import hmac, os, uuid
import boto3
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
from .core import Registry, Rejected, MAX_BYTES
from .serve import Router

class Ask(BaseModel):
    rows: list[list[float]] = Field(min_length=1, max_length=100)
    request_id: str = ""

def create_app(registry, tokens, **router_args):
    app, router = FastAPI(title="ServePlane Cloud"), Router(registry, **router_args)

    def need(role, token):
        if not tokens.get(role) or not hmac.compare_digest(token.encode(), tokens[role].encode()):
            raise HTTPException(403, "not allowed")

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/models/{name}", status_code=201)
    async def submit(name: str, request: Request, x_token: str = Header("")):
        need("scientist", x_token)
        blob = bytearray()
        async for chunk in request.stream():
            blob += chunk
            if len(blob) > MAX_BYTES:
                raise HTTPException(413, "too_large")
        try:
            return registry.submit(name, bytes(blob))
        except Rejected as e:
            raise HTTPException(422, str(e))

    @app.post("/models/{name}/{version}/release")
    def release(name: str, version: int, x_token: str = Header("")):
        need("operator", x_token)
        try:
            return {"status": registry.release(name, version)}
        except Rejected as e:
            raise HTTPException(409, str(e))

    @app.post("/predict/{name}")
    def ask(name: str, body: Ask):
        try:
            version, labels = router.predict(name, body.request_id or uuid.uuid4().hex, body.rows)
        except KeyError:
            raise HTTPException(404, "no live model")
        except Exception:
            raise HTTPException(422, "bad input")
        return {"version": version, "labels": [int(v) for v in labels]}

    return app

def from_env():
    s3 = boto3.client("s3", endpoint_url=os.getenv("S3_ENDPOINT") or None)
    reg = Registry(os.environ["DATABASE_URL"], s3, os.environ["BUCKET"])
    return create_app(reg, {"scientist": os.getenv("SCIENTIST_TOKEN", ""), "operator": os.getenv("OPERATOR_TOKEN", "")})
