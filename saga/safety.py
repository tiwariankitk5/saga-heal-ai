import hashlib
import json
from datetime import datetime, timezone
from dataclasses import dataclass
from uuid import UUID
from saga.domain import Action, Proposal, Role


def digest(plan: Proposal) -> str:
    return hashlib.sha256(json.dumps(plan.model_dump(mode="json"), sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()

@dataclass(frozen=True)
class ApprovalBinding:
    plan_hash: str
    tenant_id: UUID
    actor: UUID
    expires_at: datetime
    revoked: bool = False


def validate(plan: Proposal, state: dict, evidence_ids: set[UUID], tenant: UUID) -> list[str]:
    errors = []
    if tenant != plan.tenant_id or state.get("tenant_id") != tenant:
        errors.append("tenant mismatch")
    if state.get("saga_id") != plan.saga_id or state.get("id") != plan.entity_id:
        errors.append("entity mismatch")
    if state.get("version") != plan.expected_version:
        errors.append("stale version")
    if not set(plan.evidence_ids) <= evidence_ids:
        errors.append("unknown evidence")
    if plan.proposed_action == Action.REFUND_CAPTURE:
        if state.get("state") != "captured" or plan.amount_minor is None or plan.amount_minor != state.get("amount_minor"):
            errors.append("refund must match active full capture")
    elif plan.proposed_action == Action.RELEASE_RESERVATION:
        if state.get("state") != "reserved" or plan.quantity is None or plan.quantity != state.get("quantity"):
            errors.append("release must match active reservation")
    elif plan.proposed_action == Action.CANCEL_ORDER:
        if state.get("state") != "pending":
            errors.append("order not cancellable")
    else:
        errors.append("manual or read-only action")
    return errors


def inventory_refund_evidence(payment: dict, inventory: dict) -> bool:
    """Require matching committed business evidence; never infer a failed reservation."""
    p = payment.get("snapshot", {})
    i = inventory.get("snapshot", {})
    a, b = p.get("response", {}), i.get("response", {})
    return (
        payment.get("service") == "payment" and inventory.get("service") == "inventory"
        and p.get("status") == i.get("status") == "committed"
        and a.get("state") == "captured" and b.get("state") == "rejected"
        and a.get("journey") == b.get("journey") and a.get("journey") in {"normal", "inventory_failure"}
        and all(a.get(k) is not None and a[k] == b.get(k)
                for k in ("saga_id", "order_id", "amount_minor", "currency"))
        and all(payment.get(k) is not None and payment[k] == inventory.get(k)
                for k in ("incident_id", "saga_id", "revision"))
        and a.get("saga_id") == payment.get("saga_id")
        and isinstance(a.get("amount_minor"), int) and a["amount_minor"] > 0
    )


def inventory_cancellation_evidence(order: dict, refund: dict) -> bool:
    o, p = order.get("snapshot",{}), refund.get("snapshot",{})
    a, b = o.get("response",{}), p.get("response",{})
    return (
        order.get("service") == "order" and refund.get("service") == "payment"
        and o.get("status") == "committed" and p.get("status") == "verified"
        and a.get("state") == "pending" and b.get("state") == "refunded"
        and a.get("journey") == b.get("journey") and a.get("journey") in {"normal", "inventory_failure"}
        and a.get("id") is not None and a["id"] == b.get("order_id")
        and all(a.get(k) is not None and a[k] == b.get(k) for k in ("saga_id","amount_minor","currency"))
        and all(order.get(k) is not None and order[k] == refund.get(k) for k in ("incident_id","saga_id","revision"))
        and a.get("saga_id") == order.get("saga_id")
    )


def approval_errors(plan: Proposal, binding: ApprovalBinding, requester: UUID, role: Role,
                    now: datetime | None = None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    errors = []
    if role != Role.APPROVER or requester == binding.actor:
        errors.append("separation of duties")
    if binding.tenant_id != plan.tenant_id or binding.plan_hash != digest(plan):
        errors.append("binding mismatch")
    if binding.revoked or binding.expires_at <= now:
        errors.append("expired or revoked")
    return errors
