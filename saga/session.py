"""Browser authorization-code flow. Redis keeps access tokens outside the browser."""
import base64
import hashlib
import time
import os
import secrets
from functools import lru_cache
from urllib.parse import urlencode
from uuid import UUID

import httpx
import redis
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials
from saga.auth import identity

router = APIRouter(prefix="/session")
RESOURCES = {"overview", "sagas", "incidents", "investigations", "evidence",
             "plans", "approvals", "documents", "evaluations", "audit", "recovery_attempts"}


@lru_cache
def store():
    return redis.Redis.from_url(os.environ["REDIS_URL"], decode_responses=True,
                                socket_timeout=3, socket_connect_timeout=3)


def origin():
    url = os.environ["BROWSER_ORIGIN"].rstrip("/")
    if not url.startswith("https://") and url != "http://localhost:3000":
        raise HTTPException(503, "invalid browser origin")
    return url


def cookie(response, name, value, age):
    response.set_cookie(name, value, max_age=age, path="/session", httponly=True,
                        secure=origin().startswith("https://"), samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"


@router.get("/login")
def login():
    state, verifier, browser = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    store().setex(f"login:{browser}:{state}", 300, verifier)
    provider = os.getenv("OIDC_PROVIDER", "keycloak")
    params = dict(client_id=os.environ["OIDC_AUDIENCE"], response_type="code", scope="openid", prompt="login",
                  redirect_uri=origin()+"/session/callback", state=state,
                  code_challenge=challenge, code_challenge_method="S256")
    issuer = os.environ["OIDC_ISSUER"].rstrip("/")
    if provider == "auth0":
        params.update(client_id=os.environ["OIDC_CLIENT_ID"], audience=os.environ["OIDC_AUDIENCE"])
        endpoint = issuer + "/authorize"
    elif provider == "keycloak":
        endpoint = issuer + "/protocol/openid-connect/auth"
    else:
        raise HTTPException(503, "unsupported identity provider")
    response = RedirectResponse(endpoint+"?"+urlencode(params))
    cookie(response, "saga_login", browser, 300)
    return response


@router.get("/callback")
def callback(request: Request, code: str, state: str):
    browser = request.cookies.get("saga_login", "")
    verifier = store().getdel(f"login:{browser}:{state}")
    if not verifier:
        raise HTTPException(400, "login expired or invalid")
    params = dict(grant_type="authorization_code", code=code, client_id=os.environ["OIDC_AUDIENCE"],
                  redirect_uri=origin()+"/session/callback", code_verifier=verifier)
    if os.getenv("OIDC_PROVIDER", "keycloak") == "auth0":
        params.update(client_id=os.environ["OIDC_CLIENT_ID"], client_secret=os.environ["OIDC_CLIENT_SECRET"])
    try:
        response = httpx.post(os.environ["OIDC_TOKEN_URL"], data=params, timeout=8)
        response.raise_for_status()
        token = response.json()["access_token"]
    except (httpx.HTTPError, KeyError, ValueError):
        raise HTTPException(401, "authorization exchange failed") from None
    claims = identity(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
    ttl = min(3600, int(claims["exp"] - time.time()))
    if ttl < 1:
        raise HTTPException(401, "token expired")
    sid = secrets.token_urlsafe(32)
    store().setex("session:"+sid, ttl, token)
    previous = request.cookies.get("saga_session")
    if previous and previous != sid:
        store().delete("session:"+previous)
    result = RedirectResponse(origin()+"/", status_code=303)
    cookie(result, "saga_session", sid, ttl)
    cookie(result, "saga_login", "", 0)
    return result


@router.post("/logout")
def logout(request: Request):
    if request.headers.get("origin") != origin():
        raise HTTPException(403, "invalid origin")
    store().delete("session:"+request.cookies.get("saga_session", ""))
    response = RedirectResponse(origin()+"/", status_code=303)
    cookie(response, "saga_session", "", 0)
    return response


def session_claims(request: Request):
    token = store().get("session:"+request.cookies.get("saga_session", ""))
    if not token:
        raise HTTPException(401, "sign in required")
    return identity(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))


@router.get("/user")
def user(request: Request):
    claims = session_claims(request)
    from sqlalchemy import text
    from saga.db import engine, transaction
    with engine("control").connect() as db:
        candidates = db.execute(text("SELECT id,name FROM tenants ORDER BY name")).all()
    tenants = []
    for tid,name in candidates:
        with transaction("control",tid) as db:
            role = db.execute(text("SELECT role FROM memberships WHERE tenant_id=:t AND issuer=:i AND subject=:s"),
                              {"t":tid,"i":claims["iss"],"s":claims["sub"]}).scalar_one_or_none()
            if role:
                tenants.append({"id":str(tid),"name":name,"role":role})
    return JSONResponse({"name": claims.get("preferred_username", claims["sub"]), "tenants":tenants},
                        headers={"Cache-Control": "no-store"})


@router.get("/tenants/{tenant}/{resource}")
def read_resource(tenant: UUID, resource: str, request: Request):
    from services.control.main import overview, list_records
    if resource not in RESOURCES:
        raise HTTPException(404)
    claims = session_claims(request)
    rows = overview(tenant, claims) if resource == "overview" else list_records(tenant, resource, 50, claims)
    from fastapi.encoders import jsonable_encoder
    return JSONResponse(jsonable_encoder(rows), headers={"Cache-Control": "no-store"})
