# ServePlane runbook

Every alert in `alerts.yml` links here. Metrics come from `GET /metrics` on each serving pod.

## prediction-errors
Predictions are failing fast enough to spend the 30-day error budget (99.5% success) in about two days.
1. `serveplane_requests_total` by `status` and `version`: is one model version failing? If it is a canary, it will roll back by itself; if it is live, release the previous version (`POST /models/{name}/{version}/release`).
2. `status="no_model"`: a model has no live version. Check the registry's audit trail.
3. Errors on every version: check PostgreSQL and S3 reachability from the pod.

## slow-predictions
p95 over 250 ms for 10 minutes. Check pod CPU (the model runs on CPU), recent releases, and request size (`rows` per call, max 100). Scale the deployment if load rose.

## canary-rolled-back
A new version erred or disagreed with the live one too often and was rolled back. Nothing is broken for users. Tell the data scientist; the reason is in the audit entry (`errors=... disagreements=...`).

## llm-answers-rejected
Over 20% of LLM answers failed the output check (numbers not in the facts, secrets, too long). Callers already fall back to a plain summary. Compare `llm_calls` by prompt version; if a new prompt version caused it, make the previous version active again. If the model changed, pin the previous model id.

## llm-spend
Over $25 of LLM calls in an hour (prices in `dock/prompts.py` must be set from the provider's price list). Look at `llm_calls` for the prompt and caller with the most tokens; a retry loop or a surge of breaks is the usual cause.

## breaks-backlog
A settlement break has waited over 15 minutes. Check that the break workers are running and their consumer group is not stuck rebalancing; check PostgreSQL. Redelivered breaks are safe: each is processed once.
