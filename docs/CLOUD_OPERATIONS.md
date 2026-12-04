# Low-traffic cloud operations

The full Docker Compose edition remains the reference implementation. Free managed hosting is not equivalent to an always-on cluster. No provider-specific deployment has been verified.

## Startup and reconnection

The browser checks the session endpoint on entry and retries transient startup failures up to five attempts with bounded exponential backoff. A disconnected dashboard labels existing records potentially stale and disables business-action buttons. Visible authenticated pages poll normally; hidden pages pause requests. Failed reads back off to 60 seconds. Mutating requests are not automatically retried: reconcile the operation and its existing idempotency key before repeating it.

Database connections use pre-ping, bounded pool waits and recycling. This does not replay a failed database transaction. Redis session loss requires signing in again; never cache access tokens in browser storage.

## Monitoring

Use an authorized external monitor against the public HTTPS frontend and a minimal readiness endpoint once deployed. Alert on genuine availability failures, use a cadence allowed by the provider, and do not generate synthetic traffic solely to defeat free-tier inactivity policies. Do not expose internal service ports, metrics, administrative consoles or credentials. A successful frontend check is not proof that background workers are running.

## Quotas and budgets

Before provisioning, verify current provider eligibility, memory, request limits, database storage, egress, worker availability, inactivity policies and spending caps. Keep paid AI disabled and verify that Gemini is unbilled. Configure provider-native budget and usage alerts where supported. Do not enable paid upgrades automatically. Review credit expiry and service suspension notices.

## Backups and restart verification

Use provider-supported encrypted PostgreSQL backups, including the authentication database and tenant data. Preserve the required application configuration separately in secure secret storage. Never commit backup files or credentials. Test restoration in an isolated environment, validate membership and audit history, and verify recovered workflows and duplicate-effect prevention. Backup retention and RPO/RTO are unmeasured until a real restoration drill succeeds.

For a restart drill, use an isolated test stack: submit a synthetic order, stop a worker, resume it, check persisted workflow status and authoritative payment state, then confirm no duplicate effect. Repeat for interrupted database access, provider unavailability and browser session loss. Review shutdown behavior and bounded concurrency before public rollout.

## Release gate

Resolve the outstanding public Git secret-scan finding before deployment. Confirm HTTPS, exact OIDC issuer and callback, secure cookies, tenant isolation, resource limits, backup restoration, continuous-worker hosting and end-to-end recovery on the selected host. Do not represent the local acceptance results as cloud verification.
