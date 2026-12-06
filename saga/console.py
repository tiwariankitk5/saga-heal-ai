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


@router.get("/observability")
async def observability(tenant: UUID, request: Request):
    import asyncio
    from datetime import datetime, timezone
    from fastapi.responses import JSONResponse
    claims = session_claims(request)
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "read")
    from saga.cloud_runtime import enabled
    if enabled():
        from saga.db import engine
        def probe_db(service):
            try:
                with engine(service).connect() as db:
                    db.execute(text("SELECT 1"))
                state = "ready"
            except Exception:
                state = "unreachable"
            return {"id": service, "state": state,
                    "created_at": datetime.now(timezone.utc).isoformat()}
        rows = await asyncio.gather(*(asyncio.to_thread(probe_db, name)
                                     for name in ("control", "order", "payment", "inventory", "shipping")))
        from saga.cloud_runtime import worker_health
        rows.extend({"id": name, "state": state, "created_at": datetime.now(timezone.utc).isoformat()}
                    for name, state in worker_health().items())
        return JSONResponse(rows, headers={"Cache-Control": "no-store"})
    async with httpx.AsyncClient(timeout=2) as client:
        async def probe(service):
            try:
                response = await client.get(f"http://{service}:8000/health/ready")
                return {"id": service, "state": "ready" if response.status_code == 200 else "not_ready",
                        "created_at": datetime.now(timezone.utc).isoformat()}
            except httpx.HTTPError:
                return {"id": service, "state": "unreachable", "created_at": datetime.now(timezone.utc).isoformat()}
        rows = await asyncio.gather(*(probe(name) for name in ("control", "order", "payment", "inventory", "shipping")))
    return JSONResponse(rows, headers={"Cache-Control": "no-store"})


class OrderInput(BaseModel):
    saga_id: UUID
    sku: str = Field(min_length=1,max_length=100)
    amount_minor: int = Field(gt=0,le=100000000)
    quantity: int = Field(ge=1,le=10000)
    journey: Literal["normal","payment_timeout","inventory_failure"]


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
    claims = browser_action(request)
    payload = dict(body.model_dump(mode="json"),operation_id=str(uuid5(body.saga_id,"order")),
                   correlation_id=str(body.saga_id))
    from saga.cloud_runtime import enabled
    if enabled():
        from saga.business import Create, create_record
        with transaction("control",tenant) as db:
            authorize(db,claims,tenant,"propose")
        return create_record("order",tenant,Create.model_validate(payload))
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
        approvals = db.execute(text("SELECT a.id,a.state,a.created_at,a.data FROM approvals a JOIN plans p "
                                    "ON p.tenant_id=a.tenant_id AND p.id=a.id "
                                    "WHERE a.tenant_id=:t AND p.data->\'proposal\'->>\'saga_id\'=:sid "
                                    "ORDER BY a.created_at DESC,a.id"),args).mappings().all()
        role = db.execute(text("SELECT role FROM memberships WHERE tenant_id=:t AND issuer=:i AND subject=:sub"),
                          dict(args,i=claims["iss"],sub=claims["sub"])).scalar_one()
        indexed = db.execute(text("SELECT count(*) FROM documents WHERE tenant_id=:t AND state='indexed'"),args).scalar_one()
        return {"state":state or "awaiting order event","role":role,"indexed":indexed,"events":events,
                "incidents":[dict(r) for r in incidents],"evidence":[dict(r) for r in facts],
                "investigations":[dict(r) for r in studies],"plans":[dict(r) for r in plans],
                 "approvals":[dict(r) for r in approvals]}


@router.post("/investigate/{incident}")
def diagnosis(tenant: UUID, incident: UUID, request: Request):
    return investigate(tenant,incident,browser_action(request))


class Consent(BaseModel):
    plan_hash: str = Field(pattern="^[a-f0-9]{64}$")


@router.post("/cancellation/{incident}",status_code=201)
def cancellation(tenant: UUID, incident: UUID, request: Request):
    from saga.incidents import propose_cancellation
    return propose_cancellation(tenant,incident,browser_action(request))


@router.post("/recover/{plan_id}",status_code=202)
async def recover(tenant: UUID, plan_id: UUID, body: Consent, request: Request):
    claims = browser_action(request)
    headers = access_header(request)
    # The showcase dispatches only the verified refund path.
    with transaction("control",tenant) as db:
        authorize(db,claims,tenant,"approve")
        action = db.execute(text("SELECT data->'proposal'->>'proposed_action' FROM plans WHERE tenant_id=:t AND id=:id"),
                            {"t":tenant,"id":plan_id}).scalar_one_or_none()
        if action not in {"REFUND_CAPTURE", "CANCEL_ORDER"}:
            raise HTTPException(409,"unsupported showcase recovery")
    service = "order" if action == "CANCEL_ORDER" else "payment"
    prefix = "cancel" if service == "order" else "refund"
    approve(tenant,plan_id,body.plan_hash,claims)
    from saga.cloud_runtime import enabled, enqueue_recovery
    if enabled():
        from starlette.concurrency import run_in_threadpool
        await run_in_threadpool(enqueue_recovery,tenant,plan_id,claims)
        return {"workflow_id":f"{prefix}-{tenant}-{plan_id}","state":"submitted"}
    async with httpx.AsyncClient(timeout=8) as api:
        registered = await api.post(f"http://{service}:8000/v1/tenants/{tenant}/grants/{plan_id}",headers=headers)
    if registered.status_code != 200:
        raise HTTPException(registered.status_code,"grant registration failed")
    client = await Client.connect(os.environ["TEMPORAL_ADDRESS"])
    wid = f"{prefix}-{tenant}-{plan_id}"
    try:
        await client.start_workflow(RecoverApprovedOperation.run,{"tenant_id":str(tenant),"plan_id":str(plan_id)},
            id=wid,task_queue="approved-"+service,id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE)
    except WorkflowAlreadyStartedError:
        pass
    return {"workflow_id":wid,"state":"submitted"}
