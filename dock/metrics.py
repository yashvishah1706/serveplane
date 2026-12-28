"""Prometheus metrics that SRE dashboards and alerts read (see monitoring/)."""
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REG = CollectorRegistry()
REQUESTS = Counter("serveplane_requests_total", "Prediction requests", ["model", "version", "status"], registry=REG)
LATENCY = Histogram("serveplane_request_seconds", "Prediction latency", ["model"], registry=REG,
                    buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5))
CANARY = Counter("serveplane_canary_decisions_total", "Canary outcomes", ["model", "result"], registry=REG)
LLM_CALLS = Counter("serveplane_llm_calls_total", "LLM calls", ["prompt", "version", "outcome"], registry=REG)
LLM_TOKENS = Counter("serveplane_llm_tokens_total", "LLM tokens", ["prompt", "direction"], registry=REG)
LLM_COST = Counter("serveplane_llm_cost_usd_total", "Estimated LLM cost in US dollars", ["prompt"], registry=REG)
BREAKS = Counter("serveplane_breaks_processed_total", "Settlement breaks processed", ["route"], registry=REG)
BREAK_DUPES = Counter("serveplane_breaks_duplicate_total", "Redelivered breaks skipped", registry=REG)
BREAK_LAG = Gauge("serveplane_break_oldest_unprocessed_seconds", "Age of the oldest break waiting", registry=REG)
