"""Live acceptance checks against an explicitly selected, isolated Compose project."""
import base64
from contextlib import contextmanager
import json
import hashlib
import os
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http.cookiejar import DefaultCookiePolicy
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest

PROJECT = os.getenv("SAGA_TEST_PROJECT", "")
pytestmark = pytest.mark.skipif(not PROJECT, reason="set SAGA_TEST_PROJECT for disposable Compose stack")
ISSUER = "http://localhost:8080/realms/saga-heal"
CALLBACK = "http://localhost:3000/session/callback"


class LocalBrowserPolicy(DefaultCookiePolicy):
    """Browsers treat localhost as a secure context even on HTTP in local development."""
    def return_ok_secure(self, cookie, request):
        if urlparse(request.get_full_url()).hostname == "localhost":
            return True
        return super().return_ok_secure(cookie, request)


class LoginForm(HTMLParser):
    action = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("id") == "kc-form-login":
            self.action = attrs["action"]


def sql(database, statement):
    result = subprocess.run(["docker", "compose", "-p", PROJECT, "exec", "-T", "postgres",
                             "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", database],
                            input=statement, text=True, capture_output=True, check=True)
    return result.stdout.strip()


def submit_login(client, url, username, password):
    client.cookies.jar.set_policy(LocalBrowserPolicy())
    def attach_browser_cookies(request):
        request.headers.pop("cookie", None)
        client.cookies.set_cookie_header(request)
    client.event_hooks["request"].append(attach_browser_cookies)
    response = client.get(url, follow_redirects=True)
    response.raise_for_status()
    form = LoginForm()
    form.feed(response.text)
    assert form.action, "Keycloak login form missing"
    response = client.post(form.action, data={"username": username, "password": password})
    if not response.is_redirect:
        import re
        summary = re.search(r'<(?:span|p)[^>]+(?:kc-feedback-text|instruction)[^>]*>([^<]{1,250})', response.text)
        pytest.fail(f"Keycloak login HTTP {response.status_code}: {summary.group(1) if summary else 'no reason supplied'}")
    return response.headers["location"]


@contextmanager
def provision(tenant, role):
    env = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines() if "=" in line)
    admin = httpx.post("http://localhost:8080/realms/master/protocol/openid-connect/token",
                       data={"grant_type":"password", "client_id":"admin-cli", "username":"admin",
                             "password":env["KEYCLOAK_PASSWORD"]})
    admin.raise_for_status()
    headers = {"Authorization":"Bearer "+admin.json()["access_token"]}
    username, password = "stack-"+uuid4().hex, secrets.token_urlsafe(32)
    endpoint = "http://localhost:8080/admin/realms/saga-heal/users"
    created = httpx.post(endpoint, headers=headers, json={"username":username, "enabled":True,
        "firstName":"Stack", "lastName":"Test", "email":username+"@example.invalid", "emailVerified":True,
        "credentials":[{"type":"password","value":password,"temporary":False}]})
    created.raise_for_status()
    subject = created.headers["location"].split("/")[-1]
    try:
        sql("svc_control", f"INSERT INTO tenants VALUES ('{tenant}','Integration test') ON CONFLICT DO NOTHING; "
            f"INSERT INTO memberships VALUES ('{tenant}','{ISSUER}','{subject}','{role}');")
        verifier = secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        with httpx.Client(timeout=15) as client:
            auth = httpx.URL(ISSUER+"/protocol/openid-connect/auth", params=dict(client_id="saga-heal",
                redirect_uri=CALLBACK,response_type="code",scope="openid",code_challenge=challenge,
                code_challenge_method="S256",state=secrets.token_urlsafe(32)))
            callback = submit_login(client, auth, username, password)
            code = parse_qs(urlparse(callback).query)["code"][0]
            result = client.post(ISSUER+"/protocol/openid-connect/token",data=dict(grant_type="authorization_code",
                client_id="saga-heal",redirect_uri=CALLBACK,code=code,code_verifier=verifier))
            result.raise_for_status()
            yield tenant, {"Authorization":"Bearer "+result.json()["access_token"]}, username, password
    finally:
        with httpx.Client() as client:
            renewed = client.send(admin.request)
            renewed.raise_for_status()
            headers["Authorization"] = "Bearer " + renewed.json()["access_token"]
        httpx.delete(endpoint+"/"+subject,headers=headers).raise_for_status()
        sql("svc_control",f"DELETE FROM memberships WHERE tenant_id='{tenant}' AND subject='{subject}';")


