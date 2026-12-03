"""A local Anthropic Messages endpoint for the real Claude Code binary: scripted, networkless.

It answers each request with the blocks ``script(request, turn)`` gives, where ``turn`` counts the
assistant messages the request carries, so a thread's turns go on across a resume; the
usage of each answer is a known function of that count (``usage``, unless the server is given
another), and ``usages`` keeps every one sent, the truth a session's usage is held to. A script
that gives an HTTP status in place of blocks has the request refused with it, as a provider's
momentary refusal is.
"""

from __future__ import annotations

import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from durin import _json as json

Block = dict[str, Any]
Script = Callable[[Mapping[str, Any], int], Sequence[Block] | int]


def outside_dev(tmp_path: Path) -> Iterator[Path]:
    """A test's folder that Claude Code's sandbox can see. The sandbox mounts a `/dev` of its own,
    so a lab's folder under `/dev/shm`, where `scripts/check.py` keeps pytest's temporary files, is
    hidden from it and read-only; a lab never lives there. Such a test's folder is made in `/tmp`
    instead, and removed after the test."""
    if not tmp_path.is_relative_to("/dev"):
        yield tmp_path
        return
    with tempfile.TemporaryDirectory(prefix="claude-code-", dir="/tmp") as folder:
        yield Path(folder)


def text(words: str) -> Block:
    return {"type": "text", "text": words}


def thinking(summary: str) -> Block:
    return {"type": "thinking", "thinking": summary, "signature": "scripted"}


def tool(name: str, arguments: Mapping[str, Any]) -> Block:
    return {
        "type": "tool_use",
        "id": f"toolu_{uuid.uuid4().hex}",
        "name": name,
        "input": dict(arguments),
    }


def usage(turn: int) -> dict[str, int]:
    """What the answer at ``turn`` says it used: each count different, so a sum is a check."""
    return {
        "input_tokens": 3 + turn,
        "cache_creation_input_tokens": 1_000 + 100 * turn,
        "cache_read_input_tokens": 2_000 * turn,
        "output_tokens": 50 + turn,
    }


def _sse(message: Mapping[str, Any]) -> bytes:
    events: list[tuple[str, Mapping[str, Any]]] = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    **message,
                    "content": [],
                    "stop_reason": None,
                    "usage": {**message["usage"], "output_tokens": 1},
                },
            },
        )
    ]
    for index, block in enumerate(message["content"]):
        kind = block["type"]
        if kind == "thinking":
            start = {"type": "thinking", "thinking": ""}
            deltas = [
                {"type": "thinking_delta", "thinking": block["thinking"]},
                {"type": "signature_delta", "signature": block["signature"]},
            ]
        elif kind == "tool_use":
            start = {"type": "tool_use", "id": block["id"], "name": block["name"], "input": {}}
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        else:
            start = {"type": "text", "text": ""}
            deltas = [{"type": "text_delta", "text": block["text"]}]
        events.append(
            (
                "content_block_start",
                {"type": "content_block_start", "index": index, "content_block": start},
            )
        )
        events += [
            ("content_block_delta", {"type": "content_block_delta", "index": index, "delta": d})
            for d in deltas
        ]
        events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
    events.append(
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None},
                "usage": {"output_tokens": message["usage"]["output_tokens"]},
            },
        )
    )
    events.append(("message_stop", {"type": "message_stop"}))
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


class ScriptedMessagesServer(ThreadingHTTPServer):
    """Answers every Messages request from ``script(request, turn)``; keeps what it was sent and
    the usage of each answer."""

    def __init__(self, script: Script, *, usage: Callable[[int], dict[str, int]] = usage) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.script, self.usage = script, usage
        self.requests: list[dict[str, Any]] = []
        self.usages: list[dict[str, int]] = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def __enter__(self) -> ScriptedMessagesServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.shutdown()
        self.server_close()

    def total(self) -> dict[str, int]:
        """Every answer's usage added, in Anthropic's four counts."""
        with self._lock:
            return {
                key: sum(each[key] for each in self.usages)
                for key in (
                    "input_tokens",
                    "cache_creation_input_tokens",
                    "cache_read_input_tokens",
                    "output_tokens",
                )
            }

    def answer(self, request: dict[str, Any]) -> dict[str, Any] | int:
        turn = sum(1 for each in request.get("messages", ()) if each.get("role") == "assistant")
        answer = self.script(request, turn)
        if isinstance(answer, int):
            return answer
        blocks = list(answer)
        used = self.usage(turn)
        with self._lock:
            self.requests.append(request)
            self.usages.append(used)
        return {
            "id": f"msg_{uuid.uuid4().hex}",
            "type": "message",
            "role": "assistant",
            "model": request.get("model"),
            "content": blocks,
            "stop_reason": "tool_use"
            if any(block["type"] == "tool_use" for block in blocks)
            else "end_turn",
            "stop_sequence": None,
            "usage": used,
        }


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, data: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
        if self.path.split("?")[0].endswith("/count_tokens"):
            return self._send(200, json.dumps({"input_tokens": 1}).encode(), "application/json")
        message = self.server.answer(body)  # type: ignore[attr-defined]
        if isinstance(message, int):
            error = {
                "type": "error",
                "error": {"type": "scripted", "message": f"scripted {message}"},
            }
            return self._send(message, json.dumps(error).encode(), "application/json")
        if body.get("stream"):
            return self._send(200, _sse(message), "text/event-stream")
        return self._send(200, json.dumps(message).encode(), "application/json")

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._send(404, b"", "application/json")

    def log_message(self, *_args: object) -> None:
        return
