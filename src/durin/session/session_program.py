"""Sessions, whatever program carries them: what every session program shares.

A proposal is one session, started by the trusted supervisor and carried by a *session program*,
the program that holds the session's conversation with its model and runs the model's tool calls.
The two kinds of session differ only in equipment: a *single-shot* session has no tools, and a
*lab* is the program's own agent loop, its own sandbox off, inside a container of ours, the walled
room on our own machines, and as the person's own process on a person's computer, with MCP grading
tools and one recorded network setting.

This module holds what is the same for every program: a session and its equipment, its lab's
shell's environment (``shell``), its texts (``write_texts``), its turns (``turns``), and the
reading of what it left (``record``): a host runs the turns (``durin.computer.host``), and our end
writes the texts and reads what came up. A walled lab's turn runs in the
wall its host is given (``walled``), a container of ours in a room of its job on our own machines. A
program is a module beside it whose one record (``adapter.Adapter``) says what it provides, and
``adapter`` names the program that runs a model, the one a session ran and the one whose decoder
reads a file.
"""

from __future__ import annotations

import asyncio
import contextlib
import getpass
import os
import re
import shlex
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Protocol

import durin
from durin import _json as json
from durin.harness import adapter
from durin.session import lab_cli
from durin.session.isolation import (
    FIRST,
    GRACE_SECONDS,
    GROUPS,
    SCORE,
    Fence,
    fenced,
    launch_async,
    stop_async,
)
from durin.session.reading import jsonl_gained, jsonl_records

if TYPE_CHECKING:
    from durin.harness import harnesses

HOST = re.compile(r"[A-Za-z0-9*][A-Za-z0-9*.-]*")
# Hosts a lab never names: an address (a name never ends in a number; a URL parser reads such a
# host as an IPv4 address) and localhost with its subdomains, which are the host itself.
LOCAL = re.compile(r"(?:.*\.)?(?:localhost|[0-9]+|0x[0-9a-f]*)", re.IGNORECASE)
# A lab resumes its thread after the provider's momentary refusal for as long as its clock lasts.
# It waits 15 s, twice as long each time after, doubling at most four times (to 4 minutes).
_REFUSED_DOUBLINGS = 4
_REFUSED_DELAY_SECONDS = 15.0
# Each user turn after a lab's first, as it was sent: one line of its kind and its parts.
SENT = "sent.jsonl"
GRADER = ".grader"
# Each turn's room, a line a turn: when it started, the limits it was given, what it used (its
# CPU, the CPU held back at its limit, its peak memory and its kills for memory) and its series.
ROOMS = "lab-series.jsonl"
# The turn's room's holder as the turn runs, its process and its unit, by which our end reads the
# room's memory.
SCOPE = "lab-scope.json"
# What a walled lab's turn writes in its session's folder for its wall (``walled``): the session's
# document as this host runs it, and what this host's side of the turn needs inside the wall; and
# the file the wall writes there only where it did not start the program, saying why. Each is a
# file of the turn's alone, as its room's report is, which comes up to no end.
DOCUMENT, WALL, UNSTARTED = ".session.json", ".wall.json", ".unstarted.txt"
# What a wall has, after its program's grace, to stop its room: its holder's report, after a grace
# of its own, and its removal, which waits on the room's last processes leaving.
ROOM_SECONDS = 10
_ROOM = ("cpu_seconds", "cpu_throttled_seconds", "peak_memory_bytes", "oom_kills")


@dataclass(frozen=True, slots=True)
class Network:
    """The hosts a lab may reach, ``("*",)`` for any and none for no network, and the hosts it
    never reaches. A task's ceiling and a lab's network are both one.

    The proxy of a lab's room (``durin.session.proxy``) carries it to a host its network names,
    and only at a public address, so ``reach`` names hosts, never an address or ``localhost``."""

    reach: tuple[str, ...] = ("*",)
    denied: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for hosts in (self.reach, self.denied):
            if (
                not isinstance(hosts, tuple)
                or len(set(hosts)) != len(hosts)
                or any(not isinstance(host, str) or not HOST.fullmatch(host) for host in hosts)
            ):
                raise ValueError("a lab network names unique host names")
        if "*" in self.reach and self.reach != ("*",):
            raise ValueError("a lab network reaching any host names no other")
        if any(LOCAL.fullmatch(host.rstrip(".")) for host in self.reach):
            raise ValueError("a lab network names hosts, never addresses or localhost")

    @classmethod
    def of(cls, value: str | tuple[str, ...]) -> Network:
        """A researcher's network setting: "off", "open" or a nonempty list of hosts."""
        if value == "off":
            return cls(reach=())
        if value == "open":
            return cls()
        if isinstance(value, str) or not value:
            raise ValueError("lab network is off, open, or a list of hosts")
        return cls(reach=value)

    def within(self, ceiling: Network) -> Network:
        """This network bounded by ``ceiling``: hosts both may reach, and both one's denials.

        An open network takes the ceiling's hosts; listed hosts stay when the ceiling names
        them exactly."""
        if "*" in ceiling.reach:
            reach = self.reach
        elif "*" in self.reach:
            reach = ceiling.reach
        else:
            reach = tuple(host for host in self.reach if host in ceiling.reach)
        return Network(reach, tuple(dict.fromkeys((*self.denied, *ceiling.denied))))

    @property
    def document(self) -> dict[str, object]:
        reach = "off" if not self.reach else "open" if self.reach == ("*",) else list(self.reach)
        return {"reach": reach, "denied": list(self.denied)}


class Clock(Protocol):
    """What bounds a session, as its caller's clock does: the seconds it has left, and a check
    that raises once it has none."""

    @property
    def remaining(self) -> float: ...

    def check(self) -> None: ...


@dataclass(frozen=True, slots=True)
class Libraries:
    """A task's libraries as a lab interpreter on a person's computer takes them, paths of the
    lab's world: the folders it takes as site directories, in order (``site``), those of their
    scripts, which its shell's PATH puts after the interpreter's own (``scripts``), the Python they
    were built for, ``MAJOR.MINOR.MICRO`` (``python``), whose minor version that interpreter must
    be, and the file of the same libraries' wheels for each other platform, a Mac's among them,
    which a computer of such a platform installs its own from (``platforms``), or None."""

    site: tuple[str, ...]
    scripts: tuple[str, ...]
    python: str
    platforms: str | None = None

    @classmethod
    def of(cls, document: Mapping[str, Any] | None) -> Libraries | None:
        if document is None:
            return None
        return cls(
            tuple(document["site"]),
            tuple(document["scripts"]),
            document["python"],
            document.get("platforms"),
        )


@dataclass(frozen=True, slots=True)
class Grader:
    """A run's job session. It has the task's environment but no agent, login or turns."""

    directory: Path
    environment: Mapping[str, str]
    path: tuple[str, ...]
    libraries: Libraries | None
    task: Path | None = Path("/task")
    python: tuple[Path, ...] = ()

    @classmethod
    def of(cls, document: Mapping[str, Any], root: Path) -> Grader:
        return cls(
            root / GRADER,
            document.get("environment", {}),
            tuple(document.get("path", ())),
            Libraries.of(document.get("libraries")),
        )


