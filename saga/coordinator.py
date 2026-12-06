"""Project durable event receipts and service versions without inferring missing effects."""
import json
import os
import time
from uuid import UUID, uuid5

from confluent_kafka import Consumer, Producer
from pydantic import ValidationError
from sqlalchemy import text

from saga.business import INITIAL, Create, create_record
from saga.db import engine, transaction
from saga.domain import Event
from saga.events import kafka_config, publish_batch
from saga.recovery import EFFECTS

SOURCES = {event: service for service, (_, event) in INITIAL.items()}
SOURCES.update({event: service for service, _, event in EFFECTS.values()})
SOURCES.update(PaymentOutcomeUnknown='payment', CaptureReconciled='payment', RecoveryVerified='payment', InventoryRejected='inventory')
SOURCES.update(InventoryRefundVerified='payment', InventoryCancellationVerified='order')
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

        if event.event_type == "PaymentOutcomeUnknown":
            incident = uuid5(event.saga_id, str(event.tenant_id)+"/timeout")
            info = {"saga_id":str(event.saga_id),"revision":1,"service":"payment","description":"Payment acknowledgement timed out",
                    "operation_id":str(event.operation_id)}
            db.execute(text("INSERT INTO incidents(id,tenant_id,state,data) VALUES(:id,:t,'open',CAST(:d AS jsonb)) "
                            "ON CONFLICT DO NOTHING"),dict(args,id=incident,d=json.dumps(info)))
            db.execute(text("UPDATE sagas SET state='incident' WHERE tenant_id=:t AND id=:s AND state='observed'"),args)
        elif event.event_type == "CaptureReconciled":
            incident = uuid5(event.saga_id, str(event.tenant_id)+"/timeout")
            fact = dict(incident_id=str(incident),service="payment",operation_id=str(event.operation_id),
                        saga_id=str(event.saga_id),revision=1,snapshot={"status":"committed","response":event.payload})
            db.execute(text("INSERT INTO evidence(id,tenant_id,state,data) VALUES(:id,:t,'observed',CAST(:d AS jsonb))"),
                       dict(args,d=json.dumps(fact)))
        elif event.event_type == "InventoryRejected":
            info = {"saga_id":str(event.saga_id),"revision":1,"service":"inventory",
                    "description":"Stock reservation rejected","operation_id":str(event.operation_id)}
            db.execute(text("INSERT INTO incidents(id,tenant_id,state,data) VALUES(:id,:t,'open',CAST(:d AS jsonb)) "
                            "ON CONFLICT DO NOTHING"),dict(args,id=event.event_id,d=json.dumps(info)))
            fact = dict(incident_id=str(event.event_id), service="inventory",
                        operation_id=str(event.operation_id), saga_id=str(event.saga_id),
                        revision=1, snapshot={"status":"committed","response":event.payload})
            db.execute(text("INSERT INTO evidence(id,tenant_id,state,data) VALUES(:id,:t,'observed',CAST(:d AS jsonb)) "
                            "ON CONFLICT DO NOTHING"),dict(args,d=json.dumps(fact)))
            # The committed capture precedes inventory reservation in the same saga.
            # Preserve historical evidence; execution must still revalidate live state.
            captures = db.execute(text("SELECT body FROM event_receipts WHERE tenant_id=:t AND saga_id=:s "
                "AND body->>'event_type'='PaymentCaptured' AND body->>'operation_id'=:op"),
                dict(args,op=str(uuid5(event.saga_id,"payment")))).scalars().all()
            if len(captures) == 1:
                capture = Event.model_validate(captures[0])
                payment = capture.payload
                if (payment.get("state") == "captured" and payment.get("order_id") == event.payload.get("order_id")
                        and payment.get("amount_minor") == event.payload.get("amount_minor")
                        and payment.get("currency") == event.payload.get("currency")):
                    fact = dict(incident_id=str(event.event_id),service="payment",
                                operation_id=str(capture.operation_id),saga_id=str(event.saga_id),
                                revision=1,snapshot={"status":"committed","response":payment})
                    db.execute(text("INSERT INTO evidence(id,tenant_id,state,data) VALUES(:id,:t,'observed',CAST(:d AS jsonb)) "
                                    "ON CONFLICT DO NOTHING"),dict(args,id=uuid5(event.event_id,"payment"),d=json.dumps(fact)))
            db.execute(text("UPDATE sagas SET state='incident' WHERE tenant_id=:t AND id=:s AND state='observed'"),args)
        elif event.event_type == "ShipmentCreated":
            db.execute(text("UPDATE sagas SET state='fulfilled' WHERE tenant_id=:t AND id=:s AND state='observed'"),args)
        elif event.event_type in {"InventoryRefundVerified", "InventoryCancellationVerified"}:
            incident = db.execute(text("SELECT data FROM incidents WHERE tenant_id=:t AND id=:id AND state='open' FOR UPDATE"),
                                  dict(args,id=event.correlation_id)).scalar_one_or_none()
            if not incident or incident["service"] != "inventory" or incident["saga_id"] != str(event.saga_id):
                raise ValueError("verification incident mismatch")
            if event.event_type == "InventoryRefundVerified":
                orders = db.execute(text("SELECT body FROM event_receipts WHERE tenant_id=:t AND saga_id=:s "
                    "AND body->>'event_type'='OrderCreated' AND body->>'operation_id'=:op"),
                    dict(args,op=str(uuid5(event.saga_id,"order")))).scalars().all()
                if len(orders) != 1:
                    raise ValueError("missing original order")
                original = Event.model_validate(orders[0])
                if original.payload["id"] != event.payload.get("order_id"):
                    raise ValueError("refund order mismatch")
                for name, owner, receipt in (("verified_refund","payment",event),("order","order",original)):
                    fact = dict(incident_id=str(event.correlation_id),service=owner,
                                operation_id=str(receipt.operation_id),saga_id=str(event.saga_id),
                                revision=incident["revision"],snapshot={"status":"verified" if owner=="payment" else "committed",
                                "response":receipt.payload})
                    db.execute(text("INSERT INTO evidence(id,tenant_id,state,data) VALUES(:id,:t,'observed',CAST(:d AS jsonb)) "
                                    "ON CONFLICT DO NOTHING"),dict(args,id=uuid5(event.correlation_id,name),d=json.dumps(fact)))
            else:
                refund = db.execute(text("SELECT data FROM evidence WHERE tenant_id=:t AND id=:id"),
                                    dict(args,id=uuid5(event.correlation_id,"verified_refund"))).scalar_one_or_none()
                if not refund or refund["snapshot"]["response"].get("order_id") != event.payload.get("id"):
                    raise ValueError("verified refund missing")
                if event.payload.get("state") != "cancelled" or refund["snapshot"]["response"].get("state") != "refunded":
                    raise ValueError("compensation state mismatch")
                db.execute(text("UPDATE sagas SET state='recovered' WHERE tenant_id=:t AND id=:s AND state='incident'"),args)
                db.execute(text("UPDATE incidents SET state='resolved' WHERE tenant_id=:t AND id=:id"),
                           dict(args,id=event.correlation_id))
        elif event.event_type == "RecoveryVerified":
            db.execute(text("UPDATE sagas SET state='recovered' WHERE tenant_id=:t AND id=:s"),args)
            db.execute(text("UPDATE incidents SET state='resolved' WHERE tenant_id=:t AND id=:id"),
                       dict(args,id=event.correlation_id))


