"""Generate `apps/web/openapi.json`, the contract the frontend is built against.

    uv run python -m vian_studio.api.openapi           # rewrite the snapshot
    uv run python -m vian_studio.api.openapi --check   # exit 1 when it is stale

The document comes from `create_app()` with fixed, non-secret settings (local mode, no
environment), is serialized with sorted keys and a trailing newline, and so is byte-for-byte
reproducible. `tests/integration/api/test_openapi.py` fails when the committed file drifts.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from vian_studio.config import Settings
from vian_studio.main import create_app

SNAPSHOT_PATH = Path(__file__).resolve().parents[5] / "apps" / "web" / "openapi.json"


def build_openapi() -> dict[str, Any]:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    schema: dict[str, Any] = create_app(settings).openapi()
    return schema


def render_openapi_json() -> str:
    return json.dumps(build_openapi(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vian_studio.api.openapi")
    parser.add_argument("--check", action="store_true", help="fail if the snapshot is stale")
    args = parser.parse_args(argv)
    text = render_openapi_json()
    if args.check:
        current = SNAPSHOT_PATH.read_text(encoding="utf-8") if SNAPSHOT_PATH.exists() else ""
        if json.loads(current or "null") != json.loads(text):
            print(f"{SNAPSHOT_PATH} is stale; regenerate it", file=sys.stderr)
            return 1
        return 0
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SNAPSHOT_PATH.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print(f"wrote {SNAPSHOT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