@pytest.fixture(scope="module")
def account():
    with provision(uuid4(), "operator") as user:
        yield user


def test_dependency_health():
    for port in range(8000, 8005):
        assert httpx.get(f"http://localhost:{port}/health/ready").status_code == 200
    assert sql("svc_control","SELECT count(*) FROM pg_extension WHERE extname='vector';") == "1"
    for service, command, expected in [
        ("redis", ["redis-cli","ping"], "PONG"),
        ("temporal", ["temporal","operator","cluster","health","--address","temporal:7233"], "SERVING"),
        ("kafka", ["/opt/kafka/bin/kafka-topics.sh","--bootstrap-server","kafka:9092","--list"], ""),
    ]:
        result = subprocess.run(["docker","compose","-p",PROJECT,"exec","-T",service,*command],
                                capture_output=True,text=True,timeout=30,check=True)
        assert expected in result.stdout


def test_concurrent_retries_and_tenant_isolation(account):
    tenant, headers, *_ = account
    root = "http://localhost:8002/v1/tenants"
    body = dict(saga_id=str(uuid4()),operation_id=str(uuid4()),order_id=str(uuid4()),
                correlation_id=str(uuid4()),amount_minor=1250)
    url = f"{root}/{tenant}/records"
    with httpx.Client(timeout=20,headers=headers) as client, ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda _:client.post(url,json=body), range(8)))
        assert [r.status_code for r in replies] == [201]*8
        record = replies[0].json()
        assert all(r.json() == record for r in replies)
        assert client.post(url,json=dict(body,amount_minor=1251)).status_code == 409
        assert client.get(f"{root}/{tenant}/operations/{body['operation_id']}").json()["response"] == record
        assert client.get(f"{root}/{uuid4()}/records/{record['id']}").status_code == 403
        assert httpx.get(url+"/"+record["id"]).status_code == 401
    from time import monotonic, sleep
    deadline = monotonic()+30
    while sql("svc_control", f"SELECT count(*) FROM event_receipts WHERE tenant_id='{tenant}';") != "1":
        assert monotonic() < deadline, "Kafka projection did not commit"
        sleep(0.5)
    assert sql("svc_control", f"SELECT count(*) FROM sagas WHERE tenant_id='{tenant}';")=="1"
    for table in ("records","operations","outbox"):
        assert sql("svc_payment",f"SELECT count(*) FROM {table} WHERE tenant_id='{tenant}';")=="1"
    assert sql("svc_control","SELECT has_table_privilege('svc_payment','plans','SELECT');")=="f"
    assert sql("svc_control","SELECT has_table_privilege('svc_control','memberships','UPDATE');")=="f"
    assert sql("svc_payment",f"SET ROLE svc_payment; SELECT count(*) FROM records WHERE tenant_id='{tenant}';")=="0"


def test_browser_session(account):
    tenant, _, username, password = account
    origin = "http://localhost:3000"
    with httpx.Client(timeout=20) as client:
        assert client.get(origin+"/session/user").status_code == 401
        start = client.get(origin+"/session/login")
        callback = submit_login(client,start.headers["location"],username,password)
        assert client.get(callback).status_code == 303
        assert client.get(callback).status_code == 400
        assert client.get(origin+"/session/user").json()["name"] == username
        overview = client.get(f"{origin}/session/tenants/{tenant}/overview")
        assert overview.status_code == 200
        assert client.get(f"{origin}/session/tenants/{uuid4()}/overview").status_code == 403
        assert client.post(origin+"/session/logout",headers={"Origin":"http://invalid.test"}).status_code == 403
        assert client.post(origin+"/session/logout",headers={"Origin":origin}).status_code == 303
        assert client.get(origin+"/session/user").status_code == 401


