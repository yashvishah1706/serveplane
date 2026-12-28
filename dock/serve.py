"""Routes predictions to the live model and a small share to the canary; decides the canary on its own."""
import hashlib, threading
import numpy as np
from .core import predict
from .metrics import CANARY

class Router:
    def __init__(self, registry, share=0.10, sample=200, max_bad=0.02, max_disagree=0.10):
        self.reg, self.share, self.sample, self.max_bad, self.max_disagree = registry, share, sample, max_bad, max_disagree
        self.cache, self.seen, self.lock = {}, {}, threading.Lock()

    def _session(self, sha):
        if sha not in self.cache:
            self.cache[sha] = self.reg.load(sha)
        return self.cache[sha]

    def predict(self, name, request_id, x):
        routes = self.reg.routes(name)
        if "live" not in routes:
            raise KeyError(name)
        live_v, live_sha = routes["live"]
        answer = predict(self._session(live_sha), x)
        canary = routes.get("canary")
        bucket = int(hashlib.sha256(request_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
        if not canary or bucket >= self.share:
            return live_v, answer
        version, sha = canary
        try:
            other = predict(self._session(sha), x)
            bad, differ = False, bool((other != answer).any())
        except Exception:
            other, bad, differ = None, True, False
        with self.lock:
            s = self.seen.setdefault((name, version), [0, 0, 0])
            s[0] += 1; s[1] += bad; s[2] += differ
            n, errors, diffs = s
        if errors > self.max_bad * self.sample or diffs > self.max_disagree * self.sample:
            if self.reg.finish(name, version, False, f"errors={errors} disagreements={diffs} of {n}"):
                CANARY.labels(name, "rolled_back").inc()
        elif n >= self.sample:
            if self.reg.finish(name, version, True, f"errors={errors} disagreements={diffs} of {n}"):
                CANARY.labels(name, "promoted").inc()
        return (live_v, answer) if other is None else (version, other)

    def confidence(self, name, x):
        """Probability of class 1 from the live model, for callers that act on the answer automatically."""
        live_v, live_sha = self.reg.routes(name)["live"]
        sess = self._session(live_sha)
        out = sess.run(None, {sess.get_inputs()[0].name: np.asarray(x, np.float32)})
        return float(np.asarray(out[1])[0][1]) if len(out) > 1 else float(out[0][0])
