"""Start only for a specific business service after the recovery safety gate passes."""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid5
from saga.domain import Event, Proposal

from sqlalchemy import text
from temporalio import activity
from temporalio.client import Client
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from saga.db import transaction
from saga.recovery import apply_grant
from saga.workflow import RecoverApprovedOperation


@activity.defn(name="apply_approved_grant")
def apply(binding: dict) -> dict:
    try:
        return apply_grant(os.environ["RECOVERY_SERVICE"],UUID(binding["tenant_id"]),UUID(binding["plan_id"]))
    except ValueError as exc:
        raise ApplicationError(str(exc), non_retryable=True) from None


@activity.defn(name="verify_approved_effect")
def verify(binding: dict) -> dict:
    return verify_effect(os.environ["RECOVERY_SERVICE"], UUID(binding["tenant_id"]), UUID(binding["plan_id"]))


def verify_effect(service: str, tenant: UUID, plan: UUID) -> dict:
    """Verify the committed effect using service-owned data."""
    with transaction(service,tenant) as db:
        result = db.execute(text("SELECT o.response FROM recovery_grants g "
            "JOIN operations o ON o.tenant_id=g.tenant_id AND o.id=g.operation_id "
            "JOIN records r ON r.tenant_id=g.tenant_id AND r.id=CAST(g.proposal->>'entity_id' AS uuid) "
            "WHERE g.tenant_id=:t AND g.plan_id=:p AND o.fingerprint=('recovery:' || g.plan_hash) "
            "AND r.data=o.response"),{"t":tenant,"p":plan}).scalar_one_or_none()
        if result is None:
            raise ApplicationError("authoritative result unavailable", non_retryable=True)
        grant = db.execute(text("SELECT proposal FROM recovery_grants WHERE tenant_id=:t AND plan_id=:p"),
                           {"t":tenant,"p":plan}).scalar_one()
        proposal = Proposal.model_validate(grant)
        event_type = None
        if service == "payment" and result["state"] == "refunded":
            if result.get("journey") == "payment_timeout":
                event_type = "RecoveryVerified"
            elif result.get("journey") in {"normal", "inventory_failure"}:
                event_type = "InventoryRefundVerified"
        elif service == "order" and result["state"] == "cancelled" and result.get("journey") in {"normal", "inventory_failure"}:
            event_type = "InventoryCancellationVerified"
        if event_type:
            event = Event(event_id=uuid5(plan,"verified"),event_type=event_type,tenant_id=tenant,
                          saga_id=proposal.saga_id,correlation_id=proposal.incident_id,
                          operation_id=proposal.operation_id,entity_version=result["version"],payload=result)
            db.execute(text("INSERT INTO outbox(id,tenant_id,saga_id,body) VALUES(:id,:t,:s,CAST(:b AS jsonb)) "
                            "ON CONFLICT DO NOTHING"),{"id":event.event_id,"t":tenant,"s":event.saga_id,"b":event.model_dump_json()})
        return result


async def run():
    service = os.environ["RECOVERY_SERVICE"]
    if service not in {"order","payment","inventory"}:
        raise ValueError("unsupported recovery service")
    client = await Client.connect(os.environ["TEMPORAL_ADDRESS"])
    with ThreadPoolExecutor(4) as executor:
        worker = Worker(client,task_queue="approved-"+service,workflows=[RecoverApprovedOperation],
                        activities=[apply,verify],activity_executor=executor)
        await worker.run()


if __name__ == "__main__":
    asyncio.run(run())
