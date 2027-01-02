"""Sessions, whatever harness carries them.

A session is one *lab*'s: an agent's conversation with its model in the thread of a harness, its own
sandbox off, run as its person's own process on their computer, within the room its host gives it
(``durin.computer.host``). A machine of ours that holds seats runs the same host, so there is one
kind of session.

This module holds what is the same for every harness: a session and its equipment, its lab's shell's
environment (``shell``), its texts (``write_texts``), its turns (``turns``), and the reading of what
it left (``rollouts``, ``priced``, ``EventCursor``): a host runs the turns, and our end writes the
texts and reads what came up. ``durin.harness.adapter`` names the harness that runs a model and the
one whose decoder reads a file, and ``durin.harness.harnesses`` starts it.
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
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import durin
from durin import _json as json
from durin.harness import adapter, harnesses
from durin.harness.adapter import rollouts
from durin.session import lab_cli
from durin.session.isolation import (
    FIRST,
    GROUPS,
    SCORE,
    Fence,
    fenced,
    launch_async,
    stop_async,
)
from durin.session.reading import jsonl_records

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
    # The task's environment, which its shell reads and never writes, or None.
    task: Path | None = None
    # The folders of the lab interpreter its shell runs, first on its PATH, which its computer makes
    # from durin's own (`durin.computer.host`), or none for a lab whose run has no task, whose shell
    # runs this process's.
    python: tuple[Path, ...] = ()
    # The folders the task's environment puts on its shell's PATH after the interpreter's, as its
    # caller read them from the task's `environment.json`, whose variables are in ``environment``.
    path: tuple[str, ...] = ()
    # The task's libraries its computer lays for it (``durin.computer.host``), as its caller read
    # them from the task, or None.
    libraries: Libraries | None = None
    # The most cores the lab's work may hold at once (`durin.session.lab_cli`'s ``work``), or None
    # for a lab that has no work.
    cores: int | None = None
    # The session's socket, which a lab's verbs (`durin.session.lab_cli`) and its Git reach, or
    # None.
    socket: Path | None = None
    # Whether every turn on a person's computer requires an active OS sandbox and command room
    # (e.g. a public board): refused on any turn where no real sandbox is active.
    sandbox_required: bool = False

    def __post_init__(self) -> None:
        if type(self.network) is not Network:
            raise ValueError("a lab states its network")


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
    """One lab's session, with its charter (``instructions``), its task's brief and its prompt, all
    of which its first message tells it (``first_message``). It runs the harness its setup names
    (``harness``), at the model and effort its run gives it, each None where it gives none, its
    harness then choosing. A lab that is woken is sent ``retry`` after a turn the provider
    momentarily refused, and ``restart`` after one its computer cut by stopping
    (``durin.computer.host``)."""

    directory: Path
    model: str | None
    effort: str | None
    prompt: str
    lab: Lab
    instructions: str | None = None
    clock: Clock | None = None
    task_brief: str | None = None
    # The thread this session goes on with, as its harness named it (``adapter.thread_of``).
    thread: str | None = None
    # Set, the turn in progress ends at once and counts as one that exited (a lab's pause).
    cut: threading.Event | None = None
    retry: Message | None = None
    restart: Message | None = None
    # The command of the harness its setup names, which carries it where set (``program_of``).
    harness: str | None = None
    # The setup of its computer's it runs on, by its name (``durin.computer.setups``), which its
    # computer's host runs it on; None for the one named for its program, else none.
    setup: str | None = None
    # On a person's computer, the account of its harness it runs on there, by its name
    # (``durin.harness.harnesses.accounts``), as its setup names it; None for its person's own
    # login. It stays here.
    account: str | None = None

    def document(self, root: Path) -> dict[str, Any]:
        """This session as a JSON document, which another machine opens under a ``root`` of its
        own (``of``): every path under ``root`` relative to it, and every other as it is, a path of
        the lab's world, which each end lays alike (``/task``, the task's libraries). A variable
        whose value is a list of paths, one under ``root`` at least, is that list. The callbacks
        (``clock``, ``cut``) stay here. Hosts up to 2.8.5 know other kinds of session, and read
        which this is from ``one_launch``, ``grader`` and ``walled``."""
        lab = self.lab
        return {
            "directory": _relative(self.directory, root),
            "model": self.model,
            "effort": self.effort,
            "one_launch": True,
            **({"harness": self.harness} if self.harness is not None else {}),
            "setup": self.setup,
            "prompt": self.prompt,
            "instructions": self.instructions,
            "task_brief": self.task_brief,
            "thread": self.thread,
            "retry": _message_document(self.retry),
            "restart": _message_document(self.restart),
            "lab": {
                "network": lab.network.document,
                "grader": [],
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
                "walled": False,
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
    ) -> Session:
        """The session a ``document`` holds, its paths under ``root``, with this process's own
        clock; its cut is its turns' (``turns``). Its folder is refused where it would leave
        ``root`` (``below``), and a session of no lab, of one in a wall, or of one with a grader of
        its own, which older ends could open. A lab's other paths may be absolute: its computer
        gives it its own in place of its task, its task's folders on its PATH, its socket and its
        interpreter, and it reads no other (``durin.computer.host``)."""
        lab = document["lab"]
        if lab is None or lab.get("walled") or lab.get("grader"):
            raise ValueError("a session is of one lab, in no wall, with no grader of its own")
        return cls(
            directory=root / below(document["directory"]),
            model=document["model"],
            effort=document["effort"],
            harness=document.get("harness"),
            setup=document["setup"],
            prompt=document["prompt"],
            instructions=document["instructions"],
            task_brief=document["task_brief"],
            thread=document["thread"],
            retry=_message(document["retry"]),
            restart=_message(document["restart"]),
            clock=clock,
            lab=Lab(
                network=_network(lab["network"]),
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
    error: str | None  # the terminal error when its harness exited unsuccessfully


def write_texts(session: Session) -> None:
    """The texts our side sends a session, in its folder: its prompt, its lab's charter and its
    task's brief, beside an empty ``SENT``. Our end writes them, and a computer reads them where our
    end laid them; the lab is told the three as its first message (``first_message``), and a brief
    that changes in the message that wakes it."""
    directory = session.directory
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "prompt.txt").write_text(session.prompt, encoding="utf-8")
    (directory / "charter.txt").write_text(session.instructions or "", encoding="utf-8")
    (directory / "task-brief.txt").write_text(session.task_brief or "", encoding="utf-8")
    # Empty until a message after the first is sent, so a reader knows it records them.
    (directory / SENT).touch()


def program_of(session: Session) -> adapter.Adapter:
    """The harness that carries ``session``: the one its setup names, else the one that runs its
    model (``adapter.of``)."""
    if session.harness is not None:
        return adapter.harness(session.harness)
    return adapter.of(session.model)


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
    """A lab's first message: its charter, its brief and its prompt, each that it
    has, in that order."""
    return "\n\n".join(part for part in (charter, brief, prompt) if part)


# The system's programs, last on a lab's shell's PATH, those a computer's person installed among
# them: Homebrew's on a Mac and /usr/local's.
SYSTEM_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
# Where a room with a network of its own listens for its proxy (``durin.session.doors``).
PROXY = ("127.0.0.1", 3128)


def identity() -> dict[str, str]:
    """Who a program is, which an image's passwd may not say: the user that runs its turn."""
    name = getpass.getuser()
    return {"USER": name, "LOGNAME": name}


