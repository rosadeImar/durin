"""The record of a session's thread, whatever harness ran it, and its one reader (``decode``); and
the harnesses we name that keep no transcript of their own we read (``ADAPTERS``), with the record
of any other (``named``).

ACP (agentclientprotocol.com) is JSON-RPC over an agent's stdin and stdout, made for one client to
drive any coding agent. A turn is one process of our client (``durin.harness.acp_client``): it
starts the harness, drives one message, and keeps each message of the turn as a line of the
session's record, ``native-home/acp/<session id>.jsonl`` in the session's folder
(``adapter.rollouts``), which every reader of the session reads through ``decode``.
"""

from __future__ import annotations

import functools
import hashlib
import shlex
from collections.abc import Mapping
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from durin import _json as json
from durin.harness.adapter import THREAD, Adapter, rollouts
from durin.session import lab_cli

# Who a line of the record is from: `agent`, what the harness said; `client`, what our client sent
# it; and our client's own notes of the session (where it started, its model, how its turn ended),
# `durin`, which a session recorded before 2.0.0 says as `rosa-local`.
OURS = ("durin", "rosa-local")
# The tools of an ACP agent by what a reader makes of them, by the kinds ACP gives their calls: the
# shell, the tools that write a lab's files, and those that wait (none: a lab waits by ending its
# turn).
SHELLS = frozenset({"execute"})
WRITERS = frozenset({"edit"})
WAITS: frozenset[str] = frozenset()
# The keys of a tool's raw output, or of its `metadata` there (OpenCode's), that hold its command's
# exit code.
_EXIT_KEYS = ("exit_code", "exitCode", "returncode", "status_code", "exit")
# The keys of a tool's raw output that hold what its command printed, in the order they are read.
_OUTPUT_KEYS = ("stdout", "stderr", "output")
# Updates that say nothing a reader of a session reads.
_QUIET = frozenset(
    {
        "plan",
        "plan_update",
        "plan_removed",
        "available_commands_update",
        "current_mode_update",
        "config_option_update",
        "session_info_update",
    }
)


def _texts(content: Any) -> list[str]:
    """The texts of an ACP content block, a list of them, or a tool call's content."""
    if isinstance(content, list):
        return [text for each in content for text in _texts(each)]
    if not isinstance(content, Mapping):
        return []
    if content.get("type") == "text" and isinstance(content.get("text"), str):
        return [content["text"]]
    if content.get("type") == "content":
        return _texts(content.get("content"))
    return []


def _command(call: Mapping[str, Any], wrapped: bool) -> str:
    """The command a shell call ran, as its agent gave it: its raw input's, else its title."""
    raw = call.get("rawInput")
    if isinstance(raw, Mapping):
        for key in ("command", "cmd"):
            value = raw.get(key)
            if isinstance(value, str):
                if wrapped and key == "command" and call.get("name") == "exec_command":
                    with suppress(ValueError):
                        shell, flag, body = shlex.split(value)
                        path = Path(shell)
                        if (
                            path.is_absolute()
                            and path.name in ("bash", "zsh", "sh")
                            and flag in ("-lc", "-c")
                        ):
                            return body
                return value
            if isinstance(value, list) and all(isinstance(word, str) for word in value):
                return shlex.join(value)
    return str(call.get("title") or "")


def _typed(call: Mapping[str, Any], wrapped: bool) -> str:
    """What a call was given: a shell's command, else its raw input, else its title."""
    if call.get("kind") in SHELLS:
        return _command(call, wrapped)
    raw = call.get("rawInput")
    return json.dumps(raw) if raw is not None else str(call.get("title") or "")


def _exit(call: Mapping[str, Any]) -> int | None:
    """A shell call's exit code: what its raw output says, else its terminal's exit (``_terminal``),
    else 0 for a call that completed and None for one that did not."""
    raw = call.get("rawOutput")
    for said in (raw, raw.get("metadata") if isinstance(raw, Mapping) else None):
        if isinstance(said, Mapping):
            for key in _EXIT_KEYS:
                if isinstance(said.get(key), int):
                    return said[key]
    if isinstance(call.get("exit"), int):
        return call["exit"]
    return 0 if call.get("status") == "completed" else None


def _terminal(call: dict[str, Any], given: Mapping[str, Any]) -> None:
    """What a tool call's update says of the terminal its command ran in, as ACP's terminals are
    told beside a call (its ``_meta``, which ACP 2 makes ``terminal_output_chunk``): output to
    append (``terminal_output``, ``terminal_output_delta``), the whole of it where it comes with the
    exit, and the exit (``terminal_exit``), kept on ``call`` as its ``terminal`` and ``exit``."""
    meta = given.get("_meta")
    if not isinstance(meta, Mapping):
        return
    ended = meta.get("terminal_exit")
    output = meta.get("terminal_output") or meta.get("terminal_output_delta")
    if isinstance(output, Mapping) and isinstance(output.get("data"), str):
        call["terminal"] = output["data"] if ended else call.get("terminal", "") + output["data"]
    if isinstance(ended, Mapping):
        call["exit"] = ended.get("exit_code")


