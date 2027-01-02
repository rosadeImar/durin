"""Claude Code, the harness of every ``claude-`` model (``durin.harness.adapter``), and the reader
of its own files (``decode``). Its labs start through the ACP project's adapter, as its facts say
(``durin.harness.harnesses``), and the session's transcript is our client's record
(``durin.harness.acp``); its own files, in the folder of its own in the session's home, are read
for each request's usage, which the record, a turn a line, does not say.

They are one file for each thread, ``projects/<folder>/<session id>.jsonl``: an assistant record for
each content block, with its message's id and real usage, and ``cost-state`` records, the session's
usage by model added up across its turns, resumes and compactions, written as a turn ends.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from durin import _json as json
from durin.harness.adapter import OWN, Adapter
from durin.session import lab_cli

# Its tools by what a reader makes of them: the shell, the tools that write a lab's files, and
# those that wait (none: a lab waits by ending its turn).
SHELLS = frozenset({"Bash"})
WRITERS = frozenset({"Edit"})
WAITS: frozenset[str] = frozenset()
# The prefix of a grade tool's name, as Claude Code names an MCP server's tools, in a session from
# before a lab's verbs were commands.
_GRADE = "mcp__grade__"
# The variables it and its ACP adapter, a program Bun built, set in its lab's shell beside what the
# room gives it (``Adapter.shell``).
SHELL = (
    "AI_AGENT",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "BASH_MAX_TIMEOUT_MS",
    "BUN_ENABLE_CRASH_REPORTING",
    "CLAUDECODE",
    "CLAUDE_*",
    "COREPACK_ENABLE_AUTO_PIN",
    "DISABLE_AUTOUPDATER",
    "DISABLE_ERROR_REPORTING",
    "DISABLE_TELEMETRY",
    "GIT_EDITOR",
    "NoDefaultCurrentDirectoryInExePath",
    "SHELL",
)
# The model its own words in place of an answer name.
_SYNTHETIC = "<synthetic>"


def rollouts(directory: Path) -> list[Path]:
    """A session's files of Claude Code's own, written plain or compressed where its seal left
    them: its thread's, and a fork's copy of its parent's under its own id. Its helpers' threads
    lie deeper, and what they used is in its own file's ``cost-state``."""
    return sorted(
        path
        for path in (directory / OWN / "projects").glob("*/*")
        if path.name.endswith((".jsonl", ".jsonl.zst")) and not path.name.startswith(".")
    )


def thread_file(name: str) -> bool:
    """Whether a file a session's folder names is one of Claude Code's own."""
    return f"{OWN}/projects/" in name and name.removesuffix(".zst").endswith(".jsonl")


# A cost-state's counts by model, as a response's usage gives them.
_COUNTS = (
    "inputTokens",
    "cacheReadInputTokens",
    "cacheCreationInputTokens",
    "outputTokens",
    "thinkingTokens",
)


def _counts(usage: Mapping[str, Any]) -> dict[str, int]:
    """A response's usage as a ``cost-state`` counts it."""
    details = usage.get("output_tokens_details") or {}
    return {
        "inputTokens": int(usage.get("input_tokens") or 0),
        "cacheReadInputTokens": int(usage.get("cache_read_input_tokens") or 0),
        "cacheCreationInputTokens": int(usage.get("cache_creation_input_tokens") or 0),
        "outputTokens": int(usage.get("output_tokens") or 0),
        "thinkingTokens": int(details.get("thinking_tokens") or 0),
    }


def _usage(counts: Mapping[str, int]) -> dict[str, int]:
    """Usage in our words: ``input_tokens`` is every token sent, Anthropic's uncached input with
    what was read from the cache and what was written to it."""
    read, written = counts["cacheReadInputTokens"], counts["cacheCreationInputTokens"]
    return {
        "input_tokens": counts["inputTokens"] + read + written,
        "cached_input_tokens": read,
        "cache_write_input_tokens": written,
        "output_tokens": counts["outputTokens"],
        "reasoning_output_tokens": counts["thinkingTokens"],
    }


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _milliseconds(timestamp: str | None) -> float | None:
    """A record's time, ISO 8601 with its zone, in milliseconds since the epoch."""
    if not timestamp:
        return None
    return (datetime.fromisoformat(timestamp) - _EPOCH) / timedelta(milliseconds=1)


def _typed(name: str, arguments: Mapping[str, Any]) -> str:
    """What the model typed in a call: the shell's command, an edit's new text, or else the
    tool's arguments as JSON."""
    if name in SHELLS:
        return str(arguments.get("command", ""))
    if name in WRITERS:
        return str(arguments.get("new_string", ""))
    return json.dumps(arguments, ensure_ascii=False)