@dataclass(frozen=True, slots=True)
class Lab:
    """A lab's equipment beyond its session program's own tools. A lab works in its session's
    ``lab``, which its caller makes before its first turn: a folder, or a link to the folder it
    works in, its program's and its shell's, which it writes."""

    network: Network
    readable: tuple[Path, ...]  # directories granted read-only
    environment: Mapping[str, str]  # extra variables for the lab's shell
    cpu_percent: int
    memory_bytes: int
    writable: tuple[Path, ...] = ()  # directories granted read-write, inside readable ones
    # The task's environment, which its shell reads and never writes, or None: /task, where the
    # machine of a run job bound it.
    task: Path | None = None
    # The folders of the lab interpreter its shell runs, which our end makes, first on its PATH, or
    # none for a lab whose run has no task, whose shell runs this process's. On a person's computer
    # it is made there from durin's own interpreter (`durin.computer.host`).
    python: tuple[Path, ...] = ()
    # The folders the task's environment puts on its shell's PATH after the interpreter's, as its
    # caller read them from the task's `environment.json`, whose variables are in ``environment``.
    path: tuple[str, ...] = ()
    # The task's libraries a lab on a person's computer takes there (``durin.computer.host``), as
    # its caller read them from the task, or None: a lab on our machines takes them in its
    # interpreter (``python``).
    libraries: Libraries | None = None
    # The most cores the lab's work may hold at once (`durin.session.lab_cli`'s ``work``), or None
    # for a lab that has no work.
    cores: int | None = None
    # The session's socket, which a lab's verbs (`durin.session.lab_cli`) and its Git reach, or
    # None.
    socket: Path | None = None
    # The argv of an MCP server of tools, for a session that is not a lab's and has no verbs of
    # its own on a socket (the oversight's look); a lab's program is given none.
    grader: tuple[str, ...] = ()
    # Whether its turns run in a container of ours, the walled room on our own machines, where a
    # lab shares its user with the run's other processes; our end sets it false for a lab on a
    # person's computer, whose program runs there as the person's own process
    # (``durin.computer.host``).
    walled: bool = True
    # Whether every turn on a person's computer requires an active OS sandbox and command room
    # (e.g. a public board): refused on any turn where no real sandbox is active.
    sandbox_required: bool = False

    def __post_init__(self) -> None:
        if type(self.network) is not Network:
            raise ValueError("a lab states its network")


class Unavailable(RuntimeError):
    """A session's program, or the provider it calls, is not available to this process."""


@dataclass(frozen=True, slots=True)
class Provider:
    """The provider a session's model is called at: its base URL, its key and whether it serves a
    websocket; given by a test, and else the managed proxy this process's environment names."""

    base_url: str
    api_key: str
    websockets: bool = True

    @classmethod
    def managed_proxy(cls) -> Provider:
        # LLM_WEBSOCKETS=0 says the provider serves plain HTTP only, as a run's key holder does:
        # Codex would otherwise try a websocket for minutes before it fell back.
        try:
            return cls(
                os.environ["LLM_BASE_URL"],
                os.environ["LLM_API_KEY"],
                os.environ.get("LLM_WEBSOCKETS") != "0",
            )
        except KeyError as exc:
            raise Unavailable(f"{exc.args[0]} is required to call a model") from None

    @classmethod
    def for_model(cls, model: str) -> Provider:
        """The provider of ``model``: the managed proxy, which serves every model Codex runs."""
        return cls.managed_proxy()


@dataclass(frozen=True, slots=True)
class Message:
    """A user turn our code sends a lab after its first: its kind, as our end declares it, and its
    parts in order, each its kind's fixed words (``words``) or what it carries (``data``). What is
    sent is its parts joined."""

    kind: str
    parts: tuple[tuple[str, str], ...]
    # The model and effort its lab runs at from the turn it starts on, each None for its program's
    # own default, where it changes them (``turns``); None where it changes neither.
    switch: tuple[str | None, str | None] | None = None

    @property
    def text(self) -> str:
        return "".join(text for _role, text in self.parts)

    @property
    def document(self) -> dict[str, Any]:
        """The message as a frame or a session's document carries it: its switch only where it has
        one, so that a message with none reads as before switches were."""
        switch = self.switch
        return {
            "kind": self.kind,
            "parts": [list(part) for part in self.parts],
            **({} if switch is None else {"switch": {"model": switch[0], "effort": switch[1]}}),
        }

    @classmethod
    def of(cls, document: Mapping[str, Any]) -> Message:
        """The message a ``document`` holds (``document``)."""
        switch = document.get("switch")
        return cls(
            document["kind"],
            tuple(tuple(part) for part in document["parts"]),
            None if switch is None else (switch["model"], switch["effort"]),
        )


@dataclass(frozen=True, slots=True)
class Session:
    """One session with owned base instructions, task brief and assignment. A lab that is woken
    is sent ``retry`` after a turn the provider momentarily refused, and ``restart`` after one its
    person's computer cut by stopping (``durin.computer.host``). A lab starts the one way
    (``one_launch``): it runs its harness as its setup's folder sets it up, at the model and effort
    its run gives it, which no setup overrides (``model`` and ``effort``, each None where it gives
    none, its program then choosing, and ``harness`` naming the program), told its charter and
    brief as its first message. A session of the run's own (a single-shot one, the oversight's
    look) starts as its program's ``launch`` writes it."""

    directory: Path
    model: str | None
    effort: str | None
    prompt: str
    instructions: str | None = None
    lab: Lab | None = None
    clock: Clock | None = None
    provider: Provider | None = None
    task_brief: str | None = None
    # The thread this session goes on with, as its program named it (``thread_of``).
    thread: str | None = None
    # Set, the turn in progress ends at once and counts as one that exited (a lab's pause).
    cut: threading.Event | None = None
    retry: Message | None = None
    restart: Message | None = None
    # The program's home this session shares with the others of its computer, which holds its
    # login and their threads; None for a home of its own in its folder.
    home: Path | None = None
    # Whether it is a lab started the one way (``one_launch``), as every lab is, else a session of
    # the run's own, started as its program's ``launch`` writes it; and the command of the harness
    # its setup names, which carries it where set (``program_of``).
    one_launch: bool = False
    harness: str | None = None
    # The setup of its computer's it runs on, by its name (``durin.computer.setups``), which its
    # computer's host runs it on; None for the one named for its program, else none.
    setup: str | None = None
    # On a person's computer, the account of its harness it runs on there, by its name
    # (``durin.harness.harnesses.accounts``), as its setup names it; None for its person's own
    # login. It stays here, as its home does.
    account: str | None = None

    def __post_init__(self) -> None:
        if self.lab is None and (self.instructions is None or self.task_brief is not None):
            raise ValueError("a single-shot session has instructions and no separate task brief")

    @property
    def signed_in(self) -> bool:
        """Whether this session runs on the login in its shared home: it has one and no
        provider."""
        return self.home is not None and self.provider is None

    def document(self, root: Path) -> dict[str, Any]:
        """This session as a JSON document, which another machine opens under a ``root`` of its
        own (``of``): every path under ``root`` relative to it, and every other as it is, a path of
        the lab's world, which each end lays alike (``/task``, the task's libraries). A variable
        whose value is a list of paths, one under ``root`` at least, is that list. The grader's
        command goes as it is, since the other end serves its own, as it does the lab's
        interpreter, which it makes from its own and the task's libraries. The callbacks
        (``clock``, ``cut``), the ``provider`` with its key and the ``home`` stay here."""
        lab = self.lab
        return {
            "directory": _relative(self.directory, root),
            "model": self.model,
            "effort": self.effort,
            # Said only where set: a session of the run's own names neither.
            **({"one_launch": True} if self.one_launch else {}),
            **({"harness": self.harness} if self.harness is not None else {}),
            "setup": self.setup,
            "prompt": self.prompt,
            "instructions": self.instructions,
            "task_brief": self.task_brief,
            "thread": self.thread,
            "retry": _message_document(self.retry),
            "restart": _message_document(self.restart),
            "lab": None
            if lab is None
            else {
                "network": lab.network.document,
                "grader": list(lab.grader),
                "socket": None if lab.socket is None else _relative(lab.socket, root),
                "readable": [_relative(path, root) for path in lab.readable],
                "environment": {
                    name: _paths(value, root) for name, value in lab.environment.items()
                },
                "cpu_percent": lab.cpu_percent,
                "memory_bytes": lab.memory_bytes,
                "writable": [_relative(path, root) for path in lab.writable],
                "task": None if lab.task is None else _relative(lab.task, root),
                "python": [_relative(path, root) for path in lab.python],
                "path": list(lab.path),
                "libraries": None
                if lab.libraries is None
                else {
                    "site": list(lab.libraries.site),
                    "scripts": list(lab.libraries.scripts),
                    "python": lab.libraries.python,
                    "platforms": lab.libraries.platforms,
                },
                "cores": lab.cores,
                "walled": lab.walled,
                **({"sandbox_required": True} if lab.sandbox_required else {}),
            },
        }

    @classmethod
    def of(
        cls,
        document: Mapping[str, Any],
        root: Path,
        *,
        clock: Clock | None = None,
        provider: Provider | None = None,
        home: Path | None = None,
    ) -> Session:
        """The session a ``document`` holds, its paths under ``root``, with this process's own
        clock, provider and home; its cut is its turns' (``turns``). Its folder is refused where it
        would leave ``root`` (``below``). A lab's other paths may be absolute: a walled lab's, on
        our own machines, are that machine's own (``/task``, its socket, the run's data where the
        run holds it), and an unwalled lab, on a person's computer, is given this computer's own in
        place of its task, its task's folders on its PATH, its socket and its interpreter, and
        reads no other (``durin.computer.host``)."""
        lab = document["lab"]
        return cls(
            directory=root / below(document["directory"]),
            model=document["model"],
            effort=document["effort"],
            one_launch=document.get("one_launch", False),
            harness=document.get("harness"),
            setup=document["setup"],
            prompt=document["prompt"],
            instructions=document["instructions"],
            task_brief=document["task_brief"],
            thread=document["thread"],
            retry=_message(document["retry"]),
            restart=_message(document["restart"]),
            clock=clock,
            provider=provider,
            home=home,
            lab=None
            if lab is None
            else Lab(
                network=_network(lab["network"]),
                grader=tuple(lab["grader"]),
                socket=None if lab.get("socket") is None else root / lab["socket"],
                readable=tuple(root / path for path in lab["readable"]),
                environment={
                    name: value
                    if isinstance(value, str)
                    else os.pathsep.join(str(root / path) for path in value)
                    for name, value in lab["environment"].items()
                },
                cpu_percent=lab["cpu_percent"],
                memory_bytes=lab["memory_bytes"],
                writable=tuple(root / path for path in lab["writable"]),
                task=None if lab["task"] is None else root / lab["task"],
                python=tuple(root / path for path in lab["python"]),
                path=tuple(lab["path"]),
                libraries=Libraries.of(lab.get("libraries")),
                cores=lab.get("cores"),
                walled=lab["walled"],
                sandbox_required=bool(lab.get("sandbox_required", False)),
            ),
        )


