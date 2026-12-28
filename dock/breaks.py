"""Settlement break processing: AI/ML inside an operations pipeline.

Breaks (our record of a trade's settlement disagrees with the counterparty's) arrive on a Kafka topic. The hosted
model suggests whether a break can be fixed automatically; hard rules decide whether that suggestion may be used.
Everything else goes to an analyst queue with a short summary written by an LLM under a versioned, evaluated prompt.
Each break is handled exactly once: a redelivered message is recognised and skipped, and decisions leave through an
outbox written in the same transaction as the result.
"""
import json, math, time
import numpy as np
import psycopg2, psycopg2.extras
from .metrics import BREAK_LAG, BREAKS, BREAK_DUPES

SCHEMA = """
create table if not exists break_results(break_id text primary key, route text not null check (route in ('auto','analyst')),
  model_version int, model_says int, reason text not null, summary text, prompt_version int, at timestamptz default now());
create table if not exists break_outbox(id bigserial primary key, payload jsonb not null, sent boolean not null default false);
"""
AUTO_LIMIT_USD = 100.0          # never auto-fix a money difference larger than this, whatever the model says
MIN_CONFIDENCE = 0.95           # and only when the model is this sure (chosen on validation breaks, not the test set)


def features(b):
    """12 numbers the model reads. Order matters and matches the model's training."""
    diff = abs(b["amount_ours"] - b["amount_theirs"])
    return [math.log1p(diff), diff / max(1.0, abs(b["amount_ours"])) * 1e4, abs(b["qty_ours"] - b["qty_theirs"]),
            float(b["qty_ours"] != b["qty_theirs"]), float(b["age_days"]), float(b["ssi_match"]), float(b["currency"] == "USD"),
            b["cpty_auto_rate"], float(b["fee_code"] is not None), math.log1p(abs(b["amount_ours"])), float(b["asset"] == "bond"),
            float(b["age_days"] > 3)]


def facts_for(b):
    """What the LLM may see. The account number is replaced before it leaves (see dock/aws.redact)."""
    diff = round(abs(b["amount_ours"] - b["amount_theirs"]), 2)
    return {"break_id": b["break_id"], "trade_id": b["trade_id"], "account": b["account"], "counterparty": b["counterparty"],
            "currency": b["currency"], "amount_ours": b["amount_ours"], "amount_theirs": b["amount_theirs"], "difference": diff,
            "quantity_ours": b["qty_ours"], "quantity_theirs": b["qty_theirs"], "days_open": b["age_days"],
            "instructions_match": b["ssi_match"]}


