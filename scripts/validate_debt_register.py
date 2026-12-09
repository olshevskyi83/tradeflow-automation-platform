"""Validate the technical debt register JSON and its Markdown mirror."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JSON_PATH = ROOT / "docs/specifications/TECHNICAL_DEBT_REGISTER.json"
MD_PATH = ROOT / "docs/specifications/TECHNICAL_DEBT_REGISTER.md"

REQUIRED_KEYS = {
    "id",
    "title",
    "description",
    "originating_phase",
    "affected_components",
    "risk",
    "priority",
    "target_phase",
    "status",
    "acceptance_criteria",
    "verification_evidence",
    "resolution_commit",
}


def main() -> None:
    data = json.loads(JSON_PATH.read_text())
    entries = data["entries"]
    assert len(entries) >= 11, len(entries)
    seen: set[str] = set()
    markdown = MD_PATH.read_text()
    for entry in entries:
        missing = REQUIRED_KEYS - set(entry)
        assert not missing, (entry.get("id"), sorted(missing))
        assert entry["id"] not in seen, entry["id"]
        seen.add(entry["id"])
        assert entry["id"] in markdown, f"{entry['id']} missing from Markdown register"
        assert entry["priority"] in data["priorities"], entry["id"]
        assert entry["status"] in data["statuses"], entry["id"]
        assert entry["affected_components"], entry["id"]
        assert entry["acceptance_criteria"], entry["id"]
        if entry["status"] == "resolved":
            assert entry["resolution_commit"], f"{entry['id']} resolved without a commit reference"
        else:
            assert entry["resolution_commit"] is None, entry["id"]
        assert entry["verification_evidence"], entry["id"]
    high_open = [
        entry["id"]
        for entry in entries
        if entry["priority"] == "high" and entry["status"] not in {"resolved", "release_limitation"}
    ]
    print(f"PASS {len(entries)} technical debt entries validated; open high-priority: {high_open}")


if __name__ == "__main__":
    main()
