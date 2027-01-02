"""One turn of a harness that speaks the Agent Client Protocol (ACP): the client of ours that is the
turn's process, run as ``python -I acp_client.py --record FOLDER [--word W] [--model M] [--effort E]
[--mode M] [--meta JSON] [--mcp-servers JSON] [--thread ID] [--system-prompt FILE] [--fence JSON]
[--fails WORDS] [--failing UPDATE] -- AGENT ...`` (``durin.harness.harnesses.start``).
``durin.harness.acp`` reads the record it keeps, and ``durin.harness.adapter`` what it prints.

ACP (agentclientprotocol.com, protocol 1) is JSON-RPC over a child's stdin and stdout, one message a
line. The client reads the turn's message on stdin and starts the agent as its child, with the
environment it was given, in the folder it was started in. It says ``initialize``, offering no file
system and no terminal of its own, so the agent runs its own tools; opens a session
(``session/new``), or goes on with the one ``--thread`` names (``session/resume``, else
``session/load``; a replay of the session's history, which a load gives and some agents give as they
resume, it leaves out of the record), opened with ``--meta`` where given (what an agent takes beside
ACP's own: Claude Code's settings kept out), with the MCP servers of ``--mcp-servers``
(``attached``; given again as a session is gone on with, as ACP asks) and with the text of
``--system-prompt`` as its system prompt where the agent takes one (ACP's ``systemPrompt``:
replacing its own instructions where it offers that, ``override``, else added to them, ``append``),
else before the first message; names a session it opens by its folder where the agent takes a title
(``session/set_title``), so that the agent asks its model for none of its own with the session's
first message in it; sets the session's model, ``--model`` less its harness's word, its effort and
its mode (``--mode``, the one whose approvals and sandbox are off) among the session's options once
open (``session/set_config_option``, or ``session/set_model`` and ``session/set_mode`` where only
those are offered), checking what the agent says it holds before every prompt (``settle``), and
failing the turn in its words where it refuses one. It sets the mode only where its agent offers it.
It sends the message (``session/prompt``) and answers each permission the agent asks
(``session/request_permission``): with ``--fence``, refusing any whose target path lies outside the
active fence's readable/writable roots or inside a protected folder, and granting allowed ones once
so later paths are checked too; a call of a server of ``--mcp-servers`` it grants, since what that
names is the server's and no path here, and with the fence's ``local_tools`` false it grants nothing
else; without ``--fence``, granting always where it may. A turn whose agent ended it as answered,
its error said as its model's last words, failed with them: where they are those ``--fails`` names,
or where, once the message was sent, it sent the update ``--failing`` names (codex-acp's session
info that its thread failed, which it sends before every error of Codex's). An agent that ended
before it answered fails the turn with the end of what it printed on its stderr, which goes on to
this process's.

Each message of the turn but such a replay is one line of the session's record, ``FOLDER/<session
id>.jsonl``, which holds a tool's answer once (``_once``), beside the client's own lines (the agent
it reached, the folder, the settings asked for and held, any change during the turn, how it ended or
why it failed). On stdout, which its session keeps as ``events.jsonl``, it names the session once
settled and says how the turn ended. It exits 0 when the agent answered the message, and 1 when it
refused it, failed, ended its turn on a call the client refused, or ended before it answered. It
imports the standard library alone, as ``lab_cli`` does.

Run as ``python -I acp_client.py --mcp-http-bridge URL`` it is instead an MCP server on its stdin
and stdout, which an agent that reaches none over HTTP starts for one that is (``bridge``).
"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import itertools
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import unquote

# The protocol this client speaks.
PROTOCOL = 1
# How long an agent whose turn has ended is given to close its session, where it offers to, to end
# once its stdin closes, and again once it is asked to stop.
_ENDING_SECONDS = 5
# The most of what an agent says beside an error's message that the turn's error holds.
_SAID = 400
# What starts this file as an MCP server's bridge, and the variable that holds the server's headers.
_BRIDGE, _HEADERS = "--mcp-http-bridge", "DURIN_MCP_HEADERS"
# The session options that hold a session's model, its effort and its mode: by their category,
# else, for an agent that names no category, by their id.
_KINDS = {
    "model": ("model", ("model",)),
    "effort": ("thought_level", ("effort", "reasoning_effort", "thought_level")),
    "mode": ("mode", ("mode",)),
}
# The list a session offers a model or a mode in apart from its options (ACP's older ``models`` and
# ``modes``): its key and its entries', an entry's id, the current one's, and the method that sets
# one with its parameter.
_LISTED = {
    "model": (
        "models",
        "availableModels",
        "modelId",
        "currentModelId",
        "session/set_model",
        "modelId",
    ),
    "mode": ("modes", "availableModes", "id", "currentModeId", "session/set_mode", "modeId"),
}
# The updates that are a session's history, which a replay of it repeats; any other says where the
# session stands now (its context, its modes).
_HISTORY = frozenset(
    {
        "user_message_chunk",
        "agent_message_chunk",
        "agent_thought_chunk",
        "tool_call",
        "tool_call_update",
    }
)


# Why a turn stopped, by ACP's own code for it. `end_turn` alone is a turn that ended. The client
# cancels no turn: an agent that says it was ended on a call the client refused, as Codex does on
# its one way to refuse ("No, and tell Codex what to do differently").
_STOPPED = {
    "refusal": "its model refused to go on",
    "cancelled": "it ended its turn on a call the client refused",
    "max_tokens": "its model reached the most tokens it may write",
    "max_turn_requests": "it reached the most requests it may make in a turn",
}


class _Ended(Exception):
    """The agent ended before it answered."""


class _Refused(Exception):
    """The agent answered a request with an error, or offers no such session: in its words, its
    message with what it says beside it (``data``), which is why where the message alone is not
    (Cursor's "Invalid params")."""

    def __init__(self, error: Mapping[str, Any]):
        said = str(error.get("message") or error)
        if error.get("data"):
            said = f"{said}: {json.dumps(error['data'])[:_SAID]}"
        super().__init__(said)
        self.error = error


def initialize(version: str, *, terminal_auth: bool = False) -> dict[str, Any]:
    """What a client of ours says first: the protocol, with no file system and no terminal of its
    own, and who it is; with ``terminal_auth``, as a sign-in says it, that it can run a way of its
    terminal's and show its person a link the agent asks them to open (``on_elicitation``)."""
    capabilities: dict[str, Any] = {
        "fs": {"readTextFile": False, "writeTextFile": False},
        "terminal": False,
    }
    if terminal_auth:
        capabilities["auth"] = {"terminal": True}
        capabilities["elicitation"] = {"url": {}}
    return {
        "protocolVersion": PROTOCOL,
        "clientCapabilities": capabilities,
        "clientInfo": {"name": "durin", "version": version},
    }


def attached(servers: Sequence[Mapping[str, Any]], http: bool) -> list[dict[str, Any]]:
    """The MCP ``servers`` a session is opened with, as ACP writes them: one over HTTP as it is
    where its agent takes those (``mcpCapabilities.http``), else the command of its ``bridge``, its
    headers in a variable, which no other user of the computer reads as they may a command's words.
    One that is a command has no ``type``: Claude Code's adapter passes over one that says
    ``stdio``."""
    given: list[dict[str, Any]] = []
    for server in servers:
        if server.get("type") == "http" and not http:
            headers = {each["name"]: each["value"] for each in server.get("headers") or ()}
            server = {
                "name": server["name"],
                "command": sys.executable,
                "args": ["-I", os.path.abspath(__file__), _BRIDGE, server["url"]],
                "env": [{"name": _HEADERS, "value": json.dumps(headers)}],
            }
        if server.get("type", "stdio") == "stdio":
            command = {key: value for key, value in server.items() if key != "type"}
            given.append({"args": [], "env": [], **command})
        else:
            given.append({"headers": [], **server})
    return given


def bridge(url: str) -> int:
    """An MCP server on stdin and stdout that is the one at ``url``: each message a line, sent on by
    a POST in its turn, and each the server answers with a line, whether it answers in JSON or as
    events. A request it does not answer is answered with why. It asks the server itself, by no
    proxy, as one on this computer's loopback must be."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **json.loads(os.environ.get(_HEADERS) or "{}"),
    }

    def say(text: str) -> None:
        if text.strip():
            _say(json.loads(text))

    for line in filter(bytes.strip, sys.stdin.buffer):
        try:
            with opener.open(urllib.request.Request(url, line, headers)) as reply:
                if session := reply.headers.get("Mcp-Session-Id"):
                    headers["Mcp-Session-Id"] = session
                if reply.headers.get_content_type() != "text/event-stream":
                    say(reply.read().decode())
                    continue
                data: list[str] = []
                for raw in itertools.chain(reply, (b"",)):
                    said = raw.decode().rstrip("\r\n")
                    if said.startswith("data:"):
                        data.append(said[5:])
                    elif not said:
                        say("\n".join(data))
                        data.clear()
        except (OSError, ValueError, http.client.HTTPException) as error:
            identity = json.loads(line).get("id")
            if identity is not None:
                why = {"code": -32603, "message": f"its server did not answer: {error}"}
                _say({"jsonrpc": "2.0", "id": identity, "error": why})
    return 0


def _unsaid(message: Mapping[str, Any]) -> Mapping[str, Any]:
    """A ``message`` of ours as the record keeps it, which leaves this computer: without the values
    of its MCP servers' headers and variables, which may be keys."""
    params = message.get("params")
    if not isinstance(params, Mapping) or not params.get("mcpServers"):
        return message
    servers = [dict(server) for server in params["mcpServers"]]
    for server in servers:
        for key in server.keys() & {"headers", "env"}:
            server[key] = [{**each, "value": "***"} for each in server[key]]
    return {**message, "params": {**params, "mcpServers": servers}}


def _now() -> str:
    seconds = time.time()
    return (
        time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(seconds))
        + f".{int(seconds % 1 * 1000):03d}Z"
    )


