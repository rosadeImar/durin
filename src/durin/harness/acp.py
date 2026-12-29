"""Every harness that speaks the Agent Client Protocol (ACP), as the table has it: the row of
facts that says one (``Harness``), the record the table reads of it (``adapter``), and the one
reader of what the client of its turns keeps (``decode``).

ACP (agentclientprotocol.com) is JSON-RPC over an agent's stdin and stdout, made for one client to
drive any coding agent; a harness is a row, what ACP does not say of it. A lab's turn is one process
of our client (``durin.harness.acp_client``), the lab's first word: it starts the harness's ACP,
drives one message, and keeps each message of the turn as a line of the session's record,
``native-home/acp/<session id>.jsonl`` in the session's folder, which every reader of the session
reads through ``decode``. On stdout, which the session keeps as ``events.jsonl``, it says the
session it ran and how the turn ended (``thread_of``, ``failure``, ``refusal``).
"""

from __future__ import annotations

import functools
import hashlib
import os
import shlex
import shutil
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from durin import __version__
from durin import _json as json
from durin.harness import harnesses
from durin.harness.adapter import Adapter, Login, found, harness_of
from durin.session import lab_cli, session_program
from durin.session.reading import jsonl_records

# Where a session's record lies in its folder, and what of the session's home a seal keeps: the
# record, and for an adapter its harness's own thread (``adapter``). The rest of the home is its
# harness's, kept only as a cache.
HOME = "native-home"
THREAD = f"{HOME}/acp/"
# Who a line of the record is from: `agent`, what the harness said; `client`, what our client sent
# it; and our client's own notes of the session (where it started, its model, how its turn ended),
# `durin`, which a session recorded before 2.0.0 says as `rosa-local`.
OURS = ("durin", "rosa-local")
# The empty folder of its own a single-shot session runs in, in its session's folder.
EMPTY = "empty"
# What an adapter's harness's own evidence gives a session's in place of the record's: its usage.
PRICED = ("response_usage", "usage", "usage_models")
# The client of a turn, run as a file.
CLIENT = Path(__file__).with_name("acp_client.py")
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


@dataclass(frozen=True, slots=True)
class Ignored:
    """What keeps its tools out of a session (``Harness.toolless``), where a harness takes it apart
    from its variables (``Harness.environment``): arguments of its ACP's command, and what its
    session is opened with beside ACP's own (``_meta``)."""

    arguments: tuple[str, ...] = ()
    meta: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True, eq=False)
class Harness:
    """One harness that speaks ACP, as what ACP does not say of it: its name in the charter; its
    command, the first word of its ACP's, which a computer finds as it has it (``adapter.found``),
    and the arguments that start its ACP (``{session}`` names the session's own home); the word
    its models' names start with (``Adapter.prefix``), which a run names its model by and which
    the client takes off before it tells the agent its model (none for an adapter, whose models
    keep their names); its arguments that switch its own sandbox off, and the session mode whose
    approvals and sandbox are off; the mode in which it asks before it acts, or acts on nothing,
    where it does not by default (``asking``), and its switch to give a session no tools, if taken
    apart from its variables (``toolless``), both a single-shot session's (``launch``); a person's
    login to it (``Login``); the variables it sets in its lab's shell beside what the room gives it
    (``Adapter.shell``); its provider (``Adapter.provider``), where it finds its URL (``model``),
    and how a folder of the session's own is laid to call the one a session is given
    (``Adapter.provided``), else None for one that calls only its vendor's servers; for an ACP
    adapter of a harness that has none of its own, the variable that names the harness to it with
    the harness's command (``runs``), and where it keeps its thread in its home (``thread``, its
    ``Adapter.thread`` there), with its ``Adapter.helpers``; the
    variables its start sets, given the model and effort its session names, whether it has tools and
    the session's folder (``environment``: Codex's switch that gives a session no tools among them);
    and, for one that ends a failed turn as though its model had answered, its error said as the
    model's last words, the words that say so (``fails``, a regular expression the client matches at
    their start, with the status its provider refused with among them), or the update it sends as
    its turn fails (``failing``, which an update it sends during the turn holds where it has each of
    its keys with a value that holds the pattern's), so that its words fail the turn whatever they
    are."""

    name: str
    command: str
    serve: tuple[str, ...]
    prefix: str
    login: Login
    sandbox_off: tuple[str, ...] = ()
    mode: str | None = None
    asking: str | None = None
    toolless: Ignored = Ignored()
    shell: tuple[str, ...] = ()
    provider: str | None = None
    model: Callable[[Any], str] | None = None
    provided: Callable[[Path, Any], dict[str, str]] | None = None
    runs: tuple[str, str] | None = None
    thread: str | None = None
    helpers: str | None = None
    environment: Callable[[str | None, str | None, bool, Path], Mapping[str, str]] | None = None
    fails: str | None = None
    failing: Mapping[str, Any] | None = None


