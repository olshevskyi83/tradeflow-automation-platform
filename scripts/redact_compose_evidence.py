"""Redact secret values from rendered Compose configuration evidence."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = [
    ROOT / "evidence/phase-09/dev-compose-config.yaml",
    ROOT / "evidence/phase-09/prod-compose-config.yaml",
    ROOT / "evidence/phase-10/dev-compose-config.yaml",
    ROOT / "evidence/phase-10/prod-compose-config.yaml",
]
PATTERN = re.compile(
    r"(?P<key>[A-Z_0-9]*(?:PASSWORD|SECRET_KEY|TOKEN|PASSWORD_NEW)[A-Z_0-9]*):\s*\S+"
)


def main() -> int:
    for path in TARGETS:
        if not path.exists():
            continue
        text = path.read_text()
        redacted, count = PATTERN.subn(r"\g<key>: \"[REDACTED]\"", text)
        path.write_text(redacted)
        print(f"{path.relative_to(ROOT)}: {count} value(s) redacted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