def test_mcp_transport(account):
    import asyncio
    import sys
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    tenant, headers, *_ = account
    async def run():
        params = StdioServerParameters(command=sys.executable,args=["-m","saga.mcp_server"],
            env={"CONTROL_API_URL":"http://localhost:8000", "SAGA_ACCESS_TOKEN":headers["Authorization"][7:]})
        async with stdio_client(params) as (reader,writer), ClientSession(reader,writer) as session:
            await session.initialize()
            assert {tool.name for tool in (await session.list_tools()).tools} == {"incident_list","evidence_list"}
            assert not (await session.call_tool("incident_list",{"tenant":str(tenant)})).isError
            assert (await session.call_tool("evidence_list",{"tenant":str(uuid4())})).isError
    asyncio.run(run())


def inside(service, source, *args):
    result = subprocess.run(["docker","compose","-p",PROJECT,"exec","-T",service,"python","-",*map(str,args)],
                            input=source,text=True,capture_output=True,timeout=75)
    assert result.returncode == 0, result.stderr[-1000:]
    return result.stdout.strip()


def test_real_approval_recovery_concurrency_and_revocation(account):
    tenant, operator, *_ = account
    control = f"http://localhost:8000/v1/tenants/{tenant}"
    pay = f"http://localhost:8002/v1/tenants/{tenant}"
    with provision(tenant, "approver") as other, httpx.Client(timeout=20) as api:
        approver = other[1]
        saga_id = str(uuid4())
        capture = dict(saga_id=saga_id,operation_id=str(uuid4()),order_id=str(uuid4()),
                       correlation_id=str(uuid4()),amount_minor=690)
        response = api.post(pay+"/records",json=capture,headers=operator)
        assert response.status_code == 201
        entity = response.json()["id"]
        incident = api.post(control+"/incidents",json=dict(saga_id=saga_id,service="payment",
            operation_id=capture["operation_id"],description="Reported capture timeout"),headers=operator)
        assert incident.status_code == 201
        fact = incident.json()
        def grant(amount=690):
            proposal = dict(plan_id=str(uuid4()),tenant_id=str(tenant),incident_id=fact["incident_id"],
                saga_id=saga_id,evidence_revision=1,proposed_action="REFUND_CAPTURE",entity_id=entity,
                expected_version=1,operation_id=str(uuid4()),amount_minor=amount,
                evidence_ids=[fact["evidence_id"]],reasoning_summary="Reconcile disputed capture")
            proposed = api.post(control+"/plans",json=proposal,headers=operator)
            if amount != 690:
                assert proposed.status_code == 409
                return
            assert proposed.status_code == 201
            pid = proposal["plan_id"]
            url = control+"/plans/"+pid+"/approval"
            params = {"plan_hash":proposed.json()["hash"]}
            assert api.post(url,params=params,headers=operator).status_code == 403
            assert api.post(url,params={"plan_hash":"changed"},headers=approver).status_code == 409
            approved = api.post(url,params=params,headers=approver)
            assert approved.status_code == 201
            assert api.post(pay+"/grants/"+pid,headers=approver).status_code == 200
            return pid
        grant(691)
        revoked, active, stale = grant(), grant(), grant()
        assert api.delete(pay+"/grants/"+revoked,headers=approver).status_code == 200
        assert api.post(pay+"/grants/"+revoked,headers=approver).status_code == 409
        inside("payment", """
import sys
from uuid import UUID
from concurrent.futures import ThreadPoolExecutor
from saga.recovery import apply_grant
tenant, revoked, active, stale = map(UUID,sys.argv[1:])
def reject(plan):
    try: apply_grant("payment",tenant,plan)
    except ValueError: return
    raise AssertionError("unsafe grant accepted")
reject(revoked)
with ThreadPoolExecutor(8) as pool:
    results = list(pool.map(lambda _:apply_grant("payment",tenant,active),range(8)))
assert all(result==results[0] for result in results)
assert results[0]["state"]=="refunded" and results[0]["version"]==2
reject(stale)
""",tenant,revoked,active,stale)
        assert api.get(pay+"/records/"+entity,headers=operator).json()["state"] == "refunded"
        assert sql("svc_payment",f"SELECT count(*) FROM outbox WHERE tenant_id='{tenant}' AND saga_id='{saga_id}' AND body->>'event_type'='PaymentRefunded';") == "1"


