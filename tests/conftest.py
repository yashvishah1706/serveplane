import boto3, numpy as np, psycopg2, pytest
from moto import mock_aws
from skl2onnx import to_onnx
from sklearn.datasets import make_classification
from sklearn.linear_model import LogisticRegression
from dock.core import Registry

DSN = "postgresql://dock:dock@localhost/docktest"
X, Y = make_classification(3000, 12, n_informative=8, class_sep=1.5, random_state=7)
X = X.astype(np.float32)

def model(rows=2000, seed=0, flip=0.0, width=12):
    y = Y[:rows].copy()
    y[np.random.default_rng(seed).random(rows) < flip] ^= 1
    m = LogisticRegression(max_iter=500).fit(X[:rows, :width], y)
    return to_onnx(m, X[:1, :width], options={"zipmap": False}).SerializeToString()

@pytest.fixture
def reg():
    with psycopg2.connect(DSN) as c, c.cursor() as cur:
        cur.execute("drop table if exists models, holdout, audit, outbox")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1"); s3.create_bucket(Bucket="dock-models")
        r = Registry(DSN, s3, "dock-models")
        r.set_holdout("fraud", X[2000:], Y[2000:])
        yield r
