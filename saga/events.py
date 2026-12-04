import os
from datetime import datetime, timezone
from functools import lru_cache
from sqlalchemy import text
from saga.db import transaction
from saga.domain import Event


def kafka_config(bootstrap):
    config = {"bootstrap.servers": bootstrap}
    protocol = os.getenv("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT")
    if os.getenv("ENVIRONMENT") == "production" and protocol != "SASL_SSL":
        raise ValueError("production Kafka requires SASL_SSL")
    if protocol == "SASL_SSL":
        config.update({
            "security.protocol": protocol,
            "sasl.mechanisms": os.environ["KAFKA_SASL_MECHANISM"],
            "sasl.username": os.environ["KAFKA_SASL_USERNAME"],
            "sasl.password": os.environ["KAFKA_SASL_PASSWORD"],
            "ssl.ca.location": os.environ["KAFKA_SSL_CA_LOCATION"],
            "enable.ssl.certificate.verification": True,
            "ssl.endpoint.identification.algorithm": "https",
        })
    elif protocol != "PLAINTEXT":
        raise ValueError("unsupported Kafka security protocol")
    return config


@lru_cache(maxsize=1)
def producer_for(bootstrap):
    from confluent_kafka import Producer
    return Producer({**kafka_config(bootstrap), "enable.idempotence": True, "message.timeout.ms": 10000})


def publish_batch(service, tenant, limit=50):
    producer = producer_for(os.environ["KAFKA_BOOTSTRAP_SERVERS"])
    with transaction(service, tenant) as db:
        rows = db.execute(text('SELECT id,body FROM outbox WHERE tenant_id=:t AND sent_at IS NULL ORDER BY created_at LIMIT :n FOR UPDATE SKIP LOCKED'), {'t':tenant,'n':limit}).mappings().all()
        for row in rows:
            event = Event.model_validate(row['body'])
            errors=[]
            producer.produce('saga.domain.v1',key=str(event.saga_id),value=event.model_dump_json(),on_delivery=lambda err,msg: errors.append(err) if err else None)
            if producer.flush(12) or errors:
                raise RuntimeError('delivery not confirmed')
            db.execute(text('UPDATE outbox SET sent_at=:now WHERE id=:id AND tenant_id=:t'), {'now':datetime.now(timezone.utc),'id':row['id'],'t':tenant})
        return len(rows)


def consume_once(consumer, handler):
    message=consumer.poll(1.0)
    if message is None:
        return False
    if message.error():
        raise RuntimeError(str(message.error()))
    event=Event.model_validate_json(message.value())
    # Handler must commit the inbox and projection atomically before returning.
    handler(event)
    consumer.commit(message=message, asynchronous=False)
    return True