# What the session reads of it: the turn's stream and the session's record.


def _stream(directory: Path) -> Iterator[Mapping[str, Any]]:
    events = directory / "events.jsonl"
    if events.is_file():
        for record in jsonl_records(events):
            if "document" in record:
                yield record["document"]


def thread_of(directory: Path) -> str | None:
    """The session a lab runs: the one its first turn opened, None before one has."""
    return next((row["id"] for row in _stream(directory) if row.get("type") == "thread"), None)


def _ending(directory: Path) -> Mapping[str, Any] | None:
    ends = [row for row in _stream(directory) if row.get("type") in ("end", "error")]
    return ends[-1] if ends else None


def failure(directory: Path) -> str | None:
    """Why a session's last turn failed, as its client said it, or None where it did not."""
    last = _ending(directory)
    return None if last is None or last["type"] != "error" else str(last["message"])


def refusal(directory: Path) -> str | None:
    """The provider's momentary refusal, by HTTP status or by name, or None."""
    last = _ending(directory)
    if last is None or last["type"] != "error":
        return None
    status = last.get("status")
    if last.get("momentary") or (isinstance(status, int) and (status == 429 or status >= 500)):
        return str(last["message"])
    return None


def rollouts(directory: Path) -> list[Path]:
    """A session's records, plain or compressed where its seal left them."""
    return sorted(
        path
        for path in (directory / THREAD).glob("*")
        if path.name.endswith((".jsonl", ".jsonl.zst")) and not path.name.startswith(".")
    )


def thread_file(name: str) -> bool:
    """Whether a file a session's folder names is its record: by its path in that folder, or in a
    folder that holds it, as a run's evidence names it (``codex-sessions/PROPOSAL/...``), which the
    run's profile reads."""
    return f"/{THREAD}" in f"/{name}" and name.removesuffix(".zst").endswith(".jsonl")


def thread_files(home: Path, thread: str) -> list[Path]:
    """None: a session's record is in its own folder, whatever home its harness shares."""
    return []


def clear_caches(directory: Path, kept: tuple[str, ...]) -> None:
    """Remove what a stopped session kept only as a cache, once its evidence is read: all of its
    home but what its record keeps (``kept``, each a folder), its harness's other files among it."""
    home = directory / HOME
    if not home.is_dir():
        return

    def clear(folder: Path) -> None:
        for path in folder.iterdir():
            name = f"{path.relative_to(directory).as_posix()}/"
            if any(name.startswith(entry) for entry in kept):
                continue
            if path.is_dir() and not path.is_symlink():
                if any(entry.startswith(name) for entry in kept):
                    clear(path)
                else:
                    shutil.rmtree(path)
            else:
                path.unlink()

    clear(home)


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
    its error as its model's last words, ``Harness.fails``). ``state`` keeps what that takes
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
            # it failed the turn on (``Harness.fails``) are its agent's error, not its model's.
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


def _events(directory: Path) -> Iterator[dict[str, Any]]:
    return session_program.common_events(
        [(str(path.relative_to(directory)), path) for path in rollouts(directory)],
        decode=session_program.decoder(directory),
    )


def assistant_text(directory: Path) -> str:
    return "".join(
        event["text"]
        for event in _events(directory)
        if event["kind"] == "message" and event["role"] == "assistant"
    )


def read_evidence(directory: Path) -> dict[str, Any]:
    """A session's evidence from its record: each turn's usage as its agent said it, the models and
    efforts it ran at, and its calls. How many requests its turns made ACP does not say."""
    responses, settings, calls = {}, set(), 0
    for event in _events(directory):
        if event["kind"] == "usage":
            responses[event["response_id"]] = event["usage"]
        if event["kind"] == "context" and event["model"] is not None:
            settings.add((event["model"], event["effort"]))
        calls += event["kind"] == "call"
    files = rollouts(directory)
    return {
        "primary_session_id": thread_of(directory),
        "rollouts": [str(path.relative_to(directory)) for path in files],
        "response_usage": responses,
        "usage": {
            key: sum(each[key] for each in responses.values())
            for key in next(iter(responses.values()))
        }
        if responses
        else None,
        "usage_models": sorted({model for model, _ in settings}) if responses else [],
        "observed_primary_model_settings": [
            {"model": model, "reasoning_effort": effort}
            for model, effort in sorted(settings, key=lambda pair: (pair[0], pair[1] or ""))
        ],
        "num_total_queries": None,
        "num_tool_calls": calls if files else None,
    }


