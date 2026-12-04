# SAGA-HEAL
Agentic AI platform for distributed failure diagnosis and safe recovery.

**Partial implementation handoff — not production-ready.** This archive is a fresh repository independent of earlier GitHub branches. See [phase matrix](docs/PHASE_MATRIX.md) and [Codex handoff](docs/CODEX_HANDOFF.md).

## Development
Python 3.12/3.13, uv and Docker Compose are required. From repository root:

```sh
uv sync
uv run pytest
python scripts/setup.py
docker compose config --quiet
docker compose up --build
```

Docker startup is not verified here. Local service ports: control 8000, order 8001, payment 8002, inventory 8003, shipping 8004, Keycloak 8080. Provision real Keycloak users and matching membership rows with administrator tooling before authenticated operations. Stock must be provisioned in the inventory DB. No public deployment, real payments or recovery execution. Frontend is a visual shell; `cd web && npm install && npm run dev` is not yet authenticated. Configure OPENAI_API_KEY and OPENAI_MODEL for live provider calls; do not commit credentials. The database init scripts are fresh-volume only, not migration tooling.

## Checks
See docs/TEST_RESULTS.md for executed checks. No Docker or live AI evaluation evidence is available. Dependency versions are direct pins, not a reproducible lockfile. Never classify incomplete or unverified functionality as passed.
