"""Phase 16 reliability tests: interrupted backup recovery and restore verdict separation."""

import json
import subprocess
import tarfile
from hashlib import sha256
from pathlib import Path

import pytest

from scripts import backup_stack, restore_stack


def _fake_compose(
    monkeypatch: pytest.MonkeyPatch,
    *,
    available: set[str],
    running: set[str],
    fail_on_stop: str | None = None,
) -> list[tuple[str, ...]]:
    calls: list[tuple[str, ...]] = []

    def service_names(*arguments: str) -> set[str]:
        return set(available) if arguments[0] == "config" else set(running)

    def compose(*arguments: str, capture: bool = True) -> bytes:
        calls.append(arguments)
        if fail_on_stop is not None and arguments[:2] == ("stop", fail_on_stop):
            raise subprocess.CalledProcessError(1, ["docker", "compose", *arguments])
        return b""

    monkeypatch.setattr(backup_stack, "_service_names", service_names)
    monkeypatch.setattr(backup_stack, "_compose", compose)
    return calls


def _fake_policies(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Record restart-policy updates so the host-restart marker can be asserted."""
    updates: list[tuple[str, str]] = []

    def restart_policy(service: str) -> dict | None:
        return {"container_id": f"id-{service}", "original": "unless-stopped"}

    def set_restart_policy(container_id: str, policy: str) -> None:
        updates.append((container_id, policy))

    monkeypatch.setattr(backup_stack, "_restart_policy", restart_policy)
    monkeypatch.setattr(backup_stack, "_set_restart_policy", set_restart_policy)
    return updates


def test_interrupted_window_is_journalled_and_recovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A backup killed after stopping writers leaves a journal that restarts those writers."""
    state_path = tmp_path / "window.json"
    calls = _fake_compose(
        monkeypatch,
        available={"db", "backend", "web", "worker"},
        running={"db", "backend", "worker"},
    )
    policy_updates = _fake_policies(monkeypatch)
    window = backup_stack._quiesced_writers(True, state_path=state_path, backup_id="window-1")
    window.__enter__()
    journal = json.loads(state_path.read_text())
    assert journal["status"] == "stopped"
    assert journal["services_running_before"] == ["backend", "worker"]
    assert journal["services_stopped"] == ["backend", "worker"]
    # Docker itself would bring the writers back after a host restart inside the window.
    assert policy_updates == [
        ("id-backend", "always"),
        ("id-worker", "always"),
    ]
    assert journal["container_restart_policies"]["backend"]["original"] == "unless-stopped"
    # "web" was running but is not a database or storage writer, so it is never touched.
    assert [call for call in calls if call[0] == "stop"] == [
        ("stop", "backend"),
        ("stop", "worker"),
    ]

    # SIGKILL: __exit__ never runs, so only the journal can recover the writers.
    outcome = backup_stack.recover_interrupted_backup(state_path)
    assert outcome["status"] == "recovered"
    assert outcome["window_status"] == "stopped"
    assert outcome["backup_id"] == "window-1"
    assert outcome["restarted_services"] == ["backend", "worker"]
    assert calls[-1] == ("start", "backend", "worker")
    # The temporary host-restart policies are reverted once the writers are back.
    assert outcome["restored_restart_policies"] == ["backend", "worker"]
    assert policy_updates[-2:] == [
        ("id-backend", "unless-stopped"),
        ("id-worker", "unless-stopped"),
    ]
    assert json.loads(state_path.read_text())["status"] == "recovered"

    assert backup_stack.recover_interrupted_backup(state_path)["status"] == "no_interrupted_backup"


def test_partial_stop_failure_restarts_the_stopped_writers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop that fails part way through must not leave the already stopped writers down."""
    state_path = tmp_path / "window.json"
    calls = _fake_compose(
        monkeypatch,
        available={"backend", "worker"},
        running={"backend", "worker"},
        fail_on_stop="worker",
    )
    _fake_policies(monkeypatch)
    window = backup_stack._quiesced_writers(True, state_path=state_path, backup_id="window-2")
    with pytest.raises(subprocess.CalledProcessError):
        window.__enter__()
    assert ("start", "backend", "worker") in calls
    journal = json.loads(state_path.read_text())
    assert journal["status"] == "failed"
    assert journal["services_stopped"] == ["backend"]
    assert journal["stop_failure"] is True
    assert backup_stack.recover_interrupted_backup(state_path)["status"] == "no_interrupted_backup"


def test_kill_between_stop_and_journal_update_recovers_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The before-state journal covers a stop that finished just before SIGKILL."""
    state_path = tmp_path / "window.json"
    state_path.write_text(
        json.dumps(
            {
                "backup_id": "window-gap",
                "status": "preparing",
                "services_running_before": ["backend"],
                "services_stopped": [],
                "intentionally_stopped_services": ["worker"],
            }
        )
    )
    calls = _fake_compose(monkeypatch, available={"backend", "worker", "web"}, running=set())
    outcome = backup_stack.recover_interrupted_backup(state_path)
    assert outcome["restarted_services"] == ["backend"]
    assert calls == [("start", "backend")]


def test_recovery_preserves_unrelated_and_intentionally_stopped_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovery starts only writers the backup stopped; unrelated ones stay down."""
    state_path = tmp_path / "window.json"
    state_path.write_text(
        json.dumps(
            {
                "backup_id": "window-3",
                "status": "stopped",
                "services_running_before": ["backend"],
                "services_stopped": ["backend", "web", "smtp-sink", "worker", "removed-worker"],
                "intentionally_stopped_services": ["operations-worker"],
            }
        )
    )
    calls = _fake_compose(
        monkeypatch,
        available={"db", "backend", "web", "smtp-sink", "worker", "operations-worker"},
        running=set(),
    )
    outcome = backup_stack.recover_interrupted_backup(state_path)
    assert outcome["restarted_services"] == ["backend", "worker"]
    assert calls == [("start", "backend", "worker")]


def test_retention_selects_backup_sets_by_manifest_not_prefix(tmp_path: Path) -> None:
    """Retention keeps complete manifest-bearing sets by age, whatever they are named."""
    root = tmp_path / "backups"
    root.mkdir()

    def make_set(name: str, taken_at: str, *, complete: bool = True) -> Path:
        directory = root / name
        directory.mkdir()
        (directory / "database.dump").write_bytes(b"dump")
        if complete:
            (directory / "storage.tar.gz").write_bytes(b"archive")
        (directory / "manifest.json").write_text(
            json.dumps(
                {
                    "taken_at": taken_at,
                    "artifacts": {
                        "database": {"file": "database.dump"},
                        "storage": {"file": "storage.tar.gz"},
                    },
                }
            )
        )
        return directory

    newest = make_set("audit-remediation-20261209T200000Z", "2026-12-09T20:00:00+00:00")
    middle = make_set("phase9-20261208T200000Z", "2026-12-08T20:00:00+00:00")
    oldest = make_set("zz-custom-name", "2026-12-07T20:00:00+00:00")
    incomplete = make_set("phase9-20261210T200000Z", "2026-12-10T20:00:00+00:00", complete=False)
    unrelated = root / "operator-notes"
    unrelated.mkdir()
    (unrelated / "notes.txt").write_text("keep me")
    assert [path for _taken, path in backup_stack._backup_sets(root)] == [newest, middle, oldest]

    removed = backup_stack._prune(1, root=root)
    assert removed == [str(middle), str(oldest)]
    assert newest.is_dir()
    assert not oldest.exists()
    assert incomplete.is_dir()
    assert (unrelated / "notes.txt").is_file()


def _digest(payload: bytes) -> str:
    return sha256(payload).hexdigest()


def _backup_set(
    tmp_path: Path,
    *,
    rows: list[dict[str, str]],
    objects: dict[str, bytes],
    method: str = "quiesced-writers",
    missing_files: list[str] | None = None,
    corrupt_archive_digest: bool = False,
) -> Path:
    """Build a backup directory with a real dump, tar.gz archive and manifest."""
    backup_dir = tmp_path / "backup-set"
    backup_dir.mkdir()
    dump = b"custom-format-dump"
    (backup_dir / "database.dump").write_bytes(dump)
    staged = tmp_path / "stage"
    for key, payload in objects.items():
        target = staged / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    with tarfile.open(backup_dir / "storage.tar.gz", "w:gz") as archive:
        for key in objects:
            archive.add(staged / key, arcname=f"var/lib/tradeflow/documents/{key}")
    storage_files = []
    for key, payload in objects.items():
        digest = "0" * 64 if corrupt_archive_digest else _digest(payload)
        storage_files.append({"path": f"{restore_stack.DOCUMENT_ROOT}/{key}", "sha256": digest})
    manifest = {
        "taken_at": "2026-12-08T20:00:00+00:00",
        "consistency": {"method": method},
        "artifacts": {
            "database": {"file": "database.dump", "sha256": _digest(dump)},
            "storage": {"file": "storage.tar.gz"},
        },
        "documents": rows,
        "storage_files": storage_files,
        "documents_missing_files": list(missing_files or []),
    }
    (backup_dir / "manifest.json").write_text(json.dumps(manifest))
    return backup_dir


def _restore(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backup_dir: Path,
    rows: list[dict[str, str]],
) -> dict:
    def fake_db(command: list[str]) -> bytes:
        statement = " ".join(command)
        if "json_agg" in statement and "from document" in statement:
            return json.dumps(rows).encode()
        if "count(*) from organization" in statement:
            return b"1"
        if "count(*)" in statement:
            return b"3"
        return b""

    report = tmp_path / "restore-report.json"
    monkeypatch.setattr(restore_stack, "_db", fake_db)
    monkeypatch.setattr(restore_stack, "REPORT_PATH", report)
    verification = restore_stack.restore(
        backup_dir, target_db="tradeflow_restore_check", force=False
    )
    assert json.loads(report.read_text())["recovery_complete"] == verification["recovery_complete"]
    return verification


def test_complete_restore_reports_three_verified_verdicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"document-body"
    rows = [{"storage_key": "org-1/a.pdf", "sha256": _digest(payload)}]
    backup = _backup_set(tmp_path, rows=rows, objects={"org-1/a.pdf": payload})
    result = _restore(tmp_path, monkeypatch, backup, rows)
    assert result["backup_consistency"]["verified"] is True
    assert result["restore_integrity"]["verified"] is True
    assert result["document_completeness"]["verified"] is True
    assert result["documents_matched"] == 1
    assert result["ok"] is True
    assert result["recovery_complete"] is True


def test_missing_referenced_object_prevents_a_complete_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-existing missing document is reported separately but still blocks a clean verdict."""
    rows = [{"storage_key": "org-1/missing.pdf", "sha256": _digest(b"gone")}]
    backup = _backup_set(tmp_path, rows=rows, objects={}, missing_files=["org-1/missing.pdf"])
    result = _restore(tmp_path, monkeypatch, backup, rows)
    assert result["restore_integrity"]["verified"] is True
    assert result["document_completeness"]["verified"] is False
    assert result["document_completeness"]["missing_objects"] == ["org-1/missing.pdf"]
    assert result["document_completeness"]["pre_existing_source_defects"] == [
        {"storage_key": "org-1/missing.pdf", "reason": "missing_object"}
    ]
    assert result["ok"] is False
    assert result["recovery_complete"] is False


def test_unquiesced_backup_cannot_be_called_consistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing object without a quiesced window is an unexcused gap, not a clean restore."""
    rows = [{"storage_key": "org-1/lost.pdf", "sha256": _digest(b"body")}]
    backup = _backup_set(tmp_path, rows=rows, objects={}, method="unquiesced")
    result = _restore(tmp_path, monkeypatch, backup, rows)
    assert result["backup_consistency"]["verified"] is False
    assert "quiesced" in result["backup_consistency"]["reason"]
    assert result["restore_integrity"]["verified"] is True
    assert result["document_completeness"]["verified"] is False
    assert result["document_completeness"]["pre_existing_source_defects"] == []
    assert result["document_mismatches"] == ["org-1/lost.pdf"]
    assert result["ok"] is False


def test_invalid_document_checksum_prevents_a_complete_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archived = b"archived-body"
    rows = [{"storage_key": "org-1/b.pdf", "sha256": _digest(b"recorded-body")}]
    backup = _backup_set(tmp_path, rows=rows, objects={"org-1/b.pdf": archived})
    result = _restore(tmp_path, monkeypatch, backup, rows)
    assert result["document_completeness"]["verified"] is False
    assert result["document_completeness"]["checksum_mismatches"] == ["org-1/b.pdf"]
    assert result["documents_matched"] == 0
    assert result["ok"] is False


def test_corrupted_archive_fails_restore_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"document-body"
    rows = [{"storage_key": "org-1/c.pdf", "sha256": _digest(payload)}]
    backup = _backup_set(
        tmp_path,
        rows=rows,
        objects={"org-1/c.pdf": payload},
        corrupt_archive_digest=True,
    )
    result = _restore(tmp_path, monkeypatch, backup, rows)
    assert result["restore_integrity"]["verified"] is False
    assert result["manifest_file_mismatches"] == [f"{restore_stack.DOCUMENT_ROOT}/org-1/c.pdf"]
    assert result["ok"] is False
