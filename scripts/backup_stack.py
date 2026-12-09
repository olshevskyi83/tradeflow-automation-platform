"""Create a consistent backup of the database, document storage and exports.

Runs from the host and delegates to the Compose-managed containers so no database password is
stored on the host filesystem. Produces ``manifest.json`` with checksums and retention metadata.

Consistency boundary: every application writer (API and workers) is stopped for the whole
dump/archive/checksum window, so the PostgreSQL dump, the storage archive and the per-file listing
describe the same point in time. The document rows referenced by the dump are captured in the
manifest and re-verified against the restored storage by ``scripts/restore_stack.py``.

Interruption safety: the intended writer state is written to a durable journal (``reports/
phase9-backup-window.json``, fsynced and atomically replaced) *before* any service is stopped, and
each successful stop is recorded. A backup killed with SIGKILL, by OOM or by a host restart
therefore leaves a journal naming the exact writers that were running;
``recover_interrupted_backup()`` (run at the start of every backup, by ``--recover`` and from the
documented boot hook) starts exactly those services again. Unrelated containers and services that
were already stopped are never touched.
"""

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import tarfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUP_ROOT = ROOT / "backups"
WINDOW_STATE = ROOT / "reports" / "phase9-backup-window.json"
STORAGE_PATHS = ("/var/lib/tradeflow/documents", "/var/lib/tradeflow/integrations")
DOCUMENT_ROOT = "/var/lib/tradeflow/documents"
# Every service that writes to the database or to the storage volumes.
WRITER_SERVICES = (
    "backend",
    "document-worker",
    "worker",
    "integration-worker",
    "operations-worker",
)
# Service whose image mounts both storage volumes and provides tar/sh for the archive.
ARCHIVE_SERVICE = "backend"
# A window journal in one of these states describes a finished window: no recovery is needed.
TERMINAL_WINDOW_STATES = {"completed", "failed", "recovered"}


def _run(command: list[str], *, capture: bool = True) -> bytes:
    result = subprocess.run(
        command,
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE if capture else None,
        text=False,
    )
    return result.stdout or b""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _compose_exec(service: str, command: list[str]) -> bytes:
    return _run(["docker", "compose", "exec", "-T", service, *command])


def _compose(*arguments: str, capture: bool = True) -> bytes:
    return _run(["docker", "compose", *arguments], capture=capture)


def _service_names(*arguments: str) -> set[str]:
    return set(_compose(*arguments).decode().split())


def _write_state(path: Path, payload: dict) -> None:
    """Durably replace the window journal so it survives SIGKILL, power loss and host restart."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _read_window(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        # A truncated journal cannot name its services: recovery reports it instead of guessing.
        return {"status": "unreadable", "services_stopped": [], "services_running_before": []}
    return record if isinstance(record, dict) else {"status": "unreadable"}


def _restart_policy(service: str) -> dict | None:
    """Record a writer's container identity and restart policy before it is stopped."""
    container_id = _compose("ps", "-q", service).decode().strip()
    if not container_id:
        return None
    raw = (
        _run(["docker", "inspect", "--format", "{{.HostConfig.RestartPolicy.Name}}", container_id])
        .decode()
        .strip()
    )
    return {"container_id": container_id, "original": raw or "no"}


def _set_restart_policy(container_id: str, policy: str) -> None:
    _run(["docker", "update", f"--restart={policy}", container_id], capture=False)


def _apply_recovery_policies(journal: dict, state_path: Path) -> dict:
    """Let Docker itself restart the stopped writers after a host restart during the window.

    ``docker compose stop`` is an intentional stop that ``restart: unless-stopped`` does not
    undo, so a power loss inside the window would leave the stack down. Marking each stopped
    writer ``always`` before the stop makes a host or daemon restart bring it back unattended.
    """
    recorded: dict[str, dict] = {}
    for service in journal.get("services_running_before") or []:
        entry = _restart_policy(service)
        if entry is None:
            raise RuntimeError(f"cannot inspect restart policy for writer {service}")
        recorded[service] = entry
    # Persist original policies before changing any of them. A killed backup can then restore
    # them even if it dies between docker update and the next journal write.
    journal["container_restart_policies"] = recorded
    _write_state(state_path, journal)
    for entry in recorded.values():
        if entry["original"] != "always":
            _set_restart_policy(entry["container_id"], "always")
    return recorded