def _text(content: Any) -> list[str]:
    """A message's or a tool result's text, part by part."""
    if isinstance(content, str):
        return [content]
    return [
        part.get("text", "")
        for part in content or ()
        if isinstance(part, dict) and part.get("type") == "text"
    ]


def decode(records, *, source, state=None, tools=None):
    """The one decoder of a Claude Code session file, from wherever its records were read: the
    common view Codex's ``decode`` gives, with each record's place, and null for a fact Claude Code
    does not record (when a response's first item came, a command's process).

    A request is a message id: each of its blocks is a record, written together as it ends with
    the message's whole usage, and its ``usage`` follows its last block. A compaction's requests
    write no message: their usage is what the session's next ``cost-state`` adds past the messages
    since the last one, given as a ``usage`` of its own. Rows marked ``inherited`` are a fork's
    parent's and say nothing, but their last ``cost-state`` is where the fork's own begins.
    ``state`` keeps what that takes between reads of a file as it grows: the last ``cost-state``,
    the usage given since, the calls not yet answered and the instructions of each request shape."""
    state = {} if state is None else state
    pending: list[Any] = []

    def flush():
        if not pending:
            return
        base, identity, counts, model = pending
        pending.clear()
        if state.get("message") == identity:
            return  # an earlier read gave it
        state["message"] = identity
        since = state.setdefault("since", {}).setdefault(model, dict.fromkeys(_COUNTS, 0))
        for key in _COUNTS:
            since[key] += counts[key]
        yield {
            **base,
            "kind": "usage",
            "response_id": identity,
            "model": model,
            "usage": _usage(counts),
        }

    for record in records:
        if "document" not in record:
            yield from flush()
            yield {"kind": "diagnostic", "source": source, **record}
            continue
        row = record["document"]
        kind, message = row.get("type"), row.get("message") or {}
        inherited = bool(row.get("inherited"))
        answer = kind == "assistant" and not inherited and message.get("model") != _SYNTHETIC
        if not (answer and pending and pending[1] == message.get("id")):
            yield from flush()
        if row.get("timestamp"):
            state["at"] = row["timestamp"]
        base = {
            "source": source,
            "start": record["start"],
            "end": record["end"],
            "timestamp": row.get("timestamp") or state.get("at"),
        }
        if kind == "api-request-shape":
            system = "\n\n".join(_text((row.get("shape") or {}).get("system")))
            state.setdefault("shapes", {})[row.get("shapeHash")] = (
                len(system),
                hashlib.sha256(system.encode()).hexdigest(),
            )
        elif kind == "cost-state":
            counts = {
                model: {key: int(found.get(key) or 0) for key in _COUNTS}
                for model, found in (row.get("modelUsage") or {}).items()
            }
            for model, found in counts.items() if not inherited else ():
                before = state.get("counts", {}).get(model, {})
                given = state.get("since", {}).get(model, {})
                rest = {
                    key: max(found[key] - before.get(key, 0) - given.get(key, 0), 0)
                    for key in _COUNTS
                }
                if any(rest.values()):
                    yield {
                        **base,
                        "kind": "usage",
                        "response_id": f"cost-state@{record['start']}/{model}",
                        "model": model,
                        "usage": _usage(rest),
                    }
            state["counts"], state["since"] = counts, {}
        if inherited:
            continue
        if kind == "api-request":
            params = row.get("params") or {}
            shape = row.get("shapeHash")
            if shape != state.get("shape") and shape in state.get("shapes", {}):
                state["shape"] = shape
                characters, digest = state["shapes"][shape]
                yield {
                    **base,
                    "kind": "session",
                    "instructions_characters": characters or None,
                    "instructions_sha256": digest if characters else None,
                    "id": row.get("sessionId"),
                    "cli_version": row.get("version"),
                    "model_provider": None,
                }
            yield {**base, "kind": "input"}
            yield {
                **base,
                "kind": "context",
                "model": params.get("model"),
                "effort": (params.get("output_config") or {}).get("effort"),
                "context": {},
            }
        elif kind == "assistant" and not answer:
            for words in _text(message.get("content")):
                yield {
                    **base,
                    "kind": "native_notice",
                    "message": words,
                    "error_kind": "synthetic",
                    "classification": "unclassified",
                    "classification_basis": "Claude Code's own words in place of an answer",
                }
        elif kind == "assistant":
            yield from _answer(base, message, state)
            usage = _counts(message.get("usage") or {})
            pending[:] = [base, message.get("id"), usage, message.get("model")]
        elif kind == "user" and row.get("isCompactSummary"):
            summary = "".join(_text(message.get("content")))
            yield {
                **base,
                "kind": "compacted",
                "replacement_messages": None,
                "replacement": [(len(summary), summary[:64])],
                "summary_characters": len(summary),
                "summary_sha256": hashlib.sha256(summary.encode()).hexdigest(),
            }
        elif kind == "user":
            content = message.get("content")
            if words := _text(content):
                yield {**base, "kind": "message", "role": "user", "text": "".join(words)}
            for block in content if isinstance(content, list) else ():
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    yield from _result(row, base, block, state, tools)
        elif kind == "system" and row.get("subtype") == "api_error":
            error = row.get("error") or {}
            yield {
                **base,
                "kind": "transport_error",
                "error_kind": str(error.get("status") or "api_error"),
                "message": error.get("formatted") or error.get("message") or "",
            }
    yield from flush()