def _text(said: Any) -> str | None:
    """The words of a tool's answer: a text's, or its text blocks' together; None where it holds
    anything else."""
    if isinstance(said, str):
        return said
    if isinstance(said, list):
        texts = [_text(each) for each in said]
        return None if None in texts else "".join(texts)
    if isinstance(said, Mapping) and said.get("type") == "text":
        return _text(said.get("text"))
    if isinstance(said, Mapping) and said.get("type") == "content":
        return _text(said.get("content"))
    return None


def _once(message: Mapping[str, Any]) -> Mapping[str, Any]:
    """An agent's ``message`` as the record keeps it: a tool's answer once. Claude Code's adapter
    says one three times, in the call's ``content``, which is what a reader takes (``acp.decode``),
    in its ``rawOutput`` and, as its own tool gave it, in its ``_meta`` (``toolResponse``), which no
    reader takes. A raw output its content does not say whole stays, an exit code's among them."""
    params = message.get("params")
    update = params.get("update") if isinstance(params, Mapping) else None
    if not isinstance(update, Mapping):
        return message
    kept = dict(update)
    meta = update.get("_meta")
    own = meta.get("claudeCode") if isinstance(meta, Mapping) else None
    if isinstance(own, Mapping):
        own = {key: value for key, value in own.items() if key != "toolResponse"}
        kept["_meta"] = {**meta, "claudeCode": own}
    raw = _text(update.get("rawOutput"))
    ended = update.get("status") in ("completed", "failed")
    if ended and raw and raw.strip() in (_text(update.get("content")) or ""):
        del kept["rawOutput"]
    return {**message, "params": {**params, "update": kept}}


