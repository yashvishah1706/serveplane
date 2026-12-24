"""Talks to the service running in Kubernetes through port-forwards: seed, submit, release, predict."""
import sys, time, socket, traceback
sys.path.insert(0, "tests")
import boto3, httpx
from dock.core import Registry
from conftest import X, Y, model

def wait(port):
    for _ in range(60):
        try:
            socket.create_connection(("localhost", port), 1).close(); return
        except OSError:
            time.sleep(1)
    raise SystemExit(f"port {port} never opened")

def main():
  for p in (5000, 5432, 8080):
    wait(p)
  s3 = boto3.client("s3", endpoint_url="http://localhost:5000", region_name="us-east-1", aws_access_key_id="t", aws_secret_access_key="t")
  for i in range(60):
    try:
      s3.create_bucket(Bucket="dock-models"); break
    except Exception:
      if i == 59: raise
      time.sleep(2)
  Registry("postgresql://dock:dock@localhost:5432/dock", s3, "dock-models").set_holdout("fraud", X[2000:], Y[2000:])
  h = httpx.Client(base_url="http://localhost:8080", timeout=30)
  v = h.post("/models/fraud", content=model(), headers={"x-token": "s"}); assert v.status_code == 201, v.text
  assert h.post("/models/fraud", content=b"junk", headers={"x-token": "s"}).status_code == 422
  assert h.post(f"/models/fraud/{v.json()['version']}/release", headers={"x-token": "o"}).json() == {"status": "live"}
  ok = sum(h.post("/predict/fraud", json={"rows": [X[2000 + i].tolist()]}).status_code == 200 for i in range(200))
  assert ok == 200, ok
  print(f"::notice title=Kubernetes::2 replicas served 200 of 200 predictions after a model was checked and released")

try:
    main()
except BaseException:
    print("::error title=Smoke test::" + traceback.format_exc().replace("\n", " | ")[-1500:])
    raise
