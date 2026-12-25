"""A thread's turn on a person's computer: a message its person, or the people they share a thread
with, send an agent of a harness they added here, outside any run, which the computer's host is
given on its one connection to the relay (``durin.computer.host``) and runs as a lab's turn runs.

A thread is a folder of its own under the host's root, ``ROOT/threads/THREAD`` (``folder``), which
holds what its turns keep: our client's record of each session (``native-home/acp/SESSION.jsonl``),
the harness's own folder for it, its home, and what was masked of what it said. A turn runs our
client of the Agent Client Protocol around the harness's own command (``harnesses.start``), as each
of a lab's turns does: with the harness's facts, granted every permission it asks, on its person's
own login or one of its accounts, in a home that shows that login alone and what its fence lets it
reach of its person's home (``harnesses.home``), within the fence its host gives it, tied so that it
ends with the host, and in the folder the turn names (``working``): a folder of its person's home,
by its path there, never the home itself, nor a hidden folder or one above it, else the thread's
own ``work``. It goes on with the session the turn names where this computer holds that session's
record, else opens a new one; and where it cannot go on with it, it opens a new one once.

What it says, it says as it comes, by ``emit``: ``started``, with the session it runs, once its
harness has opened or gone on with it; ``chunk``, the agent's words as they come; ``tool``, each
tool the agent calls, by its title; and at its end ``done``, with its session and the usage its
harness says, or ``error``, with why in its harness's words, its session where it had one. A turn
whose words say its plan's limit was reached goes on at once, from its session, on the account its
host's ``failover`` gives, where it gives one, saying ``started`` again only of another session.
Cancelled, it stops its harness and all it started, and says so. Every text it says, and the title
of each tool, is masked as what leaves the computer is (``durin.session.mask``), a token the
agent's words split across two chunks among them, since each chunk holds back its trailing run for
the next."""

from __future__ import annotations

import asyncio
import contextlib
import os
import queue
import re
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from durin import _json as json
from durin.harness import adapter, harnesses
from durin.session import isolation, mask
from durin.session.session_program import identity, system_path

# Where a computer's threads are under its host's root, each thread's own working folder, and the
# file of a turn's system context in its thread's folder.
THREADS = "threads"
WORK = "work"
SYSTEM = "system.txt"
# A thread's name and a turn's, as the relay gives them: a plain name, which names one folder.
_NAME = re.compile(r"(?!\.\.?\Z)[A-Za-z0-9_.-]{1,128}")
# A session's id, as a harness names it, which names its record's file.
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}")
# What of this process's environment a turn's harness is given beside its own: its language, its
# terminal's kind, where its certificates are and its proxy.
KEPT = (
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
)
# How often a turn reads what its client wrote, the most times one starts (again with a new
# session, or on another account), and the most of its harness's stderr an error says.
LOOK_SECONDS = 0.05
STARTS = 8
SAID = 400
# Why a cancelled turn ended.
CANCELLED = "its turn was cancelled"


@dataclass(frozen=True, slots=True)
class Turn:
    """One turn of a thread, as its frame (``thread_turn``) names it: its ``thread`` and the
    ``turn`` itself, the ``harness`` it runs on, by its word, its ``model``, its harness's own where
    None, the ``session_id`` it goes on with, the message it sends (``prompt``), the folder it works
    in (``cwd``, by its path in its person's home) and what its agent is told beside its own
    instructions (``system``)."""

    thread: str
    turn: str
    harness: str
    prompt: str
    model: str | None = None
    session_id: str | None = None
    cwd: str | None = None
    system: str | None = None

    @classmethod
    def of(cls, said: Mapping[str, Any]) -> Turn:
        """The turn ``said`` names; refused (``ValueError``) where a name is not one, or a field
        is not of its kind."""
        named = ("thread", "turn", "harness", "prompt")
        maybe = ("model", "session_id", "cwd", "system")
        for key in named:
            if not isinstance(said.get(key), str) or not said[key]:
                raise ValueError(f"a thread's turn names its {key}")
        for key in maybe:
            if said.get(key) is not None and not isinstance(said[key], str):
                raise ValueError(f"a thread's turn's {key} is text, or null")
        for key in ("thread", "turn"):
            if not _NAME.fullmatch(said[key]):
                raise ValueError(f"{said[key]!r} is no {key}'s name")
        return cls(**{key: said.get(key) for key in (*named, *maybe)})


