# Reference deployment (Phase 11)

Isolated reference environment for the Phase 1 contract scope. Project name `tradeflow-reference`,
deployment root `$HOME/tradeflow-reference` on the `<deploy-host>` host.

| Path | Purpose |
|---|---|
| `app/` | synced source tree (not a Git working copy) and the generated `.env` (mode 0600) |
| `tls/` | self-signed reference certificate and key (`CN=localhost`, mode 0640, group-readable) |
| `secrets/` | `reference-admin-password` (mode 0600) |
| `backups/` | verified backup sets and manifests (mode 0700) |
| `logs/` | build, deploy and evidence logs |

## Access

```
ssh -N -L 8443:127.0.0.1:8443 <deploy-host>
# browse https://localhost:8443 (self-signed certificate warning is expected)
```

Only `127.0.0.1:8443` is published. The database and the workers publish nothing; PostgreSQL is not
reachable from the host or the LAN. Accept the tunnel mapping as-is: the production stack pins
`TRADEFLOW_ALLOWED_ORIGINS=https://localhost:8443` and `TRADEFLOW_TRUSTED_HOSTS` accordingly.

## Compose commands

```
cd "$HOME/tradeflow-reference/app"
export COMPOSE_FILE=compose.prod.yaml:compose.prod.tls.yaml:deploy/reference/compose.deploy.yaml
export COMPOSE_PROJECT_NAME=tradeflow-reference
docker compose ps            # or: deploy/reference/tf.sh ps
```

`deploy/reference/tf.sh` is a thin wrapper that sets both variables.

## Secrets

`deploy/reference/provision-secrets.sh` generates every credential on the server with `openssl rand`
(database admin and application passwords, integration encryption key, reference administrator
password). It refuses to overwrite existing material, so rotation is an explicit delete-then-provision
decision. Never copy `.env`, the TLS key, the administrator password or a rendered
`docker compose config` off the host: render with redaction instead
(`scripts/redact_compose_evidence.py` pattern used in Phase 9/10).

## Migrations

The one-shot `migrate` service runs `alembic upgrade head`; every dependant waits for
`service_completed_successfully`. Check state with:

```
deploy/reference/tf.sh exec -T backend alembic current
deploy/reference/tf.sh exec -T backend alembic heads
deploy/reference/tf.sh exec -T backend alembic check
```

## Backup

```
cd "$HOME/tradeflow-reference/app"
deploy/reference/run-backup.sh \
  --output-dir "$HOME/tradeflow-reference/backups/phase11-$(date -u +%Y%m%dT%H%M%SZ)" \
  --keep 3 --label reference-reference
```

Writes `database.dump` (pg_dump custom), `storage.tar.gz` (documents + integrations) and
`manifest.json` with SHA-256 digests; `umask 077` keeps directories 0700 and files 0600.

The backup stops every running application writer (`backend`, `document-worker`,
`integration-worker`, `operations-worker`) for the whole dump/archive/checksum window and starts them
again afterwards, so the dump, the archive and the per-file manifest describe one recoverable state.
The published API is unavailable for those few seconds; the stopped services are recorded in
`manifest.json` under `consistency`. The manifest also lists the `document` rows referenced by the
dump. Pass `--no-quiesce` only for a read-only replica or when writers cannot be stopped: such a
backup is recorded as `consistency.verified: false` and its restore can never claim a verified
consistency or a complete recovery.

### Interruption recovery

Before the first service is stopped the intended writer state is written to a durable journal,
`reports/phase9-backup-window.json` (fsynced, atomically replaced), and every stop is recorded. While
the window is open each stopped writer's container restart policy is temporarily set to `always`, so a
host or daemon restart brings the writers back by itself.

- A backup killed with `SIGKILL`, by the OOM killer or by a failed stop leaves the journal in a
  non-terminal state; the next backup run recovers it before doing anything else.
