"""Codex, the harness of every model no other runs (``durin.harness.adapter``), and the reader of
its own files, its rollouts (``decode``). Its labs start through the ACP project's adapter, as its
facts say (``durin.harness.harnesses``), and the session's transcript is our client's record
(``durin.harness.acp``); its rollouts, in the folder of its own in the session's home, are read for
each request's usage, which the record, a turn a line, does not say.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from durin import _json as json
from durin.harness.adapter import OWN, Adapter
from durin.session import lab_cli

# Its tools by what a reader makes of them: the shell, the tools that write a lab's files, and
# those that wait.
SHELLS = frozenset({"exec_command", "local_shell", "shell", "local_shell_call"})
WRITERS = frozenset({"apply_patch"})
WAITS = frozenset({"wait", "sleep"})
# The response items that hold no call, reply or message of the loop's. One of no kind read here may
# be a call, whose time would read as its model's, so it is an ``unread`` event.
_READ = frozenset({"reasoning", "additional_tools", "compaction", "compaction_summary"})
# The variables it sets in its lab's shell beside what the room gives it (``Adapter.shell``).
SHELL = (
    "CODEX_*",
    "COLORTERM",
    "GH_PAGER",
    "GIT_PAGER",
    "LANG",
    "LC_ALL",
    "NO_COLOR",
    "PAGER",
    "TERM",
)
# What a code-mode script typed for the shell.
_COMMAND = re.compile(r"cmd\"?\s*:\s*\"((?:[^\"\\]|\\.)*)\"", re.S)


def rollouts(directory: Path, home: str = OWN) -> list[Path]:
    """A session's rollout files, in order, in the folder of Codex's own in its home, or in
    ``home``, another folder of ``directory``: the live ones and the packed ones sealing leaves."""
    folder = directory / home / "sessions"
    found = sorted(folder.rglob("rollout-*.jsonl*")) if folder.is_dir() else []
    return [
        path
        for path in found
        if not path.name.startswith(".") and not path.name.endswith("sealed-link.zst")
    ]


def thread_file(name: str) -> bool:
    """Whether a file a session's folder names is one of its rollouts."""
    return Path(name).name.startswith("rollout-") and ".jsonl" in Path(name).name


def _unescaped(text: str) -> str:
    """Typed text arrives inside a string of a script, sometimes nested once."""
    return (
        text.replace("\\\\n", "\n")
        .replace("\\n", "\n")
        .replace('\\"', '"')
        .replace("\\'", "'")
        .replace("\\\\", "\\")
    )


def command_line(command: Any) -> str:
    """A decoded command as its shell was given it: the script of a shell's argv (``-c`` or
    ``-lc``), the words of any other argv joined, or the text of one recorded as text."""
    command = command or []
    if isinstance(command, str):
        return command
    return command[2] if len(command) >= 3 and command[1] in ("-c", "-lc") else " ".join(command)


def typed_commands(call: Mapping[str, Any]) -> list[str]:
    """The shell commands a decoded call's script ran, in order."""
    return [_unescaped(found) for found in _COMMAND.findall(str(call.get("arguments") or ""))]


