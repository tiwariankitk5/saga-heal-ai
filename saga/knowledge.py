import base64
import hashlib
import json
import os
import time
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from saga.auth import authorize, identity
from saga.db import engine, transaction
from saga.providers import embedding_model
from saga.rag import insert_chunks, parse_document, retrieve

router = APIRouter(prefix="/v1/tenants/{tenant}/knowledge")


class Search(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)


@router.post("/documents", status_code=202)
async def upload(tenant: UUID, extension: str, request: Request, claims=Depends(identity)):
    if extension not in {".pdf", ".txt", ".md"}:
        raise HTTPException(415, "unsupported document format")
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "manage")
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > 5_000_000:
            raise HTTPException(413, "document too large")
        raw.extend(part)
    if not raw:
        raise HTTPException(422, "empty document")
    document = uuid4()
    data = dict(raw=base64.b64encode(raw).decode(), extension=extension,
                sha256=hashlib.sha256(raw).hexdigest())
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "manage")
        db.execute(text("INSERT INTO documents(id,tenant_id,state,data) VALUES(:id,:t,'queued',CAST(:d AS jsonb))"),
                   {"id": document, "t": tenant, "d": json.dumps(data)})
    return {"document_id": document, "state": "queued"}


@router.delete("/documents/{document}", status_code=204)
def delete(tenant: UUID, document: UUID, claims=Depends(identity)):
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "manage")
        deleted = db.execute(text("DELETE FROM documents WHERE tenant_id=:t AND id=:id RETURNING id"),
                             {"t": tenant, "id": document}).first()
        if deleted is None:
            raise HTTPException(404)
    return Response(status_code=204)


@router.post("/search")
def search(tenant: UUID, body: Search, claims=Depends(identity)):
    with transaction("control", tenant) as db:
        authorize(db, claims, tenant, "read")
    return retrieve(tenant, body.query, body.limit)


def index_one(tenant):
    with transaction("control", tenant) as db:
        row = db.execute(text("SELECT id,data FROM documents WHERE tenant_id=:t AND state='queued' "
                              "ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED"), {"t": tenant}).mappings().first()
        if not row:
            return False
        data = row["data"]
        try:
            body = parse_document(base64.b64decode(data["raw"]), data["extension"])
        except Exception:
            state, metadata = "rejected", {"sha256": data["sha256"], "reason": "unreadable document"}
        else:
            try:
                with db.begin_nested():
                    insert_chunks(db, tenant, row["id"], body)
            except (ValueError,RuntimeError,KeyError) as exc:
                import logging
                import re
                match = re.search(r"HTTP (\d{3})", str(exc))
                logging.getLogger(__name__).warning("Indexing deferred: %s; provider_http_status=%s", type(exc).__name__, match.group(1) if match else "unavailable")
                state, metadata = "deferred", dict(data, reason="Provider unavailable or request budget exceeded")
            else:
                state, metadata = "indexed", {"sha256": data["sha256"], "model": embedding_model(),
                                              "name":data.get("name","uploaded document")}
        db.execute(text("UPDATE documents SET state=:s,data=CAST(:d AS jsonb) WHERE tenant_id=:t AND id=:id"),
                   {"t": tenant, "id": row["id"], "s": state, "d": json.dumps(metadata)})
        return True


def run():
    import logging
    while True:
        if not (os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY")):
            time.sleep(5)
            continue
        with engine("control").connect() as db:
            tenants = db.execute(text("SELECT id FROM tenants ORDER BY id")).scalars().all()
        for tenant in tenants:
            try:
                index_one(tenant)
            except Exception:
                logging.error("Ingestion transaction rolled back; retrying later")
        time.sleep(5)


if __name__ == "__main__":
    run()
