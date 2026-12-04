"""Read-only MCP over stdio for a client provisioned with a short-lived user access token."""
import os
from uuid import UUID

import httpx
from mcp.server.fastmcp import FastMCP

server = FastMCP("SAGA-HEAL investigation")


async def read(tenant: UUID, resource: str):
    url = os.environ["CONTROL_API_URL"].rstrip("/")
    if not url.startswith("https://") and url not in {"http://localhost:8000","http://control:8000"}:
        raise ValueError("invalid control API origin")
    async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
        response = await client.get(f"{url}/v1/tenants/{tenant}/{resource}",
                                    headers={"Authorization":"Bearer "+os.environ["SAGA_ACCESS_TOKEN"]})
    if response.status_code != 200:
        raise ValueError(f"control API denied or unavailable ({response.status_code})")
    return response.json()


@server.tool()
async def incident_list(tenant: UUID) -> list:
    """List incidents authorized for this user and tenant."""
    return await read(tenant, "incidents")


@server.tool()
async def evidence_list(tenant: UUID) -> list:
    """List recorded evidence authorized for this user and tenant."""
    return await read(tenant, "evidence")


if __name__ == "__main__":
    server.run(transport="stdio")
