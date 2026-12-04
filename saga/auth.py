import os
import jwt
from functools import lru_cache
from fastapi import HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi import Depends
from sqlalchemy import text
from uuid import UUID
from saga.domain import Role, PERMISSIONS

bearer = HTTPBearer(auto_error=False)

@lru_cache(maxsize=4)
def jwks_client(url):
    return jwt.PyJWKClient(url, timeout=5)


def identity(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    if not credentials:
        raise HTTPException(401, "authentication required")
    issuer, audience, url = (os.getenv(k) for k in ("OIDC_ISSUER", "OIDC_AUDIENCE", "OIDC_JWKS_URL"))
    if not all((issuer, audience, url)):
        raise HTTPException(503, "identity provider not configured")
    if os.getenv("ENVIRONMENT") == "production" and not (issuer.startswith("https://") and url.startswith("https://")):
        raise HTTPException(503, "insecure identity configuration")
    try:
        token = credentials.credentials
        key = jwks_client(url).get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=issuer, audience=audience,
                            options={"require": ["exp", "iss", "aud", "sub"]})
        provider = os.getenv("OIDC_PROVIDER", "keycloak")
        if provider == "keycloak":
            if claims.get("typ") != "Bearer":
                raise ValueError("not an access token")
        elif provider == "auth0":
            client = os.environ["OIDC_CLIENT_ID"]
            if audience == client or claims.get("azp") != client:
                raise ValueError("unexpected authorized party")
        else:
            raise ValueError("unsupported identity provider")
        return claims
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "invalid credentials") from None

def authorize(db, claims: dict, tenant: UUID, permission: str):
    row = db.execute(text("SELECT role FROM memberships WHERE tenant_id=:t AND issuer=:i AND subject=:s"),
                     {"t":tenant,"i":claims["iss"],"s":claims["sub"]}).scalar_one_or_none()
    if row is None or permission not in PERMISSIONS[Role(row)]:
        raise HTTPException(403, "access denied")
