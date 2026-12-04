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