def _answer(base: dict[str, Any], message: Mapping[str, Any], state: dict[str, Any]):
    """An answer's blocks: what the model wrote, its thinking as Claude Code records it (a
    summary, or nothing where it withheld it) and each call it made."""
    for block in message.get("content") or ():
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            yield {**base, "kind": "message", "role": "assistant", "text": block["text"]}
        elif block.get("type") in {"thinking", "redacted_thinking"}:
            yield {**base, "kind": "summary", "text": block.get("thinking") or ""}
        elif block.get("type") == "tool_use":
            name, arguments = block.get("name") or "", block.get("input") or {}
            state.setdefault("calls", {})[block["id"]] = (name, arguments, base["timestamp"])
            yield {
                **base,
                "kind": "call",
                "call_id": block["id"],
                "name": name.removeprefix(_GRADE),
                "namespace": _GRADE.removesuffix("__") if name.startswith(_GRADE) else None,
                "arguments": _typed(name, arguments),
            }
        else:
            yield {**base, "kind": "unread", "what": f"assistant {block.get('type')}"}


_EXIT = re.compile(r"Exit code (\d+)")


def _result(
    row: Mapping[str, Any],
    base: dict[str, Any],
    block: Mapping[str, Any],
    state: dict[str, Any],
    tools,
):
    """A tool's result: its reply, and what the call it answers did, by its tool: a command the
    shell ran, an edit, or a grade tool's operation."""
    parts = _text(block.get("content"))
    output = "".join(parts)
    identity, failed = block.get("tool_use_id"), bool(block.get("is_error"))
    yield {**base, "kind": "reply", "call_id": identity, "output": output, "parts": parts}
    name, arguments, called = state.get("calls", {}).pop(identity, ("", {}, None))
    timed = {
        **base,
        "item_id": identity,
        "item_type": name,
        "started_at_ms": _milliseconds(called),
        "completed_at_ms": _milliseconds(row.get("timestamp")),
    }
    if name in SHELLS:
        # A command that failed says its exit code; one that ran whole exited 0; one cut short
        # (a pause, its time limit) or refused said none.
        code = _EXIT.match(output) if failed else None
        result = row.get("toolUseResult")
        whole = not failed and isinstance(result, dict) and not result.get("interrupted")
        exit_code = int(code[1]) if code else 0 if whole else None
        yield {
            **timed,
            "kind": "command",
            "command": arguments.get("command"),
            "cwd": row.get("cwd"),
            "exit_code": exit_code,
            "duration": None,
            "process_id": None,
            "output_characters": len(output),
        }
        # Each verb of the lab's it ran, as a grade tool's call reads, by what it printed.
        for operation in lab_cli.operations(
            command_line(arguments.get("command")), output, exit_code != 0, tools
        ):
            yield {**timed, "kind": "operation", "call_id": identity, **operation}
    elif name in WRITERS and not failed:
        # An edit is kept as its digest and size, the way call text is.
        edit = json.dumps(arguments, ensure_ascii=False)
        yield {
            **timed,
            "kind": "patch",
            "sha256": hashlib.sha256(edit.encode()).hexdigest(),
            "characters": len(edit),
        }
    elif name.startswith(_GRADE):
        structured = (row.get("mcpMeta") or {}).get("structuredContent")
        yield {
            **timed,
            "kind": "operation",
            "call_id": identity,
            "tool": name.removeprefix(_GRADE),
            "arguments": dict(arguments),
            "result": {
                "content": [{"type": "text", "text": part} for part in parts],
                **({} if structured is None else {"structuredContent": structured}),
            },
            "error": output if failed else None,
        }


def command_line(command: Any) -> str:
    """A decoded command as its shell was given it, which is how Claude Code records it; what a
    malformed call gave in its place is no command."""
    return command if isinstance(command, str) else ""


def typed_commands(call: Mapping[str, Any]) -> list[str]:
    """The shell command a decoded call ran: a shell call's own."""
    return [str(call.get("arguments") or "")] if call.get("name") in SHELLS else []


ADAPTER = Adapter(
    name="Claude Code",
    command="claude",
    prefix="claude-",
    shell=SHELL,
    decode=decode,
    thread_file=thread_file,
    typed_commands=typed_commands,
    shells=SHELLS,
    writers=WRITERS,
    waits=WAITS,
    provider="anthropic",
    own=rollouts,
)
