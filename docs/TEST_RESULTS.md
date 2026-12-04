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
- The first Python advisory scan flagged six locked packages. After dependency updates a new pip-audit scan of the frozen runtime export returned “No known vulnerabilities found”. These are dependency advisory checks only.
- The first expanded integration run recorded 10 passes and three failures. The failures identified missing Kafka topic initialization, an invalid JSON encoder import in the session BFF, and the old MCP client's missing Windows dependency. Follow-up results are recorded separately below.
