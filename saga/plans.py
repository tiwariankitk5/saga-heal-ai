"""Persistent validation and independent human approval. No execution authority is issued here."""
import json
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text

from saga.auth import authorize, identity
from saga.db import transaction
from saga.domain import Action, Proposal
from saga.safety import digest, validate

router = APIRouter(prefix="/v1/tenants/{tenant}/plans")
SERVICES = {Action.REFUND_CAPTURE:"payment", Action.RELEASE_RESERVATION:"inventory", Action.CANCEL_ORDER:"order"}


def check_evidence(db, tenant, plan):
    incident = db.execute(text("SELECT state,data FROM incidents WHERE tenant_id=:t AND id=:id FOR SHARE"),
                          {"t":tenant,"id":plan.incident_id}).mappings().first()
    if not incident or incident["state"] != "open" or incident["data"]["revision"] != plan.evidence_revision:
        raise HTTPException(409,"incident closed or evidence revision changed")
    if incident["data"]["saga_id"] != str(plan.saga_id):
        raise HTTPException(409,"saga mismatch")
    rows = db.execute(text("SELECT id,data FROM evidence WHERE tenant_id=:t AND id = ANY(:ids)"),
                      {"t":tenant,"ids":plan.evidence_ids}).mappings().all()
    ids = {r["id"] for r in rows if r["data"]["incident_id"] == str(plan.incident_id)
           and r["data"]["revision"] == plan.evidence_revision}
    if ids != set(plan.evidence_ids):
        raise HTTPException(409,"evidence not bound to this incident revision")
    for row in rows:
        data = row["data"]
        snapshot = data["snapshot"]
        record = snapshot.get("response",{})
        if data["service"] != SERVICES.get(plan.proposed_action) or record.get("id") != str(plan.entity_id):
            continue
        if snapshot.get("status") != "committed":
            raise HTTPException(409,"effect evidence not committed")
        if plan.proposed_action == Action.CANCEL_ORDER:
            from saga.safety import inventory_cancellation_evidence
            from uuid import uuid5
            if (incident["data"]["service"] != "inventory"
                    or plan.operation_id != uuid5(plan.incident_id,"cancel")
                    or not any(r["id"] == uuid5(plan.incident_id,"verified_refund")
                               and inventory_cancellation_evidence(data,r["data"]) for r in rows)):
                raise HTTPException(409,"matching verified inventory refund required")
        if plan.proposed_action == Action.REFUND_CAPTURE and (
                incident["data"]["service"] == "inventory" or record.get("journey") in {"normal", "inventory_failure"}):
            if incident["data"]["service"] != "inventory":
                raise HTTPException(409,"normal journey requires inventory incident")
            from saga.safety import inventory_refund_evidence
            matches = [r for r in rows if inventory_refund_evidence(data,r["data"])]
            if len(matches) != 1:
                raise HTTPException(409,"matching inventory rejection evidence required")
        state = dict(record,id=plan.entity_id,tenant_id=tenant,saga_id=UUID(record["saga_id"]))
        errors = validate(plan,state,ids,tenant)
        if errors:
            raise HTTPException(409,errors)
        return
    raise HTTPException(409,"missing authoritative effect evidence")


def actor(claims):
    return {"issuer":claims["iss"],"subject":claims["sub"]}


@router.post("",status_code=201)
def propose(tenant: UUID, plan: Proposal, claims=Depends(identity)):
    if tenant != plan.tenant_id:
        raise HTTPException(409,"tenant mismatch")
    binding = digest(plan)
    data = dict(proposal=plan.model_dump(mode="json"),hash=binding,requester=actor(claims))
    with transaction("control",tenant) as db:
        authorize(db,claims,tenant,"propose")
        check_evidence(db,tenant,plan)
        inserted = db.execute(text("INSERT INTO plans(id,tenant_id,state,data) VALUES(:id,:t,'validated',CAST(:d AS jsonb)) "
                                   "ON CONFLICT DO NOTHING RETURNING id"),
                              {"id":plan.plan_id,"t":tenant,"d":json.dumps(data)}).first()
        if not inserted:
            existing = db.execute(text("SELECT data FROM plans WHERE tenant_id=:t AND id=:id"),
                                  {"t":tenant,"id":plan.plan_id}).scalar_one_or_none()
            if existing != data:
                raise HTTPException(409,"plan identity conflict")
    return {"plan_id":plan.plan_id,"hash":binding,"state":"validated"}


@router.post("/{plan_id}/approval",status_code=201)
def approve(tenant: UUID, plan_id: UUID, plan_hash: str, claims=Depends(identity)):
    with transaction("control",tenant) as db:
        authorize(db,claims,tenant,"approve")
        row = db.execute(text("SELECT data FROM plans WHERE tenant_id=:t AND id=:id"),
                         {"t":tenant,"id":plan_id}).scalar_one_or_none()
        if not row or row["hash"] != plan_hash:
            raise HTTPException(409,"plan binding mismatch")
        if row["requester"] == actor(claims):
            raise HTTPException(403,"independent approver required")
        plan = Proposal.model_validate(row["proposal"])
        check_evidence(db,tenant,plan)
        expires = db.execute(text("SELECT clock_timestamp()")).scalar_one()+timedelta(minutes=5)
        data = dict(plan_id=str(plan_id),hash=plan_hash,approver=actor(claims),expires_at=expires.isoformat())
        created = db.execute(text("INSERT INTO approvals(id,tenant_id,state,data) VALUES(:id,:t,'approved',CAST(:d AS jsonb)) "
                                  "ON CONFLICT DO NOTHING RETURNING id"),
                             {"id":plan_id,"t":tenant,"d":json.dumps(data)}).first()
        if not created:
            previous = db.execute(text("SELECT data FROM approvals WHERE tenant_id=:t AND id=:id "
                "AND CAST(data->>'expires_at' AS timestamptz)>clock_timestamp()"),{"t":tenant,"id":plan_id}).scalar_one_or_none()
            if previous and previous["hash"] == plan_hash and previous["approver"] == actor(claims):
                return previous
            raise HTTPException(409,"plan already has an approval")
        db.execute(text("INSERT INTO audit(id,tenant_id,state,data) VALUES(:id,:t,'plan_approved',CAST(:d AS jsonb))"),
                   {"id":uuid4(),"t":tenant,"d":json.dumps(data)})
    return data


@router.get("/{plan_id}/binding")
def binding(tenant: UUID, plan_id: UUID, claims=Depends(identity)):
    with transaction("control",tenant) as db:
        authorize(db,claims,tenant,"approve")
        row = db.execute(text("SELECT a.data AS approval,p.data AS plan FROM approvals a JOIN plans p "
                              "ON p.tenant_id=a.tenant_id AND p.id=a.id WHERE p.tenant_id=:t AND p.id=:id "
                              "AND CAST(a.data->>'expires_at' AS timestamptz)>clock_timestamp()"),
                         {"t":tenant,"id":plan_id}).mappings().first()
        if not row or row["approval"]["approver"] != actor(claims):
            raise HTTPException(403,"active independent approval required")
        plan = Proposal.model_validate(row["plan"]["proposal"])
        check_evidence(db,tenant,plan)
        return dict(row["approval"],proposal=plan.model_dump(mode="json"))