def _message_document(message: Message | None) -> dict[str, Any] | None:
    """A message as a session's document carries it, or None."""
    return None if message is None else message.document


def _message(document: Mapping[str, Any] | None) -> Message | None:
    """The message a session's document carries, or None."""
    return None if document is None else Message.of(document)


def below(name: object) -> str:
    """A path our end names below a folder of this computer's, as it names it: refused, with
    ``ValueError``, where it would leave that folder (absolute, empty, or with a ``.`` or ``..``
    part). Every path a frame or an ``open`` names is checked by it before it is used."""
    path = PurePosixPath(str(name))
    if path.is_absolute() or not path.parts or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"{name!r} is no path below its folder")
    return path.as_posix()


def _relative(path: Path, root: Path) -> str:
    """``path`` as a session's document holds it: relative to ``root`` when under it, else as it
    is. ``root / text`` reads it back either way, since joining an absolute path keeps it."""
    return str(path.relative_to(root)) if path.is_relative_to(root) else str(path)


def _paths(value: str, root: Path) -> str | list[str]:
    """A lab's variable as a session's document holds it: a list of its paths when it is a list
    of absolute paths, one under ``root`` at least, else as it is."""
    parts = [Path(part) for part in value.split(os.pathsep)]
    if all(part.is_absolute() for part in parts) and any(
        part.is_relative_to(root) for part in parts
    ):
        return [_relative(part, root) for part in parts]
    return value


def _network(document: Mapping[str, Any]) -> Network:
    """The network a ``Network.document`` describes."""
    reach = document["reach"]
    return Network(
        Network.of(reach if isinstance(reach, str) else tuple(reach)).reach,
        tuple(document["denied"]),
    )


@dataclass(frozen=True, slots=True)
class Ended:
    """How a session's turns ended, which a computer says to our end (``ended``)."""

    ended: str  # "exit" or "expired"
    exit_code: int | None
    error: str | None  # the terminal error when its program exited unsuccessfully


@dataclass(frozen=True, slots=True)
class Record:
    """What a session left behind: how it ended, what it said, and its evidence."""

    ended: str  # "exit" or "expired"
    exit_code: int | None
    error: str | None  # the terminal error when its program exited unsuccessfully
    text: str  # the assistant's messages, joined
    evidence: Mapping[str, Any]
    evidence_error: str | None


def write_texts(session: Session) -> None:
    """The texts our side sends a session, in its folder: its prompt, and a lab's charter and task
    brief beside an empty ``SENT``, or a single-shot session's instructions. Our end writes them,
    and a computer reads them where our end laid them; a program's launch
    reads them where they lie and writes none; a lab is told the three as its first message
    (``first_message``), and a brief that changes in the message that wakes it."""
    directory = session.directory
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "prompt.txt").write_text(session.prompt, encoding="utf-8")
    if session.lab is None:
        (directory / "instructions.txt").write_text(session.instructions or "", encoding="utf-8")
        return
    (directory / "charter.txt").write_text(session.instructions or "", encoding="utf-8")
    (directory / "task-brief.txt").write_text(session.task_brief or "", encoding="utf-8")
    # Empty until a message after the first is sent, so a reader knows it records them.
    (directory / SENT).touch()


def record(session: Session, ended: Ended) -> Record:
    """What ``session`` left in its folder, read by its program's own readers, as it ``ended``: the
    one reading of a session, at our end of a computer's as of one here."""
    program = program_of(session)
    directory = session.directory
    try:
        evidence, evidence_error = program.read_evidence(directory), None
    except Exception as exc:  # noqa: BLE001 - the caller records unavailable evidence as such
        evidence, evidence_error = {}, f"{type(exc).__name__}: {exc}"
    return Record(
        ended=ended.ended,
        exit_code=ended.exit_code,
        error=ended.error,
        text=program.assistant_text(directory),
        evidence=evidence,
        evidence_error=evidence_error,
    )


def program_of(session: Session) -> adapter.Adapter:
    """The program that carries ``session``: the harness its setup names, else the one that runs its
    model (``adapter.of``). A lab starts through its ACP adapter where its program has one
    (``adapter.on``), walled or not; the run's own sessions, one with no lab and the look (a lab
    with a grader), start as its program's own launch writes them until the ACP plan's phase 4."""
    if session.harness is not None:
        program = adapter.harness(session.harness)
    else:
        program = adapter.of(session.model or "")
    return program if session.lab is None or session.lab.grader else adapter.on(program)


