from uuid import UUID
from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy import text
from saga.auth import identity, authorize
from saga.db import transaction

from saga.metrics import instrument
from saga.console import router as console_router
from saga.session import router as session_router
from saga.plans import router as plan_router
from saga.incidents import router as incident_router
from saga.knowledge import router as knowledge_router

from saga.cloud_runtime import lifespan

app = FastAPI(title="SAGA-HEAL control plane", lifespan=lifespan)

instrument(app, "control")
app.include_router(console_router)
app.include_router(session_router)
app.include_router(knowledge_router)
app.include_router(incident_router)
app.include_router(plan_router)

@app.get("/health/ready")
def ready():
    from saga.db import engine
    try:
        from saga.cloud_runtime import enabled
        with engine("control").connect() as db:
            db.execute(text("SELECT 1 FROM memberships LIMIT 0"))
        if enabled():
            from saga.session import store
            for service in ("order", "payment", "inventory", "shipping"):
                with engine(service).connect() as db:
                    db.execute(text("SELECT 1 FROM records LIMIT 0"))
            if not store().ping():
                raise RuntimeError("session store unavailable")
    except Exception:
        raise HTTPException(503, "required database or session store unavailable") from None
    return {"status": "ready"}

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
    if resource not in {"sagas", "incidents", "evidence", "plans", "approvals", "audit", "evaluations", "documents", "investigations", "recovery_attempts"}:
        raise HTTPException(404)
    if not 1 <= limit <= 100:
        raise HTTPException(422)
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "read")
        return [dict(row) for row in db.execute(text(f"SELECT id, state, created_at FROM {resource} WHERE tenant_id=:t ORDER BY created_at DESC,id LIMIT :n"), {"t":tenant,"n":limit}).mappings()]
