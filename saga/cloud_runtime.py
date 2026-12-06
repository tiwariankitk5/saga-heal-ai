"""Opt-in single-instance showcase runtime; persisted jobs survive process restarts."""
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text

from saga.db import engine, transaction

log = logging.getLogger(__name__)
_health = {}
_health_lock = threading.Lock()


def heartbeat(name):
    with _health_lock:
        _health[name] = (time.monotonic(), "ready")


def worker_health():
    names = ("kafka-order", "kafka-payment", "kafka-inventory", "kafka-shipping", "kafka-projection", "recovery-worker")
    with _health_lock:
        return {name: (state if time.monotonic() - stamp < 60 else "stalled")
                for name in names for stamp, state in [_health.get(name, (time.monotonic(), "starting"))]}


def worker_failure(name, exc):
    with _health_lock:
        _health[name] = (time.monotonic(), "degraded")
    log.warning("Worker %s failed (%s); retrying", name, type(exc).__name__)


def enabled():
    return os.getenv("SAGA_RUNTIME") == "cloud"


def enqueue_recovery(tenant: UUID, plan: UUID, claims: dict):
    from saga.plans import binding
    from saga.recovery import register_binding
    data = binding(tenant, plan, claims)
    from saga.plans import SERVICES
    from saga.domain import Proposal
    service = SERVICES[Proposal.model_validate(data["proposal"]).proposed_action]
    register_binding(service, tenant, plan, data)
    with transaction("control", tenant) as db:
        db.execute(text("INSERT INTO recovery_attempts(id,tenant_id,state,data) "
                        "VALUES(:p,:t,'queued',jsonb_build_object('attempts',0,'service',CAST(:service AS text))) "
                        "ON CONFLICT DO NOTHING"), {"p":plan,"t":tenant,"service":service})


def recover_one(tenant):
    from saga.recovery import apply_grant
    from saga.recovery_worker import verify_effect
    from temporalio.exceptions import ApplicationError
    with transaction("control", tenant) as db:
        row = db.execute(text("SELECT id,data FROM recovery_attempts WHERE tenant_id=:t "
                              "AND state='queued' ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED"),
                         {"t":tenant}).mappings().first()
        if not row:
            return False
        plan = row["id"]
        args = {"p":plan,"t":tenant}
        try:
            service = row["data"].get("service", "payment")
            if service not in {"payment", "order", "inventory"}:
                raise ValueError("unsupported recovery service")
            result = apply_grant(service, tenant, plan)
            if result != verify_effect(service, tenant, plan):
                raise ValueError("verification mismatch")
        except (ValueError, ApplicationError):
            state = "needs_review"
        except Exception:
            log.warning("Recovery attempt deferred")
            state = "queued" if row["data"].get("attempts",0) < 2 else "needs_review"
        else:
            state = "verified"
        db.execute(text("UPDATE recovery_attempts SET state=:s,data=jsonb_set(data,'{attempts}',"
                        "to_jsonb(COALESCE((data->>'attempts')::int,0)+1)) WHERE tenant_id=:t AND id=:p"),
                   dict(args,s=state))
        return True


def worker(stop):
    from saga.knowledge import index_one
    while not stop.is_set():
        try:
            with engine("control").connect() as db:
                tenants = db.execute(text("SELECT id FROM tenants ORDER BY id")).scalars().all()
            for tenant in tenants:
                if stop.is_set():
                    break
                recover_one(tenant)
                index_one(tenant)
            heartbeat("recovery-worker")
        except Exception as exc:
            worker_failure("recovery-worker", exc)
        stop.wait(5)


def supervise(stop, target, *args):
    delay = 1
    while not stop.is_set():
        try:
            target(*args, stop=stop)
        except Exception as exc:
            worker_failure(threading.current_thread().name, exc)
            stop.wait(delay)
            delay = min(delay * 2, 60)
        else:
            if not stop.is_set():
                stop.wait(1)


@asynccontextmanager
async def lifespan(app):
    if not enabled():
        yield
        return
    stop = threading.Event()
    from saga.coordinator import consume_forever, publish_forever
    threads = [threading.Thread(target=worker, args=(stop,), daemon=True)]
    threads.extend(threading.Thread(target=supervise, args=(stop, publish_forever, service),
                                    daemon=True, name=f"kafka-{service}")
                   for service in ("order", "payment", "inventory", "shipping"))
    threads.append(threading.Thread(target=supervise, args=(stop, consume_forever),
                                    daemon=True, name="kafka-projection"))
    for thread in threads:
        thread.start()
    try:
        yield
    finally:
        stop.set()
        import asyncio
        await asyncio.to_thread(lambda: [thread.join(timeout=5) for thread in threads])