def _has_output(given: Mapping[str, Any]) -> bool:
    if given.get("rawOutput") is not None:
        return True
    meta = given.get("_meta")
    return isinstance(meta, Mapping) and any(
        meta.get(key) is not None
        for key in ("terminal_output", "terminal_output_delta", "terminal_exit")
    )


def _milliseconds(timestamp: str | None) -> float | None:
    if not timestamp:
        return None
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp() * 1000


def _usage(usage: Mapping[str, Any]) -> dict[str, int]:
    """A turn's usage as ACP's prompt answer gives it, in the common words: its input counted with
    what it read from and wrote to its cache."""
    read = int(usage.get("cachedReadTokens") or 0)
    written = int(usage.get("cachedWriteTokens") or 0)
    return {
        "input_tokens": int(usage.get("inputTokens") or 0) + read + written,
        "cached_input_tokens": read,
        "cache_write_input_tokens": written,
        "output_tokens": int(usage.get("outputTokens") or 0),
        "reasoning_output_tokens": int(usage.get("thoughtTokens") or 0),
    }


def _named(held: Mapping[str, Any], settled: Mapping[str, Any]) -> dict[str, Any]:
    """The model and effort a session holds, by the harness's displayed names, and which of the
    two its harness has ``moved`` from what the turn settled on."""
    pairs = {what: held.get(what) for what in ("model", "effort")}
    return {
        **{what: pair and (pair[1] or pair[0]) for what, pair in pairs.items()},
        "moved": [what for what, pair in pairs.items() if pair != settled.get(what)],
    }