def shell(lab: Lab, directory: Path) -> dict[str, str]:
    """The environment of a lab's shell, as its harness, started with it, gives it: the lab's
    variables; its PATH, its lab interpreter's folders first where it has one, else this process's
    Python's, then its task's folders, the commands of its verbs (its client's configuration) and
    the system's programs; its home and its temporary folder in the session's own ``tmp``; who it
    is; and, on Linux, the shell its harness runs each command in (``profile``). A work command's
    job takes it as the shell has it, but what is the room's own (``durin.session.rmd``), and puts
    its own interpreter first."""
    python = tuple(str(path) for path in lab.python)
    fallback = () if python else (str(Path(sys.executable).parent),)
    private = directory / "tmp"
    return {
        **lab.environment,
        # A lab's home shows its person's, and their Git's own settings (a signing key, a helper)
        # are none of its commits'.
        "GIT_CONFIG_GLOBAL": os.devnull,
        **identity(),
        "PATH": ":".join(
            (
                str(lab_cli.config(directory) / "python" / "bin"),
                *python,
                *lab.path,
                *fallback,
                str(lab_cli.config(directory)),
                SYSTEM_PATH,
            )
        ),
        "HOME": str(private / "home"),
        **({"SHELL": str(private / "home" / "bash")} if sys.platform == "linux" else {}),
        **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(private)),
    }


