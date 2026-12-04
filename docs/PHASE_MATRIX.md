# Release matrix — initial handoff, NOT a release

| Phase | State | Existing code / missing work |
|---|---|---|
| 0 | PARTIAL | AGENTS and architecture; expand ADRs/threat model |
| 1 | PARTIAL | Compose and Python manifest; locks, health, actual startup not verified |
| 2 | PARTIAL | PostgreSQL DDL/RLS and OIDC membership helpers; Alembic, separate credentials, service principals, schema completeness and integration tests outstanding |
| 3 | PARTIAL | Real create/read routes, operation deduplication, atomic stock decrement and outbox; cancellation/refund/release, authoritative operation query, stock seed, service authorization and concurrency tests outstanding |
| 4 | PARTIAL | Event contract and publisher/consumer primitives; coordinator, durable inbox, retry/DLQ/replay and workers not wired |
| 5 | NOT IMPLEMENTED | Incident schema only; detection and evidence collection absent |
| 6 | PARTIAL | PDF/text parsing, real embeddings, vector+FTS retrieval and RRF; no authenticated upload/deletion APIs or ingestion worker |
| 7 | PARTIAL | Live provider and one-node diagnosis graph; bounded multi-node agent, persisted plan and grounding review missing |
| 8 | NOT IMPLEMENTED | MCP service and tool authorization absent |
| 9 | PARTIAL | Pure dry-run and approval hash checks; persistent atomic enforcement missing; recovery disabled |
| 10 | NOT IMPLEMENTED | Temporal infrastructure config only; workflow and workers absent |
| 11 | PARTIAL | Visual shell matching reference; no login/session or functional pages |
| 12 | PARTIAL | Metric declarations only; tracing, instrumentation and dashboards absent |
| 13 | PARTIAL | Metric and export functions; no dataset or evaluation execution |
| 14 | PARTIAL | Baseline unit tests; no full integration/chaos/load suite |
| 15 | BLOCKED | Security review and hardening incomplete; release prohibited |
| 16 | PARTIAL | Dockerfile and baseline CI; lockfiles, deploy config and full CI absent |
| 17 | BLOCKED | End-to-end acceptance not established; no release candidate |

No phase is claimed PASS. Do not enable recovery mutations until persistent authorization, plan binding and service-side CAS/idempotency are proven. This is not a complete project or production release.
