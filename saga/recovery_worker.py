"""Start only for a specific business service after the recovery safety gate passes."""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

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
    tenant, plan = UUID(binding["tenant_id"]), UUID(binding["plan_id"])
    with transaction(os.environ["RECOVERY_SERVICE"],tenant) as db:
        result = db.execute(text("SELECT o.response FROM recovery_grants g "
            "JOIN operations o ON o.tenant_id=g.tenant_id AND o.id=g.operation_id "
            "JOIN records r ON r.tenant_id=g.tenant_id AND r.id=CAST(g.proposal->>'entity_id' AS uuid) "
            "WHERE g.tenant_id=:t AND g.plan_id=:p AND o.fingerprint=('recovery:' || g.plan_hash) "
            "AND r.data=o.response"),{"t":tenant,"p":plan}).scalar_one_or_none()
        if result is None:
            raise ApplicationError("authoritative result unavailable", non_retryable=True)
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
