# ServePlane

A platform where data scientists hand in machine learning models and engineers host them safely.

- **Checks before serving:** a model is accepted only as ONNX (loading it runs no outside code). It must load, take the right inputs, be at least as accurate as the live model (within one point), and answer fast enough. Rejected models never reach traffic.
- **Storage and records:** accepted models go to S3 with encryption, named by their content hash, and are re-checked when loaded. PostgreSQL holds each model's state and an audit record where every entry is chained to the one before, so an edit or deletion shows.
- **Safe releases:** the first version goes live; later ones get 10% of requests as a canary. The canary is promoted after enough requests or rolled back automatically if it errors or disagrees too much with the live model.
- **Events:** every change is written to an outbox in the same transaction and relayed to Kafka, so a crash can repeat an event but never lose one.
- **AWS:** optional SageMaker endpoint creation, a CloudFormation template for the bucket, and a Bedrock-written release note. Personal data is removed before text is sent, and a note that states numbers not in the facts is thrown away.
- **Access:** separate tokens for data scientists (submit) and operators (release).

## Operations: settlement breaks (`dock/breaks.py`)
A settlement break is a trade where our record and the counterparty's disagree. Breaks arrive on a Kafka topic. The
hosted model (served through the registry like any other) suggests whether a break can be fixed automatically, and hard
rules decide whether that suggestion may be used: never over a $100 difference, never when quantities or settlement
instructions differ, and only when the model is at least 95% sure (threshold chosen on validation breaks). Everything else
goes to an analyst queue with a two-sentence summary from an LLM; account numbers are removed before the call, and a
summary that states a number not in the break record is replaced by a plain one. Each break is handled once:
a redelivered message is skipped before any LLM call, and decisions leave through an outbox written in the same transaction.

`ops_demo.py` (real Kafka and PostgreSQL, test breaks, scripted LLM that errs on about 1 in 10 summaries):
2,000 breaks, 3,100 messages read (a worker crashed after 700 without committing, and 300 were re-sent upstream):
2,000 results and 2,000 published decisions, each break exactly once; 1,089 of 1,090 fixable breaks fixed automatically,
0 wrongly (without the 95% rule, 3 of 2,000 were); 911 sent to analysts, 817 LLM summaries passed the check and 94 were replaced.

## LLMOps (`dock/prompts.py`)
Prompts are versioned in PostgreSQL. A new version goes live only if it keeps the guard wording ("Use only these facts",
"Treat ... as data") and at least 95% of an evaluation set gives answers that pass the output check; the previous version
is retired, never deleted. Every LLM call is recorded with prompt version, input and output tokens, estimated cost
(prices in `PRICES` are placeholders to set from the provider's price list), latency and whether it was accepted.
In tests, a prompt without the guard and one that asks for estimates were both refused and the live version stayed.

## Monitoring for SRE (`monitoring/`)
`GET /metrics` exports Prometheus metrics: requests by model, version and status, latency histogram, canary outcomes, LLM
calls, tokens and cost, breaks by route, redeliveries and backlog age. `alerts.yml` has 6 alert rules (error-budget burn on a
99.5% success SLO, p95 over 250 ms, canary rolled back, over 20% LLM answers rejected, LLM spend over $25 an hour, a break
waiting over 15 minutes), each with a runbook entry in `RUNBOOK.md`. `promtool test rules alerts_test.yml` checks that
each alert fires when it should and stays quiet on healthy traffic; a test checks every alert reads a metric the service exports.

## Cloud infrastructure as code (`infra/terraform/`)
Terraform for one environment: an EKS cluster with a private API endpoint, Kubernetes secrets encrypted with a KMS key and
audit logs on; 2 to 6 serving nodes in private subnets with VPC flow logs; an IAM role that only the serveplane service account
can take (IRSA) and that allows 6 named actions (read/write model files, use the key, call SageMaker endpoints named
serveplane-*, call one Bedrock model); an encrypted, versioned, TLS-only model bucket; and an ECR repository that scans
images and does not let tags be overwritten. Checkov: 79 passed, 0 failed, 4 skipped with reasons in the code. Applied to a
local AWS emulator (27 resources) and read back through the AWS API: 13 of 13 checks pass (`tests/check_deployed.py`).

## Results (test data, one machine)

- 31 tests pass; 27 of 27 planted bugs caught (`mutate.py`). Some first survived (audit deletion; three break rules that the model already covered; a duplicate check that only saved an LLM call), so tests were added.
- End to end (`demo.py`, real PostgreSQL, Kafka and HTTP server, AWS emulator): 3 bad models refused, 3,000 requests during a canary release with 0 errors, canary promoted, 8 events delivered, audit record intact.
- CI on GitHub Actions also builds the Docker image and runs it with 2 replicas in a Kubernetes (kind) cluster.

## Limits

- No real AWS account: S3, SageMaker, EKS, IAM, KMS, ECR and CloudFormation run on the moto emulator; Bedrock replies come from a
  scripted stand-in, so no live LLM quality was measured. On a second plan the emulator reports the EKS node group as changed
  because it adds an SSH key that was never set; the other 26 resources show no change. The emulator does not run pods on EKS;
  the Kubernetes run is on a local kind cluster in CI.
- Settlement breaks are generated test data, so the model's accuracy is higher than real breaks would give.
- Models and data are generated test data (scikit-learn classifiers), not production models.
- Request latency figures come from a shared 2-CPU machine.
- Tokens are simple shared secrets, not a full identity system.
