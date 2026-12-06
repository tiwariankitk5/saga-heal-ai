import hashlib
import json
from uuid import UUID, uuid4, uuid5
from typing import Literal
from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import text
from saga.auth import identity, authorize
from saga.db import transaction, engine
from saga.domain import Event
from saga.metrics import instrument
from saga.recovery import routes as recovery_routes

class Create(BaseModel):
    model_config = ConfigDict(extra="forbid")
    saga_id: UUID
    operation_id: UUID
    correlation_id: UUID
    order_id: UUID | None = None
    amount_minor: int = Field(default=0, ge=0)
    currency: str = Field(default="INR", pattern="^[A-Z]{3}$")
    journey: Literal["normal","payment_timeout","inventory_failure"] | None = None
    sku: str = Field(default="", max_length=100)
    quantity: int = Field(default=1, gt=0, le=10000)

INITIAL = {"order": ("pending", "OrderCreated"), "payment": ("captured", "PaymentCaptured"),
           "inventory": ("reserved", "InventoryReserved"), "shipping": ("created", "ShipmentCreated")}


def create_record(service: str, tenant: UUID, body: Create):
    if service != "order" and body.order_id is None:
        raise HTTPException(422, "order_id required")
    if service == "payment" and body.amount_minor <= 0:
        raise HTTPException(422, "positive capture amount required")
    if service == "inventory" and not body.sku.strip():
        raise HTTPException(422, "sku required")
    if body.journey and (not body.sku.strip() or body.amount_minor < 1):
        raise HTTPException(422,"journeys require a SKU and positive amount")
    fingerprint = hashlib.sha256(body.model_dump_json(exclude={"journey"} if body.journey is None else set()).encode()).hexdigest()
    with transaction(service, tenant) as db:
        # Serialize identical operation IDs before checking stored response.
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                   {"key": f"{tenant}:{body.operation_id}"})
        existing = db.execute(text("SELECT fingerprint, response FROM operations WHERE tenant_id=:t AND id=:id"),
                              {"t":tenant,"id":body.operation_id}).mappings().first()
        if existing:
            if existing["fingerprint"] != fingerprint:
                raise HTTPException(409, "operation key reused with different input")
            return existing["response"]
        state, event_type = INITIAL[service]
        if service == "inventory":
            # Explicit showcase failure never consumes stock.
            stock = None if body.journey == "inventory_failure" else db.execute(text("UPDATE stock SET available=available-:q WHERE tenant_id=:t AND sku=:s AND available>=:q RETURNING available"),
                               {"q":body.quantity,"t":tenant,"s":body.sku}).first()
            if stock is None:
                if not body.journey:
                    raise HTTPException(409, "insufficient stock")
                state, event_type = "rejected", "InventoryRejected"
        record = uuid4()
        response = {"id":str(record),"saga_id":str(body.saga_id),"state":state,"version":1,
                    "currency":body.currency,"amount_minor":body.amount_minor,"quantity":body.quantity,"sku":body.sku,
                    "order_id":str(body.order_id) if body.order_id else None}
        if body.journey:
            response["journey"] = body.journey
            if service == "payment" and body.journey == "payment_timeout":
                event_type = "PaymentOutcomeUnknown"
        db.execute(text("INSERT INTO records(id,tenant_id,saga_id,state,version,data) VALUES(:id,:t,:s,:st,1,CAST(:d AS jsonb))"),
                   {"id":record,"t":tenant,"s":body.saga_id,"st":state,"d":json.dumps(response)})
        event = Event(event_id=uuid4(),event_type=event_type,tenant_id=tenant,saga_id=body.saga_id,
                      correlation_id=body.correlation_id,operation_id=body.operation_id,entity_version=1,payload=response)
        db.execute(text("INSERT INTO outbox(id,tenant_id,saga_id,body) VALUES(:id,:t,:s,CAST(:b AS jsonb))"),
                   {"id":event.event_id,"t":tenant,"s":body.saga_id,"b":event.model_dump_json()})
        db.execute(text("INSERT INTO operations(id,tenant_id,fingerprint,response) VALUES(:id,:t,:f,CAST(:r AS jsonb))"),
                   {"id":body.operation_id,"t":tenant,"f":fingerprint,"r":json.dumps(response)})
        return response


def application(service: str):
    app = FastAPI(title=service)
    instrument(app, service)
    if service in {"payment","order","inventory"}:
        recovery_routes(app, service)

    @app.get("/health/live")
    def live():
        return {"service": service, "status": "alive"}

    @app.get("/health/ready")
    def ready():
        try:
            with engine(service).connect() as db:
                db.execute(text("SELECT 1"))
            return {"status": "ready"}
        except Exception:
            raise HTTPException(503, "database unavailable") from None

    @app.post("/v1/tenants/{tenant}/records", status_code=201)
    def create(tenant: UUID, body: Create, claims: dict = Depends(identity)):
        # Business routes remain operator scoped. Service delegation must be added before Saga automation.
        with transaction("control", tenant) as auth_db:
            authorize(auth_db, claims, tenant, "propose")
        if service != "order" and body.journey is not None:
            raise HTTPException(422, "a journey starts at the order service")
        if service == "order" and body.journey and body.operation_id != uuid5(body.saga_id,"order"):
            raise HTTPException(422,"journey operation ID must be derived from its saga")
        return create_record(service, tenant, body)

    @app.get("/v1/tenants/{tenant}/records/{record}")
    def inspect(tenant: UUID, record: UUID, claims: dict = Depends(identity)):
        with transaction("control", tenant) as auth_db:
            authorize(auth_db, claims, tenant, "read")
        with transaction(service, tenant) as db:
            row = db.execute(text("SELECT data FROM records WHERE tenant_id=:t AND id=:id"),
                             {"t":tenant,"id":record}).scalar_one_or_none()
            if row is None:
                raise HTTPException(404, "record not found")
            return row
    @app.get("/v1/tenants/{tenant}/operations/{operation}")
    def operation_status(tenant: UUID, operation: UUID, claims: dict = Depends(identity)):
        with transaction("control", tenant) as auth_db:
            authorize(auth_db, claims, tenant, "read")
        with transaction(service, tenant) as db:
            response = db.execute(
                text("SELECT response FROM operations WHERE tenant_id=:tenant AND id=:operation"),
                {"tenant": tenant, "operation": operation},
            ).scalar_one_or_none()
            if response is None:
                raise HTTPException(404, "no committed operation")
            return {"operation_id": operation, "status": "committed", "response": response}

    return app