def unswitchable(harness: str | None, now: str | None, model: str | None) -> str | None:
    """Why a lab that runs ``now`` cannot switch to ``model`` on its thread, or None: a model
    another program runs than the one that holds its thread, the ``harness`` its setup names where
    it names one, else its model's (``adapter.of``). A model of None is its own program's default.
    Its run asks it before it asks for a switch, and ``turns`` before it makes one."""
    if model is None:
        return None
    runs = harness if harness is not None else adapter.of(now).command
    other = adapter.of(model)
    if other.command == runs:
        return None
    return (
        f"it was switched to {model}, which {other.name} runs, and its conversation is "
        f"{adapter.harness(runs).name}'s: switch it to a model of its own harness, or end it for a "
        "fresh agent on that model."
    )


def first_message(charter: str, brief: str, prompt: str) -> str:
    """A lab's first message on the one launch: its charter, its brief and its prompt, each that it
    has, in that order."""
    return "\n\n".join(part for part in (charter, brief, prompt) if part)


# The system's programs, last on a lab's shell's PATH: a container's world's, and on a person's
# computer the ones its person installed too, Homebrew's on a Mac and /usr/local's.
_WORLD_PATH = "/usr/bin:/bin"
_PERSON_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
# Where a lab's container, the walled room on our own machines, listens for its proxy.
PROXY = ("127.0.0.1", 3128)


def identity() -> dict[str, str]:
    """Who a program in a container is, which an image's passwd does not say: the user that runs
    its turn."""
    name = getpass.getuser()
    return {"USER": name, "LOGNAME": name}


def system_path(lab: Lab | None) -> str:
    """The system's programs a lab's shell finds last on its PATH, in its container or not, and a
    session's with no lab, which runs in none (``durin.harness.acp``'s single-shot session)."""
    return _WORLD_PATH if lab is not None and lab.walled else _PERSON_PATH


def shell(lab: Lab, directory: Path) -> dict[str, str]:
    """The environment of a lab's shell, as its session's program gives it, Codex to its shell and
    Claude Code to itself, whose shell shares it: the lab's variables; its PATH, its lab
    interpreter's folders first where it has one, else this process's Python's, then its task's
    folders, the commands of its verbs (its client's configuration) and the system's programs; its
    home and its temporary folder in the session's own ``tmp``; who it is; on a person's Linux
    computer, the shell its program runs each command in (``profile``); and, where its network
    reaches a host from its container, its proxy. A work command's job takes it as the shell has
    it, but what is the room's own (``durin.session.rmd``), and puts its own interpreter
    first."""
    python = tuple(str(path) for path in lab.python)
    fallback = () if python else (str(Path(sys.executable).parent),)
    private = directory / "tmp"
    return {
        **lab.environment,
        **(proxy_environment() if lab.network.reach and lab.walled else {}),
        # On a person's computer a lab's home shows its person's, and their Git's own settings (a
        # signing key, a helper) are none of its commits'.
        **({} if lab.walled else {"GIT_CONFIG_GLOBAL": os.devnull}),
        **identity(),
        "PATH": ":".join(
            (
                str(lab_cli.config(directory) / "python" / "bin"),
                *python,
                *lab.path,
                *fallback,
                str(lab_cli.config(directory)),
                system_path(lab),
            )
        ),
        "HOME": str(private / "home"),
        **({"SHELL": str(private / "home" / "bash")} if _first(lab) else {}),
        **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(private)),
    }


def _first(lab: Lab) -> bool:
    """Whether a lab's shells mark themselves (``profile``): on a person's Linux computer. A
    container's are marked by its wall, and a Mac kills by no score."""
    return not lab.walled and sys.platform == "linux"


def profile(lab: Lab, directory: Path) -> None:
    """The lab's shell's home with its profile, which a login shell reads after the system's,
    whose own PATH it sets in place of the one the shell was given (Debian's /etc/profile, and so a
    run's machine's): it gives it the lab's again, since a login shell resets PATH. On a Mac, where
    a lab runs as its person's own process, the home links its person's keychains, which the
    Keychain finds by the home a program is run with, so that a harness whose login is the
    Keychain's finds it from this home as from its person's. On a person's Linux computer, a
    shell marks itself, and so all it starts, as what Linux kills first as memory runs out
    (``isolation.FIRST``), so that a command that takes it all ends and its lab's program goes on:
    the one its ``SHELL`` names, as Claude Code and OpenCode run theirs, as it starts bash, and a
    login shell, as Codex runs its person's, by the profile. A link its lab left there carries
    neither file out of the session's folder."""
    environment = shell(lab, directory)
    home = Path(environment["HOME"])
    if not home.resolve().is_relative_to(directory.resolve()):
        raise ValueError(f"{home} lies outside its session, through a link")
    home.mkdir(parents=True, exist_ok=True)
    for name in (".profile", "bash"):
        (home / name).unlink(missing_ok=True)
    first = f"echo {FIRST} >| /proc/self/{SCORE}\n" if _first(lab) else ""
    (home / ".profile").write_text(f"{first}export PATH={shlex.quote(environment['PATH'])}\n")
    if first:
        bash = Path(environment["SHELL"])
        bash.write_text(f'#!/bin/sh\n{first}exec bash "$@"\n')
        bash.chmod(0o755)
    if not lab.walled:
        keychains(home)


def keychains(home: Path) -> None:
    """On a Mac, a link in ``home`` to its person's keychains, which the Keychain finds by the home
    a program is run with, so that a harness whose login is the Keychain's finds it from ``home``
    as from its person's; nothing elsewhere."""
    link = home / "Library" / "Keychains"
    if sys.platform == "darwin" and not link.is_symlink():
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(Path.home() / "Library" / "Keychains")


def proxy_environment(url: str = "http://{}:{}".format(*PROXY)) -> dict[str, str]:
    """What points a program at its room's proxy, a container's unless ``url`` names another: the
    standard variables, in both spellings, with the room's own loopback left to itself."""
    return {
        **dict.fromkeys(("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"), url),
        **dict.fromkeys(("NO_PROXY", "no_proxy"), "localhost,127.0.0.1,127.0.0.0/8,0.0.0.0,::1"),
    }


def one_launch(
    session: Session, program: adapter.Adapter, fence: Fence | None = None
) -> tuple[list[str], dict[str, str]]:
    """The one launch of a lab's ``program``: the command its record starts it with, headless and
    with no approval prompts, at the model and effort its session names where it names them, the
    harness this computer has (``adapter.found``) where its command stands in it, its first word
    or the one an ACP client starts (``durin.harness.acp``); and the environment it starts
    with, its lab's shell's (``shell``: its commands on its PATH, its task's variables, the
    home whose profile keeps them), its setup's folder named by the harness's own variable
    (``Login.named``), and the variables its start sets; on a person's computer, the harness its
    person added there (``_persons_launch``), its home showing what its ``fence`` lets it reach of
    theirs. Its working folder is its
    lab's folder (``_turn``) and its charter and brief are its first message (``turns``): nothing
    else of ours. A setup that names no folder runs on a folder of the session's own that its
    record lays to call the provider this process's environment names (``provided``), as a
    computer with no labs home has, the run's machine's among them."""
    lab, login = session.lab, program.login
    assert lab is not None and login is not None
    if not lab.walled and session.harness is not None:
        from durin.harness import harnesses

        if (harness := harnesses.named(session.harness)) is not None:
            return _persons_launch(session, lab, harness, fence)
    found = adapter.found(program)
    if found is None:
        raise RuntimeError(f"{program.name} ({program.command}) is not on this computer")
    folder, provided = session.home, {}
    command, own = program.start(session.model, session.effort, session.directory)
    command = [found if word == program.command else word for word in command]
    if folder is None:
        folder = session.directory / program.home
        folder.mkdir(parents=True, exist_ok=True)
        provided = program.provided(folder, session)
    (session.directory / "command.json").write_text(
        json.dumps(command, indent=2) + "\n", encoding="utf-8"
    )
    # What the record lays names the folder it laid, where that is one of its own within it (an ACP
    # adapter's harness's, ``durin.harness.acp``).
    environment = {
        **shell(lab, session.directory),
        **login.named(folder),
        **provided,
        **own,
    }
    return command, environment