def _restore_restart_policies(journal: dict) -> list[str]:
    """Put every recorded restart policy back after the window, whether it ended normally or not."""
    restored: list[str] = []
    for service, entry in (journal.get("container_restart_policies") or {}).items():
        try:
            _set_restart_policy(entry["container_id"], entry["original"])
            restored.append(service)
        except (subprocess.CalledProcessError, OSError):
            journal.setdefault("restart_policy_warnings", []).append(service)
    return restored


def recover_interrupted_backup(state_path: Path | None = None) -> dict:
    """Start exactly the writers that an interrupted backup window had stopped.

    Safe after SIGKILL, OOM or a host restart and safe to repeat: only services named as stopped in
    the journal and still defined by this Compose project are started. Unrelated containers and
    services that were already stopped before the backup are never started or removed.
    """
    path = state_path or WINDOW_STATE
    record = _read_window(path)
    if record is None:
        return {"status": "no_interrupted_backup", "state_path": str(path)}
    window_status = record.get("status")
    if window_status in TERMINAL_WINDOW_STATES:
        return {
            "status": "no_interrupted_backup",
            "state_path": str(path),
            "window_status": window_status,
        }
    if window_status == "unreadable":
        return {
            "status": "unreadable_journal",
            "state_path": str(path),
            "restarted_services": [],
            "action": "inspect the backup window journal manually before restarting writers",
        }
    available = _service_names("config", "--services")
    recorded = set(record.get("services_stopped") or [])
    # A kill can land after docker stop succeeds but before services_stopped is journalled.
    # Starting a writer that was running before the window is idempotent; services that were
    # intentionally stopped before the window are excluded.
    recorded.update(record.get("services_running_before") or [])
    intentionally_stopped = set(record.get("intentionally_stopped_services") or [])
    candidates = sorted(
        name
        for name in recorded
        if name in WRITER_SERVICES and name in available and name not in intentionally_stopped
    )
    if candidates:
        _compose("start", *candidates, capture=False)
    # The window may have been entered by a killed process; put the restart policies back too.
    restored_policies = _restore_restart_policies(record)
    recovered_at = datetime.now(UTC).isoformat()
    record.update(
        status="recovered",
        recovered_at=recovered_at,
        restarted_services=candidates,
        restored_restart_policies=restored_policies,
    )
    _write_state(path, record)
    return {
        "status": "recovered",
        "state_path": str(path),
        "window_status": window_status,
        "backup_id": record.get("backup_id"),
        "started_at": record.get("started_at"),
        "restarted_services": candidates,
        "restored_restart_policies": restored_policies,
        "recovered_at": recovered_at,
    }


class _quiesced_writers:
    """Stop every running application writer for the duration of the backup window.

    Stopping the writers is the simplest boundary that makes the database dump, the storage archive
    and the per-file checksums describe one recoverable state: no document can be created, replaced
    or deleted while any of the three is captured. Containers that were running are started again
    on exit, including when the backup fails.
    """

    def __init__(
        self,
        enabled: bool,
        *,
        state_path: Path | None = None,
        backup_id: str | None = None,
    ) -> None:
        self.enabled = enabled
        self.state_path = state_path or WINDOW_STATE
        self.backup_id = backup_id or (
            f"backup-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
        )
        self.services: list[str] = []
        self.intentionally_stopped: list[str] = []
        self.journal: dict | None = None

    def __enter__(self) -> "_quiesced_writers":
        if not self.enabled:
            return self
        available = _service_names("config", "--services")
        running = _service_names("ps", "--status", "running", "--services")
        writers = {name for name in WRITER_SERVICES if name in available}
        self.services = sorted(writers & running)
        # An already stopped writer was stopped on purpose; it stays stopped.
        self.intentionally_stopped = sorted(writers - running)
        self.journal = {
            "backup_id": self.backup_id,
            "host": socket.gethostname(),
            "pid": os.getpid(),
            "started_at": datetime.now(UTC).isoformat(),
            "status": "preparing",
            "intended_writer_state": "stopped-for-backup",
            "services_running_before": self.services,
            "services_stopped": [],
            "intentionally_stopped_services": self.intentionally_stopped,
        }
        # The intended state is durable before any service is stopped.
        _write_state(self.state_path, self.journal)
        stopped: list[str] = []
        try:
            if self.services:
                # Durable host-restart marker: Docker restarts an `always` container even though the
                # backup stopped it on purpose, so a power loss during the window self-heals.
                self.journal["container_restart_policies"] = _apply_recovery_policies(
                    self.journal, self.state_path
                )
                _write_state(self.state_path, self.journal)
            for service in self.services:
                _compose("stop", service, capture=False)
                stopped.append(service)
                self.journal["services_stopped"] = list(stopped)
                _write_state(self.state_path, self.journal)
        except BaseException:
            # A failed or interrupted stop must not leave writers down behind a failed backup.
            self.journal["services_stopped"] = list(stopped)
            self.journal["stop_failure"] = True
            _write_state(self.state_path, self.journal)
            self._restart(self.services)
            self.journal.update(
                status="failed",
                finished_at=datetime.now(UTC).isoformat(),
                restarted_services=list(self.services),
                restored_restart_policies=_restore_restart_policies(self.journal),
            )
            _write_state(self.state_path, self.journal)
            raise
        self.journal["status"] = "stopped"
        self.journal["stopped_at"] = datetime.now(UTC).isoformat()
        _write_state(self.state_path, self.journal)
        return self

    @staticmethod
    def _restart(services: list[str]) -> list[str]:
        if services:
            _compose("start", *services, capture=False)
        return list(services)

    def __exit__(self, exc_type: object, _exc: object, _tb: object) -> bool:
        if self.journal is None:
            return False
        stopped = list(self.journal.get("services_stopped") or [])
        try:
            self._restart(stopped)
        except Exception:
            # Leave the journal non-terminal so the next run or --recover retries the restart.
            self.journal["restart_failure"] = True
            _write_state(self.state_path, self.journal)
            raise
        self.journal.update(
            status="failed" if exc_type is not None else "completed",
            finished_at=datetime.now(UTC).isoformat(),
            restarted_services=stopped,
            restored_restart_policies=_restore_restart_policies(self.journal),
        )
        _write_state(self.state_path, self.journal)
        return False


