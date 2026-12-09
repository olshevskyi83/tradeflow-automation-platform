# Automation, security and operations architecture (Phase 9)

Scope: production-oriented deployment, durable background execution, notification delivery,
document retention, credential handling and operational recovery for Phase 9.

## Deployment topology

`compose.prod.yaml` (+ `compose.prod.tls.yaml` for local HTTPS) defines the production-oriented
stack, separate from the development `compose.yaml`.

| Service | Image | Network | Published | Notes |
|---|---|---|---|---|
| `db` | `postgres:17.7` | `internal` | none | 2 CPU / 2 GiB, 256 MB shm, 60 s stop grace |
| `migrate` | backend image | `internal` | none | one-shot `alembic upgrade head`, gates services |
| `backend` | multi-stage backend | `internal`, `edge` | none | UID 10001, read-only root, `/health/ready` probe |
| `document-worker` | backend image | `internal` | none | UID 10001, 1 CPU / 1 GiB |
| `integration-worker` | backend image | `internal` | none | UID 10001, 0.5 CPU / 512 MiB |
| `operations-worker` | backend image | `internal` | none | scheduler, notifications, retention |
| `web` | multi-stage nginx | `edge` | `127.0.0.1:8080/8443` | TLS termination, SPA assets, `/api` proxy |
| `smtp-sink` | simulator image | `internal` | none | profile `simulators`, local verification only |

Decisions:

- The frontend is compiled and served by nginx; Vite remains development-only. Immutable assets are
  cached 30 days, `index.html` is never cached, and SPA routes fall back to `index.html`.
- Security headers (CSP, HSTS, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`,
  `Permissions-Policy`) live in `infrastructure/nginx/security-headers.conf` and are included at
  server and location level, because `add_header` does not inherit into locations that define it.
- Only the web tier publishes ports, and only on the loopback interface by default
  (`TRADEFLOW_PROD_BIND`). The database and workers are unreachable from outside Docker.
- Synthetic simulators are profile-gated and never start with the production stack.
- nginx runs its master process as root inside the container (TD-024) with all capabilities dropped
  except `CHOWN/SETGID/SETUID/NET_BIND_SERVICE`, a read-only root filesystem and tmpfs runtime
  directories. Application containers run as UID 10001 with `cap_drop: ALL`.
- The development `compose.yaml` keeps `user: "0:0"` on the application services so the existing
  root-owned named volumes remain writable; the production stack is the non-root reference.

## Durable scheduling and background execution

Tables: `scheduled_task` (interval, config, next run, per-task bounds) and `background_job` (kind,
idempotency key, payload, attempts, lock, result, error, dead-letter timestamp).

Execution protocol (PostgreSQL only, no broker):

1. `recover_stale_jobs` returns `running` rows whose `lock_expires_at` elapsed to `pending`, or
   dead-letters them when attempts are exhausted; `release_stale_tasks` clears schedule locks.
2. `enqueue_due_tasks` selects due schedules `FOR UPDATE SKIP LOCKED`, writes one job per
   `scheduled:<task>:<slot>` idempotency key and advances `next_run_at`, so concurrent schedulers
   cannot double-enqueue a slot.
3. `claim_jobs` selects `pending` jobs `FOR UPDATE SKIP LOCKED`, increments attempts and sets a lock
   expiry; two workers never execute the same row.
4. `execute_job` runs the handler under `SET LOCAL statement_timeout`, then marks the job succeeded
   with a result summary, or applies exponential backoff (`30 s · 2^(n-1)`, max 1 h) and finally
   dead-letters after `max_attempts`. Terminal failures publish an `operations` notification and
   stay visible for authorized retry (`POST /operations/jobs/{id}/retry`).

Registered kinds: `supplier_sync`, `erp_sync`, `shipment_tracking`, `fx_rates`, `report_schedule`,
`notification_dispatch`, `retention_cleanup`. Handlers reuse the Phase 5–8 services; no domain logic
is duplicated in the worker.

Rejected alternatives: Celery/Redis, Kafka or Kubernetes add stateful services, new failure modes and
operational cost on a single 32 GB server while the PostgreSQL queue already provides durable claim,
recovery and retry semantics.