def _persons_launch(
    session: Session, lab: Lab, harness: harnesses.Harness, fence: Fence | None
) -> tuple[list[str], dict[str, str]]:
    """A lab's one launch on a person's computer: the ``harness`` its person added there
    (``durin.harness.harnesses``), with its facts, on its person's login or the account its session
    names (``Session.account``), in a home that shows its person's, or what its
    ``fence`` lets it reach of theirs, its programs' folders last on the lab's PATH. An account its
    harness no longer holds is refused."""
    from durin.harness import harnesses

    account = harnesses.account(harness, session.account)
    command, own, path = harnesses.start(
        harness, session.model, session.effort, session.directory, account
    )
    (session.directory / "command.json").write_text(
        json.dumps(command, indent=2) + "\n", encoding="utf-8"
    )
    environment = {**shell(lab, session.directory), **own}
    harnesses.home(Path(environment["HOME"]), fence, harness, account)
    return command, {**environment, "PATH": f"{environment['PATH']}:{path}"}


async def turns(
    session: Session,
    *,
    cut: Callable[[], Awaitable[object]] | None = None,
    wake: Callable[[str | None], Awaitable[Message | None]] | None = None,
    again: Message | None = None,
    wall: Sequence[str] | None = None,
    fence: Callable[[], Fence | None] | None = None,
    tools: Callable | None = None,
    failover: Callable[[Session, str], Session | None] | None = None,
) -> Ended:
    """Run one session's turns to their end or its deadline, and say how they ended. Its texts are
    in its folder (``write_texts``), and what it left is read by whoever runs it (``record``).

    A lab's session is one thread of turns, each a process of its program in a room of its own: a
    walled lab's in the ``wall`` its host was given (``walled``). A
    turn's end ends the session, unless ``wake`` is given: it waits, with no model call, for what
    wakes the lab and returns the message that resumes the thread, or None when the session is
    over. A lab that is not walled runs each turn within the fence ``fence()`` gives as it starts,
    where it gives one (``isolation``). The session's clock bounds the wait. A turn ends at once
    once ``cut()`` returns, and counts as one that exited, its partial items kept in the thread.
    With ``wake`` given, no failed turn ends a lab. One that
    stopped on the provider's momentary refusal, a 429 or a 5xx that is no plan's limit, goes on
    after a pause with the session's ``retry`` (or, before its thread is named, from its start),
    each pause in ``lab-retries.jsonl``. Before either, a failed turn whose words ``failover``
    takes, as its host's does a turn its plan's limit ended (with a 429 too) where another of its
    computer's setups can run it, goes on at once on the session it gives, with the session's
    ``retry``, from its thread, which its own folder holds whatever login it runs on. Any other
    failed turn is given to ``wake`` as why it failed, in its program's words: its lab rests until
    a person brings it back. A provider's flag of what it was sent is such a failure: nothing here
    sends a flagged request again, nor rewords it to get past the provider's check, and only a
    person decides whether its lab goes on.

    The first message is the session's ``prompt.txt``, or a lab's (``one_launch``) charter, brief
    and prompt joined (``first_message``); each message after it is a line of ``SENT`` as it is
    sent, with its time, kind and parts. A lab is told a new brief in what wakes it, and its first
    message is never rewritten. A message that wakes it may switch its model and effort
    (``Message.switch``): from the turn it starts, its program runs at them on the same thread,
    its ``SENT`` line saying so. A switch to a model another program runs is never made: it is
    given to ``wake`` as why, as a failed turn is, and its lab rests. With ``again``, the session's
    turns went on before
    in a process that has gone (a person's computer that started again, ``durin.computer.host``),
    and its first turn here goes on with its ``thread``, sending ``again`` as a message after the
    first, at the model and effort its session names now, which is what any switch it carries
    made them, since its end opened it again with them."""
    program = program_of(session)
    if session.lab is not None:
        # The commands of its verbs, on its shell's PATH: they ask the session's socket, which a
        # person's computer serves in this loop.
        await asyncio.to_thread(lab_cli.configure, session.directory, session.lab, program.shell)
    one = session.one_launch and session.lab is not None

    def launch(session: Session, thread: str | None) -> tuple[list[str], dict[str, str]]:
        """The command its turns run, at its session's model and effort, on ``thread`` where its
        program has named one: the same command resumes it, its prompt on stdin."""
        command, environment = (
            one_launch(session, program, None if fence is None else fence())
            if one
            else program.launch(session)
        )
        return (command if thread is None else program.resume(command, thread)), environment

    directory = session.directory
    thread = session.thread
    command, environment = launch(session, thread)
    if session.clock is not None:
        session.clock.check()
    # The message a turn sends after the first, None while it is the first.
    message: Message | None = again
    turn, refused = 0, 0
    resumed = thread is not None

    async def woken(failed: str | None) -> Message | None:
        """What wakes the lab, past any switch its program cannot make, each given back to
        ``wake`` as why its lab rests."""
        while True:
            message = await asyncio.wait_for(
                wake(failed), None if session.clock is None else session.clock.remaining
            )
            if message is None or message.switch is None:
                return message
            failed = unswitchable(session.harness, session.model, message.switch[0])
            if failed is None:
                return message

    while True:
        turn += 1
        report = directory / f".lab-resources-{turn}.json"
        if message is not None:
            with (directory / SENT).open("a", encoding="utf-8") as sent:
                document = {"at": time.time(), **message.document}
                sent.write(json.dumps(document, ensure_ascii=False) + "\n")
        if message is not None:
            prompt = message.text
        elif one:
            prompt = first_message(
                session.instructions or "", session.task_brief or "", session.prompt
            )
        else:
            prompt = session.prompt
        try:
            async with (
                tools(session, environment) if tools else contextlib.nullcontext()
            ) as contract:
                ended, outcome, unstarted = await _turn(
                    session,
                    program,
                    command,
                    environment,
                    prompt,
                    report,
                    cut,
                    wall,
                    fence,
                    contract,
                )
        finally:
            if session.lab is not None:
                _add_resources(directory, report, session.lab)
        hold_thread(session, program)
        # A turn whose wall never started its program ends the session with why.
        if wake is None or ended != "exit" or unstarted is not None:
            break
        if not resumed:
            # The same command resumes the thread its first turn names; stdin gives the prompt.
            thread = program.thread_of(directory)
            if thread is not None:
                command, resumed = program.resume(command, thread), True
        failed = None
        if outcome != 0:
            failed = program.failure(directory) or f"{program.name} exited with {outcome}"
            # Its failover first, which takes a plan's limit its program may say with a 429 too.
            moved = None if failover is None else failover(session, failed)
            if moved is not None:
                # On another login, from this turn on, from its thread.
                session = moved
                command, environment = launch(session, thread if resumed else None)
                message = session.retry if resumed else message
                refused = 0
                continue
            # At its plan's limit, with no other setup to go on on, it rests: asked again, it is
            # refused until the limit resets.
            error = None if _limited(session, failed) else program.refusal(directory)
            delay = _REFUSED_DELAY_SECONDS * 2 ** min(refused, _REFUSED_DOUBLINGS)
            if error is not None and (session.clock is None or delay < session.clock.remaining):
                refused += 1
                with (directory / "lab-retries.jsonl").open("a", encoding="utf-8") as retries:
                    retries.write(
                        json.dumps(
                            {
                                "at": time.time(),
                                "turn": turn,
                                "attempt": refused,
                                "delay_seconds": delay,
                                "error": error,
                            }
                        )
                        + "\n"
                    )
                await asyncio.sleep(delay)
                # A first turn refused before its program named its thread is asked again.
                message = session.retry if resumed else message
                continue
        refused = 0
        try:
            woke = await woken(failed)
        except TimeoutError:
            ended = "expired"
            break
        if woke is None:
            break
        if woke.switch is not None:
            # From this turn on, its program runs at the model and effort it switched to.
            model, effort = woke.switch
            session = replace(session, model=model, effort=effort)
            command, environment = launch(session, thread if resumed else None)
        # A first turn cut, or failed, before its program named its thread is asked again from
        # its start.
        message = woke if resumed else message
    return Ended(
        ended=ended,
        exit_code=outcome,
        error=unstarted or (None if outcome == 0 else program.failure(directory)),
    )