@dataclass(frozen=True, slots=True)
class Moved:
    """The account of its harness a turn goes on on, its own login where None."""

    account: str | None


# The fence a turn's harness runs in, given its harness, the account it runs on and the folders it
# writes; None where it runs in none (``durin.computer.sandbox.fence``, which this cannot import).
Fenced = Callable[[harnesses.Harness, Any, tuple[Path, ...]], isolation.Fence | None]


def folder(root: Path, thread: str) -> Path:
    """The folder of ``thread`` under the host's ``root``, its person's alone."""
    if not _NAME.fullmatch(thread):
        raise ValueError(f"{thread!r} is no thread's name")
    path = root / THREADS / thread
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def working(cwd: str | None, own: Path, home: Path | None = None) -> Path:
    """The folder a turn works in, made where it is not there: ``cwd``, a folder of its person's
    ``home`` by its path there; else ``own``, its thread's. Refused where ``cwd`` is absolute,
    climbs (``..``), names a hidden folder or the home itself, or leads out of the home by a
    link."""
    if cwd is None or cwd == "":
        own.mkdir(parents=True, exist_ok=True)
        return own
    home = (Path.home() if home is None else home).resolve()
    path = PurePosixPath(cwd)
    if path.is_absolute() or "\\" in cwd or "\0" in cwd:
        raise ValueError(f"{cwd!r} is not a folder of your home: give its path there")
    parts = [part for part in path.parts if part != "."]
    if ".." in parts:
        raise ValueError(f"{cwd!r} climbs out of its folder: give a folder of your home")
    if any(part.startswith(".") for part in parts):
        raise ValueError(f"{cwd!r} is a hidden folder of your home, where no thread works")
    if not parts:
        raise ValueError("a thread works in a folder of your home, not in your home itself")
    found = home.joinpath(*parts).resolve()
    if found == home or not found.is_relative_to(home):
        raise ValueError(f"{cwd!r} leads out of your home: give a folder of it")
    if any(part.startswith(".") for part in found.relative_to(home).parts):
        raise ValueError(f"{cwd!r} leads to a hidden folder of your home, where no thread works")
    found.mkdir(parents=True, exist_ok=True)
    return found


class _Said:
    """What a turn says (``emit``), each text masked, logged in its thread's folder where it has
    one; the agent's words as they come, each chunk holding back its trailing run (``mask.held``)
    for the next, so that a token two chunks split is masked whole."""

    def __init__(self, emit: Callable[[dict[str, Any]], None], where: str) -> None:
        self._emit, self._where = emit, where
        self.mask: mask.Mask | None = None
        self._pending = ""
        # The session it said it started, said once however often it starts again.
        self.started: str | None = None

    def __call__(self, event: str, **said: Any) -> None:
        given = {key: value for key, value in said.items() if value is not None}
        self._emit({"event": event, **given})

    def masked(self, text: str) -> str:
        if self.mask is None:
            return mask.masked(text.encode(), mask.SHAPES).decode()
        return self.mask.text(text, self._where)

    def chunk(self, text: str) -> None:
        data = self._pending + text
        # The run held back is of `mask.CHARS`, which are ASCII: as many characters as bytes.
        keep = mask.held(data.encode())
        sent, self._pending = data[: len(data) - keep], data[len(data) - keep :]
        if sent:
            self("chunk", text=self.masked(sent))

    def flush(self) -> None:
        if self._pending:
            text, self._pending = self._pending, ""
            self("chunk", text=self.masked(text))

    def tool(self, name: str) -> None:
        self.flush()
        self("tool", name=self.masked(name))

    def error(self, why: str, session: str | None = None) -> None:
        self.flush()
        self("error", why=self.masked(why), session_id=session)