def decode(records, *, source, state=None, tools=None):
    """The one decoder of a Codex session's records, from wherever they were read: the common
    visible view of what the model said, called and was told, with each record's place. A Codex
    record says all it means alone, but for a response's usage, whose model is its turn's: the
    model the file's last ``turn_context`` names, which ``state`` keeps between reads.

    Reasoning content and encrypted payloads are deliberately absent. A supplied
    reasoning summary keeps its wire meaning; it is never treated as full reasoning.
    A result keeps each of its parts: the runtime's status and each text() a code-mode
    script printed.
    """
    state = {} if state is None else state
    for record in records:
        if "document" not in record:
            yield {"kind": "diagnostic", "source": source, **record}
            continue
        row = record["document"]
        payload = row.get("payload", {})
        if row.get("inherited") or not isinstance(payload, dict):
            continue
        base = {
            "source": source,
            "start": record["start"],
            "end": record["end"],
            "timestamp": row.get("timestamp"),
        }
        kind, subtype = row.get("type"), payload.get("type")
        if kind == "item.completed" and (row.get("item") or {}).get("type") == "error":
            message = row["item"].get("message", "")
            yield {
                **base,
                "kind": "native_notice",
                "message": message,
                "error_kind": "item.error",
                "classification": "long_thread_warning"
                if message.startswith("Heads up: Long threads")
                else "unclassified",
                "classification_basis": (
                    "versioned text pattern; native item.error does not establish transport failure"
                ),
            }
        elif kind == "session_meta":
            instructions = payload.get("base_instructions") or {}
            instructions = (
                instructions.get("text", "")
                if isinstance(instructions, dict)
                else str(instructions)
            )
            yield {
                **base,
                "kind": "session",
                "instructions_characters": len(instructions) if instructions else None,
                "instructions_sha256": hashlib.sha256(instructions.encode()).hexdigest()
                if instructions
                else None,
                **{key: payload.get(key) for key in ("id", "cli_version", "model_provider")},
            }
        elif kind == "turn_context":
            state["model"] = payload.get("model")
            yield {
                **base,
                "kind": "context",
                "model": payload.get("model"),
                "effort": payload.get("effort"),
                "context": {
                    key: payload[key]
                    for key in (
                        "cwd",
                        "approval_policy",
                        "sandbox_policy",
                        "model_context_window",
                        "truncation_policy",
                    )
                    if key in payload
                },
            }
        elif kind == "compacted":
            summary = payload.get("message") or ""
            history = payload.get("replacement_history")
            yield {
                **base,
                "kind": "compacted",
                "replacement_messages": len(history) if isinstance(history, list) else None,
                # What a compaction hands back, by size and opening, the way call text is kept.
                "replacement": [
                    (len(text), text[:64])
                    for text in (
                        "".join(
                            part.get("text", "")
                            for part in item.get("content", ())
                            if isinstance(part, dict)
                        )
                        for item in (history if isinstance(history, list) else ())
                        if isinstance(item, dict)
                    )
                ],
                "summary_characters": len(summary),
                "summary_sha256": hashlib.sha256(summary.encode()).hexdigest()
                if isinstance(summary, str)
                else None,
            }
        elif kind in {"truncated", "context_truncated"}:
            yield {**base, "kind": "truncation"}
        elif kind == "token_usage_record":
            yield {
                **base,
                "kind": "usage",
                "response_id": payload.get("response_id"),
                "model": state.get("model"),
                "usage": payload.get("usage", {}),
            }
        elif kind == "event_msg":
            if subtype == "task_started":
                yield {**base, "kind": "input"}
            elif subtype == "token_count":
                yield {
                    **base,
                    "kind": "token_count",
                    "info": payload.get("info"),
                }
            elif subtype == "item_completed":
                item = payload.get("item") or {}
                timed = {
                    **base,
                    "item_id": item.get("id"),
                    "item_type": item.get("type"),
                    "started_at_ms": payload.get("started_at_ms"),
                    "completed_at_ms": payload.get("completed_at_ms"),
                }
                if item.get("type") in {"Reasoning", "AgentMessage"}:
                    yield {**timed, "kind": "first_item"}
                elif item.get("type") == "CommandExecution":
                    # ``cwd`` is the folder the shell ran it in, a ``file://`` URL. What it printed
                    # is kept as its size, the way call text is.
                    printed = item.get("aggregated_output")
                    command = item.get("command")
                    yield {
                        **timed,
                        "kind": "command",
                        "command": command,
                        **{
                            key: item.get(key)
                            for key in ("cwd", "exit_code", "duration", "process_id")
                        },
                        "output_characters": None if printed is None else len(printed),
                    }
                    # Each verb of the lab's it ran, as a grade tool's call reads, by what it
                    # printed.
                    for operation in lab_cli.operations(
                        command_line(command),
                        printed or "",
                        item.get("exit_code") not in (None, 0),
                        tools,
                    ):
                        yield {**timed, "kind": "operation", "call_id": item.get("id"), **operation}
                elif item.get("type") == "McpToolCall":
                    yield {
                        **timed,
                        "kind": "operation",
                        "call_id": item.get("id"),
                        **{key: item.get(key) for key in ("tool", "arguments", "result", "error")},
                    }
                elif item.get("type") == "FileChange":
                    # A patch is kept as its digest and size, the way call text is.
                    changes = json.dumps(item.get("changes"), ensure_ascii=False)
                    yield {
                        **timed,
                        "kind": "patch",
                        "sha256": hashlib.sha256(changes.encode()).hexdigest(),
                        "characters": len(changes),
                    }
        elif kind == "response_item":
            created = (payload.get("internal_chat_message_metadata_passthrough") or {}).get(
                "create_time"
            )
            if isinstance(created, (int, float)):
                yield {**base, "kind": "first_item", "started_at_ms": created * 1000}
            if subtype in {"function_call", "custom_tool_call"}:
                yield {
                    **base,
                    "kind": "call",
                    "call_id": payload.get("call_id"),
                    "name": payload.get("name"),
                    "namespace": payload.get("namespace"),
                    "arguments": payload.get("arguments", payload.get("input", "")),
                }
            elif subtype in {"function_call_output", "custom_tool_call_output"}:
                output = payload.get("output", "")
                if isinstance(output, list):
                    parts = [part.get("text", "") for part in output if isinstance(part, dict)]
                    output = "".join(parts)
                else:
                    parts = [output] if isinstance(output, str) else []
                yield {
                    **base,
                    "kind": "reply",
                    "call_id": payload.get("call_id"),
                    "output": output,
                    "parts": parts,
                }
            elif subtype == "message":
                yield {
                    **base,
                    "kind": "message",
                    "role": payload.get("role"),
                    "text": "".join(
                        p.get("text", "") for p in payload.get("content", []) if isinstance(p, dict)
                    ),
                }
            elif subtype == "reasoning" and payload.get("summary"):
                yield {
                    **base,
                    "kind": "summary",
                    "text": "\n".join(
                        p.get("text", "") for p in payload["summary"] if isinstance(p, dict)
                    ),
                }
            elif subtype == "tool_search_output":
                yield {**base, "kind": "tool_listing", "tools": payload.get("tools", [])}
            elif subtype not in _READ:
                yield {**base, "kind": "unread", "what": f"{kind} {subtype}"}
        elif kind in {"error", "turn.failed"}:
            yield {
                **base,
                "kind": "transport_error",
                "error_kind": (row.get("error") or {}).get("code") or kind,
                "message": row.get("message") or (row.get("error") or {}).get("message", ""),
            }


ADAPTER = Adapter(
    name="Codex",
    command="codex",
    prefix=None,
    shell=SHELL,
    decode=decode,
    thread_file=thread_file,
    typed_commands=typed_commands,
    shells=SHELLS,
    writers=WRITERS,
    waits=WAITS,
    own=rollouts,
)