def advance(service, event):
    if not event.payload.get("journey"):
        return
    if service == "payment" and event.event_type == "PaymentOutcomeUnknown":
        with transaction(service,event.tenant_id) as db:
            record = db.execute(text("SELECT r.data FROM records r JOIN operations o ON o.tenant_id=r.tenant_id "
                "AND o.response->>'id'=CAST(r.id AS text) WHERE r.tenant_id=:t AND o.id=:op"),
                {"t":event.tenant_id,"op":event.operation_id}).scalar_one()
            observed = event.model_copy(update={"event_id":uuid5(event.event_id,"reconciled"),"event_type":"CaptureReconciled",
                "causation_id":event.event_id,"payload":record,"entity_version":record["version"]})
            db.execute(text("INSERT INTO outbox(id,tenant_id,saga_id,body) VALUES(:id,:t,:s,CAST(:b AS jsonb)) "
                            "ON CONFLICT DO NOTHING"),{"id":observed.event_id,"t":event.tenant_id,"s":event.saga_id,"b":observed.model_dump_json()})
        return
    expected = {"payment":"OrderCreated","inventory":"PaymentCaptured","shipping":"InventoryReserved"}
    if expected.get(service) != event.event_type:
        return
    fields = {key:event.payload[key] for key in ("amount_minor","currency","sku","quantity","journey")}
    create_record(service,event.tenant_id,Create(**fields,saga_id=event.saga_id,operation_id=uuid5(event.saga_id,service),
                  correlation_id=event.correlation_id,order_id=event.payload["order_id"] or event.payload["id"]))



def publish_forever(service, stop=None):
    from saga.cloud_runtime import heartbeat
    consumer = Consumer({**kafka_config(os.environ["KAFKA_BOOTSTRAP_SERVERS"]),"group.id":"saga-step-"+service,
                         "auto.offset.reset":"earliest","enable.auto.commit":False,"enable.auto.offset.store":False})
    consumer.subscribe([TOPIC])
    next_publish = 0
    try:
        while stop is None or not stop.is_set():
            if time.monotonic() >= next_publish:
                with engine("control").connect() as db:
                    tenants = db.execute(text("SELECT id FROM tenants")).scalars().all()
                for tenant in tenants:
                    publish_batch(service, tenant)
                next_publish = time.monotonic()+0.5
            msg = consumer.poll(0.25)
            if msg is None:
                if consumer.assignment():
                    heartbeat("kafka-" + service)
                continue
            if msg.error():
                raise RuntimeError(str(msg.error()))
            try:
                event = Event.model_validate_json(msg.value())
            except ValidationError:
                # The projection consumer quarantines invalid envelopes.
                consumer.commit(message=msg,asynchronous=False)
                continue
            advance(service,event)
            consumer.commit(message=msg,asynchronous=False)
            heartbeat("kafka-" + service)
    finally:
        consumer.close()


def consume_forever(stop=None):
    from saga.cloud_runtime import heartbeat
    bootstrap = os.environ["KAFKA_BOOTSTRAP_SERVERS"]
    consumer = Consumer({**kafka_config(bootstrap),"group.id":"saga-projection-v1","auto.offset.reset":"earliest",
                         "enable.auto.commit":False,"enable.auto.offset.store":False})
    producer = Producer({**kafka_config(bootstrap),"enable.idempotence":True,"message.timeout.ms":10000})
    consumer.subscribe([TOPIC])
    try:
        while stop is None or not stop.is_set():
            message = consumer.poll(1)
            if message is None:
                if consumer.assignment():
                    heartbeat("kafka-projection")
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
            heartbeat("kafka-projection")
    finally:
        consumer.close()


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 2:
        publish_forever(sys.argv[1])
    else:
        consume_forever()