def run(
    turn: Turn,
    root: Path,
    *,
    emit: Callable[[dict[str, Any]], None],
    cancel: threading.Event | None = None,
    fence: Fenced | None = None,
    tools: Callable | None = None,
    account: str | None = None,
    failover: Callable[[str | None, str], Moved | None] | None = None,
) -> None:
    """``turn`` run to its end on this computer, under the host's ``root``, on its harness's
    ``account`` (its own login where None), within the fence ``fence`` gives, each event said by
    ``emit`` as it comes; stopped once ``cancel`` is set, and gone on on the account ``failover``
    gives where its words say its plan's limit was reached."""
    said = _Said(emit, f"thread/{turn.thread}/{turn.turn}")
    try:
        harness = harnesses.named_by(turn.harness) or harnesses.named(turn.harness)
        if harness is None:
            raise harnesses.Refused(f"no harness {turn.harness} is added here")
        directory = folder(root, turn.thread)
        said.mask = mask.Mask(directory)
        work = working(turn.cwd, directory / WORK)
    except (ValueError, OSError) as error:
        said.error(str(error))
        return
    record = directory / adapter.on(harness.program).thread
    session = turn.session_id if _held(record, turn.session_id) else None
    on = account
    for _ in range(STARTS):
        ran = _once(turn, harness, directory, work, record, session, on, fence, said, cancel, tools)
        if ran.cancelled:
            said.error(CANCELLED, ran.session or session)
            return
        if ran.failed is None:
            said.flush()
            said("done", session_id=ran.session, usage=ran.usage)
            return
        if session is not None and ran.session is None:
            # Its harness could not go on with its session: a new one, once.
            session = None
            continue
        moved = None if failover is None else failover(on, ran.failed)
        if moved is None:
            break
        on, session = moved.account, ran.session or session
    said.error(ran.failed or "it did not end", ran.session)


def _held(record: Path, session: str | None) -> bool:
    """Whether this computer holds the record of ``session`` in its thread's folder."""
    return (
        session is not None
        and _SESSION.fullmatch(session) is not None
        and (record / f"{session}.jsonl").is_file()
    )


@dataclass(slots=True)
class _Ran:
    """How one start of a turn ended: the session it ran, the usage its harness said, why it
    failed, and whether it was cancelled."""

    session: str | None = None
    usage: Mapping[str, Any] | None = None
    failed: str | None = None
    cancelled: bool = False


def _once(
    turn: Turn,
    harness: harnesses.Harness,
    directory: Path,
    work: Path,
    record: Path,
    session: str | None,
    on: str | None,
    fence: Fenced | None,
    said: _Said,
    cancel: threading.Event | None,
    tools: Callable | None,
) -> _Ran:
    """One start of ``turn``'s harness, going on with ``session`` where given, on the account
    ``on``, to its end or until ``cancel`` is set."""
    ran = _Ran()
    try:
        login = harnesses.account(harness, on)
    except harnesses.Refused as refused:
        ran.failed = str(refused)
        return ran
    command, environment, path = harnesses.start(harness, turn.model, None, directory, login)
    if session is not None:
        command = adapter.on(harness.program).resume(command, session)
    if turn.system:
        (directory / SYSTEM).write_text(turn.system, encoding="utf-8")
        at = command.index("--")
        command = [*command[:at], "--system-prompt", str(directory / SYSTEM), *command[at:]]
    temporary = directory / "tmp"
    home = temporary / "home"
    home.mkdir(parents=True, exist_ok=True)
    reach = None if fence is None else fence(harness, login, (directory, work))
    harnesses.home(home, reach, harness, login)
    environment = {
        **{key: os.environ[key] for key in KEPT if key in os.environ},
        **environment,
        **identity(),
        "PATH": f"{path}{os.pathsep}{system_path(None)}",
        "HOME": str(home),
        **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(temporary)),
        # Its person's Git settings (a signing key, a helper) are none of its commits'.
        "GIT_CONFIG_GLOBAL": os.devnull,
    }

    def run(contract: harnesses.RoomContract | None = None):
        if contract is None and reach is not None:
            contract = harnesses.contract(harness, directory, reach, login)
        turn_command, turn_fence = harnesses.apply_contract(command, reach, contract)
        return _prompt(
            turn,
            directory,
            work,
            record,
            session,
            said,
            cancel,
            turn_command,
            environment,
            turn_fence,
        )

    async def served():
        async with tools(harness, login, directory, work, environment) as contract:
            return await asyncio.to_thread(run, contract)

    # Linux makes an empty folder where a room shuts what is not there: its person's keeps none.
    shut = () if reach is None else (*reach.empty, *reach.kept)
    made = [path for path in shut if not path.exists()]
    try:
        if not tools or not reach or not harness.facts or not harness.facts.room:
            return run()
        return asyncio.run(served())
    finally:
        for path in made:
            with contextlib.suppress(OSError):  # one that holds something, or none
                path.rmdir()


