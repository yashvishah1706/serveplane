"""Model registry: artifacts in S3, state and audit trail in PostgreSQL, events through an outbox."""
import hashlib, io, json, time
import numpy as np
import onnx, onnxruntime as ort
import psycopg2, psycopg2.extras

SCHEMA = """
create table if not exists models(name text, version int, sha256 text not null, status text not null,
  metrics jsonb not null, primary key(name, version));
create unique index if not exists one_live on models(name) where status='live';
create unique index if not exists one_canary on models(name) where status='canary';
create table if not exists holdout(name text primary key, data bytea not null);
create table if not exists audit(id serial primary key, entry jsonb not null, prev text not null, hash text not null);
create table if not exists outbox(id serial primary key, payload jsonb not null, sent boolean not null default false);
"""
MAX_BYTES = 20_000_000

class Rejected(Exception):
    pass

def session(path_or_bytes):
    o = ort.SessionOptions(); o.intra_op_num_threads = 1
    return ort.InferenceSession(path_or_bytes, o, providers=["CPUExecutionProvider"])

def predict(sess, x):
    return sess.run(None, {sess.get_inputs()[0].name: np.asarray(x, np.float32)})[0]

def evaluate(blob, x, y, floor, budget_ms):
    """Check a submitted model before it can serve traffic. Only ONNX is accepted: loading it runs no user code."""
    if len(blob) > MAX_BYTES:
        raise Rejected("too_large")
    try:
        model = onnx.load_model_from_string(blob)
        onnx.checker.check_model(model)
        if any(t.external_data for t in model.graph.initializer):
            raise Rejected("external_data")
        sess = session(blob)
    except Rejected:
        raise
    except Exception:
        raise Rejected("not_a_model")
    if sess.get_inputs()[0].shape[-1] != x.shape[1]:
        raise Rejected("wrong_inputs")
    try:
        labels = predict(sess, x)
        times = []
        for row in x[:200]:
            t = time.perf_counter(); predict(sess, row[None]); times.append((time.perf_counter() - t) * 1000)
    except Exception:
        raise Rejected("fails_to_run")
    acc, p95 = float((labels == y).mean()), float(np.percentile(times, 95))
    if acc < floor:
        raise Rejected("less_accurate")
    if p95 > budget_ms:
        raise Rejected("too_slow")
    return {"accuracy": round(acc, 4), "p95_ms": round(p95, 3)}

