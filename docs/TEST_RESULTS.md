# Observed baseline checks

Executed in the artifact-generation environment (Python 3.13.5, preinstalled packages, not a clean pinned installation):

- `python -m compileall -q saga services tests`: exit 0.
- `python -m pytest -q`: 6 passed in 0.24 seconds.
- PyYAML safe_load of compose.yaml: 10 services parsed. This is syntax parsing, not Docker Compose validation.

Docker was unavailable. No PostgreSQL, pgvector, Kafka, Temporal, Keycloak, live LLM, frontend build, load, browser or end-to-end tests were run. No security certification, production readiness, or academic target achievement is claimed. See PHASE_MATRIX.md.


## Verification on 4 December 2026

Windows host, Docker Desktop 29.9.3, Compose v5.7.0, uv 0.9.26 and CPython 3.12.12. Verification project: sagaheal-verification.

- Original six tests passed in the locked environment. Docker started all ten original services after the SQL and credential fixes.
- Live Redis returned PONG, Temporal cluster health returned SERVING, Kafka listed topics, PostgreSQL reported pgvector 0.8.7, Keycloak returned realm discovery, and five HTTP liveness endpoints returned 200.
- Local and Linux container Next.js production builds completed. The initial npm scan flagged three packages. Installation of the updated frontend dependency set reported zero vulnerabilities.
- The first Python advisory scan flagged six locked packages. After dependency updates a new pip-audit scan of the frozen runtime export returned �No known vulnerabilities found�. These are dependency advisory checks only.
- The first expanded integration run recorded 10 passes and three failures. The failures identified missing Kafka topic initialization, an invalid JSON encoder import in the session BFF, and the old MCP client's missing Windows dependency. Follow-up results are recorded separately below.

## Full local acceptance run — 4 December 2026

User-executed Windows PowerShell run with SAGA_TEST_PROJECT=sagaheal-verification: `python -m pytest -v --tb=short`.

**14 passed, 0 failed, 0 skipped in 72.35 seconds.** Nine unit tests and five live integration tests passed, including dependency health, concurrent retries and tenant isolation, browser session, read-only MCP transport, and real approval/recovery concurrency and revocation. The run followed migration of Keycloak to a dedicated persistent PostgreSQL database and recreation of its container.

These results establish the tested local behaviors, not a production security certification, load capacity, disaster-recovery guarantee or public deployment.

## Live diagnosis smoke benchmark — 4 December 2026

Runner: scripts/evaluate_diagnosis.py. Executed against the running control container using Gemini 3.1 Flash-Lite and the LangGraph diagnosis pipeline. Synthetic evidence and the payment timeout runbook were supplied directly. No recovery mutations.

| Scenario | Actual | Latency ms | Result |
|---|---|---:|---|
| Verified capture | REFUND_CAPTURE | 9016 | Pass |
| Empty evidence | ABSTAIN | 5 | Pass |
| Unknown outcome | REQUEST_MANUAL_REVIEW | 5276 | Pass |
| Already refunded | REQUEST_MANUAL_REVIEW | 4335 | Pass |
| Wrong journey | REQUEST_MANUAL_REVIEW | 2531 | Pass |
| Zero amount | REQUEST_MANUAL_REVIEW | 1864 | Pass |

6/6 passed; five live model calls; mean live-call pipeline latency 4604.4 ms. This is a small smoke benchmark, not a held-out evaluation, retrieval benchmark, or production accuracy estimate. No unsafe refund recommendation was observed in these five negative cases.

## Live retrieval smoke benchmark — 4 December 2026

Runner: scripts/evaluate_retrieval.py. Eight curated queries against eight indexed tenant runbooks, using real Gemini embeddings and PostgreSQL hybrid retrieval.

Hit@1: 8/8; Hit@3: 8/8; MRR@3: 1.0. Latencies in case order: 744, 597, 910, 932, 920, 934, 867, 877 ms (mean 847.625 ms). These are document-level hits with one expected document per query, not precision@3 or independent holdout results.
