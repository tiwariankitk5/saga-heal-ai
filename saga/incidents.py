"""Reconcile a reported uncertain operation against its owning business service."""
import json
from typing import Literal
from uuid import UUID, uuid4, uuid5
from saga.domain import Action, Proposal
from saga.plans import propose
from saga.rag import retrieve

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import text

from saga.auth import authorize, bearer, identity
from saga.db import transaction
from saga.investigation import graph

router = APIRouter(prefix="/v1/tenants/{tenant}/incidents")


@router.post("/{incident}/cancellation", status_code=201)
def propose_cancellation(tenant: UUID, incident: UUID, claims=Depends(identity)):
    from saga.safety import inventory_cancellation_evidence
    with transaction("control",tenant) as db:
        authorize(db,claims,tenant,"propose")
        rows = db.execute(text("SELECT id,data FROM evidence WHERE tenant_id=:t AND id=ANY(:ids)"),
                          {"t":tenant,"ids":[uuid5(incident,"order"),uuid5(incident,"verified_refund")]}).mappings().all()
    facts = {r["id"]:r["data"] for r in rows}
    order = facts.get(uuid5(incident,"order"),{})
    refund = facts.get(uuid5(incident,"verified_refund"),{})
    if not inventory_cancellation_evidence(order,refund):
        raise HTTPException(409,"verified refund and matching order required")
    record = order["snapshot"]["response"]
    plan = Proposal(plan_id=uuid5(incident,"cancel-plan"),tenant_id=tenant,incident_id=incident,
        saga_id=UUID(record["saga_id"]),evidence_revision=order["revision"],proposed_action=Action.CANCEL_ORDER,
        entity_id=UUID(record["id"]),expected_version=record["version"],operation_id=uuid5(incident,"cancel"),
        evidence_ids=[uuid5(incident,"order"),uuid5(incident,"verified_refund")],
        reasoning_summary="Cancel pending order after verified inventory-failure refund")
    return propose(tenant,plan,claims)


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
    try:
        query = " ".join(f"{r['data']['service']} {r['data']['snapshot']['status']} "
                         f"{r['data']['snapshot'].get('response',{}).get('journey','')} operation reconciliation"
                         for r in rows)
        runbooks = retrieve(tenant,query[:2000],3)
    except Exception:
        raise HTTPException(503,"Runbook retrieval unavailable. Check the embedding provider configuration.") from None
    if not runbooks:
        raise HTTPException(409,"Index the tenant runbooks before investigating.")
    outcome = graph().invoke({"evidence":[dict(id=str(r["id"]), **r["data"]) for r in rows],
                              "runbooks":[dict(r,id=str(r["id"]),document_id=str(r["document_id"])) for r in runbooks]},
                             {"recursion_limit":5})
    result = {"incident_id":str(incident),"diagnosis":outcome.get("diagnosis"),"error":outcome.get("error")}
    status = "manual_review" if result["error"] or result["diagnosis"]["escalation_required"] else "diagnosed"
    result["runbooks"] = [{"id":str(r["id"]),"document_id":str(r["document_id"]),"content":r["content"]} for r in runbooks]
    if status == "diagnosed" and result["diagnosis"]["recommendation"] == "REFUND_CAPTURE":
        citations = result["diagnosis"]["evidence_ids"]
        facts = [r for r in rows if str(r["id"]) in citations and r["data"]["service"] == "payment"]
        record = facts[0]["data"]["snapshot"].get("response",{}) if len(facts)==1 else {}
        from saga.safety import inventory_refund_evidence
        rejected = [r for r in rows if str(r["id"]) in citations and r["data"]["service"] == "inventory"]
        inventory_supported = len(facts) == 1 and len(rejected) == 1 and inventory_refund_evidence(
            facts[0]["data"], rejected[0]["data"])
        if record.get("state") == "captured" and (record.get("journey") == "payment_timeout" or inventory_supported):
            plan = Proposal(plan_id=uuid4(),tenant_id=tenant,incident_id=incident,saga_id=UUID(record["saga_id"]),
                evidence_revision=facts[0]["data"]["revision"],proposed_action=Action.REFUND_CAPTURE,entity_id=UUID(record["id"]),
                expected_version=record["version"],operation_id=uuid5(incident,"refund"),amount_minor=record["amount_minor"],
                evidence_ids=citations,reasoning_summary=result["diagnosis"]["root_cause_hypothesis"])
            result["plan"] = propose(tenant,plan,claims)
            result["plan"]["plan_id"] = str(result["plan"]["plan_id"])
        else:
            status = "manual_review"
    investigation = uuid4()
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "investigate")
        db.execute(text("INSERT INTO investigations(id,tenant_id,state,data) VALUES(:id,:t,:s,CAST(:d AS jsonb))"),
                   {"id":investigation,"t":tenant,"s":status,"d":json.dumps(result)})
    return {"investigation_id":investigation,"state":status,**result}