def _limited(session: Session, failed: str) -> bool:
    """Whether ``failed``, a turn's words, say its plan's limit was reached, as its harness on this
    computer says it (``harnesses.limited``)."""
    from durin.harness import harnesses

    harness = None if session.harness is None else harnesses.named(session.harness)
    return harnesses.limited(harness, failed)


def hold_thread(session: Session, program: adapter.Adapter) -> None:
    """In a shared home, the files of the session's thread, each a hard link at its own path in
    the session's own home, where a reader of a session's folder finds its thread: the shared home
    holds the rest, its login among it. After each turn, and on a person's computer before each
    time what changed goes up (``durin.computer.host``), so that a turn's thread comes up as it
    runs. An ACP adapter's harness's own thread, under the session's id, is held too, in the
    harness's folder of the session's home (``adapter.harness_home``): its usage, a request a line,
    is what prices the session and draws its responses (``priced``)."""
    thread = program.thread_of(session.directory) or session.thread
    if session.home is None or thread is None:
        return
    held = [(program.home, program)]
    if (harness := adapter.harness_of(program)) is not None:
        held.append((adapter.harness_home(program), harness))
    for home, holder in held:
        own = session.directory / home
        for path in holder.thread_files(session.home, thread):
            kept = own / path
            if not kept.exists():
                kept.parent.mkdir(parents=True, exist_ok=True)
                os.link(session.home / path, kept)


def walled(session: Session, program: adapter.Adapter, command: list[str], report: Path) -> None:
    """What a walled lab's turn gives its wall, a command its host is given (``durin.computer.host
    --wall``), which runs the turn's ``COMMAND`` as ``WALL SESSION -- COMMAND...`` where the host
    runs any lab's program: in the lab's folder, with the program's environment alone, its stdin,
    stdout and stderr, under the same tether and stopped the same way (``_turn``). Before each turn
    it writes in the session's folder ``SESSION`` the session's document as this host runs it
    (``DOCUMENT``: ``Session.document`` below the folder that holds ``SESSION``), which holds the
    lab's grants, its network, memory and CPU; and what this host's side of the turn needs inside
    the wall (``WALL``), nothing of the lab's grants, every path absolute:

    - ``readable``: what the turn reads: this program's own installation (``installed``), the
      harness's (``installation``), the session's input files its program has, and its client's
      configuration, its verbs' commands (``lab_cli.config``);
    - ``writable``: what it writes: the lab's folder, the program's home in the session, the home
      it shares with the computer's other sessions where it has one, and its temporary folder;
    - ``work``, of those the lab's folder, where the program runs, and ``tmp``, its temporary
      folder, which is the program's /tmp;
    - ``model``: the address the program calls its model at;
    - ``hosts``: each ``host:port`` its login refreshes at, where it runs on one;
    - ``report``: where what the wall's room used is written as it ends;
    - ``scope``: where the room's holder, its process and its unit, is named while the turn runs
      (``SCOPE``);
    - ``unstarted``: the file the wall writes only where it did not start the program, saying why
      (``UNSTARTED``), which this host removes before each turn.

    The wall ends with the program's exit code where it started it; a turn whose wall wrote
    ``unstarted`` never started, whatever its code. Told to stop (SIGTERM), it gives the program
    the grace any program the host stops is given (``isolation.GRACE_SECONDS``), then stops its
    room and ends within ``ROOM_SECONDS`` more, which its host allows it before its kill. The lab's
    network, where its document grants it any, is an HTTP proxy the wall serves in it at ``PROXY``
    (``proxy_environment``)."""
    lab, directory = session.lab, session.directory
    assert lab is not None
    # Its program's installation: its executable's, and, for a harness an ACP client of ours
    # starts (`durin.harness.acp`), the harness's, and for an ACP adapter the harness it runs, as
    # the adapter's start finds it (`adapter.harness_of`).
    harness = next((Path(word) for word in command[1:] if Path(word).name == program.command), None)
    runs = adapter.harness_of(program)
    ran = None if runs is None else adapter.found(runs)
    login = program.login if session.signed_in else None
    work, temporary = (directory / "lab").resolve(), directory / "tmp"
    readable = (
        *installed(),
        installation(Path(command[0])),
        *(() if harness is None else (installation(harness),)),
        *(() if ran is None else (installation(Path(ran)),)),
        # Each of its program's inputs this session has: a lab's Claude Code has no mcp.json.
        *(directory / name for name in program.inputs if (directory / name).exists()),
        lab_cli.config(directory),
    )
    writable = (
        work,
        directory / program.home,
        # A home shared with the computer's other sessions, whole, since its program writes its
        # login there by a rename, which a file bound alone would refuse.
        *((session.home,) if session.home is not None else ()),
        temporary,
    )
    (directory / DOCUMENT).write_text(
        json.dumps(session.document(directory.parent)), encoding="utf-8"
    )
    (directory / UNSTARTED).unlink(missing_ok=True)
    given = {
        "readable": [str(path) for path in readable],
        "writable": [str(path) for path in writable],
        "work": str(work),
        "tmp": str(temporary),
        "model": program.model(session),
        "hosts": [] if login is None else list(login.hosts),
        "report": str(report),
        "scope": str(directory / SCOPE),
        "unstarted": str(directory / UNSTARTED),
    }
    (directory / WALL).write_text(json.dumps(given), encoding="utf-8")


def python_roots() -> tuple[Path, ...]:
    """The interpreter's environment and both names of its base: a venv points at the alias. A
    lab's tool, its doors and its lab interpreter run on it, whatever its program."""
    base = Path(sys.executable).resolve().parents[1]
    alias = Path(getattr(sys, "_base_executable", sys.executable)).parents[1]
    return tuple(dict.fromkeys((Path(sys.prefix).resolve(), base, alias)))


def installed() -> tuple[Path, ...]:
    """This program's own installation, which a walled lab's verbs, its Git's helper and its ACP
    client run from in its wall: its Python's roots and the folder of its package, Durin's, which
    imports nothing of ours but itself."""
    return (*python_roots(), Path(durin.__file__).parent)


def installation(executable: Path) -> Path:
    """A program's installation, which its wall is granted: its executable's `bin`, its links
    resolved, and what lies beside it."""
    return executable.resolve().parents[1]