def _prompt(turn, directory, work, record, session, said, cancel, command, environment, reach):
    ran = _Ran()
    before = {} if session is None else {session: _size(record / f"{session}.jsonl")}
    errors = directory / "stderr.log"
    printed = _size(errors)
    with errors.open("ab") as stderr:
        running = isolation.launch_process(
            isolation.fenced(command, reach),
            environment=environment,
            stdout=subprocess.PIPE,
            stderr=stderr,
            cwd=work,
            tied=True,
        )
    process = running.process
    isolation.GROUPS[process.pid] = directory
    lines: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()

    def read() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    assert process.stdin is not None
    tail: _Tail | None = None
    ended = False
    try:
        threading.Thread(target=read, daemon=True).start()
        try:
            process.stdin.write(turn.prompt.encode())
            process.stdin.close()
        except (BrokenPipeError, ValueError):
            pass  # it ended at once: its exit and stderr say why
        while True:
            while not ended:
                try:
                    line = lines.get_nowait()
                except queue.Empty:
                    break
                if line is None:
                    ended = True
                    break
                event = _event(line)
                if event.get("type") == "thread" and isinstance(event.get("id"), str):
                    ran.session = event["id"]
                    tail = _Tail(record / f"{ran.session}.jsonl", before.get(ran.session, 0))
                    if said.started != ran.session:
                        said.started = ran.session
                        said("started", session_id=ran.session)
                elif event.get("type") == "error":
                    ran.failed = str(event.get("message") or "its harness failed")
            if tail is not None:
                tail.read(lambda line: _heard(line, ran, said))
            if ended and process.poll() is not None:
                break
            if cancel is not None and cancel.is_set():
                ran.cancelled = True
                break
            time.sleep(LOOK_SECONDS)
    finally:
        isolation.GROUPS.pop(process.pid, None)
        isolation.stop_process(running)
        if tail is not None:
            tail.read(lambda line: _heard(line, ran, said))
    if not ran.cancelled and ran.failed is None and process.returncode != 0:
        with errors.open("rb") as stderr:
            stderr.seek(printed)
            words = stderr.read().decode(errors="replace").strip()[-SAID:]
        ran.failed = f"its client ended with {process.returncode}" + (f": {words}" if words else "")
    return ran


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _event(line: bytes) -> dict[str, Any]:
    """A line our client said of its turn (``durin.harness.acp_client``), or nothing."""
    try:
        event = json.loads(line)
    except ValueError:
        return {}
    return event if isinstance(event, dict) else {}


class _Tail:
    """A session's record as our client writes it, read from ``offset`` a whole line at a time."""

    def __init__(self, path: Path, offset: int) -> None:
        self.path, self.offset = path, offset

    def read(self, heard: Callable[[Mapping[str, Any]], None]) -> None:
        try:
            with self.path.open("rb") as record:
                record.seek(self.offset)
                data = record.read()
        except FileNotFoundError:
            return
        whole = data[: data.rfind(b"\n") + 1]
        self.offset += len(whole)
        for line in whole.splitlines():
            if line := _event(line):
                heard(line)


def _heard(line: Mapping[str, Any], ran: _Ran, said: _Said) -> None:
    """A line of a session's record, said where it is the agent's words or a tool it calls, and
    the usage of its prompt's answer kept."""
    if line.get("from") != "agent":
        return
    message = line.get("message") or {}
    result = message.get("result")
    if message.get("method") == "session/update":
        update = (message.get("params") or {}).get("update") or {}
        kind, content = update.get("sessionUpdate"), update.get("content")
        if kind == "agent_message_chunk" and isinstance(content, Mapping):
            if content.get("type") == "text" and content.get("text"):
                said.chunk(str(content["text"]))
        elif kind == "tool_call":
            said.tool(str(update.get("title") or update.get("kind") or "tool"))
    elif isinstance(result, Mapping) and "stopReason" in result:
        said.flush()
        if isinstance(result.get("usage"), Mapping):
            ran.usage = dict(result["usage"])


__all__ = ["CANCELLED", "THREADS", "WORK", "Moved", "Turn", "folder", "run", "working"]