def instructions(charter: str, brief: str) -> str:
    """A lab's charter and brief as it is told them: in its first message, as ACP has no
    instructions of a client's."""
    return f"{charter}\n\n{brief}"


def typed_text(call: Mapping[str, Any]) -> str:
    """What a call wrote: its shell's command or its edit, and never what a read or a search asked
    for, whose words may name a verb it does not run."""
    return str(call.get("arguments") or "") if call.get("name") in SHELLS | WRITERS else ""


def typed_commands(call: Mapping[str, Any]) -> list[str]:
    return [str(call.get("arguments") or "")] if call.get("name") in SHELLS else []


def typed_posts(call: Mapping[str, Any], tools=None) -> list[str]:
    return [post for command in typed_commands(call) for post in lab_cli.posted(command, tools)]


def reply_part(part: str, call: Mapping[str, Any] | None) -> tuple[str, str]:
    name = None if call is None else call.get("name")
    return ("shell" if name in SHELLS else "plumbing" if name in WRITERS else "text"), part


def command_line(command: Any) -> str:
    return command if isinstance(command, str) else ""


def resume(command: list[str], thread: str) -> list[str]:
    """The command of a later turn of ``thread``: the first turn's, going on with it."""
    at = command.index("--")
    words = command[:at]
    if "--thread" in words:
        where = words.index("--thread")
        words = [*words[:where], *words[where + 2 :]]
    return [*words, "--thread", thread, *command[at:]]


# The record the table reads of a harness.


