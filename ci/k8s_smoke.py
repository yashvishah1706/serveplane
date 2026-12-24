"""Talks to the service running in Kubernetes through port-forwards: seed, submit, release, predict."""
import sys, time
sys.path.insert(0, "tests")
import boto3, httpx
from dock.core import Registry
from conftest import X, Y, model

s3 = boto3.client("s3", endpoint_url="http://localhost:5000", region_name="us-east-1", aws_access_key_id="t", aws_secret_access_key="t")
s3.create_bucket(Bucket="dock-models")
Registry("postgresql://dock:dock@localhost:5432/dock", s3, "dock-models").set_holdout("fraud", X[2000:], Y[2000:])
h = httpx.Client(base_url="http://localhost:8080", timeout=30)
v = h.post("/models/fraud", content=model(), headers={"x-token": "s"}); assert v.status_code == 201, v.text
assert h.post("/models/fraud", content=b"junk", headers={"x-token": "s"}).status_code == 422
assert h.post(f"/models/fraud/{v.json()['version']}/release", headers={"x-token": "o"}).json() == {"status": "live"}
ok = sum(h.post("/predict/fraud", json={"rows": [X[2000 + i].tolist()]}).status_code == 200 for i in range(200))
assert ok == 200, ok
print(f"::notice title=Kubernetes::2 replicas served 200 of 200 predictions after a model was checked and released")