- To recover immediately, without waiting for the next scheduled backup:
  `deploy/reference/run-backup.sh --recover`.
- To make that automatic after a host restart, add one boot hook line to the operator crontab
  (`crontab -e`), which is outside the repository and therefore not installed by the deployment:
  `@reboot $HOME/tradeflow-reference/app/deploy/reference/run-backup.sh --recover >> $HOME/tradeflow-reference/logs/backup-recovery.log 2>&1`
- Recovery only starts the writers named in the journal that are still part of the Compose project.
  Unrelated containers and services that were already stopped before the backup are never started,
  stopped or removed.

Retention (`--keep`) selects complete backup sets by their manifest `taken_at`, whatever the directory
is called; directories without a readable manifest plus both artifacts are never deleted.

## Restore rehearsal (never into the active database)

```
cd "$HOME/tradeflow-reference/app"
export COMPOSE_FILE=compose.prod.yaml:compose.prod.tls.yaml:deploy/reference/compose.deploy.yaml
python3 scripts/restore_stack.py --backup-dir "$HOME/tradeflow-reference/backups/<set>" \
  --target-db tradeflow_restore_check
deploy/reference/tf.sh exec -T db psql -U postgres -d postgres -c "DROP DATABASE tradeflow_restore_check"
```

`scripts/restore_stack.py` refuses `tradeflow`, `tradeflow_test` and `postgres` unless forced, verifies
the dump checksum, and after extraction checks every document row of the restored database against its
restored object checksum. It also requires the restored document rows to match the document rows
captured in the manifest, and reports any row whose stored object was already inconsistent before the
backup as a source defect rather than a backup inconsistency.

The verification report keeps three verdicts apart and only sets `ok`/`recovery_complete` when all of
them pass:

| Verdict | Meaning |
|---|---|
| `backup_consistency.verified` | the manifest records a quiesced writer window; an unquiesced backup is `false` |
| `restore_integrity.verified` | dump checksum, archive file checksums and dump/manifest document rows agree |
| `document_completeness.verified` | every referenced document object exists with the checksum recorded in its row |

A missing referenced object, an invalid checksum, or a defect that predates the backup
(`document_completeness.pre_existing_source_defects`) keeps `document_completeness` and therefore the
overall result at `false`; it is reported separately rather than excused.

## Rollback

1. Record the current commit and take a verified backup.
2. Stop the web tier (`deploy/reference/tf.sh stop web`) so no client sees a half-migrated state.
3. Redeploy the previous source revision, rebuild only the affected images
   (`deploy/reference/tf.sh build backend` or `... build web`) and `deploy/reference/tf.sh up -d --wait`.
4. Downgrade the schema by exactly one revision only when the migration is reversible and a
   pre-migration backup exists: `deploy/reference/tf.sh run --rm migrate alembic downgrade -1`.
5. Confirm `/healthz`, `/health` and `/api/v1/operations/health` before re-enabling access.

## Operational notes

- Synthetic reference simulators (supplier, ERP, carrier) are defined in
  `deploy/reference/compose.simulators.yaml`, join the `internal` network only, publish no host ports
  and start only with `--profile simulators`. Provision their tokens with
  `deploy/reference/provision-simulators.sh` (values are generated on the server, never disclosed).
- `deploy/reference/run-demo-seed.sh` seeds the synthetic demo dataset and re-runs the end-to-end
  workflow; it is idempotent and prints a machine-readable verification block. See
  `reports/DEMO_DATA_MANUAL_TESTING_GUIDE.md` for the click-through script.

- The host's Sunday `docker-cleanup.sh` runs `docker volume prune -f`; leaving this project stopped
  over that window can delete its named volumes (TD-027). Keep the stack running or add volume labels
  before relying on long-term retention.
- The stack has no reboot/shutdown timer dependency, but it uses `restart: unless-stopped`, so it
  returns automatically after a host reboot.
- Simulator profiles must stay off here; synthetic fixtures belong to the smoke script only.