def adapter(row: Harness):
    """The record of ``row``'s harness: the one launch, the readers and the login of every ACP
    harness, with ``row``'s facts."""
    # An adapter's harness keeps its own files in a folder of its own in the session's home
    # (``provided``). Of them its thread, a request a line, is kept beside the record and read for
    # its usage alone: it prices the session (``read_evidence`` and `session_program.priced`),
    # which the record, a turn a line and short of its provider's count, cannot. It is the one
    # exception to the record being a session's transcript for every reader, to be deleted once the
    # adapters say each request's usage (the ACP plan's Decision 17).
    own = None if row.runs is None else f"{HOME}/{row.runs[1]}"
    kept = (THREAD,) if own is None else (THREAD, f"{own}/{row.thread}")

    def require_model(model: str, effort: str) -> None:
        # An adapter's models are its harness's (``harness_of``).
        harness = harness_of(program)
        if harness is not None:
            return harness.require_model(model, effort)
        if not model.startswith(row.prefix):
            raise ValueError(
                f"model {model!r} is not one {row.name} runs: its names start {row.prefix}"
            )

    def start(
        model: str | None,
        effort: str | None,
        directory: Path,
        *,
        tools: bool = True,
        told: tuple[str, ...] = (),
    ) -> tuple[list[str], dict[str, str]]:
        """A lab's one launch of ``row``'s harness: the client of a turn (``acp_client``), given
        where the session's record lies in its ``directory``, the model and effort its session
        names, where it names them, and the mode whose approvals and sandbox are off, around the
        harness's ACP; for an adapter, the harness this computer has named to it. A session of the
        run's own (``launch``) gives the client what else it is ``told``; one with no ``tools`` runs
        with its harness's own switch that gives it none (``Harness.toolless``, or its variables
        given none, ``Harness.environment``), in its asking mode, every permission it asks refused
        (``--refuse``)."""
        toolless = Ignored() if tools else row.toolless
        mode = row.mode if tools else row.asking
        # The harness this computer has, as it finds it (``adapter.found``), where it has one.
        runs = harness_of(program)
        harness = None if runs is None else found(runs)
        command = [
            sys.executable,
            "-I",
            str(CLIENT),
            "--record",
            str(directory / THREAD),
            "--client-version",
            __version__,
            "--word",
            row.prefix,
            *(("--model", model) if model is not None else ()),
            *(("--effort", effort) if effort is not None else ()),
            *(("--mode", mode) if mode is not None else ()),
            *(("--meta", json.dumps(toolless.meta)) if toolless.meta else ()),
            *(() if tools else ("--refuse",)),
            *told,
            *(("--fails", row.fails) if row.fails is not None else ()),
            *(("--failing", json.dumps(row.failing)) if row.failing is not None else ()),
            "--",
            row.command,
            *(arg.replace("{session}", str(directory / HOME)) for arg in row.serve),
            *row.sandbox_off,
            *toolless.arguments,
        ]
        environment = {
            **({} if row.environment is None else row.environment(model, effort, tools, directory)),
            **({row.runs[0]: harness} if row.runs is not None and harness is not None else {}),
        }
        return command, environment

    def provided(folder: Path, session) -> dict[str, str]:
        """``folder``, a session's own, laid to call its provider. An adapter's harness is laid a
        folder of its own in it, named by its login's variable, so that what the harness keeps of
        its own (Codex's rollouts, Claude Code's session files) is no thread a reader of the
        session reads: the record beside it is the session's transcript."""
        if row.provided is None:
            raise ValueError(f"{row.name} calls only its vendor's servers, on its person's login")
        if row.runs is None:
            return row.provided(folder, session)
        own = folder / row.runs[1]
        own.mkdir(exist_ok=True)
        return {**row.provided(own, session), **row.login.named(own)}

    def launch(session) -> tuple[list[str], dict[str, str]]:
        """A session of the run's own, our instructions its system prompt where its agent takes
        one, else before its message (``acp_client``'s ``--system-prompt``), on the folder its
        home names, else on one of its own laid to call its provider.

        With a lab, the oversight's look: the lab's one launch (``session_program.one_launch``),
        its instructions its charter, and its grader its one MCP server, ``grade``, which says why
        a call failed in its reply's text, as every agent reads a reply (``session_mcp``'s
        ``--error-text``). With none, a single-shot session: one turn in an empty folder of its
        own (``EMPTY``) with no tools (``start``): its harness's own switch gives it none where it
        has one (Claude Code's ``_meta``, Codex's variables), and in its asking mode
        (``Harness.asking``) every permission it asks is refused, so that no tool it asks for runs
        (Cursor's, which has no such switch); its home and its temporary folder its session's own,
        as a lab's are (``session_program.shell``), its person's keychains linked there on a Mac
        (``session_program.keychains``), and on its PATH its agent's folder, then the system's
        programs."""
        directory = session.directory
        if session.lab is not None:
            grader = session.lab.grader
            told: tuple[str, ...] = ("--system-prompt", str(directory / "charter.txt"))
            if grader:
                # ACP's own form of an MCP server its agent starts, which names its environment.
                served = {
                    "name": "grade",
                    "command": grader[0],
                    "args": [*grader[1:], "--error-text"],
                    "env": [],
                }
                told += ("--mcp", json.dumps([served]))
            look = replace(program, start=functools.partial(start, told=told))
            command, environment = session_program.one_launch(replace(session, home=None), look)
            if session.home is not None:
                environment = {**environment, **row.login.named(session.home)}
            return command, environment
        agent = found(program)
        if agent is None:
            raise RuntimeError(f"{row.name} ({row.command}) is not on this computer")
        empty, private = directory / EMPTY, directory / "tmp"
        empty.mkdir(parents=True, exist_ok=True)
        (private / "home").mkdir(parents=True, exist_ok=True)
        session_program.keychains(private / "home")
        folder, provided = session.home, {}
        command, own = start(
            session.model,
            session.effort,
            directory,
            tools=False,
            told=("--system-prompt", str(directory / "instructions.txt"), "--cwd", str(empty)),
        )
        command = [agent if word == row.command else word for word in command]
        if folder is None:
            folder = directory / HOME
            folder.mkdir(parents=True, exist_ok=True)
            provided = program.provided(folder, session)
        (directory / "command.json").write_text(
            json.dumps(command, indent=2) + "\n", encoding="utf-8"
        )
        environment = {
            "PATH": f"{Path(agent).parent}:{session_program.system_path(None)}",
            "HOME": str(private / "home"),
            "TMPDIR": str(private),
            # The folder named, unless what was laid to call its provider names its harness's own.
            **row.login.named(folder),
            **provided,
            **own,
        }
        return command, environment

    def model(session) -> str:
        """The base URL a lab's turns call, behind its room's model door. For an adapter it is its
        harness's (``harness_of``), where ``provided`` lays the harness to call: the provider this
        process's environment names when its session is given none, as on a run's machine."""
        harness = harness_of(program)
        if harness is not None:
            return harness.model(session)
        return session.provider.base_url if session.provider is not None else row.login.model

    def evidence(directory: Path) -> dict[str, Any]:
        """A session's evidence from its record (``read_evidence``), and for an adapter whose
        harness kept its own thread in its folder of the session's home, as on a run's machine,
        that thread's usage in its place (``kept``)."""
        found = read_evidence(directory)
        harness = harness_of(program)
        if harness is None or not harness.rollouts(directory, own):
            return found
        its_own = harness.read_evidence(directory, own)
        return {**found, **{key: its_own[key] for key in PRICED}}

    program = Adapter(
        name=row.name,
        command=row.command,
        prefix=row.prefix,
        require_model=require_model,
        launch=launch,
        start=start,
        provided=provided,
        resume=resume,
        thread_of=thread_of,
        refusal=refusal,
        failure=failure,
        model=row.model or model,
        sandbox_off=row.sandbox_off,
        home=HOME,
        # The look's instructions, which its client reads in its room (``launch``).
        inputs=("charter.txt",),
        shell=row.shell,
        single_shot=None,
        reachable=None,
        thread=THREAD,
        kept=kept,
        clear_caches=functools.partial(clear_caches, kept=kept),
        thread_files=thread_files,
        login=row.login,
        decode=decode,
        rollouts=rollouts,
        thread_file=thread_file,
        instructions=instructions,
        assistant_text=assistant_text,
        read_evidence=evidence,
        typed_text=typed_text,
        typed_commands=typed_commands,
        typed_posts=typed_posts,
        reply_part=reply_part,
        command_line=command_line,
        shells=SHELLS,
        writers=WRITERS,
        waits=WAITS,
        script=None,
        provider=row.provider,
        words=(),
        harness=None if row.runs is None else row.runs[1],
        helpers=row.helpers,
    )
    return program


