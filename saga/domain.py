from enum import StrEnum
from uuid import UUID
from datetime import datetime, timezone
from pydantic import BaseModel, Field, ConfigDict

class Action(StrEnum):
    REFUND_CAPTURE = "REFUND_CAPTURE"
    RELEASE_RESERVATION = "RELEASE_RESERVATION"
    CANCEL_ORDER = "CANCEL_ORDER"
    RECONCILE_OPERATION = "RECONCILE_OPERATION"
    REQUEST_MANUAL_REVIEW = "REQUEST_MANUAL_REVIEW"

class Role(StrEnum):
    VIEWER = "viewer"
    OPERATOR = "operator"
    APPROVER = "approver"
    ADMIN = "administrator"

PERMISSIONS = {Role.VIEWER: {"read"}, Role.OPERATOR: {"read", "investigate", "propose"},
               Role.APPROVER: {"read", "approve"}, Role.ADMIN: {"read", "manage"}}

TRANSITIONS = {
    "order": {"pending": {"confirmed", "cancelled"}},
    "payment": {"captured": {"refunded"}},
    "inventory": {"reserved": {"released"}},
    "shipping": {"created": {"cancelled"}},
}

def allows_transition(service: str, current: str, target: str) -> bool:
    return target in TRANSITIONS.get(service, {}).get(current, set())

class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    event_type: str
    schema_version: int = Field(default=1, ge=1, le=1)
    tenant_id: UUID
    saga_id: UUID
    correlation_id: UUID
    causation_id: UUID | None = None
    operation_id: UUID
    entity_version: int = Field(ge=1)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    payload: dict

class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: UUID
    tenant_id: UUID
    incident_id: UUID
    saga_id: UUID
    evidence_revision: int = Field(ge=1)
    proposed_action: Action
    entity_id: UUID
    expected_version: int = Field(ge=1)
    operation_id: UUID
    amount_minor: int | None = Field(default=None, gt=0)
    quantity: int | None = Field(default=None, gt=0)
    evidence_ids: list[UUID] = Field(min_length=1, max_length=20)
    reasoning_summary: str = Field(max_length=2000)
