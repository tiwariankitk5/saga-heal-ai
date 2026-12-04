from uuid import UUID
from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy import text
from saga.auth import identity, authorize
from saga.db import transaction

app = FastAPI(title="SAGA-HEAL control plane")

@app.get("/health/live")
def live():
    return {"status":"alive"}

@app.get("/v1/tenants/{tenant}/overview")
def overview(tenant: UUID, claims: dict = Depends(identity)):
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "read")
        counts = {}
        for table in ("sagas", "incidents", "approvals", "recovery_attempts"):
            counts[table] = db.execute(text(f"SELECT count(*) FROM {table} WHERE tenant_id=:t"), {"t":tenant}).scalar_one()
        return counts

@app.get("/v1/tenants/{tenant}/{resource}")
def list_records(tenant: UUID, resource: str, limit: int = 50, claims: dict = Depends(identity)):
    if resource not in {"sagas", "incidents", "evidence", "plans", "approvals", "audit", "evaluations"}:
        raise HTTPException(404)
    if not 1 <= limit <= 100:
        raise HTTPException(422)
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "read")
        return [dict(row) for row in db.execute(text(f"SELECT id, state, created_at FROM {resource} WHERE tenant_id=:t ORDER BY created_at DESC,id LIMIT :n"), {"t":tenant,"n":limit}).mappings()]