def decode(records, *, source, state=None, tools=None):
    """The one decoder of a session's record, from wherever its records were read: the common view
    every reader takes, with each record's place, and null for a fact ACP does not say (when a
    response's first item came, a command's process, how many requests a turn made).

    An agent's text and thinking come in chunks, which are one message until a record of another
    kind, or of another message, comes. An agent's ``user_message_chunk`` carries ``"chunk": True``
    so a reader can tell mid-turn or replayed user chunks apart from a new prompt turn
    (``session/prompt``). A tool call is one call once it has ended, its reply beside
    it, and a shell's command, an edit's patch and each lab verb a command ran beside that; one
    still running when its turn's answer comes is a call with no reply. A turn's usage is its
    prompt's answer's, summed over its requests (``summed``); what its context holds, as each
    ``usage_update`` says it, is a ``window``. A message still in chunks at that answer waits for
    the client's next line, and is none where the client failed the turn on it (an agent that says
    its error as its model's last words, ``Facts.fails``). ``state`` keeps what that takes
    between reads of a file as it grows: the message in chunks or waiting, the calls not ended and
    when the first of them began (``begun``, which `session_program.EventCursor` reads), the model
    and effort the session was set to, its folder and the prompts not yet answered. A whole read
    (no ``state``) gives its last message at its end."""
    whole = state is None
    state = {} if state is None else state
    calls: dict[str, dict[str, Any]] = state.setdefault("calls", {})
    prompts: set[Any] = state.setdefault("prompts", set())

    def flush(held: str = "chunk"):
        chunk = state.pop(held, None)
        if chunk is None:
            return
        kind, base, texts = chunk
        text = "".join(texts)
        if kind == "agent_thought_chunk":
            yield {**base, "kind": "summary", "text": text}
        elif kind == "user_message_chunk":
            yield {**base, "kind": "message", "role": "user", "text": text, "chunk": True}
        else:
            yield {**base, "kind": "message", "role": "assistant", "text": text}

    def ended(call: Mapping[str, Any], base: Mapping[str, Any]):
        identity = call["toolCallId"]
        kind = call.get("kind") or "other"
        typed = _typed(call, state.get("codex_shell", False))
        yield {
            **call["base"],
            "kind": "call",
            "call_id": identity,
            "name": kind,
            "namespace": None,
            "arguments": typed,
        }
        if call.get("status") not in ("completed", "failed"):
            return
        parts = _texts(call.get("content"))
        if not parts and call.get("terminal"):
            parts = [call["terminal"]]
        raw = call.get("rawOutput")
        if not parts and isinstance(raw, Mapping):
            parts = [raw[key] for key in _OUTPUT_KEYS if isinstance(raw.get(key), str) and raw[key]]
        output = "".join(parts)
        if not parts and call.get("rawOutput") is not None:
            output = json.dumps(call["rawOutput"])
            parts = [output]
        yield {**base, "kind": "reply", "call_id": identity, "output": output, "parts": parts}
        timed = {
            **base,
            "item_id": identity,
            "item_type": kind,
            "started_at_ms": _milliseconds(call["base"]["timestamp"]),
            "completed_at_ms": _milliseconds(base["timestamp"]),
        }
        if kind in SHELLS:
            command, code = typed, _exit(call)
            yield {
                **timed,
                "kind": "command",
                "command": command,
                "cwd": state.get("cwd"),
                "exit_code": code,
                "duration": None,
                "process_id": None,
                "output_characters": len(output),
            }
            for operation in lab_cli.operations(command, output, code != 0, tools):
                yield {**timed, "kind": "operation", "call_id": identity, **operation}
        elif kind in WRITERS and call.get("status") == "completed":
            diffs = [each for each in call.get("content") or () if each.get("type") == "diff"]
            edit = json.dumps(diffs or call.get("rawInput"), ensure_ascii=False)
            yield {
                **timed,
                "kind": "patch",
                "sha256": hashlib.sha256(edit.encode()).hexdigest(),
                "characters": len(edit),
            }

    for record in records:
        if "document" not in record:
            yield from flush()
            yield {"kind": "diagnostic", "source": source, **record}
            continue
        row = record["document"]
        base = {
            "source": source,
            "start": record["start"],
            "end": record["end"],
            "timestamp": row.get("at"),
        }
        origin, message = row.get("from"), row.get("message") or {}
        method = message.get("method")
        params = message.get("params") or {}
        update = (params.get("update") or {}) if method == "session/update" else {}
        kind = update.get("sessionUpdate")
        chunked = kind in ("agent_message_chunk", "agent_thought_chunk", "user_message_chunk")
        chunk = state.get("chunk")
        said = state.get("said")
        if said is not None:
            # A turn's last words, held from its answer until the client says how it ended: those
            # it failed the turn on (``Facts.fails``) are its agent's error, not its model's.
            error = row.get("error") if origin in OURS else None
            if isinstance(error, Mapping) and "".join(said[2]).strip() == error.get("message"):
                state.pop("said")
            else:
                yield from flush("said")
        answer = origin == "agent" and method is None and message.get("id") in prompts
        if answer and chunk is not None and chunk[0] == "agent_message_chunk":
            state["said"], chunk = state.pop("chunk"), None
        if not chunked or chunk is None or chunk[0] != kind:
            yield from flush()
        if origin in OURS:
            if "cwd" in row:
                state["cwd"] = row["cwd"]
                agent = row.get("agent") or {}
                # Earlier codex-acp records have the command as typed, even a literal bash -lc.
                version = str(agent.get("version")).split(".")
                state["codex_shell"] = (
                    agent.get("name") == "@agentclientprotocol/codex-acp"
                    and len(version) == 3
                    and all(part.isdecimal() for part in version)
                    and tuple(map(int, version)) >= (2, 16, 1)
                )
                yield {
                    **base,
                    "kind": "session",
                    "id": None,
                    "cli_version": agent.get("version"),
                    "model_provider": None,
                    "instructions_characters": None,
                    "instructions_sha256": None,
                }
            if "model" in row or "effort" in row:
                state["model"], state["effort"] = row.get("model"), row.get("effort")
                held = row.get("held")
                if "asked" in row:
                    state["settled"] = held
                yield {
                    **base,
                    "kind": "context",
                    "model": row.get("model"),
                    "effort": row.get("effort"),
                    "held": held and _named(held, state["settled"]),
                    "context": {},
                }
            if "error" in row:
                error = row["error"] or {}
                yield {
                    **base,
                    "kind": "transport_error",
                    "error_kind": str(error.get("status") or "error"),
                    "message": str(error.get("message") or ""),
                }
        elif origin == "client" and method == "initialize":
            # A turn starts: a call the last one's cut left unanswered is a call, with no reply.
            for identity in list(calls):
                yield from ended(calls.pop(identity), base)
        elif origin == "client" and method == "session/prompt":
            prompts.add(message.get("id"))
            yield {
                **base,
                "kind": "message",
                "role": "user",
                "text": "".join(_texts(params.get("prompt"))),
            }
        elif chunked:
            if kind in ("agent_thought_chunk", "agent_message_chunk"):
                for other in calls.values():
                    if not other["started"]:
                        other["base"] = base
            texts = _texts(update.get("content"))
            if state.get("chunk") is None:
                state["chunk"] = (kind, base, [])
            state["chunk"][2].extend(texts)
        elif kind in ("tool_call", "tool_call_update") or method == "session/request_permission":
            # A permission request names its call, and says why it asks in its content, which is
            # no output of the call's.
            given = (
                update
                if method == "session/update"
                else {
                    key: value
                    for key, value in (params.get("toolCall") or {}).items()
                    if key not in ("content", "status")
                }
            )
            identity = given.get("toolCallId")
            if identity is None:
                continue
            status = given.get("status")
            terminal = status in ("completed", "failed")
            output = _has_output(given)
            starts = status == "in_progress" or method == "session/request_permission"
            if method == "session/update" and not starts and not output and not terminal:
                for other in calls.values():
                    if not other["started"]:
                        other["base"] = base
            if identity not in calls:
                call = calls[identity] = {
                    "toolCallId": identity,
                    "base": base,
                    "started": starts or output or terminal,
                }
            else:
                call = calls[identity]
                if not call["started"]:
                    if output or terminal:
                        call["started"] = True
                    else:
                        call["base"] = base
                        if starts:
                            call["started"] = True
            _terminal(call, given)
            call.update({key: value for key, value in given.items() if value is not None})
            if call.get("status") in ("completed", "failed"):
                yield from ended(calls.pop(identity), base)
        elif kind == "usage_update":
            # ACP's own usage, any agent's that sends it, as it sends it: the tokens its context
            # holds of its window's, and what the session has cost so far, where it says that.
            cost = update.get("cost") or {}
            yield {
                **base,
                "kind": "window",
                "used": update.get("used"),
                "size": update.get("size"),
                "cost": cost.get("amount"),
                "currency": cost.get("currency"),
            }
        elif kind is not None and kind not in _QUIET:
            yield {**base, "kind": "unread", "what": f"session/update {kind}"}
        elif answer:
            prompts.discard(message.get("id"))
            for identity in list(calls):
                yield from ended(calls.pop(identity), base)
            usage = (message.get("result") or {}).get("usage")
            if isinstance(usage, Mapping):
                yield {
                    **base,
                    "kind": "usage",
                    # A turn's, summed over its requests: no one request's context.
                    "summed": True,
                    "response_id": f"{source}@{record['start']}",
                    "model": state.get("model"),
                    "effort": state.get("effort"),
                    "usage": _usage(usage),
                }
    began = (call["base"]["timestamp"] for call in calls.values())
    state["begun"] = min((at for at in began if at), default=None)
    if whole:
        yield from flush()
        yield from flush("said")
        # A call its turn's cut left unanswered is a call, with no reply.
        for identity in list(calls):
            yield from ended(calls.pop(identity), base)


