"""End to end on one machine: CloudFormation on the moto emulator, real PostgreSQL, Kafka and HTTP server."""
import json, os, subprocess, sys, time, concurrent.futures as cf
sys.path.insert(0, "tests")
import boto3, httpx, numpy as np, psycopg2
from kafka import KafkaConsumer
from dock.core import Registry
from dock import relay
from conftest import X, Y, model

env = dict(os.environ, DATABASE_URL="postgresql://dock:dock@localhost/dock", BUCKET="dock-models", S3_ENDPOINT="http://localhost:5055",
           AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test", AWS_DEFAULT_REGION="us-east-1", SCIENTIST_TOKEN="s", OPERATOR_TOKEN="o")
os.environ.update(env)
procs = [subprocess.Popen(["moto_server", "-p", "5055"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
try:
    time.sleep(3)
    cfn = boto3.client("cloudformation", endpoint_url=env["S3_ENDPOINT"])
    cfn.create_stack(StackName="serveplane", TemplateBody=open("infra.yaml").read())
    print("stack", cfn.describe_stacks(StackName="serveplane")["Stacks"][0]["StackStatus"])
    with psycopg2.connect(env["DATABASE_URL"]) as c, c.cursor() as cur:
        cur.execute("drop table if exists models, holdout, audit, outbox")
    s3 = boto3.client("s3", endpoint_url=env["S3_ENDPOINT"])
    Registry(env["DATABASE_URL"], s3, "dock-models").set_holdout("fraud", X[2000:], Y[2000:])
    procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "dock.api:from_env", "--factory", "--port", "8077", "--log-level", "warning"], env=env))
    h = httpx.Client(base_url="http://localhost:8077", timeout=30)
    for _ in range(60):
        try: h.get("/health"); break
        except httpx.TransportError: time.sleep(0.5)
    sc, op = {"x-token": "s"}, {"x-token": "o"}
    def submit(blob): return h.post("/models/fraud", content=blob, headers=sc)
    def release(v): return h.post(f"/models/fraud/{v}/release", headers=op).json()["status"]
    v1 = submit(model()).json(); print("v1", v1, release(v1["version"]))
    bad = {"junk file": b"junk", "wrong inputs": model(width=8), "weak model": model(flip=0.6, seed=1)}
    for name, blob in bad.items():
        r = submit(blob); print(name, r.json()); assert r.status_code == 422
    def ask(i):
        t = time.perf_counter()
        r = h.post("/predict/fraud", json={"rows": [X[2000 + i % 1000].tolist()], "request_id": f"q{i}"})
        return r.status_code, r.json().get("version"), (time.perf_counter() - t) * 1000
    def load(n):
        t = time.time()
        with cf.ThreadPoolExecutor(16) as ex: out = list(ex.map(ask, range(n)))
        ms = [o[2] for o in out]
        return {"requests": n, "errors": sum(o[0] != 200 for o in out), "rps": round(n / (time.time() - t)),
                "p95_ms": round(float(np.percentile(ms, 95)), 1)}
    v2 = submit(model(1900)).json(); print("v2", v2, release(v2["version"]))
    res = load(3000); print("load with good canary", res); assert res["errors"] == 0
    now = ask(1)[1]; print("serving", now); assert now == 2
    sent = relay.main(once=True); print("events sent", sent); assert sent == 8
    ok = Registry(env["DATABASE_URL"], s3, "dock-models").verify_audit(); print("audit intact", ok); assert ok
    print(f"::notice title=End to end::3000 requests, {res['errors']} errors, {res['rps']} req/s, p95 {res['p95_ms']} ms, events {sent}")
finally:
    for p in procs[::-1]:
        p.terminate()