async def _turn(
    session: Session,
    program: adapter.Adapter,
    command: list[str],
    environment: Mapping[str, str],
    prompt: str,
    report: Path,
    cut: Callable[[], Awaitable[object]] | None,
    wall: Sequence[str] | None,
    fence: Callable[[], Fence | None] | None = None,
    contract: harnesses.RoomContract | None = None,
) -> tuple[str, int, str | None]:
    """One process of the session's program from its launch to its end: how it ended, its exit
    code, and for a lab's wall that never started its program, what it said of why (``UNSTARTED``)
    with what the turn printed on its stderr. What it prints is added to the session's events and
    stderr. It runs under a tether that ends it with this process, a host killed alone too
    (``isolation``): a lab's in the lab's folder, with the session's environment alone, which on a
    person's computer (``Lab.walled`` false) is the person's own process, within the fence
    ``fence()`` gives where it gives one, so that it spends nothing of its person's plan once our
    end counts its computer away, and on our machines is the ``wall`` around it (``walled``), whose
    room reports its use to ``report`` and is named in ``SCOPE``. A turn that ``cut()`` ends, once
    it returns, is stopped as an expired one is, and exited, with 0."""
    directory = session.directory
    stderr = directory / "stderr.log"
    # Where this turn's own lines of its stderr begin.
    before = stderr.stat().st_size if stderr.exists() else 0
    walls = session.lab is not None and session.lab.walled
    if walls:
        assert wall is not None, "a host given no wall rests a walled lab (durin.computer.host)"
        walled(session, program, command, report)
        command = [*wall, str(directory), "--", *command]
    else:
        from durin.harness import harnesses

        active = None if fence is None else fence()
        if session.lab is not None and session.lab.sandbox_required and active is None:
            raise harnesses.Refused("this run requires a sandbox, and none is active")
        if contract is None and active is not None:
            harness = None if session.harness is None else harnesses.named(session.harness)
            account = None if harness is None else harnesses.account(harness, session.account)
            contract = harnesses.contract(harness, directory, active, account)
        command, active = harnesses.apply_contract(command, active, contract)
        command = fenced(command, active)
    # In its own folder, which a program that names where it runs (Claude Code) names, as who it
    # runs as, as a lab's program is: on a Mac Claude Code finds its person's login in the Keychain
    # by their user name, and with none it answers "Not logged in". What it prints it writes to the
    # session's files itself, which only it holds open once it has started.
    with (directory / "events.jsonl").open("ab") as events, stderr.open("ab") as errors:
        process = await launch_async(
            command,
            environment={**environment, **identity()},
            stdin=asyncio.subprocess.PIPE,
            stdout=events,
            stderr=errors,
            cwd=directory if session.lab is None else (directory / "lab").resolve(),
            tied=True,
        )
    group = process.pid

    async def communicate() -> int:
        assert process.stdin is not None
        try:
            process.stdin.write(prompt.encode())
            await process.stdin.drain()
            process.stdin.close()
            await process.stdin.wait_closed()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the exit code and stderr describe this failed launch
        return await process.wait()

    communication = asyncio.create_task(communicate())
    cutting = asyncio.create_task(_never() if cut is None else cut())
    GROUPS[group] = directory
    try:
        done, _ = await asyncio.wait(
            (communication, cutting),
            return_when=asyncio.FIRST_COMPLETED,
            timeout=None if session.clock is None else session.clock.remaining,
        )
        was_cut = cutting in done and communication not in done
        ended = "exit" if done else "expired"
    finally:
        GROUPS.pop(group, None)
        cutting.cancel()
        # A wall has its program's grace and then its room's stop.
        grace = GRACE_SECONDS + (ROOM_SECONDS if walls else 0)
        await stop_async(process, group, grace)
        outcome = (await asyncio.gather(communication, return_exceptions=True))[0]
        # What it wrote is on the disk once it has stopped, as a turn's end keeps it.
        for name in ("events.jsonl", "stderr.log"):
            with (directory / name).open("ab") as written:
                os.fsync(written.fileno())
    if isinstance(outcome, BaseException):
        raise outcome
    if walls and (directory / UNSTARTED).exists():
        why = (directory / UNSTARTED).read_text(encoding="utf-8").strip()
        with stderr.open("rb") as said:
            said.seek(before)
            printed = said.read().decode(errors="replace").strip()
        return ended, outcome, f"{why}: {printed}" if printed else why
    return ended, 0 if was_cut else outcome, None


async def _never() -> None:
    await asyncio.get_running_loop().create_future()


# How a lab's turns add up. Each turn's scope reports on its own: these add, a peak is the largest,
# a flag holds if any turn's does, and the last turn's exit is the session's. The machine's busy
# CPUs and the 32 slices of a scope's life describe one scope and have no sum.
_ADDED = (
    "cpu_seconds",
    "oom_kills",
    "memory_limit_events",
    "cpu_throttled_seconds",
    "cpu_pressure_seconds",
    "memory_pressure_seconds",
    "io_pressure_seconds",
    "io_read_bytes",
    "io_write_bytes",
    "elapsed_seconds",
)


def _add_resources(directory: Path, report: Path, lab: Lab) -> None:
    """Add a turn's report to ``lab-resources.json``, where every reader finds what the lab used
    in all its turns, and keep its room's series, with the time its room started, the limits it
    was given and what it used, as one line of ``ROOMS``. A turn whose scope left no report adds
    nothing."""
    try:
        turn = json.loads(report.read_text())
    except (FileNotFoundError, ValueError):
        turn = None
    report.unlink(missing_ok=True)
    if turn is None:
        return
    # A holder stopped before its room started reports no series.
    series = turn.pop("series", None)
    if series is not None:
        room = {"started_at": turn["started_at"], "cpu_percent": lab.cpu_percent}
        room |= {"memory_bytes": lab.memory_bytes, **{key: turn.get(key) for key in _ROOM}}
        room["series"] = series
        with (directory / ROOMS).open("a", encoding="utf-8") as kept:
            kept.write(json.dumps(room) + "\n")
    path = directory / "lab-resources.json"
    try:
        earlier = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        path.write_text(json.dumps(turn) + "\n")
        return
    reports = [earlier, turn]

    def added(key: str) -> object:
        values = [each.get(key) for each in reports]
        return None if None in values else sum(values)

    peaks = [
        each["peak_memory_bytes"] for each in reports if each.get("peak_memory_bytes") is not None
    ]
    path.write_text(
        json.dumps(
            {
                **{key: added(key) for key in _ADDED},
                "peak_memory_bytes": max(peaks, default=None),
                "cpu_hit": any(each.get("cpu_hit") for each in reports),
                "exit_status": turn.get("exit_status"),
                "settled": all(each.get("settled") for each in reports),
                "stopped": any(each.get("stopped") for each in reports),
            }
        )
        + "\n"
    )


