"""A stand-in `codex.exe` for `CodexCliClient` tests: no network, no login.

Run as `python fake_codex_cli.py <mode> <dump.json> [real CLI args...]` (the test passes the first
two through `Settings.codex_cli_prefix_args`). For `exec` it records argv, cwd, the environment,
stdin and the contents of the schema / instructions files into `dump.json`, then behaves by `mode`:

- `success`       the real JSONL of tests/fixtures/codex/success.jsonl; the answer is also written
                  to the `-o` file: `{"ok": true, "echo": <last 20 chars of stdin>}`
- `events_only`   answer only in the JSONL (no `-o` content)
- `not_json`      the answer is plain prose
- `limit_in`      "You've hit your usage limit ... Try again in 5 minutes." (a turn.failed), exit 1
- `limit_at`      the same with "try again at 11:59 PM." (a clock time)
- `login`         "ChatGPT OAuth login required", exit 1
- `bad_model`     the real JSONL of tests/fixtures/codex/bad-model.jsonl, exit 1
- `crash`         exit 3, no stdout, stderr carrying a fake secret
- `no_answer`     exit 0, a turn without any agent message
- `hang`          spawn a sleeping grandchild (pid in `<dump>.child`), then sleep

`--version` prints the tested version (0.200.1 in mode `newer`); `login status` exits 0 unless
the mode is `logged_out`.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "codex"


def _events(*events: dict[str, object]) -> str:
    return "".join(json.dumps(event) + "\n" for event in events)


def _failed(message: str) -> str:
    return _events(
        {"type": "thread.started", "thread_id": "t"},
        {"type": "turn.started"},
        {"type": "error", "message": message},
        {"type": "turn.failed", "error": {"message": message}},
    )


def _flag(args: list[str], name: str) -> str | None:
    return args[args.index(name) + 1] if name in args else None


def main() -> int:
    mode, dump = sys.argv[1], Path(sys.argv[2])
    args = sys.argv[3:]
    if args[:1] == ["--version"]:
        print("codex-cli 0.200.1" if mode == "newer" else "codex-cli 0.171.0-alpha.13.2")
        return 0
    if args[:2] == ["login", "status"]:
        if mode == "logged_out":
            print("Not logged in")
            return 1
        print("Logged in using ChatGPT")
        return 0
    stdin = sys.stdin.buffer.read().decode("utf-8")
    schema_file = _flag(args, "--output-schema")
    instructions = None
    for index, arg in enumerate(args):
        if arg == "-c" and args[index + 1].startswith("model_instructions_file="):
            path = args[index + 1].split("=", 1)[1].strip("'")
            instructions = Path(path).read_text(encoding="utf-8")
    dump.write_text(
        json.dumps(
            {
                "argv": args,
                "cwd": os.getcwd(),
                "env": dict(os.environ),
                "stdin": stdin,
                "schema": json.loads(Path(schema_file).read_text(encoding="utf-8"))
                if schema_file
                else None,
                "instructions": instructions,
                "images": sorted(p.name for p in Path.cwd().glob("keyframe_*.jpg")),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    out_file = _flag(args, "-o")
    answer = json.dumps({"ok": True, "echo": stdin[-20:]}, ensure_ascii=False)
    if mode == "success":
        if out_file:
            Path(out_file).write_text(answer, encoding="utf-8")
        sys.stdout.write(
            (FIXTURES / "success.jsonl")
            .read_text(encoding="utf-8")
            .replace(json.dumps('{"a":"xin chao","b":7}'), json.dumps(answer))
        )
        return 0
    if mode == "events_only":
        sys.stdout.write(
            _events(
                {"type": "turn.started"},
                {"type": "item.completed", "item": {"type": "agent_message", "text": answer}},
                {"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 6}},
            )
        )
        return 0
    if mode == "not_json":
        if out_file:
            Path(out_file).write_text("Xin chào, đây không phải JSON.", encoding="utf-8")
        return 0
    if mode == "limit_in":
        sys.stdout.write(
            _failed(
                "You've hit your usage limit. Upgrade to Plus to continue using Codex "
                "(https://chatgpt.com/explore/plus), or try again in 5 minutes."
            )
        )
        return 1
    if mode == "limit_at":
        sys.stdout.write(
            _failed("You've hit your usage limit. Upgrade to Plus, or try again at 11:59 PM.")
        )
        return 1
    if mode == "login":
        sys.stdout.write(_failed("ChatGPT OAuth login required"))
        return 1
    if mode == "bad_model":
        sys.stdout.write((FIXTURES / "bad-model.jsonl").read_text(encoding="utf-8"))
        return 1
    if mode == "crash":
        sys.stderr.write("fatal: upstream said api_key=sk-DUMMY_DUMMY123456 nope\n")
        return 3
    if mode == "no_answer":
        sys.stdout.write(_events({"type": "turn.started"}, {"type": "turn.completed", "usage": {}}))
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
