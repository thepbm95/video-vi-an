"""A stand-in `claude` executable for `ClaudeCliClient` tests: no network, no login.

Run as `python fake_claude_cli.py <mode> <dump.json> [real CLI flags...]` (the test passes the
first two through `Settings.claude_cli_prefix_args`). It records argv, cwd, the environment
and stdin into `dump.json`, then behaves according to `mode`:

- `success`         envelope from tests/fixtures/claude/cli_success_envelope.json, with
                    `structured_output` = the `--json-schema` echo check `{"ok": true}`
- `text_json`       success envelope without `structured_output`; JSON only in `result`
- `not_logged_in`   the real "Not logged in" envelope, exit 1
- `usage_limit`     a usage-limit envelope, exit 1
- `crash`           exit 3, no stdout, stderr carrying a fake secret
- `garbage`         exit 0 with non-JSON stdout
- `hang`            spawn a sleeping grandchild (pid written to `<dump>.child`), then sleep
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "claude"


def _envelope(name: str) -> dict[str, object]:
    data: dict[str, object] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


def main() -> int:
    mode, dump = sys.argv[1], Path(sys.argv[2])
    flags = sys.argv[3:]
    stdin = sys.stdin.buffer.read().decode("utf-8")
    images: dict[str, list[int]] = {}
    for entry in sorted(Path.cwd().iterdir()):
        if entry.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            from PIL import Image

            with Image.open(entry) as image:
                images[str(entry)] = list(image.size)
    dump.write_text(
        json.dumps(
            {
                "argv": flags,
                "cwd": os.getcwd(),
                "env": dict(os.environ),
                "stdin": stdin,
                "images": images,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    out = sys.stdout
    if mode == "success":
        envelope = _envelope("cli_success_envelope.json")
        envelope["structured_output"] = {"ok": True, "echo": stdin[-20:]}
        envelope["result"] = json.dumps(envelope["structured_output"], ensure_ascii=False)
        out.write(json.dumps(envelope, ensure_ascii=False))
        return 0
    if mode == "text_json":
        envelope = _envelope("cli_success_envelope.json")
        envelope.pop("structured_output", None)
        envelope["result"] = '```json\n{"ok": true}\n```'
        out.write(json.dumps(envelope))
        return 0
    if mode == "not_logged_in":
        out.write(json.dumps(_envelope("cli_not_logged_in_envelope.json")))
        return 1
    if mode == "usage_limit":
        out.write(json.dumps(_envelope("cli_usage_limit_envelope.json")))
        return 1
    if mode == "crash":
        sys.stderr.write("fatal: upstream said api_key=sk-ant-DUMMY_DUMMY_123 nope\n")
        return 3
    if mode == "garbage":
        out.write("this is not json")
        return 0
    if mode == "hang":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        dump.with_suffix(".child").write_text(str(child.pid), encoding="utf-8")
        time.sleep(120)
        return 0
    sys.stderr.write(f"unknown fake mode {mode}\n")
    return 64


if __name__ == "__main__":
    raise SystemExit(main())