def _say(event: Mapping[str, Any]) -> None:
    """One line of the turn's stream, which its session keeps as its ``events.jsonl``."""
    sys.stdout.write(json.dumps(dict(event)) + "\n")
    sys.stdout.flush()


# Path-bearing keys inspected in ACP toolCall.rawInput when enforcing ``--fence``.
_PATH_KEYS = frozenset(
    {
        "path",
        "file_path",
        "filepath",
        "target_file",
        "targetfile",
        "absolute_path",
        "absolutepath",
        "search_path",
        "searchpath",
        "directory_path",
        "directorypath",
        "directory",
        "dir",
        "cwd",
        "working_directory",
        "workdir",
        "destination",
        "dest",
        "source",
        "src",
        "old_path",
        "new_path",
        "from_path",
        "to_path",
        "notebook_path",
        "notebookpath",
        "file",
        "folder",
        "root",
        "root_dir",
        "base_dir",
        "target",
        "target_path",
        "target_dir",
        "uri",
    }
)
_PATH_LIST_KEYS = frozenset(
    {
        "paths",
        "files",
        "file_paths",
        "filepaths",
        "target_files",
        "targetfiles",
        "targets",
        "directories",
        "dirs",
        "locations",
        "edits",
        "items",
        "entries",
    }
)
_EXECUTE_DIR_KEYS = frozenset(
    {
        "cwd",
        "working_directory",
        "workdir",
        "directory",
        "dir",
        "directory_path",
        "directorypath",
        "root",
        "root_dir",
    }
)
_WRITE_INPUT_KEYS = frozenset(
    {
        "new_string",
        "old_string",
        "new_source",
        "content",
        "codecontent",
        "replacementcontent",
        "targetcontent",
        "patch",
        "edits",
    }
)
_WRITE_TOOL_WORDS = (
    "write",
    "edit",
    "delete",
    "remove",
    "move",
    "rename",
    "patch",
    "create",
    "mkdir",
    "rmdir",
    "unlink",
    "replace",
)
_GLOB_KEYS = frozenset({"pattern", "glob", "include"})
_GLOB_META = re.compile(r"[*?\[\{]")
# The kinds of ACP's calls that change no file, whatever words their input holds.
_READING = ("read", "search", "think", "fetch")
_SCHEME = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*)://")


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return Path(os.path.abspath(path))


