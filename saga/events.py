import os
from datetime import datetime, timezone
from functools import lru_cache
from sqlalchemy import text
from saga.db import transaction
from saga.domain import Event


@lru_cache(maxsize=1)
def producer_for(bootstrap):
    from confluent_kafka import Producer
    return Producer({"bootstrap.servers":bootstrap,"enable.idempotence":True,"message.timeout.ms":10000})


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
