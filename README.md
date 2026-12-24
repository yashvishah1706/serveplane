# ServePlane

A platform where data scientists hand in machine learning models and engineers host them safely.

- **Checks before serving:** a model is accepted only as ONNX (loading it runs no outside code). It must load, take the right inputs, be at least as accurate as the live model (within one point), and answer fast enough. Rejected models never reach traffic.
- **Storage and records:** accepted models go to S3 with encryption, named by their content hash, and are re-checked when loaded. PostgreSQL holds each model's state and an audit record where every entry is chained to the one before, so an edit or deletion shows.
- **Safe releases:** the first version goes live; later ones get 10% of requests as a canary. The canary is promoted after enough requests or rolled back automatically if it errors or disagrees too much with the live model.
- **Events:** every change is written to an outbox in the same transaction and relayed to Kafka, so a crash can repeat an event but never lose one.
- **AWS:** optional SageMaker endpoint creation, a CloudFormation template for the bucket, and a Bedrock-written release note. Personal data is removed before text is sent, and a note that states numbers not in the facts is thrown away.
- **Access:** separate tokens for data scientists (submit) and operators (release).

## Results (test data, one machine)

- 17 tests pass; 15 of 15 planted bugs caught (`mutate.py`). One planted bug first survived (audit deletion), so a test was added.
- End to end (`demo.py`, real PostgreSQL, Kafka and HTTP server, AWS emulator): 3 bad models refused, 3,000 requests during a canary release with 0 errors, canary promoted, 8 events delivered, audit record intact.
- CI on GitHub Actions also builds the Docker image and runs it with 2 replicas in a Kubernetes (kind) cluster.

## Limits

- No real AWS account: S3, SageMaker and CloudFormation run on the moto emulator; Bedrock replies are stubbed in tests.
- Models and data are generated test data (scikit-learn classifiers), not production models.
- Request latency figures come from a shared 2-CPU machine.
- Tokens are simple shared secrets, not a full identity system.
