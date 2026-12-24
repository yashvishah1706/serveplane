"""Routes predictions to the live model and a small share to the canary; decides the canary on its own."""
import hashlib, threading
from .core import predict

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
            self.reg.finish(name, version, False, f"errors={errors} disagreements={diffs} of {n}")
        elif n >= self.sample:
            self.reg.finish(name, version, True, f"errors={errors} disagreements={diffs} of {n}")
        return (live_v, answer) if other is None else (version, other)