def _sha256_stream(handle) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _archive_listing(archive_path: Path) -> list[dict]:
    """Describe exactly what the storage archive contains, by reading the archive itself."""
    digests: dict[str, str] = {}
    with tarfile.open(archive_path) as archive:
        for member in archive:
            if not (member.isfile() or member.islnk()):
                continue
            handle = archive.extractfile(member)
            if handle is None:  # pragma: no cover - defensive
                continue
            digests["/" + member.name.lstrip("/")] = _sha256_stream(handle)
    return [{"path": path, "sha256": digest} for path, digest in sorted(digests.items())]


def _document_rows() -> list[dict]:
    """Document rows referenced by the dump, read inside the backup window."""
    payload = _compose_exec(
        "db",
        [
            "psql",
            "-U",
            "postgres",
            "-d",
            "tradeflow",
            "-tAc",
            "select coalesce(json_agg(json_build_object("
            "'storage_key', storage_key, 'sha256', sha256, 'organization_id', organization_id::text"
            ") order by storage_key), '[]'::json) from document",
        ],
    ).decode()
    return json.loads(payload or "[]")


def backup(output_dir: Path, *, keep: int, label: str, quiesce: bool = True) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    # A previous backup may have been killed while its writers were stopped: restore them first.
    recovered = recover_interrupted_backup()
    database_file = output_dir / "database.dump"
    storage_file = output_dir / "storage.tar.gz"
    with _quiesced_writers(quiesce, backup_id=output_dir.name) as window:
        database_file.write_bytes(
            _compose_exec(
                "db",
                ["pg_dump", "-U", "postgres", "-d", "tradeflow", "-Fc", "--no-owner"],
            )
        )
        # The archive is produced by a one-off container on the same volumes so it can be captured
        # while the writer containers are stopped.
        storage_file.write_bytes(
            _compose(
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "--entrypoint",
                "sh",
                ARCHIVE_SERVICE,
                "-c",
                "tar czf - " + " ".join(STORAGE_PATHS),
            )
        )
        files = _archive_listing(storage_file)
        documents = _document_rows()
        table_counts = json.loads(
            _compose_exec(
                "db",
                [
                    "psql",
                    "-U",
                    "postgres",
                    "-d",
                    "tradeflow",
                    "-tAc",
                    "select json_build_object('tables', count(*)) from information_schema.tables "
                    "where table_schema='public'",
                ],
            ).decode()
        )
        captured_at = datetime.now(UTC).isoformat()
        stored = {entry["path"] for entry in files}
        missing = [
            document["storage_key"]
            for document in documents
            if f"{DOCUMENT_ROOT}/{document['storage_key']}" not in stored
        ]
    manifest = {
        "label": label,
        "taken_at": captured_at,
        "format": "pg_dump-custom + tar.gz",
        "retention_keep": keep,
        "consistency": {
            "method": "quiesced-writers" if quiesce else "unquiesced",
            # Only a quiesced window proves that the dump, the archive and the manifest describe one
            # point in time; an unquiesced backup says so instead of implying a guarantee.
            "verified": quiesce,
            "guarantee": (
                "database, storage archive and document listing captured while every application "
                "writer was stopped"
                if quiesce
                else None
            ),
            "unverified_reason": (
                None
                if quiesce
                else "writers were not stopped; dump, archive and manifest may describe "
                "different states"
            ),
            "quiesced_services": window.services,
            "intentionally_stopped_services": window.intentionally_stopped,
            "backup_window_id": window.backup_id,
            "window_journal": str(window.state_path),
            "captured_at": captured_at,
            "documents_in_database": len(documents),
        },
        "previous_interrupted_backup": (
            recovered if recovered.get("status") == "recovered" else None
        ),
        "artifacts": {
            "database": {
                "file": database_file.name,
                "bytes": database_file.stat().st_size,
                "sha256": _sha256(database_file),
            },
            "storage": {
                "file": storage_file.name,
                "bytes": storage_file.stat().st_size,
                "sha256": _sha256(storage_file),
                "files": len(files),
            },
        },
        "database_tables": table_counts.get("tables"),
        "documents": documents,
        "documents_missing_files": missing,
        "storage_files": files,
        "limitations": "local Mac development stack; not a reference-environment measurement",
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    manifest_sha = _sha256(manifest_path)
    state = {
        "taken_at": manifest["taken_at"],
        "label": label,
        "path": str(output_dir),
        "manifest_sha256": manifest_sha,
        "status": "verified-pending-restore",
    }
    state_path = Path("./reports/phase9-last-backup.json")
    state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    # Retention applies where this backup set lives, not to an assumed fixed directory, so server
    # backups under an operator-chosen root are pruned by manifest age and valid sets are kept.
    _prune(keep, root=output_dir.parent)
    print(
        json.dumps(
            {
                "manifest": str(manifest_path),
                "manifest_sha256": manifest_sha,
                "consistency": manifest["consistency"],
                "bytes": manifest["artifacts"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return manifest


def _backup_sets(root: Path | None = None) -> list[tuple[datetime, Path]]:
    """Every directory under the backup root that holds a complete, self-describing backup set.

    Selection is by manifest content, not by an assumed filename prefix: any directory with a
    readable manifest, a parseable ``taken_at`` and both artifact files is a retention candidate.
    Directories that are not complete backup sets are never candidates and are never deleted.
    """
    directory = root or BACKUP_ROOT
    if not directory.exists():
        return []
    found: list[tuple[datetime, Path]] = []
    for candidate in sorted(directory.iterdir()):
        if not candidate.is_dir():
            continue
        manifest_path = candidate / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            taken_at = datetime.fromisoformat(str(manifest["taken_at"]))
            artifacts = manifest["artifacts"]
            database = str(artifacts["database"]["file"])
            storage = str(artifacts["storage"]["file"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        if taken_at.tzinfo is None:
            taken_at = taken_at.replace(tzinfo=UTC)
        if not (candidate / database).is_file() or not (candidate / storage).is_file():
            continue
        found.append((taken_at, candidate))
    found.sort(key=lambda entry: (entry[0], entry[1].name), reverse=True)
    return found


def _prune(keep: int, *, root: Path | None = None) -> list[str]:
    """Delete the oldest complete backup sets beyond ``keep``; return the removed directories."""
    removed: list[str] = []
    for _taken_at, stale in _backup_sets(root)[keep:]:
        for child in stale.iterdir():
            if child.is_file() or child.is_symlink():
                child.unlink()
        stale.rmdir()
        removed.append(str(stale))
    return removed


def main(argv: list[str] | None = None) -> int:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=f"backups/phase9-{stamp}")
    parser.add_argument("--keep", type=int, default=3)
    parser.add_argument("--label", default="local-development")
    parser.add_argument(
        "--no-quiesce",
        dest="quiesce",
        action="store_false",
        help="skip stopping the application writers (records an unquiesced consistency boundary)",
    )
    parser.add_argument(
        "--recover",
        action="store_true",
        help=(
            "only restart writers left stopped by an interrupted backup window "
            "(boot hook after SIGKILL or a host restart) and exit"
        ),
    )
    args = parser.parse_args(argv)
    try:
        if args.recover:
            outcome = recover_interrupted_backup()
            print(json.dumps(outcome, indent=2, sort_keys=True))
            return 1 if outcome["status"] == "unreadable_journal" else 0
        if args.keep < 1:
            raise SystemExit("--keep must be at least 1")
        backup(Path(args.output_dir), keep=args.keep, label=args.label, quiesce=args.quiesce)
    except subprocess.CalledProcessError as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
