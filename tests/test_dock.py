import boto3, psycopg2, pytest
from botocore.stub import Stubber, ANY
from fastapi.testclient import TestClient
from moto import mock_aws
from dock import aws
from dock.api import create_app
from dock.core import Rejected
from dock.serve import Router
from conftest import X, DSN, model

def live(reg):
    v = reg.submit("fraud", model())["version"]
    assert reg.release("fraud", v) == "live"
    return v

def drive(router, n=1500):
    for i in range(n):
        router.predict("fraud", f"r{i}", X[2000 + i % 1000][None])

def status(v):
    with psycopg2.connect(DSN) as c, c.cursor() as cur:
        cur.execute("select status from models where version=%s", (v,)); return cur.fetchone()[0]

@pytest.mark.parametrize("blob,reason", [
    (b"junk", "not_a_model"), (b"\x00" * 20_000_001, "too_large"),
    (model(width=8), "wrong_inputs"), (model(flip=0.6, seed=1), "less_accurate")], ids=["junk", "huge", "width", "weak"])
def test_bad_models_are_rejected(reg, blob, reason):
    with pytest.raises(Rejected, match=reason):
        reg.submit("fraud", blob)
    assert reg.routes("fraud") == {}

def test_slow_model_and_unknown_name(reg):
    with pytest.raises(Rejected, match="unknown_model_name"):
        reg.submit("other", model())
    reg.budget_ms = 0.000001
    with pytest.raises(Rejected, match="too_slow"):
        reg.submit("fraud", model())

def test_accuracy_may_not_drop_below_the_live_model(reg):
    live(reg); reg.floor = 0.5
    with pytest.raises(Rejected, match="less_accurate"):
        reg.submit("fraud", model(flip=0.45, seed=2))

def test_good_canary_is_promoted(reg):
    old = live(reg)
    new = reg.submit("fraud", model(1900))["version"]
    assert reg.release("fraud", new) == "canary"
    drive(Router(reg, sample=100))
    assert (status(new), status(old)) == ("live", "retired")

def test_disagreeing_canary_is_rolled_back(reg):
    old = live(reg); reg.floor = 0.0
    with reg.tx() as c:
        c.execute("update models set metrics='{\"accuracy\":0}'")
    new = reg.submit("fraud", model(flip=1.0))["version"]
    reg.release("fraud", new)
    drive(Router(reg, sample=100))
    assert (status(new), status(old)) == ("rolled_back", "live")

def test_changed_artifact_is_not_served(reg):
    v = reg.submit("fraud", model())["version"]
    key = reg.s3.list_objects_v2(Bucket="dock-models")["Contents"][0]["Key"]
    reg.s3.put_object(Bucket="dock-models", Key=key, Body=model(1500))
    with pytest.raises(Rejected, match="artifact_changed"):
        reg.release("fraud", v)
    assert reg.routes("fraud") == {}

def test_audit_edit_is_detected(reg):
    live(reg)
    assert reg.verify_audit()
    with reg.tx() as c:
        c.execute("""update audit set entry = jsonb_set(entry,'{version}','9') where id=1""")
    assert not reg.verify_audit()

def test_events_survive_a_failed_send(reg):
    live(reg)
    def broken(_):
        raise ConnectionError
    with pytest.raises(ConnectionError):
        reg.flush_events(broken)
    got = []
    assert reg.flush_events(got.append) == 2 and reg.flush_events(got.append) == 0
    assert [e["action"] for e in got] == ["approved", "live"]

def test_api_roles(reg):
    c = TestClient(create_app(reg, {"scientist": "s", "operator": "o"}))
    assert c.post("/models/fraud", content=model()).status_code == 403
    assert c.post("/models/fraud", content=model(), headers={"x-token": "o"}).status_code == 403
    v = c.post("/models/fraud", content=model(), headers={"x-token": "s"}).json()["version"]
    assert c.post(f"/models/fraud/{v}/release", headers={"x-token": "s"}).status_code == 403
    assert c.post("/predict/fraud", json={"rows": [X[0].tolist()]}).status_code == 404
    assert c.post(f"/models/fraud/{v}/release", headers={"x-token": "o"}).json() == {"status": "live"}
    assert c.post("/predict/fraud", json={"rows": [X[0].tolist()]}).json()["version"] == v
    assert c.post("/predict/fraud", json={"rows": [[1.0]]}).status_code == 422

def test_sagemaker_endpoint_on_emulator():
    with mock_aws():
        sm = boto3.client("sagemaker", region_name="us-east-1")
        aws.host_on_sagemaker(sm, "fraud", 1, "abc", "dock-models", "arn:aws:iam::123456789012:role/r",
                              "123456789012.dkr.ecr.us-east-1.amazonaws.com/dock:1")
        assert sm.describe_endpoint(EndpointName="fraud-v1")["EndpointStatus"] == "InService"

@pytest.mark.parametrize("answer,kept", [("fraud version 2 has accuracy 0.91.", True),
                                         ("fraud version 2 has accuracy 0.99.", False),
                                         ("fraud version 2, ask a@b.com.", False)])
def test_bedrock_note_is_redacted_and_checked(answer, kept):
    client = boto3.client("bedrock-runtime", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    seen = []
    client.meta.events.register("provide-client-params.bedrock-runtime.Converse", lambda params, **k: seen.append(params))
    with Stubber(client) as stub:
        stub.add_response("converse", {"output": {"message": {"role": "assistant", "content": [{"text": answer}]}},
                          "stopReason": "end_turn", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
                          "metrics": {"latencyMs": 1}}, {"modelId": "m", "messages": ANY, "inferenceConfig": ANY})
        _, used = aws.release_note(client, "m", {"name": "fraud", "version": 2, "accuracy": 0.91},
                                   "mail jo@corp.com, account 123456789012")
    prompt = seen[0]["messages"][0]["content"][0]["text"]
    assert used is kept and "jo@corp.com" not in prompt and "123456789012" not in prompt

def test_audit_deletion_is_detected(reg):
    live(reg)
    with reg.tx() as c:
        c.execute("delete from audit where id=1")
    assert not reg.verify_audit()
