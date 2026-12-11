"""A stand-in `agy.exe` for `AgyCliClient` tests: no network, no login.

Run as `python fake_agy_cli.py <mode> <dump.json> [real CLI args...]` (the test passes the first two
through `Settings.agy_cli_prefix_args`). For a print call (`-p`) it records argv, cwd, the
environment, the files of the cwd and the contents of prompt.txt / the schema file into
`dump.json`, then behaves by `mode`:

- `success`        the real envelope of tests/fixtures/agy/success.txt, with
                   `structured_output` = `{"ok": true, "echo": <last 20 chars of prompt.txt>}`
- `noisy`          the same, preceded by log lines (as agy prints them around an error)
- `text_only`      exit 0, the answer as plain JSON text, no envelope
- `print_timeout`  the real output of tests/fixtures/agy/print-timeout.txt, exit 3
- `bad_model`      the real output of tests/fixtures/agy/bad-model.txt, exit 1
- `limit`          an AGY_ERROR line "RESOURCE_EXHAUSTED ... reset after 5m" + an ERROR envelope
- `login`          an AGY_ERROR line "UNAUTHENTICATED" + an ERROR envelope
- `crash`          exit 3, no stdout, stderr carrying a fake secret
- `no_answer`      a SUCCESS envelope with an empty response and no structured output
- `hang`           spawn a sleeping grandchild (pid in `<dump>.child`), then sleep

`--version` prints the tested version (2.0.1 in mode `newer`); `login --status` exits 0 unless the
mode is `logged_out`.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "agy"


def _envelope_line(text: str) -> dict[str, object]:
    for line in text.splitlines():
        if line.startswith("{"):
            data: dict[str, object] = json.loads(line)
            return data
    raise ValueError("no envelope")


def _error(status: str, message: str, *, reason: str = "") -> str:
    short = {"short_error": message, "status": status, "retryable": False, "reason": reason}
    envelope = {"conversation_id": "c", "status": "ERROR", "response": "", "error": message}
    return f"error: {message}\nAGY_ERROR: {json.dumps(short)}\n{json.dumps(envelope)}\n"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    mode, dump = sys.argv[1], Path(sys.argv[2])
    args = sys.argv[3:]
    if args[:1] == ["--version"]:
        print("2.0.1" if mode == "newer" else "1.5.28")
        return 0
    if args[:2] == ["login", "--status"]:
        if mode == "logged_out":
            print("Not signed in.")
            return 1
        print("Signed in as someone@example.com (Google OAuth).")
        return 0
    cwd = Path.cwd()
    prompt_file = cwd / "prompt.txt"
    schema_arg = args[args.index("--json-schema") + 1] if "--json-schema" in args else None
    prompt = prompt_file.read_text(encoding="utf-8") if prompt_file.is_file() else ""
    dump.write_text(
        json.dumps(
            {
                "argv": args,
                "cwd": str(cwd),
                "env": dict(os.environ),
                "files": sorted(p.name for p in cwd.iterdir()),
                "prompt": prompt,
                "schema": json.loads(Path(schema_arg).read_text(encoding="utf-8"))
                if schema_arg and Path(schema_arg).is_file()
                else None,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    answer = {"ok": True, "echo": prompt[-20:]}
    if mode in ("success", "noisy"):
        envelope = _envelope_line((FIXTURES / "success.txt").read_text(encoding="utf-8"))
        envelope["structured_output"] = answer
        envelope["response"] = json.dumps(answer, ensure_ascii=False) + "\n"
        if mode == "noisy":
            sys.stdout.write("[agy] starting\nwarning: something harmless\n")
        sys.stdout.write(json.dumps(envelope, ensure_ascii=False) + "\n")
        return 0
    if mode == "text_only":
        sys.stdout.write(json.dumps(answer, ensure_ascii=False))
        return 0
    if mode == "print_timeout":
        sys.stdout.write((FIXTURES / "print-timeout.txt").read_text(encoding="utf-8"))
        return 3
    if mode == "bad_model":
        sys.stdout.write((FIXTURES / "bad-model.txt").read_text(encoding="utf-8"))
        return 1
    if mode == "limit":
        sys.stdout.write(
            _error(
                "RESOURCE_EXHAUSTED",
                "You have exhausted your capacity on this model. Your quota will reset after 5m.",
            )
        )
        return 1
    if mode == "login":
        sys.stdout.write(
            _error("UNAUTHENTICATED", "request had invalid authentication credentials")
        )
        return 1
    if mode == "crash":
        sys.stderr.write("fatal: upstream said api_key=AIzaDUMMY_DUMMY123456 nope\n")
        return 3
    if mode == "no_answer":
        envelope = _envelope_line((FIXTURES / "success.txt").read_text(encoding="utf-8"))
        envelope.pop("structured_output", None)
        envelope["response"] = ""
        sys.stdout.write(json.dumps(envelope) + "\n")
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