class Registry:
    def __init__(self, dsn, s3, bucket, floor=0.80, budget_ms=20.0):
        self.dsn, self.s3, self.bucket, self.floor, self.budget_ms = dsn, s3, bucket, floor, budget_ms
        with self.tx() as c:
            c.execute(SCHEMA)

    def tx(self):
        reg = self
        class Tx:
            def __enter__(self):
                self.conn = psycopg2.connect(reg.dsn); self.cur = self.conn.cursor(); return self.cur
            def __exit__(self, et, ev, tb):
                (self.conn.rollback if et else self.conn.commit)(); self.conn.close()
        return Tx()

    def _log(self, c, action, **detail):
        c.execute("select pg_advisory_xact_lock(1)")
        c.execute("select hash from audit order by id desc limit 1")
        prev = (c.fetchone() or ["0"])[0]
        entry = {"action": action, **detail}
        digest = hashlib.sha256((prev + json.dumps(entry, sort_keys=True)).encode()).hexdigest()
        c.execute("insert into audit(entry,prev,hash) values(%s,%s,%s)", (json.dumps(entry), prev, digest))
        c.execute("insert into outbox(payload) values(%s)", (json.dumps(entry),))

    def verify_audit(self):
        with self.tx() as c:
            c.execute("select entry,prev,hash from audit order by id")
            last = "0"
            for entry, prev, digest in c.fetchall():
                if prev != last or hashlib.sha256((prev + json.dumps(entry, sort_keys=True)).encode()).hexdigest() != digest:
                    return False
                last = digest
        return True

    def set_holdout(self, name, x, y):
        buf = io.BytesIO(); np.savez_compressed(buf, x=x, y=y)
        with self.tx() as c:
            c.execute("insert into holdout values(%s,%s) on conflict(name) do update set data=excluded.data",
                      (name, psycopg2.Binary(buf.getvalue())))

    def submit(self, name, blob):
        with self.tx() as c:
            c.execute("select data from holdout where name=%s", (name,))
            row = c.fetchone()
            c.execute("select metrics->>'accuracy' from models where name=%s and status='live'", (name,))
            live = c.fetchone()
        if not row:
            raise Rejected("unknown_model_name")
        data = np.load(io.BytesIO(bytes(row[0])), allow_pickle=False)
        floor = max(self.floor, float(live[0]) - 0.01) if live else self.floor
        sha = hashlib.sha256(blob).hexdigest()
        try:
            metrics = evaluate(blob, data["x"], data["y"], floor, self.budget_ms)
        except Rejected as e:
            with self.tx() as c:
                self._log(c, "rejected", name=name, sha256=sha, reason=str(e))
            raise
        self.s3.put_object(Bucket=self.bucket, Key=f"models/{sha}.onnx", Body=blob, ServerSideEncryption="AES256")
        with self.tx() as c:
            c.execute("select pg_advisory_xact_lock(2)")
            c.execute("select coalesce(max(version),0)+1 from models where name=%s", (name,))
            version = c.fetchone()[0]
            c.execute("insert into models values(%s,%s,%s,'approved',%s)", (name, version, sha, json.dumps(metrics)))
            self._log(c, "approved", name=name, version=version, sha256=sha)
        return {"version": version, **metrics}

    def load(self, sha):
        blob = self.s3.get_object(Bucket=self.bucket, Key=f"models/{sha}.onnx")["Body"].read()
        if hashlib.sha256(blob).hexdigest() != sha:
            raise Rejected("artifact_changed")
        return session(blob)

    def release(self, name, version):
        """First release goes live; later ones start as a canary."""
        with self.tx() as c:
            c.execute("select pg_advisory_xact_lock(2)")
            c.execute("select sha256 from models where name=%s and version=%s and status in ('approved','retired')", (name, version))
            row = c.fetchone()
            if not row:
                raise Rejected("not_releasable")
            self.load(row[0])
            c.execute("select 1 from models where name=%s and status='live'", (name,))
            status = "canary" if c.fetchone() else "live"
            if status == "canary":
                c.execute("update models set status='approved' where name=%s and status='canary'", (name,))
            c.execute("update models set status=%s where name=%s and version=%s", (status, name, version))
            self._log(c, status, name=name, version=version)
        return status

    def finish(self, name, version, promote, why):
        with self.tx() as c:
            c.execute("select pg_advisory_xact_lock(2)")
            c.execute("select 1 from models where name=%s and version=%s and status='canary'", (name, version))
            if not c.fetchone():
                return False
            if promote:
                c.execute("update models set status='retired' where name=%s and status='live'", (name,))
            c.execute("update models set status=%s where name=%s and version=%s",
                      ("live" if promote else "rolled_back", name, version))
            self._log(c, "promoted" if promote else "rolled_back", name=name, version=version, why=why)
        return True

    def routes(self, name):
        with self.tx() as c:
            c.execute("select status,version,sha256 from models where name=%s and status in ('live','canary')", (name,))
            return {s: (v, h) for s, v, h in c.fetchall()}

    def flush_events(self, send):
        """Send unsent events. A crash between send and mark repeats an event, never loses one."""
        with self.tx() as c:
            c.execute("select id,payload from outbox where not sent order by id for update skip locked")
            rows = c.fetchall()
            for i, payload in rows:
                send(payload)
                c.execute("update outbox set sent=true where id=%s", (i,))
        return len(rows)
