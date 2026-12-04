# Observed baseline checks

Executed in the artifact-generation environment (Python 3.13.5, preinstalled packages, not a clean pinned installation):

- `python -m compileall -q saga services tests`: exit 0.
- `python -m pytest -q`: 6 passed in 0.24 seconds.
- PyYAML safe_load of compose.yaml: 10 services parsed. This is syntax parsing, not Docker Compose validation.

Docker was unavailable. No PostgreSQL, pgvector, Kafka, Temporal, Keycloak, live LLM, frontend build, load, browser or end-to-end tests were run. No security certification, production readiness, or academic target achievement is claimed. See PHASE_MATRIX.md.
