"""Rotate connector credential encryption keys without exposing secret material.

The current key comes from ``TRADEFLOW_INTEGRATION_SECRET_KEY``; the replacement comes from
``TRADEFLOW_INTEGRATION_SECRET_KEY_NEW``. Both are validated locally and only key identifiers
are printed. Run with ``--apply`` to persist the rotation.
"""

import argparse
import base64
import json
import os
import sys
from pathlib import Path

from sqlalchemy.orm import Session

from backend.app.core.database import get_engine
from backend.app.integrations.secrets import key_fingerprint, reencrypt_all


def _decode(name: str) -> bytes:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is required")
    try:
        key = base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise SystemExit(f"{name} must be valid base64") from exc
    if len(key) != 32:
        raise SystemExit(f"{name} must decode to exactly 32 bytes")
    return key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="persist the re-encrypted secrets")
    parser.add_argument("--report", default="reports/phase9-key-rotation.json")
    args = parser.parse_args(argv)
    if os.environ.get("TRADEFLOW_ENVIRONMENT") == "production" and not args.apply:
        print("production rotation requires --apply; dry run is unavailable", file=sys.stderr)
        return 2
    old_key = _decode("TRADEFLOW_INTEGRATION_SECRET_KEY")
    new_key = _decode("TRADEFLOW_INTEGRATION_SECRET_KEY_NEW")
    if key_fingerprint(old_key) == key_fingerprint(new_key):
        raise SystemExit("replacement key must differ from the active key")
    summary: dict[str, object] = {
        "mode": "apply" if args.apply else "dry_run",
        "environment": os.environ.get("TRADEFLOW_ENVIRONMENT", "development"),
        "from_key": key_fingerprint(old_key),
        "to_key": key_fingerprint(new_key),
    }
    if args.apply:
        with Session(get_engine()) as db:
            summary |= reencrypt_all(db, old_key=old_key, new_key=new_key)
            db.commit()
    else:
        with Session(get_engine()) as db:
            from backend.app.models import IntegrationSecret

            summary |= {"total": db.query(IntegrationSecret).count()}
    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
