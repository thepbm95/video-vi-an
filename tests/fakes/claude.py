"""Scripted `ClaudeClient` for planner/service tests: no subprocess, no network.

Each queued item answers one `complete_json` call, in order:
- a `dict`/`list` -> returned as already-parsed structured output (`data`), text = its JSON;
- a `str`         -> raw model text; `data` is its JSON parse, or None when it is not JSON;
- an exception    -> raised (transport errors such as `ClaudeUsageLimitError`);
- a callable      -> called with the `ClaudeRequest`; its return value is handled as above.
A call with nothing queued fails the test.
"""

import json
from collections.abc import Callable
from typing import Any

from vian_studio.planning.claude_client import ClaudeRequest, ClaudeResult
from vian_studio.planning.prompts import read_data_block

Response = Any
Responder = Callable[[ClaudeRequest], Response]


class FakeClaudeClient:
    provider = "fake"

    def __init__(self, *responses: Response, model: str = "fake-claude-1") -> None:
        self.model = model
        self._queue: list[Response] = list(responses)
        self.requests: list[ClaudeRequest] = []

    def queue(self, *responses: Response) -> None:
        self._queue.extend(responses)

    @property
    def remaining(self) -> int:
        return len(self._queue)

    def complete_json(self, request: ClaudeRequest) -> ClaudeResult:
        self.requests.append(request)
        if not self._queue:
            raise AssertionError(
                f"unexpected Claude call #{len(self.requests)} ({request.purpose})"
            )
        item = self._queue.pop(0)
        if callable(item) and not isinstance(item, type):
            item = item(request)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, str):
            text = item
            try:
                data: Any = json.loads(item)
            except ValueError:
                data = None
        else:
            data = item
            text = json.dumps(item, ensure_ascii=False)
        return ClaudeResult(
            data=data,
            text=text,
            model=request.model or self.model,
            provider=self.provider,
            usage={"input_tokens": len(request.prompt) // 4, "output_tokens": len(text) // 4},
            cost_usd=0.0,
            latency_ms=1,
            num_turns=1,
        )


def block(request: ClaudeRequest, name: str) -> Any:
    """The JSON payload of data block `name` in the request prompt."""
    return read_data_block(request.prompt, name)
