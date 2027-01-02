"""A local MCP server over HTTP, as a run's would be: one tool, ``read``, of files only it holds."""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

INSTRUCTIONS = "Read the program by its own path."
_READ = {
    "name": "read",
    "description": "Read a file of the program.",
    "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
}


class ScriptedMcpServer(ThreadingHTTPServer):
    """Serves ``files`` to whoever holds ``key``, in JSON, or, with ``events``, as a stream of
    them; each session it opens it names, and takes nothing more without that name. It keeps the
    messages it was sent."""

    def __init__(self, files: Mapping[str, str], key: str, *, events: bool = False) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.files, self.key, self.events = files, key, events
        self.sent: list[dict[str, Any]] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/mcp"

    def __enter__(self) -> ScriptedMcpServer:
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.shutdown()
        self.server_close()

    def answer(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            return {
                "protocolVersion": params["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "scripted", "version": "1"},
                "instructions": INSTRUCTIONS,
            }
        if method == "tools/list":
            return {"tools": [_READ]}
        held = self.files.get(params["arguments"]["path"])
        text = "no such file" if held is None else held
        return {"content": [{"type": "text", "text": text}], "isError": held is None}


class _Handler(BaseHTTPRequestHandler):
    server: ScriptedMcpServer

    def _send(self, status: int, data: bytes = b"", kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.send_header("mcp-session-id", "one")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        message = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.headers.get("authorization") != f"Bearer {self.server.key}":
            return self._send(401)
        if self.server.events and message["method"] != "initialize":
            if self.headers.get("mcp-session-id") != "one":
                return self._send(400)
        self.server.sent.append(message)
        if "id" not in message:
            return self._send(202)
        result = self.server.answer(message["method"], message.get("params") or {})
        said = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result})
        if self.server.events:
            return self._send(200, f"data: {said}\n\n".encode(), "text/event-stream")
        return self._send(200, said.encode())

    def log_message(self, *_args: object) -> None:
        return
