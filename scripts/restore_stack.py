"""Restore a Phase 9 backup into a disposable, isolated verification environment.

The tool refuses to restore over the active development database, restores into a throwaway
database, then verifies representative row counts and stored document checksums.
"""

import argparse
import hashlib
import json
import subprocess
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT_PATH = Path("reports/phase9-restore-verification.json")
DOCUMENT_ROOT = "/var/lib/tradeflow/documents"
PROTECTED_DATABASES = {"tradeflow", "postgres", "tradeflow_test"}
REPRESENTATIVE_TABLES = (
    "organization",
    "app_user",
    "purchase_order",
    "shipment",
    "document",
    "report_execution",
    "scheduled_task",
    "notification",
)


def _run(command: list[str], *, capture: bool = True) -> bytes:
    result = subprocess.run(
        command,
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE if capture else None,
        text=False,
    )
    return result.stdout or b""


def _db(command: list[str]) -> bytes:
    return _run(["docker", "compose", "exec", "-T", "db", *command])


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def restore(backup_dir: Path, *, target_db: str, force: bool) -> dict:
    manifest = json.loads((backup_dir / "manifest.json").read_text())
    if target_db in PROTECTED_DATABASES and not force:
        raise SystemExit(f"refusing to restore over protected database {target_db}")
    database_file = backup_dir / manifest["artifacts"]["database"]["file"]
    if _sha256(database_file) != manifest["artifacts"]["database"]["sha256"]:
        raise SystemExit("database dump checksum does not match the manifest")
    _db(["psql", "-U", "postgres", "-d", "postgres", "-c", f"DROP DATABASE IF EXISTS {target_db}"])
    _db(["createdb", "-U", "postgres", target_db])
    _db(["pg_restore", "-U", "postgres", "-d", target_db, "--no-owner", "/tmp/restore.dump"])
    counts: dict[str, int] = {}
    for table in REPRESENTATIVE_TABLES:
        value = _db(
            [
                "psql",
                "-U",
                "postgres",
                "-d",
                target_db,
                "-tAc",
                f"select count(*) from {table}",
            ]
        )
        counts[table] = int(value.decode().strip() or 0)
    consistency = dict(manifest.get("consistency") or {})
    # Only a backup taken inside a quiesced writer window proves that its dump, archive and
    # manifest describe one state; an unquiesced backup is reported as unverified, not assumed.
    quiesced = consistency.get("method") == "quiesced-writers"
    verification = {
        "target_database": target_db,
        "restored_at": datetime.now(UTC).isoformat(),
        "row_counts": counts,
        "checksums": {"database": "match"},
        "backup_consistency": consistency,
        "manifest_documents": len(manifest.get("documents") or []),
        "documents_in_database": 0,
        "documents_checked": 0,
        "documents_matched": 0,
        "document_mismatches": [],
        # Document rows whose stored object was already inconsistent with the row before the backup.
        # They are reported, not silently accepted, and are proven to predate the backup.
        "document_source_defects": [],
        "documents_missing_at_backup": sorted(manifest.get("documents_missing_files") or []),
        "manifest_file_mismatches": [],
        "database_manifest_mismatch": [],
    }
    restored_documents = json.loads(
        _db(
            [
                "psql",
                "-U",
                "postgres",
                "-d",
                target_db,
                "-tAc",
                "select coalesce(json_agg(json_build_object("
                "'storage_key', storage_key, 'sha256', sha256"
                ") order by storage_key), '[]'::json) from document",
            ]
        ).decode()
        or "[]"
    )
    verification["documents_in_database"] = len(restored_documents)
    recorded = {
        document["storage_key"]: document["sha256"] for document in manifest.get("documents") or []
    }
    for document in restored_documents:
        if recorded.get(document["storage_key"]) != document["sha256"]:
            # The dump and the manifest were captured in different states.
            verification["database_manifest_mismatch"].append(document["storage_key"])
    for key in sorted(set(recorded) - {d["storage_key"] for d in restored_documents}):
        verification["database_manifest_mismatch"].append(key)
    archived = {entry["path"]: entry["sha256"] for entry in manifest["storage_files"]}
    with tempfile.TemporaryDirectory() as workspace:
        with tarfile.open(backup_dir / manifest["artifacts"]["storage"]["file"]) as archive:
            archive.extractall(workspace, filter="data")
        # Every document file listed by the manifest must match its recorded checksum.
        for entry in manifest["storage_files"]:
            if not entry["path"].startswith(DOCUMENT_ROOT):
                continue
            restored = Path(workspace) / entry["path"].lstrip("/")
            if not restored.exists() or _sha256(restored) != entry["sha256"]:
                verification["manifest_file_mismatches"].append(entry["path"])
        # Every document row in the restored database must resolve to a restored object whose
        # checksum equals the checksum stored in the row. A row that disagrees with a restored
        # object identical to the archived copy was already defective when a quiesced backup was
        # taken; without a quiesced window that cannot be proven, so it stays an unexcused mismatch.
        for document in restored_documents:
            key = document["storage_key"]
            path = f"{DOCUMENT_ROOT}/{key}"
            restored = Path(workspace) / path.lstrip("/")
            exists = restored.exists()
            digest = _sha256(restored) if exists else None
            verification["documents_checked"] += 1
            if digest == document["sha256"]:
                verification["documents_matched"] += 1
            elif quiesced and archived.get(path) == digest:
                verification["document_source_defects"].append(
                    {
                        "storage_key": key,
                        "reason": "checksum_mismatch" if exists else "missing_object",
                    }
                )
            else:
                verification["document_mismatches"].append(key)
    defects = {defect["storage_key"] for defect in verification["document_source_defects"]}
    missing_objects = sorted(
        defect["storage_key"]
        for defect in verification["document_source_defects"]
        if defect["reason"] == "missing_object"
    )
    checksum_mismatches = sorted(
        defect["storage_key"]
        for defect in verification["document_source_defects"]
        if defect["reason"] == "checksum_mismatch"
    )
    unverified_at_backup = sorted(set(verification["documents_missing_at_backup"]) - defects)
    # Consistency, restore integrity and document completeness are separate verdicts. Only a backup
    # whose writers were stopped can be called consistent, and any missing or checksum-invalid
    # referenced document - including one that predates the backup - prevents a complete recovery.
    complete = (
        verification["documents_checked"] == len(restored_documents)
        and verification["documents_matched"] == len(restored_documents)
        and not verification["document_source_defects"]
        and not verification["document_mismatches"]
        and not unverified_at_backup
    )
    verification["backup_consistency"] = {
        **consistency,
        "verified": quiesced,
        "reason": (
            None
            if quiesced
            else "the backup was not taken inside a quiesced writer window; its database, archive "
            "and manifest are not proven to describe one point in time"
        ),
    }
    verification["restore_integrity"] = {
        "verified": (
            verification["checksums"]["database"] == "match"
            and not verification["manifest_file_mismatches"]
            and not verification["database_manifest_mismatch"]
        ),
        "database_checksum": verification["checksums"]["database"],
        "archive_file_mismatches": verification["manifest_file_mismatches"],
        "database_manifest_mismatch": verification["database_manifest_mismatch"],
    }
    verification["document_completeness"] = {
        "verified": complete,
        "documents_in_database": verification["documents_in_database"],
        "documents_checked": verification["documents_checked"],
        "documents_matched": verification["documents_matched"],
        "missing_objects": missing_objects,
        "checksum_mismatches": checksum_mismatches,
        "document_mismatches": verification["document_mismatches"],
        # Pre-existing source defects are reported apart from the restore result, and they still
        # prevent a complete-recovery claim.
        "pre_existing_source_defects": verification["document_source_defects"],
        "unverified_defects_at_backup": unverified_at_backup,
        "reason": (
            None
            if complete
            else "one or more referenced document objects are missing, have an invalid checksum "
            "or were already defective when the backup was taken"
        ),
    }
    verification["ok"] = bool(
        verification["backup_consistency"]["verified"]
        and verification["restore_integrity"]["verified"]
        and verification["document_completeness"]["verified"]
        and counts.get("organization", 0) >= 1
    )
    # Kept as an explicit, non-ambiguous statement for reports and automated gates.
    verification["recovery_complete"] = verification["ok"]
    report = REPORT_PATH
    report.write_text(json.dumps(verification, indent=2, sort_keys=True) + "\n")
    print(json.dumps(verification, indent=2, sort_keys=True))
    return verification


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup-dir", required=True)
    parser.add_argument("--target-db", default="tradeflow_restore_check")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    backup_dir = Path(args.backup_dir)
    manifest = json.loads((backup_dir / "manifest.json").read_text())
    database_file = backup_dir / manifest["artifacts"]["database"]["file"]
    if _sha256(database_file) != manifest["artifacts"]["database"]["sha256"]:
        print("dump checksum mismatch", file=sys.stderr)
        return 1
    subprocess.run(
        ["docker", "compose", "cp", str(database_file), "db:/tmp/restore.dump"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    try:
        verification = restore(backup_dir, target_db=args.target_db, force=args.force)
    except subprocess.CalledProcessError as exc:
        print(f"restore failed: {exc}", file=sys.stderr)
        return 1
    return 0 if verification["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