def test_inventory_rejection_evidence(account):
    from uuid import UUID, uuid5
    from time import monotonic, sleep
    tenant, headers, *_ = account
    saga = uuid4()
    body = dict(saga_id=str(saga), operation_id=str(uuid5(saga,'order')), correlation_id=str(saga), amount_minor=1250, sku='DEMO-BOOK', quantity=1, journey='inventory_failure')
    response = httpx.post(f'http://localhost:8001/v1/tenants/{tenant}/records',json=body,headers=headers,timeout=20)
    assert response.status_code == 201
    deadline = monotonic()+45
    while sql('svc_control',f"SELECT count(*) FROM evidence WHERE tenant_id='{tenant}' AND data->>'saga_id'='{saga}' AND data->>'service'='inventory' AND data->'snapshot'->'response'->>'state'='rejected';") != '1':
        assert monotonic() < deadline, 'Inventory rejection evidence not projected'
        sleep(1)
    assert sql('svc_control',f"SELECT state FROM sagas WHERE tenant_id='{tenant}' AND id='{saga}';") == 'incident'
    assert sql('svc_payment',f"SELECT state FROM records WHERE tenant_id='{tenant}' AND saga_id='{saga}';") == 'captured'
    assert sql('svc_control',f"SELECT count(*) FROM evidence WHERE tenant_id='{tenant}' AND data->>'saga_id'='{saga}' AND data->>'service'='payment' AND data->'snapshot'->'response'->>'state'='captured';") == '1'
    assert sql('svc_shipping',f"SELECT count(*) FROM records WHERE tenant_id='{tenant}' AND saga_id='{saga}';") == '0'
    assert sql('svc_control',f"SELECT count(*) FROM plans WHERE tenant_id='{tenant}' AND data->'proposal'->>'saga_id'='{saga}';") == '0'
    incident = sql('svc_control',f"SELECT id FROM incidents WHERE tenant_id='{tenant}' AND data->>'saga_id'='{saga}';")
    payment_fact = sql('svc_control',f"SELECT id FROM evidence WHERE tenant_id='{tenant}' AND data->>'saga_id'='{saga}' AND data->>'service'='payment';")
    inventory_fact = sql('svc_control',f"SELECT id FROM evidence WHERE tenant_id='{tenant}' AND data->>'saga_id'='{saga}' AND data->>'service'='inventory';")
    entity = sql('svc_payment',f"SELECT id FROM records WHERE tenant_id='{tenant}' AND saga_id='{saga}';")
    control = f"http://localhost:8000/v1/tenants/{tenant}"
    pay = f"http://localhost:8002/v1/tenants/{tenant}"
    proposal = dict(plan_id=str(uuid4()), tenant_id=str(tenant), incident_id=incident,
                    saga_id=str(saga), evidence_revision=1, proposed_action="REFUND_CAPTURE",
                    entity_id=entity, expected_version=1, operation_id=str(uuid5(UUID(incident),"refund")),
                    amount_minor=1250, evidence_ids=[payment_fact], reasoning_summary="Rejected stock reservation")
    with httpx.Client(timeout=20) as api:
        assert api.post(control+"/plans",json=proposal,headers=headers).status_code == 409
        proposal["evidence_ids"].append(inventory_fact)
        proposed = api.post(control+"/plans",json=proposal,headers=headers)
        assert proposed.status_code == 201, proposed.text
        pid = proposal["plan_id"]
        url = control+"/plans/"+pid+"/approval"
        params = {"plan_hash":proposed.json()["hash"]}
        assert api.post(url,params=params,headers=headers).status_code == 403
        with provision(tenant,"approver") as other:
            approver = other[1]
            assert api.post(url,params=params,headers=approver).status_code == 201
            assert api.post(pay+"/grants/"+pid,headers=approver).status_code == 200
            inside("payment", """
import sys
from uuid import UUID
from concurrent.futures import ThreadPoolExecutor
from saga.recovery import apply_grant
tenant, plan = map(UUID,sys.argv[1:])
with ThreadPoolExecutor(4) as pool:
    results = list(pool.map(lambda _:apply_grant("payment",tenant,plan),range(4)))
assert all(result==results[0] for result in results)
assert results[0]["state"]=="refunded" and results[0]["version"]==2
""",tenant,pid)
        assert api.get(pay+"/records/"+entity,headers=headers).json()["state"] == "refunded"
    assert sql('svc_payment',f"SELECT count(*) FROM outbox WHERE tenant_id='{tenant}' AND saga_id='{saga}' AND body->>'event_type'='PaymentRefunded';") == '1'
    assert sql('svc_control',f"SELECT state FROM sagas WHERE tenant_id='{tenant}' AND id='{saga}';") == 'incident'
    cancel_url = control+"/incidents/"+incident+"/cancellation"
    assert httpx.post(cancel_url,headers=headers).status_code == 409
    inside("payment", """
import sys
from uuid import UUID
from saga.recovery_worker import verify_effect
assert verify_effect("payment", *map(UUID,sys.argv[1:]))["state"] == "refunded"
""",tenant,pid)
    deadline = monotonic()+45
    while sql('svc_control',f"SELECT count(*) FROM evidence WHERE tenant_id='{tenant}' AND data->>'incident_id'='{incident}' AND data->'snapshot'->>'status'='verified';") != '1':
        assert monotonic() < deadline
        sleep(1)
    assert sql('svc_control',f"SELECT state FROM sagas WHERE tenant_id='{tenant}' AND id='{saga}';") == 'incident'
    order_url = f"http://localhost:8001/v1/tenants/{tenant}"
    with provision(tenant,"approver") as other, httpx.Client(timeout=20) as api:
        approver = other[1]
        assert api.post(cancel_url,headers=approver).status_code == 403
        cancellation = api.post(cancel_url,headers=headers)
        assert cancellation.status_code == 201, cancellation.text
        plan = cancellation.json()
        cancel_id = plan["plan_id"]
        assert api.post(cancel_url,headers=headers).json() == plan
        approval_url = control+"/plans/"+cancel_id+"/approval"
        params = {"plan_hash":plan["hash"]}
        assert api.post(approval_url,params=params,headers=headers).status_code == 403
        assert api.post(order_url+"/grants/"+cancel_id,headers=approver).status_code == 403
        assert api.post(approval_url,params=params,headers=approver).status_code == 201
        assert api.post(order_url+"/grants/"+cancel_id,headers=approver).status_code == 200
        inside("order", """
import sys
from uuid import UUID
from concurrent.futures import ThreadPoolExecutor
from saga.recovery import apply_grant
from saga.recovery_worker import verify_effect
tenant, plan = map(UUID,sys.argv[1:])
with ThreadPoolExecutor(4) as pool:
    results = list(pool.map(lambda _:apply_grant("order",tenant,plan),range(4)))
assert all(r == results[0] for r in results)
assert results[0]["state"] == "cancelled"
assert verify_effect("order",tenant,plan) == results[0]
""",tenant,cancel_id)
    deadline = monotonic()+45
    while sql('svc_control',f"SELECT state FROM sagas WHERE tenant_id='{tenant}' AND id='{saga}';") != 'recovered':
        assert monotonic() < deadline
        sleep(1)
    assert sql('svc_control',f"SELECT state FROM incidents WHERE tenant_id='{tenant}' AND id='{incident}';") == 'resolved'
    assert sql('svc_order',f"SELECT state FROM records WHERE tenant_id='{tenant}' AND saga_id='{saga}';") == 'cancelled'
    assert sql('svc_order',f"SELECT count(*) FROM outbox WHERE tenant_id='{tenant}' AND saga_id='{saga}' AND body->>'event_type'='OrderCancelled';") == '1'