def profile(lab: Lab, directory: Path) -> None:
    """The lab's shell's home with its profile, which a login shell reads after the system's, whose
    own PATH it sets in place of the one the shell was given (Debian's /etc/profile): it gives it
    the lab's again. On a Mac the home links its person's keychains, which the Keychain finds by the
    home a program is run with, so that a harness whose login is the Keychain's finds it from this
    home as from its person's. On Linux, a shell marks itself, and so all it starts, as what Linux
    kills first as memory runs out (``isolation.FIRST``), so that a command that takes it all ends
    and its lab's harness goes on: the one its ``SHELL`` names, as Claude Code and OpenCode run
    theirs, as it starts bash, and a login shell, as Codex runs its person's, by the profile. A link
    its lab left there carries neither file out of the session's folder."""
    environment = shell(lab, directory)
    home = Path(environment["HOME"])
    if not home.resolve().is_relative_to(directory.resolve()):
        raise ValueError(f"{home} lies outside its session, through a link")
    home.mkdir(parents=True, exist_ok=True)
    for name in (".profile", "bash"):
        (home / name).unlink(missing_ok=True)
    first = f"echo {FIRST} >| /proc/self/{SCORE}\n" if sys.platform == "linux" else ""
    (home / ".profile").write_text(f"{first}export PATH={shlex.quote(environment['PATH'])}\n")
    if first:
        bash = Path(environment["SHELL"])
        bash.write_text(f'#!/bin/sh\n{first}exec bash "$@"\n')
        bash.chmod(0o755)
    link = home / "Library" / "Keychains"
    if sys.platform == "darwin" and not link.is_symlink():
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(Path.home() / "Library" / "Keychains")


def proxy_environment(url: str = "http://{}:{}".format(*PROXY)) -> dict[str, str]:
    """What points a program at its room's proxy, at ``PROXY`` unless ``url`` names another: the
    standard variables, in both spellings, with the room's own loopback left to itself."""
    return {
        **dict.fromkeys(("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"), url),
        **dict.fromkeys(("NO_PROXY", "no_proxy"), "localhost,127.0.0.1,127.0.0.0/8,0.0.0.0,::1"),
    }


def harness_of(session: Session) -> harnesses.Harness | None:
    """The harness that carries ``session`` as its computer's person added it, or None."""
    return harnesses.named(program_of(session).command)


def launch(session: Session, fence: Fence | None = None) -> tuple[list[str], dict[str, str]]:
    """The launch of a lab's turn: the command and the environment of the harness that carries
    ``session`` (``harnesses.start``), on its person's login or the account its session names
    (``Session.account``), with its lab's shell's variables and its harness's own, its harness's
    programs' folders last on its PATH, in a home that shows its person's, or what its ``fence``
    lets it reach of theirs. Refused where its person added no such harness, and for an account it
    no longer holds."""
    harness = harness_of(session)
    if harness is None:
        raise harnesses.Refused(f"no harness {program_of(session).command} is added here")
    account = harnesses.account(harness, session.account)
    command, own, path = harnesses.start(
        harness, session.model, session.effort, session.directory, account
    )
    (session.directory / "command.json").write_text(
        json.dumps(command, indent=2) + "\n", encoding="utf-8"
    )
    environment = {**shell(session.lab, session.directory), **own}
    harnesses.home(Path(environment["HOME"]), fence, harness, account)
    return command, {**environment, "PATH": f"{environment['PATH']}:{path}"}


