"""Service-owned recovery grants and atomic simulated effects."""
import json
from datetime import datetime
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, HTTPException
from sqlalchemy import text

from saga.auth import authorize, bearer, identity
from saga.db import transaction
from saga.domain import Action, Event, Proposal
from saga.safety import digest, validate

EFFECTS = {
    Action.REFUND_CAPTURE: ("payment","refunded","PaymentRefunded"),
    Action.RELEASE_RESERVATION: ("inventory","released","InventoryReleased"),
    Action.CANCEL_ORDER: ("order","cancelled","OrderCancelled"),
}


def routes(app, service):
    @app.post("/v1/tenants/{tenant}/grants/{plan_id}")
    def register(tenant: UUID, plan_id: UUID, claims=Depends(identity), credentials=Depends(bearer)):
        # The approval is read directly from control, never accepted in a caller-provided body.
        url = f"http://control:8000/v1/tenants/{tenant}/plans/{plan_id}/binding"
        try:
            response = httpx.get(url,headers={"Authorization":"Bearer "+credentials.credentials},timeout=5)
        except httpx.HTTPError:
            raise HTTPException(503,"control service unavailable") from None
        if response.status_code != 200:
            raise HTTPException(response.status_code,"approval not available")
        data = response.json()
        return register_binding(service, tenant, plan_id, data)

    @app.delete("/v1/tenants/{tenant}/grants/{plan_id}")
    def revoke(tenant: UUID, plan_id: UUID, claims=Depends(identity)):
        with transaction("control",tenant) as db:
            authorize(db,claims,tenant,"approve")
        with transaction(service,tenant) as db:
            row = db.execute(text("UPDATE recovery_grants SET revoked_at=coalesce(revoked_at,clock_timestamp()) "
                                  "WHERE tenant_id=:t AND plan_id=:id RETURNING revoked_at"), {"t":tenant,"id":plan_id}).first()
            if not row:
                raise HTTPException(404)
        return {"plan_id":plan_id,"revoked_at":row[0]}


def register_binding(service: str, tenant: UUID, plan_id: UUID, data: dict):
    """Register a binding obtained from the authenticated control-plane approval."""
    plan = Proposal.model_validate(data["proposal"])
    if (plan.tenant_id != tenant or plan.plan_id != plan_id or digest(plan) != data["hash"]
            or EFFECTS.get(plan.proposed_action,(None,))[0] != service):
        raise HTTPException(409,"grant binding mismatch")
    args = {"t":tenant,"id":plan_id,"op":plan.operation_id,"hash":data["hash"],
            "plan":plan.model_dump_json(),"actor":json.dumps(data["approver"]),
            "expires":datetime.fromisoformat(data["expires_at"])}
    with transaction(service,tenant) as db:
        db.execute(text("INSERT INTO recovery_grants(tenant_id,plan_id,operation_id,plan_hash,proposal,approver,expires_at) "
                        "SELECT :t,:id,:op,:hash,CAST(:plan AS jsonb),CAST(:actor AS jsonb),:expires "
                        "WHERE :expires>clock_timestamp() ON CONFLICT DO NOTHING"),args)
        active = db.execute(text("SELECT plan_hash FROM recovery_grants WHERE tenant_id=:t AND plan_id=:id "
                                 "AND revoked_at IS NULL AND expires_at>clock_timestamp()"),args).scalar_one_or_none()
        if active != data["hash"]:
            raise HTTPException(409,"grant expired, revoked or conflicting")
    return {"plan_id":plan_id,"hash":active}


def apply_grant(service: str, tenant: UUID, plan_id: UUID):
    with transaction(service,tenant) as db:
        args = {"t":tenant,"id":plan_id}
        grant = db.execute(text("SELECT * FROM recovery_grants WHERE tenant_id=:t AND plan_id=:id FOR UPDATE"),
                           args).mappings().first()
        if not grant:
            raise ValueError("unknown grant")
        plan = Proposal.model_validate(grant["proposal"])
        effect = EFFECTS.get(plan.proposed_action)
        fingerprint = "recovery:"+digest(plan)
        if (not effect or effect[0] != service or plan.tenant_id != tenant or plan.plan_id != plan_id
                or grant["operation_id"] != plan.operation_id or grant["plan_hash"] != digest(plan)):
            raise ValueError("grant mismatch")
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                   {"key":f"{tenant}:{plan.operation_id}"})
        op = db.execute(text("SELECT fingerprint,response FROM operations WHERE tenant_id=:t AND id=:op"),
                        dict(args,op=plan.operation_id)).mappings().first()
        if op:
            if op["fingerprint"] != fingerprint:
                raise ValueError("operation collision")
            return op["response"]
        record = db.execute(text("SELECT id,tenant_id,saga_id,state,version,data FROM records "
                                 "WHERE tenant_id=:t AND id=:entity FOR UPDATE"),dict(args,entity=plan.entity_id)).mappings().first()
        if not record:
            raise ValueError("record missing")
        state = {**record["data"], **dict(record)}
        if validate(plan,state,set(plan.evidence_ids),tenant):
            raise ValueError("precondition changed")
        if plan.proposed_action == Action.RELEASE_RESERVATION:
            stock = db.execute(text("UPDATE stock SET available=available+:q WHERE tenant_id=:t AND sku=:sku RETURNING available"),
                               dict(args,q=plan.quantity,sku=state["sku"])).first()
            if not stock:
                raise ValueError("stock missing")
        result = dict(record["data"],state=effect[1],version=record["version"]+1)
        params = dict(args,entity=plan.entity_id,version=plan.expected_version,s=effect[1],d=json.dumps(result))
        applied = db.execute(text("UPDATE records SET state=:s,version=version+1,data=CAST(:d AS jsonb) "
                                  "WHERE tenant_id=:t AND id=:entity AND version=:version "
                                  "AND EXISTS(SELECT 1 FROM recovery_grants WHERE tenant_id=:t AND plan_id=:id "
                                  "AND revoked_at IS NULL AND expires_at>clock_timestamp()) RETURNING id"),params).first()
        if not applied:
            raise ValueError("expired, revoked or stale")
        db.execute(text("INSERT INTO operations VALUES(:op,:t,:f,CAST(:d AS jsonb))"),
                   dict(params,op=plan.operation_id,f=fingerprint))
        event = Event(event_id=uuid4(),event_type=effect[2],tenant_id=tenant,saga_id=plan.saga_id,
                      correlation_id=plan.incident_id,operation_id=plan.operation_id,
                      entity_version=result["version"],payload=result)
        db.execute(text("INSERT INTO outbox(id,tenant_id,saga_id,body) VALUES(:id,:t,:s,CAST(:b AS jsonb))"),
                   {"id":event.event_id,"t":tenant,"s":plan.saga_id,"b":event.model_dump_json()})
        return result