# Antigravity on a Google key (1.5.32), by the name Google's archive gives its program, which a
# person installs as `agy`. Its own ACP takes its folder by --gemini-dir, so the
# shell keeps the lab's HOME. Its conversations there go on between turns. A seal keeps the ACP
# record alone. Its usage sums the main model's calls, leaving out the title of a new session
# and the separate request its search_web tool makes.
_AGY = harnesses.facts("antigravity")
_GOOGLE = "GOOGLE_GEMINI_BASE_URL"


def _google_url(session) -> str:
    if session.provider is not None:
        return session.provider.base_url
    try:
        return os.environ[_GOOGLE]
    except KeyError:
        raise session_program.Unavailable(f"{_GOOGLE} is required to call a model") from None


def _antigravity_provided(folder: Path, session) -> dict[str, str]:
    """Choose Gemini in the session's settings. Its key rides in the environment alone."""
    url = _google_url(session)
    settings = (folder / ANTIGRAVITY.login.file).with_name("settings.json")
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps({"modelProvider": "gemini"}) + "\n")
    if session.lab is None or not session.lab.network.reach:
        # search_web calls Google through the model door, even in a room with no network.
        hooks = folder / "config/hooks.json"
        hooks.parent.mkdir(exist_ok=True)
        deny = {"decision": "deny", "reason": "This session has no network."}
        command = f"echo {shlex.quote(json.dumps(deny))}"
        search = {"matcher": "search_web", "hooks": [{"command": command}]}
        hooks.write_text(json.dumps({"offline": {"PreToolUse": [search]}}) + "\n")
    return {
        _GOOGLE: url,
        "GEMINI_API_KEY": session.provider.api_key if session.provider else "placeholder",
        "AGY_CLI_DISABLE_AUTO_UPDATE": "1",
        **harnesses.displayless(_AGY),
    }


ANTIGRAVITY = Harness(
    name="Antigravity",
    command=_AGY.word,
    serve=(
        *_AGY.serve,
        "--gemini-dir",
        "{session}",
        "--disable-telemetry",
        "--include-default-customizations=false",
    ),
    prefix=f"{_AGY.word}:",
    login=Login(file=_AGY.login[0].removeprefix("~/.gemini/"), model="", hosts=(), variable=""),
    sandbox_off=("--sandbox=false",),
    shell=(
        "AGY_CLI_DISABLE_AUTO_UPDATE",
        *_AGY.displayless,
        "ANTIGRAVITY_*",
        "GEMINI_API_KEY",
        _GOOGLE,
        "GIT_EDITOR",
        "GIT_PAGER",
        "PAGER",
        "TERM",
    ),
    provider="google",
    model=_google_url,
    provided=_antigravity_provided,
    fails=_AGY.fails,
)