def _within(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _both(raw: str | Path) -> tuple[Path, ...]:
    path = Path(os.path.expanduser(str(raw)))
    lexical = Path(os.path.abspath(path))
    resolved = _resolved(path)
    return (lexical,) if lexical == resolved else (lexical, resolved)


def _strip_uri(value: str) -> str:
    scheme = _SCHEME.match(value)
    if scheme is not None and scheme[1].lower() == "file":
        return unquote(value[scheme.end() :])
    return value


def _elsewhere(key: str, value: str) -> bool:
    """Whether ``value`` is a ``uri`` of no file here (``https://...``). Under any other key it is
    still checked as a path: a tool that opens one opens ``x://../..`` through a folder ``x:``."""
    scheme = _SCHEME.match(value) if key == "uri" else None
    return scheme is not None and scheme[1].lower() != "file"


def _glob_prefix(pattern: str) -> str | None:
    """When a glob pattern starts with ``/``, ``~`` or contains ``..`` segments, return its
    non-glob path prefix so ``_Fence`` can refuse out-of-fence patterns."""
    cleaned = pattern.strip()
    if not cleaned:
        return None
    parts = cleaned.replace("\\", "/").split("/")
    if not (cleaned.startswith(("/", "~")) or ".." in parts):
        return None
    match = _GLOB_META.search(cleaned)
    prefix = cleaned[: match.start()] if match else cleaned
    prefix = prefix.rstrip("/")
    return prefix or ("/" if cleaned.startswith("/") else cleaned)


def _looks_like_write(name: str, raw: Any, content: Any) -> bool:
    if isinstance(content, list) and any(
        isinstance(block, Mapping) and block.get("type") == "diff" for block in content
    ):
        return True
    if any(word in name for word in _WRITE_TOOL_WORDS):
        return True
    if isinstance(raw, Mapping):
        lowered = {str(key).lower() for key in raw}
        if lowered & _WRITE_INPUT_KEYS:
            return True
        if "text" in lowered and bool(lowered & _PATH_KEYS):
            return True
    return False


def _collect_paths(
    value: Any, *, execute_only: bool, globs: frozenset[str], found: list[str]
) -> None:
    if not isinstance(value, Mapping):
        return
    for key, item in value.items():
        lowered = str(key).lower()
        if execute_only:
            if lowered in _EXECUTE_DIR_KEYS and isinstance(item, str) and item.strip():
                found.append(_strip_uri(item))
            continue
        if lowered in _PATH_KEYS and isinstance(item, str) and item.strip():
            if not _elsewhere(lowered, item):
                found.append(_strip_uri(item))
        elif lowered in globs and isinstance(item, str):
            if prefix := _glob_prefix(item):
                found.append(prefix)
        elif lowered in _PATH_LIST_KEYS and isinstance(item, list):
            for entry in item:
                if isinstance(entry, str) and entry.strip():
                    found.append(_strip_uri(entry))
                elif isinstance(entry, Mapping):
                    _collect_paths(entry, execute_only=False, globs=globs, found=found)
        elif isinstance(item, Mapping):
            _collect_paths(item, execute_only=False, globs=globs, found=found)


def _target_paths(call: Mapping[str, Any], name: str, *, is_execute: bool) -> list[str]:
    found: list[str] = []
    # What a grep looks for is words of files, such as `/api/v1`, and no path.
    globs = _GLOB_KEYS - {"pattern"} if "grep" in name else _GLOB_KEYS
    for location in call.get("locations") or ():
        if isinstance(location, Mapping) and isinstance(location.get("path"), str):
            if location["path"].strip():
                found.append(_strip_uri(location["path"]))
    for block in call.get("content") or ():
        if isinstance(block, Mapping) and isinstance(block.get("path"), str):
            if block["path"].strip():
                found.append(_strip_uri(block["path"]))
    raw = call.get("rawInput")
    if isinstance(raw, Mapping):
        _collect_paths(raw, execute_only=is_execute, globs=globs, found=found)
    return found


class _Fence:
    """Permission-request path policy derived from the turn's active ``isolation.Fence`` and
    protected directories. Resolves symlinks (including macOS ``/private/var`` and
    ``/private/tmp``) so symlinks cannot escape the fence. A call of one of the session's MCP
    ``servers`` is the server's to refuse; with the policy's ``local_tools`` false, every other call
    is refused, whatever it names."""

    def __init__(
        self, policy: Mapping[str, Any], cwd: str | Path, servers: Sequence[str] = ()
    ) -> None:
        self.cwd = _resolved(Path(cwd))
        self.servers = tuple(servers)
        self.local_tools = policy.get("local_tools", True)
        writable = [_resolved(Path(p)) for p in policy.get("writable") or ()]
        readable = [*writable, *(_resolved(Path(p)) for p in policy.get("readable") or ())]
        scratch = policy.get("scratch")
        if isinstance(scratch, str) and scratch:
            scratch_resolved = _resolved(Path(scratch))
            writable.append(scratch_resolved)
            readable.append(scratch_resolved)
            # Inside Linux bubblewrap, /tmp is bind-mounted to scratch.
            try:
                if os.path.samefile("/tmp", scratch):
                    tmp = _resolved(Path("/tmp"))
                    writable.append(tmp)
                    readable.append(tmp)
            except OSError:
                pass
        self.writable = tuple(dict.fromkeys(writable))
        self.readable = tuple(dict.fromkeys(readable))
        self.denied = tuple(
            dict.fromkeys(each for p in policy.get("denied") or () for each in _both(p))
        )
        self.read_only = tuple(
            dict.fromkeys(each for p in policy.get("read_only") or () for each in _both(p))
        )

    def path_allowed(self, raw_path: str, *, write: bool) -> bool:
        if not isinstance(raw_path, str) or not raw_path.strip() or "\0" in raw_path:
            return False
        try:
            candidate = Path(os.path.expanduser(raw_path))
            if not candidate.is_absolute():
                candidate = self.cwd / candidate
            lexical = Path(os.path.abspath(candidate))
            resolved = candidate.resolve()
        except (OSError, RuntimeError, ValueError):
            return False
        if any(_within(p, root) for p in (lexical, resolved) for root in self.denied):
            return False
        if write:
            if any(_within(p, root) for p in (lexical, resolved) for root in self.read_only):
                return False
            return any(_within(resolved, root) for root in self.writable)
        return any(_within(resolved, root) for root in self.readable)

    def _served(self, call: Mapping[str, Any]) -> bool:
        """Whether ``call`` is of one of ``servers``, by what its agent's adapter writes of it and
        its model does not: the tool's name, where it says one (Claude Code's
        ``mcp__SERVER__TOOL``), else an input that holds Codex's words of such a call, or of its
        asking for one it cannot tell from another, and nothing else. A title alone says nothing: a
        command's is the command."""
        name, title, raw = call.get("name"), call.get("title"), call.get("rawInput")
        if name:
            words = (re.sub(r"[^A-Za-z0-9_-]", "_", server) for server in self.servers)
            return str(name).startswith(tuple(f"mcp__{word}__" for word in words))
        if not isinstance(raw, Mapping):
            return False
        if raw.keys() == {"server", "tool", "arguments"}:
            server, said = raw["server"], f"{raw['server']}: {raw['tool']}"
        elif raw.keys() == {"serverName", "description", "schema"}:
            server, said = raw["serverName"], "MCP tool call approval"
        else:
            return False
        return title == said and server in [re.sub(r"\s", "_", each) for each in self.servers]

    def allows(self, call: Mapping[str, Any]) -> bool:
        if self._served(call):
            return True
        if not self.local_tools:
            return False
        kind = str(call.get("kind") or "").lower()
        name = str(call.get("name") or "").lower()
        is_execute = kind == "execute"
        is_write = kind in ("edit", "delete", "move") or (
            not is_execute
            and kind not in _READING
            and _looks_like_write(name, call.get("rawInput"), call.get("content"))
        )
        targets = _target_paths(call, name, is_execute=is_execute)
        if not targets and kind in ("read", "search", "edit", "delete", "move"):
            targets = [str(self.cwd)]
        return all(self.path_allowed(target, write=is_write) for target in targets)


class _Connection:
    """An agent's JSON-RPC on its stdin and stdout, each message one line of the session's record,
    held until the record's path is known (``named``), and a replay of its history left out; every
    permission the agent asks answered according to ``fence``, and what it asks of its person
    (``elicitation/create``) as ``on_elicitation`` answers it."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        quiet: bool = False,
        fence: _Fence | None = None,
        on_elicitation: Callable[[Mapping[str, Any]], Mapping[str, Any] | None] | None = None,
    ):
        self.process = process
        self.quiet = quiet
        self.fence = fence
        self.on_elicitation = on_elicitation
        self._calls: dict[str, dict[str, Any]] = {}
        # The update with which the agent says its turn failed, watched for once the message is
        # sent (``watch``), and whether it has said it since.
        self.failing: Mapping[str, Any] | None = None
        self.failed = False
        self.settings: dict[str, Any] | None = None
        self.ids = itertools.count(1)
        self.lock = threading.Lock()
        self.waiting: dict[int, queue.SimpleQueue[Mapping[str, Any] | None]] = {}
        self.lines: list[str] = []
        self.path: Path | None = None
        self.replaying = False
        # Whether the agent's stdout has ended, so that nothing answers any more.
        self.over = False
        # What the agent's model said last, its message's last piece.
        self.said = ""
        # The end of what the agent printed on its stderr, which goes on to this process's as it
        # comes: why it ended, where it ended before it answered.
        self.printed = b""
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.echo = threading.Thread(target=self._echo, daemon=True)
        self.echo.start()

    def _echo(self) -> None:
        # None where the agent prints on this process's own stderr (``harnesses.sign_in``).
        for line in self.process.stderr or ():
            if not self.quiet:
                sys.stderr.buffer.write(line)
                sys.stderr.flush()
            self.printed = (self.printed + line)[-4 * _SAID :]

    def last_printed(self) -> str:
        """The end of what the agent printed on its stderr, once it has ended, at most ``_SAID``
        characters."""
        self.echo.join(_ENDING_SECONDS)
        return self.printed.decode(errors="replace").strip()[-_SAID:]

    def named(self, path: Path) -> None:
        """Keep the record at ``path`` from now on, with what came before."""
        with self.lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.path = path
            with path.open("a", encoding="utf-8") as record:
                record.writelines(self.lines)
            self.lines.clear()

    def keep(self, line: Mapping[str, Any]) -> None:
        text = json.dumps({"at": _now(), **line}) + "\n"
        with self.lock:
            if self.path is None:
                self.lines.append(text)
                return
            with self.path.open("a", encoding="utf-8") as record:
                record.write(text)

    def send(self, message: Mapping[str, Any]) -> None:
        self.keep({"from": "client", "message": _unsaid(message)})
        assert self.process.stdin is not None
        try:
            self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
            self.process.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass  # the agent has ended; its reader says so to whoever waits

    def call(
        self, method: str, params: Mapping[str, Any], within: float | None = None
    ) -> Mapping[str, Any]:
        """``method``'s result, once the agent answers it; ``queue.Empty`` where it has not
        ``within`` so many seconds."""
        identity = next(self.ids)
        answer: queue.SimpleQueue[Mapping[str, Any] | None] = queue.SimpleQueue()
        self.waiting[identity] = answer
        if self.over:
            raise _Ended
        self.send({"id": identity, "method": method, "params": dict(params)})
        reply = answer.get(timeout=within)
        if reply is None:
            raise _Ended
        if "error" in reply:
            raise _Refused(reply["error"] or {})
        return reply.get("result") or {}

    def _read(self) -> None:
        assert self.process.stdout is not None
        for raw in self.process.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            method = message.get("method")
            params = message.get("params") or {}
            update = params.get("update") or {} if method == "session/update" else {}
            if not (self.replaying and update.get("sessionUpdate") in _HISTORY):
                self.keep({"from": "agent", "message": _once(message)})
                if method == "session/update":
                    self._heard(params)
            if method is None:
                answer = self.waiting.pop(message.get("id"), None)
                if answer is not None:
                    answer.put(message)
            elif "id" in message:
                self._answer(message)
        self.over = True
        for answer in list(self.waiting.values()):
            answer.put(None)

    def watch(
        self,
        failing: Mapping[str, Any] | None,
        word: str,
        asked: Mapping[str, str | None],
        settings: dict[str, Any],
    ) -> None:
        """Keep what the session holds. Only now do its updates say what changes in this
        turn, or that it failed (``failing``), as a replay or a setting of ours may say too."""
        self.failing, self.word = failing, word
        self._note(_held(settings), asked)
        self.settings = settings

    def _note(self, held: dict, asked: Mapping[str, str | None] | None = None) -> None:
        def named(what):
            return (asked or {}).get(what) or (held[what] and held[what][0])

        model = named("model")
        self.keep(
            {
                "from": "durin",
                "model": None if model is None else f"{self.word}{model}",
                "effort": named("effort"),
                **({"asked": asked} if asked is not None else {}),
                "held": held,
            }
        )

    def _heard(self, params: Mapping[str, Any]) -> None:
        update = params.get("update") or {}
        kind = update.get("sessionUpdate")
        if kind in ("tool_call", "tool_call_update"):
            identity = update.get("toolCallId")
            if isinstance(identity, str):
                call = self._calls.setdefault(identity, {})
                call.update({k: v for k, v in update.items() if v is not None})
        if self.settings is not None and kind == "config_option_update":
            before = _held(self.settings)
            self.settings["configOptions"] = update.get("configOptions")
            held = _held(self.settings)
            if held != before:
                self._note(held)
        content = update.get("content") or {}
        if kind == "agent_message_chunk" and content.get("type") == "text":
            self.said = str(content.get("text") or "")
        if self.failing is not None and _holds(update, self.failing):
            self.failed = True
            self.said = ""  # Only the words after the failure can explain it.

    def _answer(self, request: Mapping[str, Any]) -> None:
        """An agent's request of the client: where ``fence`` denies the tool call, refused (once
        where offered, else always, else cancelled); otherwise granted (preferring ``allow_once``
        when ``fence`` is active so every later call is checked too). What it asks of its person has
        ``on_elicitation``'s answer, where that takes it. Any other request is refused, since the
        client offered no other."""
        if request["method"] == "session/request_permission":
            params = request.get("params") or {}
            options = params.get("options") or []
            tool_call = params.get("toolCall") or {}
            merged: dict[str, Any] = {}
            if isinstance(tool_call, Mapping):
                identity = tool_call.get("toolCallId")
                if isinstance(identity, str) and identity in self._calls:
                    merged.update(self._calls[identity])
                merged.update({k: v for k, v in tool_call.items() if v is not None})
            if self.fence is not None and not self.fence.allows(merged):
                kinds = ("reject_once", "reject_always")
            elif self.fence is not None:
                kinds = ("allow_once", "allow_always")
            else:
                kinds = ("allow_always", "allow_once")
            chosen = next(
                (
                    option["optionId"]
                    for kind in kinds
                    for option in options
                    if option.get("kind") == kind
                ),
                None,
            )
            outcome = (
                {"outcome": "cancelled"}
                if chosen is None
                else {"outcome": "selected", "optionId": chosen}
            )
            self.send({"id": request["id"], "result": {"outcome": outcome}})
            return
        if request["method"] == "elicitation/create" and self.on_elicitation is not None:
            answer = self.on_elicitation(request.get("params") or {})
            if answer is not None:
                self.send({"id": request["id"], "result": dict(answer)})
                return
        self.send(
            {
                "id": request["id"],
                "error": {"code": -32601, "message": f"no method {request['method']}"},
            }
        )


def _choices(option: Mapping[str, Any]) -> list[tuple[str, str | None]]:
    """The values a session's select option offers, its groups' among them, each with its name."""
    found = []
    for each in option.get("options") or ():
        if isinstance(each, Mapping) and "options" in each:
            found += [(inner["value"], inner.get("name")) for inner in each["options"]]
        elif isinstance(each, Mapping):
            found.append((each["value"], each.get("name")))
    return found


def _chosen(choices: Sequence[tuple[str, str | None]], wanted: str) -> str:
    """The value that ``wanted`` names among ``choices``: itself where it is one, else the one
    value the agent names so, as Cursor names each of its models' one value
    (`claude-haiku-5-5[thinking=true,…]` is `claude-haiku-5-5`), else itself, for the agent to take
    or refuse (Claude Code takes `claude-opus-5-5` as its `opus`)."""
    if wanted in (value for value, _ in choices):
        return wanted
    named = [value for value, name in choices if name == wanted]
    return named[0] if len(named) == 1 else wanted


def _option(options: Sequence[Mapping[str, Any]], kind: tuple[str, tuple[str, ...]]):
    """The session option of ``kind``: by its category, else by its id."""
    category, ids = kind
    return next(
        (option for option in options if option.get("category") == category),
        next((option for option in options if option.get("id") in ids), None),
    )


class _Setting(NamedTuple):
    config: str | None
    choices: list[tuple[str, str | None]]
    value: str | None

    @property
    def held(self):
        return None if self.value is None else [self.value, dict(self.choices).get(self.value)]


def _setting(said: Mapping[str, Any], what: str) -> _Setting:
    """One of the session's options, else its older list where only that offers it."""
    option = _option(said.get("configOptions") or (), _KINDS[what])
    if option is not None:
        return _Setting(option["id"], _choices(option), option.get("currentValue"))
    if what in _LISTED:
        key, entries, identity, current, _, _ = _LISTED[what]
        if listed := said.get(key):
            choices = [(each[identity], each.get("name")) for each in listed.get(entries) or ()]
            return _Setting(None, choices, listed.get(current))
    return _Setting(None, [], None)