def thread_file(name: str) -> bool:
    """Whether a file a session's folder names is its record: by its path in that folder, or in a
    folder that holds it, as a run's evidence names it."""
    return f"/{THREAD}" in f"/{name}" and name.removesuffix(".zst").endswith(".jsonl")


def typed_commands(call: Mapping[str, Any]) -> list[str]:
    return [str(call.get("arguments") or "")] if call.get("name") in SHELLS else []


def _adapter(
    name: str,
    command: str,
    prefix: str,
    *,
    shell: tuple[str, ...] = (),
    provider: str | None = None,
) -> Adapter:
    """The record of a harness whose sessions are read by their record alone."""
    return Adapter(
        name=name,
        command=command,
        prefix=prefix,
        shell=shell,
        decode=decode,
        thread_file=thread_file,
        typed_commands=typed_commands,
        shells=SHELLS,
        writers=WRITERS,
        waits=WAITS,
        provider=provider,
    )


ANTIGRAVITY = _adapter(
    "Antigravity",
    "antigravity",
    "antigravity:",
    shell=(
        "AGY_CLI_*",
        "ANTIGRAVITY_*",
        "GEMINI_API_KEY",
        "GOOGLE_GEMINI_BASE_URL",
        "GIT_EDITOR",
        "GIT_PAGER",
        "PAGER",
        "TERM",
    ),
    provider="google",
)
# Cursor's CLI, which sets no variable of its own in its shell.
CURSOR = _adapter("Cursor", "cursor-agent", "cursor:")
# OpenCode gives each command it runs its environment whole, with its own variables beside it.
OPENCODE = _adapter(
    "OpenCode",
    "opencode",
    "opencode:",
    shell=(
        "AGENT",
        "AI_AGENT",
        "NO_PROXY",
        "no_proxy",
        "OPENCODE",
        "OPENCODE_*",
        "TERM",
        "XDG_DATA_HOME",
    ),
)
ADAPTERS = (ANTIGRAVITY, CURSOR, OPENCODE)


@functools.cache
def named(word: str) -> Adapter:
    """The record of any harness that speaks ACP, by the ``word`` its computer's person added it by
    (``durin.harness.harnesses``): what ACP says of it is all our end knows."""
    return _adapter(word, word, f"{word}:")


__all__ = [
    "ADAPTERS",
    "ANTIGRAVITY",
    "CURSOR",
    "OPENCODE",
    "OURS",
    "decode",
    "named",
    "rollouts",
    "thread_file",
    "typed_commands",
]