# Cursor's CLI, `cursor-agent` (Grok Build's since 30 November 2026), on its person's login: it
# calls only Cursor's servers. Its models are its ACP's values, each a model at its one effort
# (`claude-haiku-5-5[thinking=true,…]`), which the client chooses by the name it gives each
# (`claude-haiku-5-5`): it offers no effort of its own. Each turn it reports no usage, and no
# `agentInfo`. Of its modes, `ask` makes no edit and runs no command (a single-shot session's).
# (2026.12.02-5c6ebdc, on a Mac, the ACP plan's step 2.)
CURSOR = Harness(
    name="Cursor",
    command="cursor-agent",
    serve=("acp",),
    prefix="cursor:",
    asking="ask",
    login=Login(
        file="cursor/auth.json",
        model="https://api2.cursor.sh",
        hosts=("api2.cursor.sh:443", "cursor.com:443"),
        variable="XDG_CONFIG_HOME",
    ),
)


# OpenCode 2 (`opencode`, Anomaly's, MIT), on its person's login or on a provider it is given. Its
# ACP is `opencode acp`, which starts its own server as its child (`opencode serve --stdio`), which
# starts a daemon that runs its commands (`opencode-pty`, laid in its cache folder): each ends with
# the turn. Its vendor's installer lays it in `~/.opencode/bin`. Its login is its
# database, `opencode/opencode.db` in its data folder (`$XDG_DATA_HOME`, else `~/.local/share`, on a
# Mac too), which keeps its sessions beside the credentials `opencode auth login` saves, whatever
# its provider: it makes the file as it first starts, signed in or not, and runs its free models
# with no login. Its configuration (models, providers, MCP servers, plugins, its own AGENTS.md) is
# its person's config folder, `~/.config/opencode`, which a lab's home in a sandbox does not show
# (`harnesses.home`), so their servers start in no lab there; outside one, they do. Its
# models are each provider's (`anthropic/claude-haiku-5-5`), each with its efforts and `default`,
# which it offers as the session's options and keeps on its session. Each command it runs is given
# its environment whole, with its own variables beside it. It asks before it reads a `.env` file.
# Each turn it reports its usage, of the lab's own requests: not of those that title its session.
# A command still running after two minutes, where its model gave no longer wait, goes on in the
# background and is said to the model when it ends; the turn's end ends it. (2.4.3 on the research
# box, the ACP plan's OpenCode step.)
def _opencode_provided(folder: Path, session) -> dict[str, str]:
    """A folder of the session's own, which needs nothing laid in it: a configuration, in the
    variable OpenCode reads one from beside its files, that sends the provider its model names to
    the one its session is given, with its key. OpenCode takes a provider's base URL with its
    version, as OpenAI's is given (`LLM_BASE_URL`), and Anthropic's too, which ours give without it
    (`ANTHROPIC_BASE_URL`, as Claude Code takes it)."""
    if session.provider is None or not session.model:
        raise ValueError("OpenCode is laid to call a provider of ours for a model it is given")
    provider = session.model.removeprefix(OPENCODE.prefix).split("/", 1)[0]
    url = session.provider.base_url.rstrip("/")
    settings = {"baseURL": f"{url}/v1" if provider == "anthropic" else url}
    settings["apiKey"] = session.provider.api_key
    configured = {"providers": {provider: {"settings": settings}}}
    return {"OPENCODE_CONFIG_CONTENT": json.dumps(configured)}


OPENCODE = Harness(
    name="OpenCode",
    command="opencode",
    serve=("acp",),
    prefix="opencode:",
    login=Login(
        file="opencode/opencode.db",
        # Its own provider's, which serves its free models with no login.
        model="https://opencode.ai/inference/systemone/v1",
        # Its Console, which its own sign-in and its refresh reach.
        hosts=("opencode.ai:443",),
        variable="XDG_DATA_HOME",
    ),
    # Its agent that runs every tool unasked, but a `.env` file's read.
    mode="build",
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
    provided=_opencode_provided,
)


@functools.cache
def named(word: str) -> Adapter:
    """The record of any harness that speaks ACP, by the ``word`` its computer's person added it by
    (``durin.harness.harnesses``): what ACP says of it is all our end knows. Its computer starts
    it."""
    login = Login(file="", model="", hosts=(), variable="")
    return adapter(Harness(word, word, (), f"{word}:", login))


# Every harness that speaks ACP that a computer offers, one record each, which the table lists
# (``adapter.programs``).
ADAPTERS = (adapter(ANTIGRAVITY), adapter(CURSOR), adapter(OPENCODE))