def _held(said: Mapping[str, Any]) -> dict:
    return {what: _setting(said, what).held for what in _KINDS}


def _saved(path: Path, asked: Mapping[str, str | None]) -> dict:
    """What the last turn settled on, unless the seat has switched since."""
    last = {}
    with path.open("rb") as record:
        for line in record:
            if b'"asked"' in line:
                row = json.loads(line)
                if row.get("from") == "durin" and "asked" in row:
                    last = row
    return last["held"] if last.get("asked") == asked else {}


def settle(
    connection: _Connection,
    session: str,
    opened: Mapping[str, Any],
    asked: Mapping[str, str | None],
    saved: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The session as its agent says it stands before a prompt. Each answer replaces all
    options. The mode is set only where offered.
    The older lists give no answer to read back, so only a listed value can be set there."""
    said = dict(opened)
    saved = saved or {}
    held = {}

    def refused(what, why, error=None):
        choices = _setting(said, what).choices
        model = _setting(said, "model").held
        where = f" for {model[1] or model[0]}" if model and what != "model" else ""
        offers = f"it offers no choice of {what}{where}"
        if choices:
            names = ", ".join(name or value for value, name in choices)
            offers = f"it offers the {what}s {names}{where}"
        return _Refused({**(error or {}), "message": f"{why}; {offers}"})

    for what in _KINDS:
        wanted = asked.get(what)
        setting = _setting(said, what)
        before = held[what] = setting.held
        if wanted is None or (before and before == saved.get(what)):
            continue
        value = _chosen(setting.choices, wanted)
        listed = value in dict(setting.choices)
        if value == setting.value or (what == "mode" and not listed):
            continue
        if setting.config is not None:
            method = "session/set_config_option"
            params = {"configId": setting.config, "value": value}
        else:
            if not listed:
                raise refused(what, f"it does not list the {what} {wanted}")
            key, _, _, current, method, parameter = _LISTED[what]
            params = {parameter: value}
        try:
            answer = connection.call(method, {"sessionId": session, **params})
        except _Refused as error:
            raise refused(what, error.error.get("message") or str(error), error.error) from None
        if setting.config is None:
            said[key] = {**said[key], current: value}
        else:
            said["configOptions"] = answer.get("configOptions")
        after = held[what] = _setting(said, what).held
        if after is None or (after[0] != value and (listed or after == before)):
            now = (after[1] or after[0]) if after else "none"
            raise refused(what, f"asked for the {what} {wanted}, it holds {now}")
    for what, now in _held(said).items():
        if now != held[what]:
            name = (now[1] or now[0]) if now else "none"
            raise refused(what, f"another setting changed the {what} to {name}")
    return said


def _holds(given: Any, pattern: Any) -> bool:
    """Whether ``given`` holds ``pattern``: each of a mapping's keys with a value that holds the
    pattern's, any other value equal."""
    if isinstance(pattern, Mapping):
        return isinstance(given, Mapping) and all(
            _holds(given.get(key), value) for key, value in pattern.items()
        )
    return given == pattern


def _failed(said: str, fails: str | None, failing: bool = False) -> Mapping[str, Any] | None:
    """The error an agent said as its model's last words, ``said``, where they are those ``fails``
    names, or where it said that its turn failed (``failing``), else None."""
    said = said.strip()
    named = fails is not None and re.match(fails, said)
    return {"message": said} if named or failing else None


def _status(error: Mapping[str, Any]) -> int | None:
    """The HTTP status an agent's error says its provider answered, where it says one."""
    data = error.get("data")
    if isinstance(data, Mapping):
        for key in ("status", "httpStatus", "statusCode"):
            if isinstance(data.get(key), int):
                return data[key]
        # codex-acp 2.16 and later send a CodexErrorInfo variant with the turn's error.
        info = data.get("codexErrorInfo")
        if isinstance(info, Mapping):
            for kind in (
                "httpConnectionFailed",
                "responseStreamConnectionFailed",
                "responseStreamDisconnected",
                "responseTooManyFailedAttempts",
            ):
                detail = info.get(kind)
                if isinstance(detail, Mapping) and isinstance(detail.get("httpStatusCode"), int):
                    return detail["httpStatusCode"]
    if error.get("code") == -32003:  # A number in a quota message is no HTTP status.
        return None
    found = re.search(r"\b([45]\d\d)\b", str(error.get("message") or ""))
    return None if found is None else int(found[1])


def _momentary(error: Mapping[str, Any], reason: str) -> bool:
    """A temporary Codex failure with no HTTP number. Before codex-acp 2.16 only its words
    came through, as still happens for a capacity limit."""
    data = error.get("data")
    info = data.get("codexErrorInfo") if isinstance(data, Mapping) else None
    if info is not None:
        return info in ("internalServerError", "serverOverloaded", "rateLimitExceeded")
    if error.get("code") not in (None, -32603):
        return False
    return reason.startswith("rate limit exceeded:") or reason in (
        "We’re currently experiencing high demand, which may cause temporary errors.",
        "Selected model is at capacity. Please try a different model.",
        "Policy-restricted capacity is unavailable. Please try again later.",
    )


def main(argv: Sequence[str]) -> int:
    if argv[:1] == [_BRIDGE]:
        return bridge(argv[1])
    parser = argparse.ArgumentParser(prog="acp_client.py")
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--word", default="")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--mode")
    parser.add_argument("--meta", type=json.loads)
    parser.add_argument("--mcp-servers", type=json.loads, default=[])
    parser.add_argument("--thread")
    parser.add_argument("--client-version", default="0")
    parser.add_argument("--system-prompt", type=Path)
    parser.add_argument("--fence", type=json.loads)
    parser.add_argument("--fails")
    parser.add_argument("--failing", type=json.loads)
    parser.add_argument("agent", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    agent = args.agent[1:] if args.agent[:1] == ["--"] else args.agent
    message = sys.stdin.read()
    cwd = os.getcwd()
    servers = [server["name"] for server in args.mcp_servers]
    fence = _Fence(args.fence, cwd, servers) if isinstance(args.fence, Mapping) else None
    process = subprocess.Popen(
        agent, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd
    )
    connection = _Connection(process, fence=fence)
    # Stopped, it stops its agent before it ends (``_end``), which outlives it otherwise (Cursor's).
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(128 + signal.SIGTERM))
    try:
        started = connection.call("initialize", initialize(args.client_version))
        # Our own lines say `"from": "durin"` (``acp.OURS``): what this client notes of the session,
        # beside what its agent said and what it sent.
        connection.keep({"from": "durin", "agent": started.get("agentInfo"), "cwd": cwd})
        capabilities = started.get("agentCapabilities") or {}
        sessions = capabilities.get("sessionCapabilities") or {}
        named = (args.model.removeprefix(args.word) or None) if args.model else None
        asked = {"model": named, "effort": args.effort, "mode": args.mode}
        opening = {
            "cwd": cwd,
            "mcpServers": attached(
                args.mcp_servers, bool((capabilities.get("mcpCapabilities") or {}).get("http"))
            ),
            **({"_meta": args.meta} if args.meta else {}),
        }
        instructions = (
            "" if args.system_prompt is None else args.system_prompt.read_text(encoding="utf-8")
        )
        offered = sessions.get("systemPrompt")
        if instructions and isinstance(offered, Mapping):
            # Sent again as a session is gone on with, as ACP asks, since an agent may build its
            # prompt again from what it is opened with.
            replaces = (offered.get("mode") or {}).get("override") is not None
            opening["systemPrompt"] = {
                "mode": "override" if replaces else "append",
                "content": [{"type": "text", "text": instructions}],
            }
        elif instructions and args.thread is None:
            message = f"{instructions}\n\n{message}"
        if args.thread is None:
            opened = connection.call("session/new", opening)
            session = opened["sessionId"]
            if sessions.get("title") is not None:
                connection.call("session/set_title", {"sessionId": session, "title": cwd})
        else:
            session = args.thread
            if sessions.get("resume") is not None:
                method = "session/resume"
            elif capabilities.get("loadSession"):
                method = "session/load"
            else:
                raise _Refused({"message": "it cannot go on with a session"})
            connection.replaying = True
            opened = connection.call(method, {**opening, "sessionId": session})
            connection.replaying = False
        path = args.record / f"{session}.jsonl"
        connection.named(path)
        saved = _saved(path, asked) if args.thread else None
        settings = settle(connection, session, opened, asked, saved)
        connection.watch(args.failing, args.word, asked, settings)
        _say({"type": "thread", "id": session})
        answer = connection.call(
            "session/prompt",
            {"sessionId": session, "prompt": [{"type": "text", "text": message}]},
        )
        stop = answer.get("stopReason")
        if stop != "end_turn":
            raise _Refused({"message": _STOPPED.get(stop, f"it stopped: {stop}")})
        failed = _failed(connection.said, args.fails, connection.failed)
        if failed is not None:
            raise _Refused(failed)
        connection.keep({"from": "durin", "end": stop})
        _say({"type": "end", "stop": stop})
        if sessions.get("close") is not None:
            # So that it gives up what it still does for the session, which its program's end would
            # cut: codex-acp, still listing a short turn's commands, says that Codex has gone.
            with contextlib.suppress(_Ended, _Refused, queue.Empty):
                connection.call("session/close", {"sessionId": session}, _ENDING_SECONDS)
        return 0
    except _Refused as refused:
        # A failed Codex turn still says why before answering with JSON-RPC's internal error.
        reason = str(refused)
        if connection.failed and refused.error.get("code") == -32603:
            reason = connection.said.strip() or reason
        error = {"message": reason, "status": _status(refused.error)}
        if connection.failed and error["status"] is None and _momentary(refused.error, reason):
            error["momentary"] = True
        connection.keep({"from": "durin", "error": error})
        _say({"type": "error", **error})
        return 1
    except _Ended:
        code = process.wait()
        # Its own words of why, where it printed any: codex-acp's "could not be started" of a Codex
        # it cannot run, after which it ends with 0.
        printed = connection.last_printed()
        error = {
            "message": f"{Path(agent[0]).name} ended with {code} before it answered"
            + (f": {printed}" if printed else "")
        }
        connection.keep({"from": "durin", "error": {**error, "status": None}})
        _say({"type": "error", **error, "status": None})
        return 1
    finally:
        _end(process)


def _end(process: subprocess.Popen[bytes]) -> None:
    """End the agent: its stdin closed, as a client that has gone, then stopped."""
    try:
        if process.stdin is not None:
            process.stdin.close()
        process.wait(timeout=_ENDING_SECONDS)
    except (BrokenPipeError, subprocess.TimeoutExpired):
        process.terminate()
        try:
            process.wait(timeout=_ENDING_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
