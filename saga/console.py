"""Same-origin actions for the authenticated showcase console."""
import json
import os
from uuid import UUID, uuid5
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from saga.auth import authorize
from saga.db import transaction
from saga.incidents import investigate
from saga.plans import approve
from saga.session import origin, session_claims, store
from saga.workflow import RecoverApprovedOperation

router = APIRouter(prefix="/session/tenants/{tenant}")


class OrderInput(BaseModel):
    saga_id: UUID
    sku: str = Field(min_length=1,max_length=100)
    amount_minor: int = Field(gt=0,le=100000000)
    quantity: int = Field(ge=1,le=10000)
    journey: Literal["normal","payment_timeout"]


def browser_action(request: Request):
    if request.headers.get("origin") != origin():
        raise HTTPException(403,"invalid request origin")
    return session_claims(request)


def access_header(request):
    token = store().get("session:"+request.cookies.get("saga_session",""))
    if not token:
        raise HTTPException(401,"session expired")
    return {"Authorization":"Bearer "+token}


@router.post("/journeys",status_code=201)
def order(tenant: UUID, body: OrderInput, request: Request):
    browser_action(request)
    payload = dict(body.model_dump(mode="json"),operation_id=str(uuid5(body.saga_id,"order")),
                   correlation_id=str(body.saga_id))
    response = httpx.post(f"http://order:8000/v1/tenants/{tenant}/records",json=payload,
                          headers=access_header(request),timeout=10)
    if response.status_code != 201:
        raise HTTPException(response.status_code,"order rejected")
    return response.json()


@router.get("/timeline/{saga}")
def timeline(tenant: UUID, saga: UUID, request: Request):
    claims = session_claims(request)
    with transaction("control",tenant) as db:
        authorize(db,claims,tenant,"read")
        args = {"t":tenant,"s":saga,"sid":str(saga)}
        state = db.execute(text("SELECT state FROM sagas WHERE tenant_id=:t AND id=:s"),args).scalar_one_or_none()
        events = db.execute(text("SELECT body FROM event_receipts WHERE tenant_id=:t AND saga_id=:s "
                                 "ORDER BY (body->>'occurred_at')::timestamptz,id"),args).scalars().all()
        incidents = db.execute(text("SELECT id,state,data FROM incidents WHERE tenant_id=:t AND data->>'saga_id'=:sid "
                                    "ORDER BY created_at DESC,id"),args).mappings().all()
        facts = db.execute(text("SELECT id,data FROM evidence WHERE tenant_id=:t AND data->>'saga_id'=:sid"),args).mappings().all()
        studies = db.execute(text("SELECT i.id,i.state,i.data FROM investigations i JOIN incidents n "
                    "ON n.tenant_id=i.tenant_id AND CAST(n.id AS text)=i.data->>'incident_id' "
                    "WHERE i.tenant_id=:t AND n.data->>'saga_id'=:sid ORDER BY i.created_at DESC"),args).mappings().all()
        plans = db.execute(text("SELECT id,data FROM plans WHERE tenant_id=:t AND data->'proposal'->>'saga_id'=:sid "
                                "ORDER BY created_at DESC"),args).mappings().all()
        role = db.execute(text("SELECT role FROM memberships WHERE tenant_id=:t AND issuer=:i AND subject=:sub"),
                          dict(args,i=claims["iss"],sub=claims["sub"])).scalar_one()
        indexed = db.execute(text("SELECT count(*) FROM documents WHERE tenant_id=:t AND state='indexed'"),args).scalar_one()
        return {"state":state or "awaiting order event","role":role,"indexed":indexed,"events":events,
                "incidents":[dict(r) for r in incidents],"evidence":[dict(r) for r in facts],
                "investigations":[dict(r) for r in studies],"plans":[dict(r) for r in plans]}


@router.post("/investigate/{incident}")
def diagnosis(tenant: UUID, incident: UUID, request: Request):
    return investigate(tenant,incident,browser_action(request))


class Consent(BaseModel):
    plan_hash: str = Field(pattern="^[a-f0-9]{64}$")


@router.post("/recover/{plan_id}",status_code=202)
async def recover(tenant: UUID, plan_id: UUID, body: Consent, request: Request):
    claims = browser_action(request)
    headers = access_header(request)
    # The showcase dispatches only the verified refund path.
    with transaction("control",tenant) as db:
        authorize(db,claims,tenant,"approve")
        action = db.execute(text("SELECT data->'proposal'->>'proposed_action' FROM plans WHERE tenant_id=:t AND id=:id"),
                            {"t":tenant,"id":plan_id}).scalar_one_or_none()
        if action != "REFUND_CAPTURE":
            raise HTTPException(409,"unsupported showcase recovery")
    approve(tenant,plan_id,body.plan_hash,claims)
    async with httpx.AsyncClient(timeout=8) as api:
        registered = await api.post(f"http://payment:8000/v1/tenants/{tenant}/grants/{plan_id}",headers=headers)
    if registered.status_code != 200:
        raise HTTPException(registered.status_code,"grant registration failed")
    client = await Client.connect(os.environ["TEMPORAL_ADDRESS"])
    wid = f"refund-{tenant}-{plan_id}"
    try:
        await client.start_workflow(RecoverApprovedOperation.run,{"tenant_id":str(tenant),"plan_id":str(plan_id)},
            id=wid,task_queue="approved-payment",id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE)
    except WorkflowAlreadyStartedError:
        pass
    return {"workflow_id":wid,"state":"submitted"}