class BreakProcessor:
    def __init__(self, dsn, router, prompts, model, model_id, model_name="breaks", prompt_name="break-summary"):
        self.dsn, self.router, self.prompts, self.model, self.model_id = dsn, router, prompts, model, model_id
        self.model_name, self.prompt_name = model_name, prompt_name
        with psycopg2.connect(dsn) as c, c.cursor() as cur:
            cur.execute(SCHEMA)

    def _c(self):
        return psycopg2.connect(self.dsn, cursor_factory=psycopg2.extras.RealDictCursor)

    def decide(self, b):
        version, label = self.router.predict(self.model_name, b["break_id"], [features(b)])
        says = int(label[0])
        diff = abs(b["amount_ours"] - b["amount_theirs"])
        sure = self.router.confidence(self.model_name, [features(b)]) if says == 1 else 0.0
        blockers = [why for bad, why in ((says == 1 and sure < MIN_CONFIDENCE, "model not sure enough"), (diff > AUTO_LIMIT_USD, "difference over limit"), (b["qty_ours"] != b["qty_theirs"], "quantities differ"),
                                         (not b["ssi_match"], "settlement instructions differ")) if bad]
        if says == 1 and not blockers:
            return {"route": "auto", "model_version": version, "model_says": says, "reason": "model and rules agree"}
        reason = "model: needs a person" if says == 0 else "rules: " + ", ".join(blockers)
        return {"route": "analyst", "model_version": version, "model_says": says, "reason": reason}

    def process(self, b):
        """Returns 'auto', 'analyst' or 'duplicate'."""
        with self._c() as c, c.cursor() as cur:
            cur.execute("select 1 from break_results where break_id=%s", (b["break_id"],))
            if cur.fetchone():
                BREAK_DUPES.inc()
                return "duplicate"
        d = self.decide(b)
        summary = pv = None
        if d["route"] == "analyst":
            p = self.prompts.active(self.prompt_name)
            if p:
                summary, _ = self.prompts.call(self.model, self.model_id, self.prompt_name, p["version"], p["template"], facts_for(b))
                pv = p["version"]
            summary = summary or (f"Break {b['break_id']} on trade {b['trade_id']}: {b['currency']} {b['amount_ours']} ours vs "
                                  f"{b['amount_theirs']} theirs. {d['reason']}.")      # plain fallback when the LLM answer fails checks
        with self._c() as c, c.cursor() as cur:
            cur.execute("insert into break_results(break_id,route,model_version,model_says,reason,summary,prompt_version) "
                        "values(%s,%s,%s,%s,%s,%s,%s) on conflict do nothing returning break_id",
                        (b["break_id"], d["route"], d["model_version"], d["model_says"], d["reason"], summary, pv))
            if not cur.fetchone():
                BREAK_DUPES.inc()
                return "duplicate"
            cur.execute("insert into break_outbox(payload) values(%s)", (json.dumps({"break_id": b["break_id"], **d, "summary": summary}),))
        BREAKS.labels(d["route"]).inc()
        return d["route"]

    def flush(self, send):
        with self._c() as c, c.cursor() as cur:
            cur.execute("select id, payload from break_outbox where not sent order by id for update skip locked limit 500")
            rows = cur.fetchall()
            for r in rows:
                send(r["payload"])
            if rows:
                cur.execute("update break_outbox set sent=true where id = any(%s)", ([r["id"] for r in rows],))
            return len(rows)

    def run(self, consumer, producer, stop_after=None, topic_out="break-decisions"):
        """Kafka loop: process, publish through the outbox, then commit the offset. A crash before the commit
        means redelivery, which process() recognises."""
        done, idle = 0, 0
        while stop_after is None or done < stop_after:
            batch = consumer.poll(timeout_ms=1000, max_records=200)
            if not batch:
                idle += 1
                if stop_after is not None and idle >= 15:      # joining a consumer group can take several empty polls
                    break
                continue
            idle = 0
            oldest = min(m.timestamp for msgs in batch.values() for m in msgs)
            BREAK_LAG.set(max(0.0, time.time() - oldest / 1000))
            for msgs in batch.values():
                for m in msgs:
                    self.process(json.loads(m.value))
                    done += 1
            self.flush(lambda p: producer.send(topic_out, json.dumps(p).encode()).get(timeout=10))
            consumer.commit()
        return done


def generate(n, seed=0):
    """Test breaks with a known true answer (auto_ok) from the kind of break it is."""
    rng = np.random.default_rng(seed)
    kinds = ["rounding", "timing", "fee", "quantity", "instructions", "large_amount", "unknown"]
    weights = [0.22, 0.18, 0.15, 0.12, 0.10, 0.13, 0.10]
    out = []
    for i in range(n):
        kind = rng.choice(kinds, p=weights)
        amount = round(float(rng.lognormal(11, 1.2)), 2)
        qty = int(rng.integers(100, 100000))
        diff = {"rounding": rng.uniform(0.01, 0.99), "timing": 0.0, "fee": rng.uniform(5, 60), "quantity": amount * rng.uniform(0.01, 0.2),
                "instructions": 0.0, "large_amount": rng.uniform(500, 50000), "unknown": rng.uniform(1, 400)}[kind]
        b = {"break_id": f"BRK-{seed}-{i:06d}", "trade_id": f"T{rng.integers(10**7, 10**8)}", "account": f"{rng.integers(10**9, 10**10)}",
             "counterparty": f"CPTY{int(rng.integers(1, 40)):02d}", "currency": str(rng.choice(["USD", "EUR", "GBP"], p=[.7, .2, .1])),
             "asset": str(rng.choice(["equity", "bond"])), "amount_ours": amount, "amount_theirs": round(amount - float(diff), 2),
             "qty_ours": qty, "qty_theirs": qty - (int(qty * rng.uniform(.01, .1)) or 1 if kind == "quantity" else 0),
             "age_days": int(rng.integers(0, 2) if kind == "timing" else rng.integers(0, 10)), "ssi_match": kind != "instructions",
             "fee_code": "FEE" if kind == "fee" else None, "cpty_auto_rate": float(np.clip(rng.normal(0.6 if kind in ("rounding", "timing", "fee") else 0.4, 0.15), 0, 1))}
        b["auto_ok"] = kind in ("rounding", "timing", "fee")
        b["kind"] = str(kind)
        out.append(b)
    return out