async def turns(
    session: Session,
    *,
    cut: Callable[[], Awaitable[object]] | None = None,
    wake: Callable[[str | None], Awaitable[Message | None]] | None = None,
    again: Message | None = None,
    fence: Callable[[], Fence | None] | None = None,
    tools: Callable | None = None,
    failover: Callable[[Session, str], Session | None] | None = None,
) -> Ended:
    """Run one session's turns to their end or its deadline, and say how they ended. Its texts are
    in its folder (``write_texts``).

    A session is one thread of turns, each a process of its harness, within the fence ``fence()``
    gives as it starts, where it gives one (``isolation``). A turn's end ends the session, unless
    ``wake`` is given: it waits, with no model call, for what wakes the lab and returns the message
    that resumes the thread, or None when the session is over. The session's clock bounds the wait.
    A turn ends at once once ``cut()`` returns, and counts as one that exited, its partial items
    kept in the thread. With ``wake`` given, no failed turn ends a lab. One that stopped on the
    provider's momentary refusal, a 429 or a 5xx that is no plan's limit, goes on after a pause with
    the session's ``retry`` (or, before its thread is named, from its start), each pause in
    ``lab-retries.jsonl``. Before either, a failed turn whose words ``failover`` takes, as its
    host's does a turn its plan's limit ended (with a 429 too) where another of its computer's
    setups can run it, goes on at once on the session it gives, with the session's ``retry``, from
    its thread, which its own folder holds whatever login it runs on. Any other failed turn is given
    to ``wake`` as why it failed, in its harness's words: its lab rests until a person brings it
    back. A provider's flag of what it was sent is such a failure: nothing here sends a flagged
    request again, nor rewords it to get past the provider's check, and only a person decides
    whether its lab goes on.

    The first message is the lab's charter, brief and prompt (``first_message``); each after it is a
    line of ``SENT`` as it is sent, with its time, kind and parts. A lab is told a new brief in what
    wakes it, and its first message is never rewritten. A message that wakes it may switch its model
    and effort (``Message.switch``): from the turn it starts, its harness runs at them on the same
    thread, its ``SENT`` line saying so. A switch to a model another harness runs is never made: it
    is given to ``wake`` as why, as a failed turn is, and its lab rests. With ``again``, the
    session's turns went on before in a process that has gone (a person's computer that started
    again, ``durin.computer.host``), and its first turn here goes on with its ``thread``, sending
    ``again`` as a message after the first, at the model and effort its session names now, which is
    what any switch it carries made them, since its end opened it again with them."""
    program = program_of(session)
    # The commands of its verbs, on its shell's PATH: they ask the session's socket, which its host
    # serves in this loop.
    await asyncio.to_thread(lab_cli.configure, session.directory, session.lab, program.shell)

    def started(session: Session, thread: str | None) -> tuple[list[str], dict[str, str]]:
        """The command its turns run, at its session's model and effort, on ``thread`` where its
        harness has named one: the same command resumes it, its prompt on stdin."""
        command, environment = launch(session, None if fence is None else fence())
        return (command if thread is None else harnesses.resume(command, thread)), environment

    directory = session.directory
    thread = session.thread
    command, environment = started(session, thread)
    if session.clock is not None:
        session.clock.check()
    # The message a turn sends after the first, None while it is the first.
    message: Message | None = again
    turn, refused = 0, 0
    resumed = thread is not None

    async def woken(failed: str | None) -> Message | None:
        """What wakes the lab, past any switch its harness cannot make, each given back to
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
        if message is not None:
            with (directory / SENT).open("a", encoding="utf-8") as sent:
                document = {"at": time.time(), **message.document}
                sent.write(json.dumps(document, ensure_ascii=False) + "\n")
            prompt = message.text
        else:
            prompt = first_message(
                session.instructions or "", session.task_brief or "", session.prompt
            )
        async with tools(session, environment) if tools else contextlib.nullcontext() as contract:
            ended, outcome = await _turn(
                session, command, environment, prompt, cut, fence, contract
            )
        if wake is None or ended != "exit":
            break
        if not resumed:
            # The same command resumes the thread its first turn names; stdin gives the prompt.
            thread = adapter.thread_of(directory)
            if thread is not None:
                command, resumed = harnesses.resume(command, thread), True
        failed = None
        if outcome != 0:
            failed = adapter.failure(directory) or f"{program.name} exited with {outcome}"
            # Its failover first, which takes a plan's limit its harness may say with a 429 too.
            moved = None if failover is None else failover(session, failed)
            if moved is not None:
                # On another login, from this turn on, from its thread.
                session = moved
                command, environment = started(session, thread if resumed else None)
                message = session.retry if resumed else message
                refused = 0
                continue
            # At its plan's limit, with no other setup to go on on, it rests: asked again, it is
            # refused until the limit resets.
            error = None if _limited(session, failed) else adapter.refusal(directory)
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
                # A first turn refused before its harness named its thread is asked again.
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
            # From this turn on, its harness runs at the model and effort it switched to.
            model, effort = woke.switch
            session = replace(session, model=model, effort=effort)
            command, environment = started(session, thread if resumed else None)
        # A first turn cut, or failed, before its harness named its thread is asked again from
        # its start.
        message = woke if resumed else message
    return Ended(
        ended=ended,
        exit_code=outcome,
        error=None if outcome == 0 else adapter.failure(directory),
    )


def _limited(session: Session, failed: str) -> bool:
    """Whether ``failed``, a turn's words, say its plan's limit was reached, as its harness on this
    computer says it (``harnesses.limited``)."""
    return harnesses.limited(harness_of(session), failed)


def python_roots() -> tuple[Path, ...]:
    """The interpreter's environment and both names of its base: a venv points at the alias. A
    lab's tool, its doors and its lab interpreter run on it, whatever its harness."""
    base = Path(sys.executable).resolve().parents[1]
    alias = Path(getattr(sys, "_base_executable", sys.executable)).parents[1]
    return tuple(dict.fromkeys((Path(sys.prefix).resolve(), base, alias)))


