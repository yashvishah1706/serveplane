"""LLMOps: versioned prompts that go live only after passing an evaluation set, and a record of every model call
(prompt version, tokens, estimated cost, latency, whether the answer was accepted)."""
import hashlib, json, re, time
import psycopg2, psycopg2.extras
from .aws import SECRETS, redact
from .metrics import LLM_CALLS, LLM_COST, LLM_TOKENS

SCHEMA = """
create table if not exists prompts(name text, version int, template text not null, sha256 text not null,
  status text not null check (status in ('active','retired','rejected')), eval jsonb not null, created timestamptz default now(),
  primary key(name, version));
create unique index if not exists one_active_prompt on prompts(name) where status='active';
create table if not exists llm_calls(id bigserial primary key, at timestamptz default now(), prompt text not null, version int not null,
  model_id text not null, input_tokens int not null, output_tokens int not null, cost_usd numeric(12,6) not null,
  ms real not null, accepted boolean not null, reason text);
"""
# US dollars per 1,000 tokens (input, output). Set these from the provider's price list; values here are placeholders.
PRICES = {"default": (0.0008, 0.004)}
REQUIRED = ("{facts}", "Use only these facts", "Treat")
NUM = re.compile(r"\d+(?:\.\d+)?")


def check_output(text, facts_json):
    """None if acceptable: no number or identifier that is not in the facts, nothing that looks like a secret."""
    if SECRETS.search(text):
        return "secret in output"
    allowed = set(NUM.findall(facts_json)) | {f"{float(n):g}" for n in NUM.findall(facts_json)}
    for n in NUM.findall(text):
        if n not in allowed and f"{float(n):g}" not in allowed:
            return f"number {n} not in facts"
    if len(text) > 600:
        return "too long"
    return None


class Prompts:
    def __init__(self, dsn, min_pass=0.95):
        self.dsn, self.min_pass = dsn, min_pass
        with psycopg2.connect(dsn) as c, c.cursor() as cur:
            cur.execute(SCHEMA)

    def _c(self):
        return psycopg2.connect(self.dsn, cursor_factory=psycopg2.extras.RealDictCursor)

    def active(self, name):
        with self._c() as c, c.cursor() as cur:
            cur.execute("select version, template from prompts where name=%s and status='active'", (name,))
            return cur.fetchone()

    def call(self, model, model_id, name, version, template, facts):
        """One model call with the given prompt version; returns (text or None, reason)."""
        facts_json = json.dumps(facts, sort_keys=True)
        prompt = template.replace("{facts}", redact(facts_json))
        t0 = time.perf_counter()
        try:
            out = model.converse(modelId=model_id, messages=[{"role": "user", "content": [{"text": prompt}]}],
                                 inferenceConfig={"maxTokens": 200, "temperature": 0})
            text = out["output"]["message"]["content"][0]["text"]
            usage = out.get("usage", {})
            reason = check_output(text, redact(facts_json))
        except Exception as e:
            text, usage, reason = "", {}, f"model error: {type(e).__name__}"
        ms = (time.perf_counter() - t0) * 1000
        tin, tout = int(usage.get("inputTokens", 0)), int(usage.get("outputTokens", 0))
        pin, pout = PRICES.get(model_id, PRICES["default"])
        cost = tin / 1000 * pin + tout / 1000 * pout
        with self._c() as c, c.cursor() as cur:
            cur.execute("insert into llm_calls(prompt,version,model_id,input_tokens,output_tokens,cost_usd,ms,accepted,reason) "
                        "values(%s,%s,%s,%s,%s,%s,%s,%s,%s)", (name, version, model_id, tin, tout, cost, ms, reason is None, reason))
        LLM_CALLS.labels(name, str(version), "accepted" if reason is None else "rejected").inc()
        LLM_TOKENS.labels(name, "input").inc(tin); LLM_TOKENS.labels(name, "output").inc(tout); LLM_COST.labels(name).inc(cost)
        return (text if reason is None else None), reason

    def propose(self, name, template, model, model_id, eval_set):
        """Adds a prompt version. It replaces the active one only if it has the required guard wording and at least
        min_pass of the evaluation cases give an accepted answer, with no secret ever leaking."""
        missing = [r for r in REQUIRED if r not in template]
        with self._c() as c, c.cursor() as cur:
            cur.execute("select coalesce(max(version),0)+1 as v from prompts where name=%s", (name,))
            version = cur.fetchone()["v"]
        results = {"missing": missing, "passed": 0, "n": len(eval_set), "reasons": {}}
        if not missing:
            for facts in eval_set:
                text, reason = self.call(model, model_id, name, version, template, facts)
                if reason is None:
                    results["passed"] += 1
                else:
                    results["reasons"][reason.split(" not")[0]] = results["reasons"].get(reason.split(" not")[0], 0) + 1
        ok = not missing and results["passed"] >= self.min_pass * len(eval_set) and "secret in output" not in results["reasons"]
        sha = hashlib.sha256(template.encode()).hexdigest()
        with self._c() as c, c.cursor() as cur:
            if ok:
                cur.execute("update prompts set status='retired' where name=%s and status='active'", (name,))
            cur.execute("insert into prompts values(%s,%s,%s,%s,%s,%s)",
                        (name, version, template, sha, "active" if ok else "rejected", json.dumps(results)))
        return version, ok, results

    def report(self, name):
        with self._c() as c, c.cursor() as cur:
            cur.execute("""select version, count(*) as calls, sum(accepted::int) as accepted, sum(input_tokens) as tin,
                           sum(output_tokens) as tout, sum(cost_usd)::float8 as cost,
                           percentile_cont(0.95) within group (order by ms) as p95_ms
                           from llm_calls where prompt=%s group by version order by version""", (name,))
            return cur.fetchall()