def rooms(directory: Path, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    """The turns' rooms a session's ``ROOMS`` holds past ``offset``, each when it started
    (``started_at``), its ``cpu_percent`` and ``memory_bytes``, what it used and its ``series``,
    and the offset after them."""
    return jsonl_gained(directory / ROOMS, offset)


def decode(records, *, source, state=None, tools=None):
    """A session file's records decoded by the program that wrote it (``adapter.reading``), given
    ``state`` where an earlier read of the same file left one, and the listing the session's verbs
    are read by, where it kept one (``lab_cli.read_tools``): the decoder a reader of events uses
    unless it names another."""
    return adapter.reading(source).decode(records, source=source, state=state, tools=tools)


def decoder(directory: Path) -> Callable[..., Iterator[dict[str, Any]]]:
    """The decoder (``decode``) of the files of the session whose folder is ``directory``, by the
    listing kept there."""
    return partial(decode, tools=lab_cli.read_tools(directory))


def common_events(artifacts, *, coverage=None, active=False, decode=decode):
    """Merge visible native streams, preserving record order and captured source prefixes."""
    from heapq import merge

    def source_events(name, path):
        stat = path.stat()
        facts = {
            "records": 0,
            "invalid": 0,
            "end": 0,
            "physical_bytes": stat.st_size,
            "record_types": {},
        }
        if coverage is not None:
            coverage[name] = facts

        def records(selected):
            for record in jsonl_records(
                selected,
                end=stat.st_size if active and path.suffix != ".zst" else None,
                complete_only=active,
            ):
                facts["records"] += 1
                facts["invalid"] += "diagnostic" in record
                facts["end"] = record["end"]
                kind = record.get("document", {}).get("type", "invalid")
                facts["record_types"][kind] = facts["record_types"].get(kind, 0) + 1
                yield record

        yield from _common_events([(name, path)], records=records, decode=decode)

    yield from merge(
        *(source_events(name, path) for name, path in artifacts),
        key=lambda event: event.get("timestamp") or "",
    )


def _common_events(artifacts, *, records=jsonl_records, state=None, decode=decode):
    """The decoder over files: each artifact's records, read by ``records`` and decoded by
    ``decode``, given ``state`` where an earlier read of the same file left one."""
    for name, path in artifacts:
        yield from decode(records(path), source=name, state=state)


def rollouts(directory: Path) -> list[Path]:
    """A session's thread files, whichever program wrote them, in order: each program's under its
    own home, once though several programs read one record (every ACP harness's)."""
    return list(
        dict.fromkeys(path for program in adapter.every() for path in program.rollouts(directory))
    )


def priced(directory: Path) -> list[Path]:
    """The files whose usage prices a session: its threads (``rollouts``), but where an ACP
    adapter's harness keeps its own thread in its folder of the session's home, as on a run's
    machine, that thread, a request a line, in their place: the record says each turn's usage alone,
    short of its provider's count. Beside a seal's evidence (``Adapter.read_evidence``), the one
    reader of that thread, until the adapters say each request's usage (the ACP plan's
    Decision 17)."""
    own = [
        path
        for program in adapter.every()
        if (harness := adapter.harness_of(program)) is not None
        for path in harness.rollouts(directory, adapter.harness_home(program))
    ]
    return own or rollouts(directory)


def thread_file(name: str) -> bool:
    """Whether a session's file of this name is a thread file of its program: none that a harness
    keeps in an ACP adapter's folder of its own (``priced``)."""
    return adapter.harness_file(name) is None and any(
        program.thread_file(name) for program in adapter.every()
    )


def tools(kind: str) -> frozenset[str]:
    """Every program's tools of a kind, ``shells``, ``writers`` or ``waits``, by the names its
    decoder gives their calls."""
    return frozenset().union(*(getattr(program, kind) for program in adapter.every()))


def kept(name: str) -> bool:
    """Whether a seal keeps a file of a session's home of this name: what any program's ``kept``
    names, a folder by its prefix and a file by its name."""
    return any(
        name.startswith(entry) if entry.endswith("/") else name == entry
        for program in adapter.every()
        for entry in program.kept
    )


def words(event: Mapping[str, Any]) -> str:
    """What a decoded event says, whichever its kind: a message's or summary's text, a call's
    code or arguments, a result's output, an error's message. Empty where it says none."""
    for key in ("text", "arguments", "output", "message"):
        if isinstance(event.get(key), str):
            return event[key]
    return ""


class Replaced(ValueError):
    """A file an ``EventCursor`` was reading is another now, or gone: its reader starts again."""


class EventCursor:
    """Read complete append prefixes through one decoder (``decode``, the program's own unless a
    reader names another); no transcript cache."""

    def __init__(self, decode=decode):
        self.decode = decode
        self.sources = {}
        self.records_read = 0
        self.bytes_read = 0

    def events(self, artifacts, *, active, coverage=None):
        if set(self.sources) - {name for name, _ in artifacts}:
            raise Replaced("native evidence source disappeared; rebuild selection")
        for name, path in artifacts:
            try:
                stat = path.stat()
            except FileNotFoundError:
                # A live lab's file the listing named is gone: compressed where it lay, which
                # is the same source, or moved by its session's close, which is not there yet.
                if not active:
                    raise
                path = path.with_suffix(path.suffix + ".zst")
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    continue
            identity = (str(path), stat.st_dev, stat.st_ino)
            previous = self.sources.get(name)
            # A finished lab's file compressed where it lies holds the same bytes, so it is the
            # same source and its reading goes on from the same place.
            if previous and str(path) != previous["identity"][0] + ".zst":
                if (
                    previous["identity"] != identity
                    or stat.st_size < previous["size"]
                    or (stat.st_size == previous["size"] and stat.st_mtime_ns != previous["mtime"])
                    or (path.suffix == ".zst" and stat.st_size != previous["size"])
                ):
                    raise Replaced("native evidence source replaced or shrank; rebuild selection")
                if stat.st_size == previous["size"] and stat.st_mtime_ns == previous["mtime"]:
                    if coverage is not None:
                        coverage[name] = self._coverage(previous)
                    continue
            offset = 0 if previous is None else previous["end"]
            source = {
                "identity": identity,
                "size": stat.st_size,
                "mtime": stat.st_mtime_ns,
                "end": offset,
                "records": 0 if previous is None else previous["records"],
                "invalid": 0 if previous is None else previous["invalid"],
                "record_types": {} if previous is None else dict(previous["record_types"]),
                # What the file's decoder keeps between reads of it as it grows.
                "state": {} if previous is None else previous["state"],
            }
            self.sources[name] = source

            def records(selected):
                for record in jsonl_records(
                    selected,
                    offset=offset,
                    end=stat.st_size if active and path.suffix != ".zst" else None,
                    complete_only=active,
                ):
                    self.records_read += 1
                    self.bytes_read += record["end"] - record["start"]
                    source["records"] += 1
                    source["invalid"] += "diagnostic" in record
                    source["end"] = record["end"]
                    kind = record.get("document", {}).get("type", "invalid")
                    source["record_types"][kind] = source["record_types"].get(kind, 0) + 1
                    yield record

            yield from _common_events(
                [(name, path)], records=records, state=source["state"], decode=self.decode
            )
            if coverage is not None:
                coverage[name] = self._coverage(source)

    @property
    def begun(self) -> str | None:
        """When the first call began of those a decoder has read the start of and gives only once
        they end, as an ACP record's does; None where it holds none."""
        held = (source["state"].get("begun") for source in self.sources.values())
        return min((at for at in held if at), default=None)

    @staticmethod
    def _coverage(source):
        return {
            **{key: source[key] for key in ("end", "records", "invalid", "record_types")},
            "physical_bytes": source["size"],
        }


__all__ = [
    "Clock",
    "DOCUMENT",
    "UNSTARTED",
    "WALL",
    "below",
    "Ended",
    "EventCursor",
    "HOST",
    "Lab",
    "Libraries",
    "Message",
    "Network",
    "PROXY",
    "ROOMS",
    "ROOM_SECONDS",
    "Record",
    "Replaced",
    "SENT",
    "Session",
    "common_events",
    "decode",
    "decoder",
    "first_message",
    "hold_thread",
    "identity",
    "installed",
    "kept",
    "profile",
    "program_of",
    "proxy_environment",
    "python_roots",
    "record",
    "rollouts",
    "one_launch",
    "priced",
    "rooms",
    "shell",
    "system_path",
    "thread_file",
    "tools",
    "turns",
    "walled",
    "words",
    "write_texts",
]
