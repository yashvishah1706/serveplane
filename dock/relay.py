import json, os, time
import boto3
from kafka import KafkaProducer
from .core import Registry

def main(once=False):
    reg = Registry(os.environ["DATABASE_URL"], boto3.client("s3", endpoint_url=os.getenv("S3_ENDPOINT") or None), os.environ["BUCKET"])
    p = KafkaProducer(bootstrap_servers=os.getenv("KAFKA", "localhost:9092"), acks="all")
    send = lambda e: p.send("model-events", json.dumps(e).encode()).get(timeout=10)
    while True:
        n = reg.flush_events(send)
        if once:
            return n
        time.sleep(1)

if __name__ == "__main__":
    main()
