"""Project durable event receipts and service versions without inferring missing effects."""
import json
import os
import time
from uuid import UUID

from confluent_kafka import Consumer, Producer
from pydantic import ValidationError
from sqlalchemy import text

from saga.business import INITIAL
from saga.db import engine, transaction
from saga.domain import Event
from saga.events import publish_batch
from saga.recovery import EFFECTS

SOURCES = {event: service for service, (_, event) in INITIAL.items()}
SOURCES.update({event: service for service, _, event in EFFECTS.values()})
TOPIC = "saga.domain.v1"
DLQ = "saga.domain.dead.v1"


def project(event: Event):
    service = SOURCES.get(event.event_type)
    if service is None:
        raise ValueError("unsupported event type")
    entity = UUID(str(event.payload.get("id")))
    if str(event.saga_id) != event.payload.get("saga_id") or event.payload.get("version") != event.entity_version:
        raise ValueError("inconsistent event payload")
    args = {"id": event.event_id, "t": event.tenant_id, "s": event.saga_id, "b": event.model_dump_json()}
    with transaction("control", event.tenant_id) as db:
        inserted = db.execute(text("INSERT INTO event_receipts(tenant_id,id,saga_id,body) "
                                   "VALUES(:t,:id,:s,CAST(:b AS jsonb)) ON CONFLICT DO NOTHING RETURNING id"), args).first()
        if not inserted:
            previous = db.execute(text("SELECT body FROM event_receipts WHERE tenant_id=:t AND id=:id"), args).scalar_one()
            if previous != event.model_dump(mode="json"):
                raise ValueError("event identity collision")
            return
        db.execute(text("INSERT INTO sagas(id,tenant_id,state) VALUES(:s,:t,'observed') ON CONFLICT DO NOTHING"), args)
        data = db.execute(text("SELECT data FROM sagas WHERE id=:s AND tenant_id=:t FOR UPDATE"),args).scalar_one()
        key = service + "/" + str(entity)
        if event.entity_version > data.get(key, {}).get("version", 0):
            data[key] = {"version":event.entity_version,"state":event.payload["state"],"operation_id":str(event.operation_id)}
            db.execute(text("UPDATE sagas SET data=CAST(:d AS jsonb) WHERE id=:s AND tenant_id=:t"),
                       dict(args,d=json.dumps(data)))


def publish_forever(service):
    while True:
        with engine("control").connect() as db:
            tenants = db.execute(text("SELECT id FROM tenants")).scalars().all()
        for tenant in tenants:
            publish_batch(service, tenant)
        time.sleep(1)


def consume_forever():
    bootstrap = os.environ["KAFKA_BOOTSTRAP_SERVERS"]
    consumer = Consumer({"bootstrap.servers":bootstrap,"group.id":"saga-projection-v1","auto.offset.reset":"earliest",
                         "enable.auto.commit":False,"enable.auto.offset.store":False})
    producer = Producer({"bootstrap.servers":bootstrap,"enable.idempotence":True,"message.timeout.ms":10000})
    consumer.subscribe([TOPIC])
    try:
        while True:
            message = consumer.poll(1)
            if message is None:
                continue
            if message.error():
                raise RuntimeError(str(message.error()))
            try:
                project(Event.model_validate_json(message.value()))
            except (ValidationError, ValueError, KeyError):
                # Retain the source coordinates for authorized review, never copy untrusted input into logs.
                errors = []
                producer.produce(DLQ, value=json.dumps({"topic":message.topic(),"partition":message.partition(),
                    "offset":message.offset(),"reason":"invalid event"}),
                    on_delivery=lambda err, _: errors.append(err) if err else None)
                if producer.flush(12) or errors:
                    raise RuntimeError("dead-letter delivery failed")
            consumer.commit(message=message,asynchronous=False)
    finally:
        consumer.close()


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 2:
        publish_forever(sys.argv[1])
    else:
        consume_forever()
