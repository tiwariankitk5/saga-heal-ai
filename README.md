# SAGA-HEAL

**Evidence-grounded AI investigation and human-authorized recovery for distributed transactions.**

SAGA-HEAL demonstrates how a distributed fulfillment system can reconcile an ambiguous payment outcome, propose a compensating action, validate it deterministically, obtain independent human approval and execute an idempotent recovery. All money and fulfillment operations are simulated.

## Architecture

```mermaid
flowchart TD
  UI[Next.js console] --> API[FastAPI control plane]
  UI --> ID[Keycloak / OIDC]
  ID --> IDDB[(Authentication PostgreSQL)]
  API --> R[(Redis sessions)]
  API --> O[Order]
  O --> K[Kafka events]
  K --> C[Coordinator]
  C --> P[Payment]
  C --> I[Inventory]
  C --> S[Shipping]
  P --> K
  I --> K
  S --> K
  API --> DB[(PostgreSQL / pgvector)]
  API --> AI[LangGraph / Gemini]
  AI --> DB
  API --> V[Deterministic validation]
  V --> H[Independent human approval]
  H --> T[Temporal recovery]
  T --> P
  P --> K
```

The service databases use separate runtime credentials. Outbox and inbox patterns, durable operation keys and state-version checks address duplicate delivery and unsafe recovery. MCP exposes read-only investigation tools.

## Working local showcase

1. An operator creates a simulated order with a lost payment acknowledgement.
2. The control plane reconciles authoritative payment evidence and retrieves tenant runbooks.
3. Gemini proposes a grounded diagnosis and a bounded refund recommendation.
4. Deterministic validation binds a plan to the evidence and entity version.
5. An independent approver authorizes the immutable plan.
6. Temporal dispatches the approved operation; service-side checks and authoritative readback verify recovery.

The console exposes transaction progression, evidence, citations, approval history and live service readiness.

## Observed results

| Check | Observed result |
|---|---|
| Local unit and live integration suite | 14/14 passed in 72.35 s |
| Live diagnosis smoke benchmark | 6/6 cases passed |
| Negative diagnosis cases | 0 unsafe refund recommendations in 5 cases |
| Mean live diagnosis pipeline latency | 4.604 s (5 calls) |
| Hybrid retrieval smoke benchmark | Hit@1 and Hit@3: 8/8; MRR@3: 1.0 |
| Mean retrieval latency | 848 ms |
| Last direct readiness checks | 5/5 HTTP 200 |

See [test evidence](docs/TEST_RESULTS.md) for scope and limitations. Benchmarks use small curated synthetic cases, not an independent holdout or production traffic. The full acceptance run preceded the latest monitoring changes.

## Run locally

Requirements: Python 3.12, uv, Docker Desktop or Docker Engine with Compose, and sufficient resources for the multi-container stack.

```sh
uv sync --locked
uv run python scripts/setup.py
docker compose -p sagaheal-verification config --quiet
docker compose -p sagaheal-verification up -d --build
```

For live AI, configure your own unbilled Gemini Developer API project in the ignored .env file. Set GEMINI_FREE_TIER_CONFIRMED=true only after checking that billing is disabled. Leave ALLOW_PAID_AI=false. Without configured AI the application cannot perform live diagnosis.

After Keycloak realm discovery and the control API are ready:

```sh
uv run python scripts/provision_demo.py --project sagaheal-verification
```

The script stores operator and approver credentials privately in .local/. Never commit or share that file. Open http://localhost:3000. API documentation: http://localhost:8000/docs.

Authentication and application PostgreSQL volumes persist across ordinary container recreation. Never use down -v unless intentionally discarding the data. This configuration uses Keycloak development mode and loopback-bound HTTP; it is not a public deployment configuration.

## Tests

```sh
uv run pytest -q
```

Live integration tests require an explicitly selected isolated local Compose project and mutate test fixtures. In PowerShell, after bringing up the isolated stack:

```powershell
$env:SAGA_TEST_PROJECT = "sagaheal-verification"
uv run pytest -v --tb=short
```

Benchmark runners: scripts/evaluate_diagnosis.py and scripts/evaluate_retrieval.py. They require the configured control-container environment; retrieval also requires the provisioned tenant ID and indexed runbooks.

## Engineering scope

- [Architecture and trust boundaries](docs/ARCHITECTURE.md)
- [Measured test results](docs/TEST_RESULTS.md)
- [Deferred enterprise work](docs/DEFERRED.md)
- [Cloud operations and resilience](docs/CLOUD_OPERATIONS.md)

This is a locally verified portfolio implementation, not a certified production payment system. Public HTTPS deployment, comprehensive security review, backup restoration, larger holdout evaluation, and sustained load/chaos testing remain release work.
