"""Read-only retrieval smoke benchmark against the provisioned tenant's indexed runbooks."""
import argparse
import json
from time import perf_counter
from uuid import UUID
from sqlalchemy import text
from saga.db import transaction
from saga.rag import retrieve
from saga.providers import provider

CASES = [
    ("payment acknowledgement lost after capture; reconcile original operation", "payment_timeout.md"),
    ("refund already applied; avoid issuing a second refund", "duplicate_refund.md"),
    ("expired authorization; obtain new evidence and independent approval", "stale_approval.md"),
    ("dead letter replay after schema error and reconciliation", "dead_letter.md"),
    ("inventory reservation release failed during compensation", "failed_inventory_release.md"),
    ("shipment failure after fulfillment processing", "shipping_failure.md"),
    ("Kafka consumer restart and offset recovery", "kafka_consumer_recovery.md"),
    ("compensation failed; verify corrective operation outcome", "failed_compensation.md"),
]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--tenant",required=True,type=UUID)
    args=parser.parse_args()
    if provider("EMBEDDING")!="gemini":
        raise RuntimeError("Gemini free-tier configuration required")
    with transaction("control",args.tenant) as db:
        names={str(r.id):r.name for r in db.execute(text("SELECT id,data->>'name' AS name FROM documents WHERE tenant_id=:t AND state='indexed'"),{"t":args.tenant})}
    missing={expected for _,expected in CASES}-set(names.values())
    if missing:
        raise RuntimeError("Missing indexed runbooks: "+", ".join(sorted(missing)))
    rows=[]
    for query,expected in CASES:
        start=perf_counter()
        try:
            result=retrieve(args.tenant,query,k=3)
            ranked=list(dict.fromkeys(names.get(str(r["document_id"]),"unknown") for r in result))
            rank=ranked.index(expected)+1 if expected in ranked else None
            row=dict(query=query,expected=expected,ranked=ranked,hit_at_3=rank is not None,hit_at_1=rank==1,reciprocal_rank=1/rank if rank else 0,latency_ms=round((perf_counter()-start)*1000))
        except Exception as exc:
            row=dict(query=query,expected=expected,ranked=[],hit_at_3=False,hit_at_1=False,reciprocal_rank=0,latency_ms=round((perf_counter()-start)*1000),error=type(exc).__name__)
        rows.append(row)
        print(json.dumps(row),flush=True)
    print(json.dumps(dict(cases=len(rows),hit_at_3=sum(r["hit_at_3"] for r in rows),hit_at_1=sum(r["hit_at_1"] for r in rows),mrr_at_3=sum(r["reciprocal_rank"] for r in rows)/len(rows),rows=rows)))
    return int(not all(r["hit_at_3"] for r in rows))

if __name__=="__main__":
    raise SystemExit(main())
