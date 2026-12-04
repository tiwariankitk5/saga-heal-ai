"""Reconcile a reported uncertain operation against its owning business service."""
import json
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import text

from saga.auth import authorize, bearer, identity
from saga.db import transaction
from saga.investigation import graph

router = APIRouter(prefix="/v1/tenants/{tenant}/incidents")


class Report(BaseModel):
    saga_id: UUID
    operation_id: UUID
    service: Literal["order","payment","inventory","shipping"]
    description: str = Field(min_length=1,max_length=1000)


@router.post("", status_code=201)
def reconcile(tenant: UUID, report: Report, claims=Depends(identity),
              credentials: HTTPAuthorizationCredentials=Depends(bearer)):
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "investigate")
    url = f"http://{report.service}:8000/v1/tenants/{tenant}/operations/{report.operation_id}"
    try:
        response = httpx.get(url, headers={"Authorization":"Bearer "+credentials.credentials}, timeout=5)
    except httpx.HTTPError:
        raise HTTPException(503,"authoritative service unavailable") from None
    if response.status_code in (401,403):
        raise HTTPException(response.status_code)
    if response.status_code not in (200,404):
        raise HTTPException(503,"authoritative read failed")
    snapshot = response.json() if response.status_code == 200 else {"status":"no_committed_operation"}
    if response.status_code == 200 and snapshot["response"]["saga_id"] != str(report.saga_id):
        raise HTTPException(409,"operation belongs to another saga")
    incident, evidence = uuid4(), uuid4()
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "investigate")
        data = dict(report.model_dump(mode="json"), revision=1, evidence_ids=[str(evidence)])
        db.execute(text("INSERT INTO incidents(id,tenant_id,state,data) VALUES(:id,:t,'open',CAST(:d AS jsonb))"),
                   {"id":incident,"t":tenant,"d":json.dumps(data)})
        fact = {"incident_id":str(incident),"service":report.service,"operation_id":str(report.operation_id),
                "saga_id":str(report.saga_id),"revision":1,"snapshot":snapshot}
        db.execute(text("INSERT INTO evidence(id,tenant_id,state,data) VALUES(:id,:t,'observed',CAST(:d AS jsonb))"),
                   {"id":evidence,"t":tenant,"d":json.dumps(fact)})
    return {"incident_id":incident,"evidence_id":evidence,"operation_status":snapshot["status"]}


@router.post("/{incident}/investigations", status_code=201)
def investigate(tenant: UUID, incident: UUID, claims=Depends(identity)):
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "investigate")
        rows = db.execute(text("SELECT id,data FROM evidence WHERE tenant_id=:t AND data->>'incident_id'=:i "
                               "ORDER BY created_at DESC LIMIT 20"), {"t":tenant,"i":str(incident)}).mappings().all()
    if not rows:
        raise HTTPException(404,"incident evidence unavailable")
    outcome = graph().invoke({"evidence":[dict(id=str(r["id"]), **r["data"]) for r in rows]},
                             {"recursion_limit":5})
    result = {"incident_id":str(incident),"diagnosis":outcome.get("diagnosis"),"error":outcome.get("error")}
    status = "manual_review" if result["error"] or result["diagnosis"]["escalation_required"] else "diagnosed"
    investigation = uuid4()
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "investigate")
        db.execute(text("INSERT INTO investigations(id,tenant_id,state,data) VALUES(:id,:t,:s,CAST(:d AS jsonb))"),
                   {"id":investigation,"t":tenant,"s":status,"d":json.dumps(result)})
    return {"investigation_id":investigation,"state":status,**result}
