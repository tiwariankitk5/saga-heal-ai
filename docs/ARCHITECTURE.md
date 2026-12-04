# Target architecture
Browser BFF -> control API -> service APIs (order, payment, inventory, shipping). Each service owns its database. Business transaction and outbox share one commit; Kafka distributes facts, consumers deduplicate in durable inboxes. Incident evidence is collected from authoritative services, not missing events. RAG supplies versioned tenant-scoped runbooks. LangGraph proposes structured diagnoses and allowlisted plans. MCP exposes only read tools. Deterministic validation and human approval precede Temporal recovery; service-side atomic revalidation and durable operation keys prevent duplicate effects. Current implementation covers only a subset; see PHASE_MATRIX.md.
## Decisions and trust boundaries

| Decision | Reason and operational consequence |
|---|---|
| Each simulated business service owns its database. | A successful response means the record, operation result and outbox event committed together. A timeout requires an operation lookup with the same tenant and key. |
| Kafka delivery is at least once. | Commit the inbox entry and projection together before acknowledging the offset. A broker acknowledgement alone cannot establish the current payment or inventory state. |
| The control plane authorizes a human against current issuer, subject and tenant membership. | A requested tenant, model output or document cannot establish identity. Database roles must have only the grants their service needs. RLS complements application authorization. |
| Diagnosis and retrieval are advisory. | Record tenant, evidence revision, source IDs and model configuration. Abstain when authoritative evidence is unavailable or contradictory. AI-facing tools are read only. |
| Recovery grants bind an immutable plan to an independent approver. | Recheck tenant, grant, revocation, expiry, evidence revision, service, entity version and operation fingerprint at the mutation boundary. Make the effect and durable result atomic. Until proven under concurrency, expose no recovery mutation. |

## Threat model and required evidence

| Boundary or failure | Control to verify before release |
|---|---|
| Browser to BFF, identity provider to API | Server-side session, CSRF protection, exact callback and PKCE, issuer/audience/signature/expiry validation. Test logout, invalid tokens and cross-tenant access. |
| Service to database | Separate runtime and migration credentials. Membership writes are restricted to provisioning. Test grants and RLS with runtime principals and recycled pooled connections. |
| Kafka and worker restart | Broker ACLs and authenticated transport in deployed environments. Exercise duplicate delivery, crash after commit, incompatible schema, bounded retries and dead letters. |
| Documents and retrieved text to model | Authorize before processing, bound resource usage, treat all content as data, validate citations against the actual transmitted evidence. Exercise removal and tenant isolation. |
| Approval to effect | Test concurrent identical and conflicting operations, stale evidence, self-approval, revocation and a crash between service commit and workflow acknowledgement. Use authoritative readback to verify the result. |
| Operators, dependencies and telemetry | Redact tokens and submitted documents. Restrict network access, preserve audit events, lock dependencies, scan build artifacts, restore a backup and rehearse rollback before deployment. |

This table records design decisions and acceptance conditions. Test evidence belongs in TEST_RESULTS.md.
