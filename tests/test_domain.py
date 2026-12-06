from uuid import uuid4
from datetime import datetime, timedelta, timezone
from saga.domain import Proposal, Action, Role, allows_transition
from saga.safety import validate, digest, ApprovalBinding, approval_errors

def fixture():
    return Proposal(plan_id=uuid4(),tenant_id=uuid4(),incident_id=uuid4(),saga_id=uuid4(),evidence_revision=1,
                    proposed_action=Action.REFUND_CAPTURE,entity_id=uuid4(),expected_version=1,
                    operation_id=uuid4(),amount_minor=100,evidence_ids=[uuid4()],reasoning_summary="test")

def test_valid_refund_dry_run():
    p=fixture()
    state=dict(id=p.entity_id,tenant_id=p.tenant_id,saga_id=p.saga_id,version=1,state="captured",amount_minor=100)
    assert validate(p,state,set(p.evidence_ids),p.tenant_id)==[]
    state['version']=2
    assert 'stale version' in validate(p,state,set(p.evidence_ids),p.tenant_id)

def test_wrong_tenant_and_missing_evidence():
    p=fixture()
    assert 'tenant mismatch' in validate(p,{},set(),uuid4())
    assert 'unknown evidence' in validate(p,{},set(),p.tenant_id)

def test_approval_binding():
    p=fixture(); actor=uuid4(); requester=uuid4()
    a=ApprovalBinding(digest(p),p.tenant_id,actor,datetime.now(timezone.utc)+timedelta(minutes=1))
    assert not approval_errors(p,a,requester,Role.APPROVER)
    assert approval_errors(p,a,actor,Role.APPROVER)
    assert approval_errors(p,a,requester,Role.ADMIN)
    assert approval_errors(p.model_copy(update={'amount_minor':200}),a,requester,Role.APPROVER)

def test_transitions():
    assert allows_transition('payment','captured','refunded')
    assert not allows_transition('payment','refunded','captured')


def test_missing_effect_parameters_fail_closed():
    p = fixture()
    state = dict(id=p.entity_id, tenant_id=p.tenant_id, saga_id=p.saga_id, version=1)
    for action, status in [(Action.REFUND_CAPTURE, "captured"), (Action.RELEASE_RESERVATION, "reserved")]:
        plan = p.model_copy(update={"proposed_action": action, "amount_minor": None})
        assert validate(plan, dict(state, state=status), set(p.evidence_ids), p.tenant_id)


def test_inventory_refund_requires_matching_committed_evidence():
    from copy import deepcopy
    from saga.safety import inventory_refund_evidence
    common = dict(incident_id=str(uuid4()), saga_id=str(uuid4()), revision=1)
    effect = dict(saga_id=common['saga_id'], order_id=str(uuid4()), amount_minor=1250, currency='INR', journey='normal')
    payment = dict(common, service='payment', snapshot=dict(status='committed', response=dict(effect, state='captured')))
    inventory = dict(common, service='inventory', snapshot=dict(status='committed', response=dict(effect, state='rejected')))
    assert inventory_refund_evidence(payment, inventory)
    for field, value in [('order_id',str(uuid4())),('saga_id',str(uuid4())),('amount_minor',1251),('currency','USD'),('state','reserved'),('journey','payment_timeout')]:
        bad = deepcopy(inventory)
        bad['snapshot']['response'][field] = value
        assert not inventory_refund_evidence(payment,bad)
    for field, value in [('revision',2),('incident_id',str(uuid4()))]:
        assert not inventory_refund_evidence(payment,dict(inventory,**{field:value}))
    assert not inventory_refund_evidence(payment,{})
    assert not inventory_refund_evidence(payment,dict(inventory,snapshot=dict(inventory['snapshot'],status='unknown')))