def installed() -> tuple[Path, ...]:
    """This program's own installation, which a lab's verbs, its Git's helper and its harness's
    client run from in its room: its Python's roots and the folder of its package, Durin's, which
    imports nothing of ours but itself."""
    return (*python_roots(), Path(durin.__file__).parent)


async def _turn(
    session: Session,
    command: list[str],
    environment: Mapping[str, str],
    prompt: str,
    cut: Callable[[], Awaitable[object]] | None,
    fence: Callable[[], Fence | None] | None = None,
    contract: harnesses.RoomContract | None = None,
) -> tuple[str, int]:
    """One process of the session's harness from its launch to its end: how it ended, and its exit
    code. What it prints is added to the session's events and stderr. It runs in the lab's folder,
    with the session's environment alone, as the person's own process, within the fence ``fence()``
    gives where it gives one, and under a tether that ends it with this process, a host killed alone
    too (``isolation``), so that it spends nothing of its person's plan once our end counts its
    computer away. A turn that ``cut()`` ends, once it returns, is stopped as an expired one is, and
    exited, with 0."""
    directory = session.directory
    active = None if fence is None else fence()
    if session.lab.sandbox_required and active is None:
        raise harnesses.Refused("this run requires a sandbox, and none is active")
    if contract is None and active is not None:
        harness = harness_of(session)
        account = None if harness is None else harnesses.account(harness, session.account)
        contract = harnesses.contract(harness, directory, active, account)
    command, active = harnesses.apply_contract(command, active, contract)
    # As who it runs as: on a Mac Claude Code finds its person's login in the Keychain by their user
    # name, and with none it answers "Not logged in". What it prints it writes to the session's
    # files itself, which only it holds open once it has started.
    with (
        (directory / "events.jsonl").open("ab") as events,
        (directory / "stderr.log").open("ab") as errors,
    ):
        process = await launch_async(
            fenced(command, active),
            environment={**environment, **identity()},
            stdin=asyncio.subprocess.PIPE,
            stdout=events,
            stderr=errors,
            cwd=(directory / "lab").resolve(),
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
        await stop_async(process, group)
        outcome = (await asyncio.gather(communication, return_exceptions=True))[0]
        # What it wrote is on the disk once it has stopped, as a turn's end keeps it.
        for name in ("events.jsonl", "stderr.log"):
            with (directory / name).open("ab") as written:
                os.fsync(written.fileno())
    if isinstance(outcome, BaseException):
        raise outcome
    return ended, 0 if was_cut else outcome


async def _never() -> None:
    await asyncio.get_running_loop().create_future()


def decode(records, *, source, state=None, tools=None):
    """A session file's records decoded by the harness's reader it is (``adapter.reading``), given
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


def priced(directory: Path) -> list[Path]:
    """The files whose usage prices a session: its harness's own, a request a line, where it keeps
    any we read (``Adapter.own``); else its record (``rollouts``), which says each turn's usage
    alone, short of its provider's count."""
    own = [
        path
        for program in adapter.programs()
        if program.own is not None
        for path in program.own(directory)
    ]
    return own or rollouts(directory)


def tools(kind: str) -> frozenset[str]:
    """Every harness's tools of a kind, ``shells``, ``writers`` or ``waits``, by the names its
    decoder gives their calls."""
    return frozenset().union(*(getattr(program, kind) for program in adapter.programs()))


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
    "Ended",
    "EventCursor",
    "HOST",
    "Lab",
    "Libraries",
    "Message",
    "Network",
    "PROXY",
    "Replaced",
    "SENT",
    "SYSTEM_PATH",
    "Session",
    "below",
    "common_events",
    "decode",
    "decoder",
    "first_message",
    "identity",
    "installed",
    "launch",
    "priced",
    "profile",
    "program_of",
    "proxy_environment",
    "python_roots",
    "rollouts",
    "shell",
    "tools",
    "turns",
    "words",
    "write_texts",
]
