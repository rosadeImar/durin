"""A harness as the rest of Durin reads it: one record of what is its own (``Adapter``), which each
harness's module exports as its ``ADAPTER``, and the table of them: the one that runs a model
(``of``), the one a session ran (``at``) and the one whose decoder reads a file (``reading``).

What a turn leaves in its session's folder is the same whatever harness ran it, since one client of
ours runs each (``durin.harness.acp_client``): the record of its thread (``rollouts``), and on
stdout, which the session keeps as ``events.jsonl``, the thread it ran and how the turn ended
(``thread_of``, ``failure``, ``refusal``). What starts one is the harness its person added, with
what we hold of it (``durin.harness.harnesses``)."""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from durin import _json as json
from durin.session.reading import jsonl_records

# A session's home in its folder; the folder there of our client's record of its thread
# (``rollouts``), which is the session's transcript and all of the home that comes up to our end
# (`durin.session.frames`); and the one its harness keeps its own files in, where its facts name it
# one (`harnesses.start`), which stays on its computer and is read there for its usage alone
# (`session_program.priced`).
HOME = "native-home"
THREAD = f"{HOME}/acp/"
OWN = f"{HOME}/own"


@dataclass(frozen=True, slots=True, eq=False)
class Adapter:
    """What is one harness's own, each field its module's. A harness is one record, so a record is
    compared by identity."""

    # Its name in the charter, and the word a computer's rows name it by.
    name: str
    command: str
    # How the name of every model it runs starts (Claude Code's `claude-`), or None for the harness
    # that runs every other model (Codex).
    prefix: str | None
    # The variables it sets in its lab's shell beside what the room gives it, each by its name or,
    # ending in `*`, by its prefix, which a work command's job is not given (`lab_cli.configure`):
    # its own words to itself (a session's id, a socket's token), never the lab's.
    shell: tuple[str, ...]
    # The reader of a transcript of its own: its decoder of a file's records into the common events,
    # which reads the verbs its shell ran by its session's listing where given one (``tools``);
    # whether a session's file is one, by its name; and the shell commands a decoded call ran.
    decode: Callable[..., Iterator[dict[str, Any]]]
    thread_file: Callable[[str], bool]
    typed_commands: Callable[[Mapping[str, Any]], list[str]]
    # Its tools by what a reader makes of them, by the names its decoder gives their calls: the
    # shells, those that write a lab's files and those that wait.
    shells: frozenset[str]
    writers: frozenset[str]
    waits: frozenset[str]
    # The provider whose own key a run of its labs is given beside the team's credentials, or None
    # for a harness whose models those serve.
    provider: str | None = None
    # The files it keeps of its own threads in a session's folder (``OWN``), a request a line, or
    # None for one whose own files nothing reads.
    own: Callable[[Path], list[Path]] | None = None


def where(command: str) -> str | None:
    """Where this computer has ``command``: on this process's PATH, else in ``~/.local/bin``, where
    a vendor's installer and durin's own launchers lay theirs; None where it has none."""
    looked = (os.environ.get("PATH", os.defpath), str(Path.home() / ".local/bin"))
    return shutil.which(command, path=os.pathsep.join(looked))


def programs() -> tuple[Adapter, ...]:
    """Every harness of the table: Codex, which runs every model no other lists, Claude Code, and
    each other one we name (``durin.harness.acp``)."""
    from durin.harness import acp, claude_code, codex

    return codex.ADAPTER, claude_code.ADAPTER, *acp.ADAPTERS


def _table() -> tuple[Adapter, dict[str, Adapter]]:
    """The harness that runs every model no other's prefix starts, and the others by their
    prefixes."""
    every = programs()
    [default] = [program for program in every if program.prefix is None]
    return default, {program.prefix: program for program in every if program.prefix is not None}


# The word a model's name starts with where it names its harness (``WORD:MODEL``, ``WORD:`` for the
# harness's own default model).
WORD = re.compile(r"([a-z0-9][a-z0-9._-]*):")


def of(model: str | None) -> Adapter:
    """The harness that runs ``model``: the one whose prefix its name starts with, so Claude Code
    for every ``claude-`` model; the one its word names (``WORD``), one of the table by its command
    (``claude:``, ``codex:``), else any its computer's person added by that word
    (``durin.harness.acp.named``); else the one that runs every other model (Codex), which a lab
    given no model is told of too."""
    default, prefixed = _table()
    named = model or ""
    for prefix, program in prefixed.items():
        if named.startswith(prefix):
            return program
    word = WORD.match(named)
    return default if word is None else harness(word[1])


def harness(command: str) -> Adapter:
    """The harness a computer's row names by its ``command``: one of the table, else the record of
    any that speaks ACP (``durin.harness.acp.named``)."""
    from durin.harness import acp

    return next(
        (program for program in programs() if program.command == command), None
    ) or acp.named(command)


def unworded(model: str | None) -> str | None:
    """``model`` as its harness knows it, its harness's word off (``WORD``); None for a name that is
    the word alone, its harness's own default."""
    if model is None or (word := WORD.match(model)) is None:
        return model
    return model[word.end() :] or None


def rule() -> str:
    """The rule ``of`` keeps, in words a person reads: each harness's word and the harness its
    models run on, any other harness's word, and the one that runs every other model."""
    default, prefixed = _table()
    named = [
        f"{'an' if prefix[0] in 'aeiou' else 'a'} {prefix} name on {program.name}"
        for prefix, program in prefixed.items()
    ]
    any_ = "WORD:MODEL on the harness added as WORD"
    return f"{', '.join(named)}, {any_}, any other on {default.name}"


def reading(name: str) -> Adapter:
    """The harness whose decoder reads a session's file of this name: the one whose transcript it is
    (``Adapter.thread_file``), each of those that keep none of their own reading the session's
    record; else Codex's (its rollouts, and a turn's stream, which says nothing to another's
    decoder)."""
    default = _table()[0]
    return next(
        (each for each in programs() if each is not default and each.thread_file(name)), default
    )


# What a turn's client leaves in its session's folder (``durin.harness.acp_client``).


def at(directory: Path) -> Adapter:
    """The harness a session ran: the one its client was told the word of, else the one whose
    command its client started, which the facts of the harness name (``harnesses.Facts.command``)
    wherever its program is laid, else the one that runs every model no other lists."""
    from durin.harness import harnesses

    command = json.loads((directory / "command.json").read_text())
    if "--word" in command and WORD.fullmatch(told := command[command.index("--word") + 1]):
        return of(told)
    started = command[command.index("--") + 1 :] if "--" in command else command
    parts = {part for word in started for part in Path(word).parts}
    word = next((held.word for held in harnesses.known() if held.command in parts), None)
    return of(None if word is None else f"{word}:")


def rollouts(directory: Path) -> list[Path]:
    """A session's records, plain or compressed where its seal left them."""
    return sorted(
        path
        for path in (directory / THREAD).glob("*")
        if path.name.endswith((".jsonl", ".jsonl.zst")) and not path.name.startswith(".")
    )


def _stream(directory: Path) -> Iterator[Mapping[str, Any]]:
    events = directory / "events.jsonl"
    if events.is_file():
        for record in jsonl_records(events):
            if "document" in record:
                yield record["document"]


def thread_of(directory: Path) -> str | None:
    """The thread a session runs: the one its first turn opened, None before one has."""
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


__all__ = [
    "HOME",
    "OWN",
    "THREAD",
    "Adapter",
    "at",
    "failure",
    "harness",
    "of",
    "programs",
    "reading",
    "refusal",
    "rollouts",
    "rule",
    "thread_of",
    "unworded",
    "where",
]
