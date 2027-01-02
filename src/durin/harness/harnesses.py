"""The harnesses a person's computer runs its labs on: any program that speaks the Agent Client
Protocol (ACP), added by setup, with ``rosadelmar computer harness add``, or in a script
with ``add WORD`` or ``add WORD -- COMMAND...`` for one already on this computer.

Each is one file, ``ROOT/WORD/harness.json`` (``Harness``): the word it was added by, the name and
version it says of itself, the command that starts its ACP, every path whole, and the PATH of the
shell that added it. ``add`` alone writes it, once the harness has answered (``check``), and beside
it, for one it fetched, lays the files at ``ROOT/WORD/VERSION``. What it fetches is what ACP's
registry lists (``REGISTRY``), at the version it lists, when setup or its person adds it.
An npm package runs on the one Node of ``NODE``. A command of the person's own is started
where it is, renews itself, and stays when its word is added again alone.

What we know of a few of them is data, ``src/durin/harness/facts/WORD.toml`` (``Facts``), found by
the registry's id a harness was added by, else by the name it says of itself, which its vendor may
change: above all what keeps its person's own settings and connected accounts out of a lab, which
is granted everything it asks. One with no facts requires approval in the terminal picker or
``--yes`` in a named command. That approval holds when it is renewed, as ``--sign-in`` does.

A harness's login is its person's own, in their home, which its labs hold a copy of where its
facts or its person say what it is (``login``); or, once Durin signed it in (``sign_in``), a folder
of Durin's own, ``FOLDERS/WORD/default`` (``DEFAULT``), where its person declared no login of
theirs. It may hold more, each an account its person names (``add_account``), its folder
``FOLDERS/WORD/NAME`` unless they name another, kept in ``ROOT/WORD/accounts.json``
(``ACCOUNTS``). A login in a folder of its own (``logins.Account``) is signed in, started and run
on that folder itself, which its sandbox lets it write and a lab's home shows in place of its
person's: whatever files its program keeps its login in, nothing of it passing through Durin, so
that one program runs on several of its person's plans.

``start`` is the launch of every turn of a harness, a lab's (``session_program.launch``) and a
thread's (``durin.session.threads``): the client of a turn (``durin.harness.acp_client``) around the
harness's command, with its facts, on its person's own login or one of its accounts.
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import dataclasses
import fcntl
import functools
import hashlib
import io
import os
import platform
import queue
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tomllib
import urllib.request
import zipfile
from collections.abc import (
    AsyncIterator,
    Callable,
    Container,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from durin import __version__
from durin import _json as json
from durin.harness import acp_client, adapter, logins
from durin.session import isolation, mask

ROOT = Path("~/.local/share/durin/harnesses")
REGISTRY = "https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json"
FILE = "harness.json"
# The file beside it that names its accounts, and where an account's folder is unless its person
# names one: out of ``ROOT``'s folder, which every agent reads (``reach``).
ACCOUNTS = "accounts.json"
FOLDERS = Path("~/.local/state/durin/accounts")
# What a harness prepares in its own folder at a check, outside what a lab of it reaches.
CHECKS = Path("~/.local/state/durin/checks")
# Where Durin starts a harness for a moment, in a folder that then goes (``temporary``), and how
# long one whose process was killed stays: no system sweeps a home.
TEMPORARY = Path("~/.local/state/durin/tmp")
LEFT_SECONDS = 86400
# The account a harness's own login is once Durin signed it in (``sign_in``), its folder's name
# among its accounts', which no account of its person's takes.
DEFAULT = "default"
# The words a turn that failed on its plan's limit ends with, where a harness's facts say none
# (``Facts.limited``): a plan, session or usage window limit, not a transient burst 429.
LIMITED = (
    r"(?i)\b(?:usage|plan|session|weekly|daily|monthly)[ _-]?limit|hit your [\w -]*limit"
    r"|\b(?:usage|plan|quota)[ _-]?(?:limit[ _-]?)?(?:reached|exceeded)\b"
)
# The Node an npm package of the registry runs on, fetched the first time one needs it, by its
# platform in Node's own words: its archive's SHA-256.
NODE_VERSION = "v22.23.5"
NODE = {
    "darwin-arm64": "e7131995759b61a0170b646010d2ad35a5d37b4cb0d471f3e8317eac6f742f3d",
    "darwin-x64": "c53383238206b9ae4db23c5d8a63645e2e753bec8ab51a49cc81939aa64e9422",
    "linux-arm64": "8bd3dc69eee8f3f226315a80d7d1d4faccf217a4c8fae500168ac2e38f3bdba3",
    "linux-x64": "c54118104acc524633b5abe106bbf44a53126ec8b4e5fa105cb92b5d7de8a1a1",
}
# How long a check waits for a harness to open a session.
CHECK_SECONDS = 60
# The most models a computer says of a harness, and the longest name of one.
MODELS, MODEL_LENGTH = 200, 256
# A model's name as a run may give it, which a harness's own value may not be (Cursor's
# `claude-haiku-5-5[thinking=true]`), where the name beside it is.
_NAMED = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")
_WORD = re.compile(r"[a-z0-9][a-z0-9._-]*")
# The person's startup files, which a lab's home holds none of: its shell's profile is ours, and
# Git's own file is none (``session_program.shell``).
STARTUP = frozenset(
    (
        ".bash_login .bash_logout .bash_profile .bashrc .gitconfig .profile .zlogin .zlogout "
        ".zprofile .zshenv .zshrc"
    ).split()
)


class Refused(ValueError):
    """Why a harness is not added, in words its person acts on."""


@dataclass(frozen=True, slots=True)
class Facts:
    """What we hold of one harness, its file's words (``src/durin/harness/facts``): the ``word`` it
    is added by and the ``names`` it says of itself (ACP's ``agentInfo.name``), its ``ids`` in the
    registry, its own ``command`` with the arguments that start its ACP (``serve``), and the
    variable its own chat's shell holds (``chat``, by its name or, ending in ``*``, its prefix); the
    session ``mode`` with no approvals and no sandbox; what its session is opened with beside ACP's
    own (``meta``); its variables (``env``: a value, or a name in a table, may hold ``{model}``,
    ``{effort}`` and ``{lab}``, the folder its agent works in, left out where the session names
    none, ``{session}``, the session's own folder, or ``~``, and a table is given as JSON), and
    those it needs on Linux with no display (``displayless``); a program of the
    person's own a variable names to it (``runs``), the oldest version of these that takes what a
    turn gives it (``least``), and where the copy it came with lies, for a person with none
    (``bundled``: ``_bundled``); a folder of the session's own a variable names, which links the
    person's (``own``: ``_own``), and what it says, signed out, where they lack an entry it links
    (its ``lacking``: ``check``); what of its person's home its login is, each file, which its
    agents hold a copy of (``logins``), or folder, ending in ``/``, which a sandbox lets them reach
    (``login``: ``reach``);
    how to send commands to a separate sandbox (the ``server`` it asks, or the variable of what it
    puts before each, ``prefix``, else by ``PROGRAMS``), which ``keys`` stay behind, and which
    folders of its home, whose files it would run, are ``empty`` for it, beside those of every
    checkout (``WORKSPACE_CONTROL_MASK``) (``room``);
    the ``mode``, ``meta`` and ``env`` laid over these for a session with no tools of its own
    (``toolless``: ``start``);
    the last words of a turn it ended as answered that failed (``fails``), or the update it sends as
    one does (``failing``); the words of a turn that failed on its plan's limit (``limited``, else
    ``LIMITED``); and the program of its own that says its plan's limits, and the method it is asked
    by (``quota``: ``command`` and ``method``, ``quota_program``)."""

    word: str
    names: tuple[str, ...] = ()
    ids: tuple[str, ...] = ()
    command: str | None = None
    serve: tuple[str, ...] = ()
    chat: str | None = None
    mode: str | None = None
    meta: Mapping[str, Any] = field(default_factory=dict)
    env: Mapping[str, Any] = field(default_factory=dict)
    displayless: Mapping[str, str] = field(default_factory=dict)
    runs: Mapping[str, str] = field(default_factory=dict)
    least: str | None = None
    bundled: Mapping[str, Sequence[str]] = field(default_factory=dict)
    own: Mapping[str, Any] | None = None
    login: tuple[str, ...] | None = None
    fails: str | None = None
    failing: Mapping[str, Any] | None = None
    limited: str | None = None
    quota: Mapping[str, Any] | None = None
    room: Mapping[str, Any] | None = None
    toolless: Mapping[str, Any] = field(default_factory=dict)


@functools.cache
def known() -> tuple[Facts, ...]:
    """Every harness we hold facts of."""
    found = []
    for path in sorted(Path(str(resources.files("durin.harness") / "facts")).glob("*.toml")):
        table = tomllib.loads(path.read_text(encoding="utf-8"))
        lists = {
            name: tuple(table[name]) for name in ("names", "ids", "serve", "login") if name in table
        }
        found.append(Facts(**{**table, **lists}))
    return tuple(found)


def facts(word: str) -> Facts:
    """The facts of the harness we hold by ``word``."""
    return next(each for each in known() if each.word == word)


@dataclass(frozen=True, slots=True)
class Harness:
    """One harness of this computer, as ``harness.json`` holds it: the ``word`` it was added by, the
    ``name`` and ``version`` it says of itself, where it came from (``id``, the registry's, None for
    a command of the person's own), the command that starts its ACP (``start``) with the variables
    the registry gives it (``env``), the ``path`` of the shell that added it, and any ``login``
    its person declared beside its facts' (``login``), which its file holds only where they
    did."""

    word: str
    name: str
    version: str | None
    id: str | None
    start: tuple[str, ...]
    path: str
    env: Mapping[str, str] = field(default_factory=dict)
    login: tuple[str, ...] | None = None

    @property
    def program(self) -> adapter.Adapter:
        """Its record in the table (``adapter.of``)."""
        return adapter.of(f"{self.word}:")

    @property
    def facts(self) -> Facts | None:
        """What we hold of it: by the registry's id it was added by, which stays as its vendor
        renames it; else by the name it says of itself, or, where our facts name none, by its
        command's."""
        commands = {Path(part).name for part in self.start}
        held = known()
        return next(
            (each for each in held if self.id in each.ids),
            next(
                (
                    each
                    for each in held
                    if self.name in each.names or (not each.names and each.command in commands)
                ),
                None,
            ),
        )


def added() -> tuple[Harness, ...]:
    """The harnesses of this computer, by their words."""
    found = []
    for path in sorted(ROOT.expanduser().glob(f"*/{FILE}")):
        try:
            held = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue  # Removed between listing the programs and reading one.
        lists = {name: tuple(held[name]) for name in ("start", "login") if name in held}
        found.append(Harness(**{**held, **lists}))
    return tuple(found)


def login(harness: Harness) -> tuple[str, ...] | None:
    """Where ``harness``'s login is in its person's home, each a file or, ending in ``/``, a
    folder: its facts' where we hold them, with any its person declared beside them; None where
    neither says."""
    held = harness.facts
    known = () if held is None or held.login is None else held.login
    declared = () if harness.login is None else harness.login
    combined = tuple(dict.fromkeys((*known, *declared)))
    return combined or None


def kept() -> None:
    """The copies of each added harness's login in step with its person's (``logins.keep``), where
    its own login is theirs (``account``)."""
    for each in added():
        if (named := login(each)) is not None and account(each, None) is None:
            logins.keep(each.word, named)


def accounts(harness: Harness) -> tuple[logins.Account, ...]:
    """The accounts of ``harness`` its person added beside their own login, by their names."""
    path = ROOT.expanduser() / harness.word / ACCOUNTS
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ()
    return tuple(logins.Account(each["name"], Path(each["folder"])) for each in held)


def account(harness: Harness, name: str | None) -> logins.Account | None:
    """The account of ``harness`` named ``name``. For its own login (``name`` None), the folder
    Durin signed it in (``DEFAULT``), where it did and its person declared no login of theirs;
    else None, its person's home. A name it holds no account by is refused."""
    if name is None:
        folder = FOLDERS.expanduser() / harness.word / DEFAULT
        signed = harness.login is None and folder.is_dir()
        return logins.Account(DEFAULT, folder) if signed else None
    found = next((each for each in accounts(harness) if each.name == name), None)
    if found is None:
        raise Refused(f"{harness.word} holds no account {name} here")
    return found


def _account_name(name: str | None) -> str:
    if not name or not _WORD.fullmatch(name) or name == DEFAULT:
        raise Refused(
            f"{name!r} is no account's name: give one of small letters, digits, - and ., "
            f"other than {DEFAULT}, its own login's"
        )
    return name


def add_account(word: str, name: str, folder: str | Path | None = None) -> logins.Account:
    """An account of the harness ``word`` added, or its folder renamed: its login in ``folder``, a
    folder of its person's home that is not the home itself, else ``FOLDERS/WORD/NAME``, made
    theirs alone where it is not there. Refused where the harness is not added, and where the name
    is no word or its own login's (``DEFAULT``)."""
    harness = named_by(word)
    if harness is None:
        raise Refused(f"no harness {word} is added here: add it first")
    _account_name(name)
    home = Path.home()
    place = FOLDERS.expanduser() / word / name if folder is None else Path(folder).expanduser()
    place = Path(os.path.abspath(place))
    if place == home or not place.is_relative_to(home):
        raise Refused(f"{folder} is not a folder of your home: an account's login is in one")
    added = logins.Account(name, place)
    with _making(ROOT.expanduser() / word):
        place.mkdir(mode=0o700, parents=True, exist_ok=True)
        _accounts(harness, [*(each for each in accounts(harness) if each.name != name), added])
    return added


def remove_account(word: str, name: str) -> logins.Account:
    """The account ``name`` of the harness ``word`` gone from Durin; its folder, its person's
    login, stays where it is."""
    harness = named_by(word)
    if harness is None:
        raise Refused(f"no harness {word} is added here")
    with _making(ROOT.expanduser() / word):
        gone = account(harness, name)
        assert gone is not None
        _accounts(harness, [each for each in accounts(harness) if each.name != name])
    return gone


def _accounts(harness: Harness, held: Sequence[logins.Account]) -> None:
    """``held`` as the accounts of ``harness``, in its file whole; the file gone where none is."""
    for old in set(accounts(harness)).difference(held):
        shutil.rmtree(CHECKS.expanduser() / harness.word / old.name, ignore_errors=True)
    path = ROOT.expanduser() / harness.word / ACCOUNTS
    if not held:
        path.unlink(missing_ok=True)
        return
    document = [{"name": each.name, "folder": str(each.folder)} for each in held]
    temporary = path.with_name(f".{ACCOUNTS}.{os.getpid()}")
    temporary.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def limited(harness: Harness | None, words: str) -> bool:
    """Whether ``words``, a failed turn's as ``harness``'s program said them, say its plan's limit
    was reached: in the words its facts name (``Facts.limited``), else in any agent's
    (``LIMITED``)."""
    held = None if harness is None else harness.facts
    pattern = LIMITED if held is None or held.limited is None else held.limited
    return re.search(pattern, words) is not None


def quota_program(
    harness: Harness, account: logins.Account | None, folder: Path
) -> tuple[list[str], dict[str, str], str] | None:
    """How ``harness``'s own program says the limits of its person's plan, or its ``account``'s,
    where its facts name one (``Facts.quota``) and it is on this computer: its command, found as
    its programs are (``_path``), and its variables, as a lab's are, in a home of its own in
    ``folder`` that shows its login alone (its copies, or its account's folder) and on the folder
    of its own that links it (``_own``), so that it reads and refreshes the login its agents share
    and nothing else of its person's; and the method it is asked by. None where it has none."""
    held, named = harness.facts, login(harness)
    if held is None or held.quota is None or (account is None and named is None):
        return None
    command = list(held.quota["command"])
    program = _program(harness, command[0])
    if program is None:
        return None
    if account is None and named is not None:
        logins.keep(harness.word, named)
    own_home = folder / "home"
    own_home.mkdir(parents=True, exist_ok=True)
    # A fence that reaches nothing: the home shows its login, and no more.
    home(own_home, isolation.Fence(Path.home(), (), ()), harness, account)
    kept = (
        "LANG",
        "LC_ALL",
        "TERM",
        "USER",
        "LOGNAME",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    )
    environment = {
        **{key: os.environ[key] for key in kept if key in os.environ},
        "PATH": _path(harness),
        **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(folder)),
        "HOME": str(own_home),
        **_environment(harness, held, account, session=str(folder)),
        **_own(harness, folder / "own", account),
    }
    return [program, *command[1:]], environment, str(held.quota["method"])


def named(command: str) -> Harness | None:
    """The harness of this computer whose rows are named ``command`` (``Harness.program``)."""
    return next((each for each in added() if each.program.command == command), None)


# What a harness says as it starts.


@dataclass(frozen=True, slots=True)
class Checked:
    """What a harness said as it opened a session in an empty folder, with no model call: whether it
    can run a lab (``why`` not, in words its person acts on, None where it can), the name and
    version it says of itself, whether it is signed out (``signed_out``), the ways to sign in
    (``sign_in``, each its id and name) even for another login, and the models it lists."""

    why: str | None
    name: str | None = None
    version: str | None = None
    sign_in: tuple[tuple[str, str], ...] = ()
    models: tuple[str, ...] = ()
    signed_out: bool = False


def _environment(
    harness: Harness,
    held: Facts | None,
    account: logins.Account | None = None,
    **given: str | None,
) -> dict[str, str]:
    """The variables ``harness`` is started with beside its lab's shell's: the registry's and its
    facts' (``displayless`` among them), a place of ``~`` there being in ``account``'s folder where
    it runs on one."""
    if held is None:
        return dict(harness.env)

    def filled(value: Any) -> Any:
        if isinstance(value, Mapping):
            parts = {filled(name): filled(part) for name, part in value.items()}
            return {name: part for name, part in parts.items() if None not in (name, part)}
        if not isinstance(value, str):
            return value
        if value in ("{model}", "{effort}", "{lab}"):
            return given.get(value.strip("{}"))
        if value.startswith("~"):
            return str(logins.rooted(Path(value).expanduser(), account))
        return value.replace("{session}", given.get("session") or "")

    tables = {name: filled(value) for name, value in held.env.items()}
    environment = {**displayless(held), **harness.env}
    for name, value in tables.items():
        environment[name] = value if isinstance(value, str) else json.dumps(value)
    for variable, command in held.runs.items():
        found = _program(harness, command)
        if found is not None and not _outdated(harness, found):
            environment[variable] = found
    return environment


def displayless(held: Facts) -> dict[str, str]:
    """The variables a harness needs on Linux with no display (``Facts.displayless``), each as this
    process has it where it does; none elsewhere."""
    if sys.platform != "linux" or any(map(os.environ.get, ("DISPLAY", "WAYLAND_DISPLAY"))):
        return {}
    return {name: os.environ.get(name, value) for name, value in held.displayless.items()}


def _outdated(harness: Harness, program: str) -> bool:
    """Whether ``program``, its person's own, is older than ``harness`` takes (``least``): it then
    runs the one it came with. One that does not say its version is not."""
    held = harness.facts
    if held is None or held.least is None:
        return False
    said = _version(program, os.stat(program).st_mtime_ns, _path(harness))
    return () < said < _numbers(held.least)


@functools.cache
def _version(program: str, _changed: int, path: str) -> tuple[int, ...]:
    """The version ``program`` says it is, asked once until its file changes."""
    asked = [program, "--version"]
    try:
        said = subprocess.run(
            asked, env={**os.environ, "PATH": path}, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return ()
    return _numbers(said.stdout)


def _numbers(version: str) -> tuple[int, ...]:
    found = re.search(r"\d+(?:\.\d+)+", version)
    return () if found is None else tuple(map(int, found[0].split(".")))


def _path(harness: Harness) -> str:
    """Where ``harness`` finds programs: as the shell that added it did, then ``~/.local/bin``,
    then, where it runs a script it came with (``_bundled``), the folder of the Node it runs on."""
    path = os.pathsep.join((harness.path, str(Path.home() / ".local/bin")))
    for command in () if harness.facts is None else harness.facts.bundled:
        if shutil.which(command, path=path) is None and _script(_bundled(harness, command)):
            return os.pathsep.join((path, str(Path(harness.start[0]).parent)))
    return path


def _program(harness: Harness, command: str) -> str | None:
    """Where ``harness`` finds the program ``command``: on its PATH, else the copy it came with."""
    return shutil.which(command, path=_path(harness)) or _bundled(harness, command)


def _bundled(harness: Harness, command: str) -> str | None:
    """The copy of ``command`` that ``harness`` came with, at the first place its facts say that
    holds one (``Facts.bundled``), each looked for as Node looks for a package: beneath each folder
    above the harness's own files."""
    held = harness.facts
    files = [Path(part).resolve() for part in harness.start if os.path.isabs(part)]
    return next(
        (
            str(found)
            for place in (() if held is None else held.bundled.get(command, ()))
            for file in files
            for above in file.parents
            for found in sorted(above.glob(place))
            if found.is_file() and os.access(found, os.X_OK)
        ),
        None,
    )


def _script(program: str | None) -> bool:
    """Whether ``program`` is one npm laid for a package, which its harness's Node runs."""
    return program is not None and Path(program).parent.name == ".bin"


def reach(
    harness: Harness, account: logins.Account | None = None
) -> tuple[tuple[Path, ...], tuple[Path, ...]] | None:
    """What of its person's home an agent of ``harness`` reaches in a sandbox
    (``isolation.Fence``): to read, the folder of Durin's own harnesses and their Node (``ROOT``'s),
    each program its start and its facts name with its installation, each folder of its PATH,
    and what its own folder links of its person's beside its login;
    to read and write, its ``account``'s folder where it runs on one, and no other login's, else
    the folder of its login's copies and each folder of its login. None where it runs on its
    person's login and neither they nor its facts say what that is: it runs in no sandbox, which
    would keep its login from it."""
    held, home, named = harness.facts, Path.home(), login(harness)
    if account is None and named is None:
        return None
    runs = (_program(harness, each) for each in (() if held is None else held.runs.values()))
    programs = [Path(word) for word in (*harness.start, *runs) if word and os.path.isabs(word)]
    linked = []
    if account is None and held is not None and held.own is not None:
        theirs = Path(held.own["from"]).expanduser()
        login_paths = {Path(path).expanduser() for path in named or ()}
        linked = [theirs / name for name in held.own["link"] if theirs / name not in login_paths]
    readable = (
        ROOT.expanduser().parent,
        *linked,
        *_laid(programs),
        *(
            Path(folder)
            for folder in _path(harness).split(os.pathsep)
            if folder and home in Path(folder).parents
        ),
    )
    writable = (
        (account.folder,)
        if account is not None
        else (logins.folder(harness.word), *logins.folders(named or ()))
    )
    return tuple(dict.fromkeys(readable)), writable


def serves(harness: Harness) -> tuple[Path, ...]:
    """What the server that runs ``harness``'s commands is read from, where its facts name one."""
    held = harness.facts
    server = None if held is None or held.room is None else held.room.get("server")
    found = None if server is None else _program(harness, held.runs[server])
    if _script(found):
        # Its harness's Node, and the packages it loads beside its own.
        return (*_laid((Path(harness.start[0]),)), Path(found).parents[1])
    return _laid(() if found is None else (Path(found),))


def _laid(programs: Iterable[Path]) -> tuple[Path, ...]:
    """Each of ``programs`` that is there, and its installation."""
    return tuple(path for one in programs if one.exists() for path in (one, _installation(one)))


def _installation(program: Path) -> Path:
    """Where a program is installed, links resolved: the nearest folder above it that is a Node
    package (its ``package.json``), whose files it loads, else its own folder; the program alone
    where that would be its person's home or a folder above it."""
    resolved, home = program.resolve(), Path.home().resolve()
    folder = next(
        (above for above in resolved.parents if (above / "package.json").is_file()),
        resolved.parent,
    )
    return resolved if home.is_relative_to(folder) else folder


# The fence an agent of a harness runs in on this computer, on its person's login or an account,
# None where it runs in none (`durin.computer.sandbox.fence`, which this module cannot import).
Fenced = Callable[..., isolation.Fence | None]


def check(
    harness: Harness,
    fence: isolation.Fence | None = None,
    account: logins.Account | None = None,
    *,
    model: str | None = None,
    effort: str | None = None,
) -> Checked:
    """Start ``harness`` in an empty folder and a home of its own, as a lab of it starts, within
    ``fence`` where given, so that it meets what a lab of it meets, on its person's login or its
    ``account``, and open a session at the given model and effort with no model call. Where it is
    signed out, say what its facts say of a missing login file (``own``'s ``lacking``), or whether
    it is signed in outside the fence (``OUTSIDE``), its login where Durin keeps no copy of it."""
    said = _started(harness, fence, account, model=adapter.unworded(model), effort=effort)
    held = harness.facts
    if not said.signed_out:
        return said
    if account is None and held is not None and held.own is not None and "lacking" in held.own:
        theirs = Path(held.own["from"]).expanduser()
        if not all((theirs / name).exists() for name in held.own["link"]):
            return dataclasses.replace(said, why=f"{said.why}; {held.own['lacking']}")
    if fence is not None and account is None and _started(harness).why is None:
        return dataclasses.replace(said, why=f"{said.why}; {OUTSIDE.format(word=harness.word)}")
    return said


# What its person is told of a harness signed out in its sandbox, on their own login, that is
# signed in outside it: its program keeps its login where Durin keeps no copy of it.
OUTSIDE = (
    "it is signed in outside the sandbox its agents run in, so it keeps its login where Durin "
    "keeps no copy of it: sign it in by Durin (`rosadelmar computer harness add {word} --sign-in "
    "WAY`), which keeps its login in a folder of Durin's own, or say where its login is (--login "
    "PATH, a file or a folder ending in /, for each)"
)


def _started(
    harness: Harness,
    fence: isolation.Fence | None = None,
    account: logins.Account | None = None,
    **settings: str | None,
) -> Checked:
    """``harness`` started in an empty folder and a home of its own, as a lab of it starts, a
    session opened as a lab's is; on its person's login, its copies kept before it starts and
    after it ends."""
    named = login(harness) if account is None else None
    if named is not None:
        logins.keep(harness.word, named)
    try:
        return _opening(harness, fence, account, **settings)
    finally:
        if named is not None:
            logins.keep(harness.word, named)


def _opening(
    harness: Harness,
    fence: isolation.Fence | None,
    account: logins.Account | None = None,
    **settings: str | None,
) -> Checked:
    """``harness`` started in an empty folder and a home of its own, a session opened as a lab's
    is; and all it started gone before the folder goes. Fenced checks of one login take turns
    on one folder of the harness's own, so it need only prepare its dependencies once. Its home
    and working folder are new each time."""
    held = harness.facts
    with contextlib.ExitStack() as stack:
        folder = stack.enter_context(temporary("durin-harness-"))
        empty, own_home = Path(folder) / "empty", Path(folder) / "home"
        empty.mkdir()
        own_home.mkdir()
        home(own_home, fence, harness, account)
        own = Path(folder) / "own"
        if fence is not None:
            fence = dataclasses.replace(fence, writable=(*fence.writable, Path(folder)))
        if fence is not None and held is not None and held.own is not None:
            checks = CHECKS.expanduser() / harness.word / (account.name if account else ".person")
            stack.enter_context(_making(checks))
            own = checks / "own"
            fence = dataclasses.replace(fence, writable=(*fence.writable, own))
        environment = {
            **os.environ,
            "PATH": _path(harness),
            # A temporary folder and a home of its own, as a lab has (``session_program.shell``).
            **_temporaries(held, folder),
            "HOME": str(own_home),
            # Told as a sign-in in this terminal is, so that it lists the ways that work there.
            **_browserless(),
            **_environment(harness, held, account, session=folder, **settings),
            **_own(harness, own, account),
        }
        try:
            process = subprocess.Popen(
                isolation.fenced(harness.start, fence),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=empty,
                env=environment,
                # A session of its own, ended whole as the check ends (``isolation.end_group``).
                start_new_session=True,
            )
        except OSError as error:
            return Checked(f"it does not start: {error}")
        timed_out = threading.Event()

        def timeout():
            timed_out.set()
            process.kill()

        late = threading.Timer(CHECK_SECONDS, timeout)
        late.start()
        connection = acp_client._Connection(process, quiet=True)
        said: dict[str, Any] = {}
        try:
            said = dict(
                connection.call(
                    "initialize", acp_client.initialize(__version__, terminal_auth=True)
                )
            )
            meta = _meta(harness, Path(folder), account)
            return _opened(connection, said, empty, held, meta, **settings)
        except acp_client._Refused as refused:
            return _answered(said, f"it refuses: {refused}", refused.error.get("code") == -32000)
        except acp_client._Ended:
            printed = connection.last_printed()
            why = (
                f"did not open a session within {CHECK_SECONDS}s"
                if timed_out.is_set()
                else "it ended before it opened a session"
            )
            return _answered(said, f"{why}: {printed}" if printed else why)
        finally:
            late.cancel()
            groups = isolation.groups(process.pid)
            acp_client._end(process)
            for group in groups:
                isolation.end_group(group)


def temporary(prefix: str) -> tempfile.TemporaryDirectory[str]:
    """A new folder, gone as it is left, among Durin's own (``TEMPORARY``), whatever TMPDIR names: a
    host outlives the one its shell was given, which its system sweeps, and Python keeps the first
    it found. Where the person's home takes none, in /var/tmp."""
    place = TEMPORARY.expanduser()
    # What a harness still ending writes there as it goes is swept with what a killed one left.
    made = functools.partial(tempfile.TemporaryDirectory, prefix=prefix, ignore_cleanup_errors=True)
    try:
        place.mkdir(mode=0o700, parents=True, exist_ok=True)
        place.chmod(0o700)
        for left in place.iterdir():
            with contextlib.suppress(FileNotFoundError):  # another process swept it
                if time.time() - left.lstat().st_mtime > LEFT_SECONDS:
                    shutil.rmtree(left, ignore_errors=True)
        return made(dir=place)
    except OSError:
        return made(dir="/var/tmp")


def _temporaries(held: Facts | None, folder: str | Path) -> dict[str, str]:
    """The variables that name ``folder`` as a harness's temporary one. Claude Code keeps its own in
    /tmp, whatever TMPDIR says, unless its own variable names a folder (``room``)."""
    own = held.room.get("temporary") if held is not None and held.room is not None else None
    return dict.fromkeys(("TMPDIR", "TMP", "TEMP", *((own,) if own else ())), str(folder))


def _opened(
    connection: Any,
    said: Mapping[str, Any],
    folder: Path,
    held: Facts | None,
    meta: Mapping[str, Any],
    **settings: str | None,
) -> Checked:
    """A session opened on ``connection``, whose harness answered ``said`` as it began, as a lab's
    is: with what it is opened with beside ACP's own (``meta``: Claude Code's settings and servers
    kept out, and its rules), and in its facts' ``mode`` where the session offers it, as a lab's
    turn sets it (``acp_client.settle``), so that what it refuses fails here as it would there."""
    capabilities = said.get("agentCapabilities") or {}
    sessions = capabilities.get("sessionCapabilities") or {}
    if sessions.get("resume") is None and not capabilities.get("loadSession"):
        return _answered(said, "it cannot go on with a session, which a lab does after each rest")
    opened = connection.call(
        "session/new",
        {"cwd": str(folder), "mcpServers": [], **({"_meta": dict(meta)} if meta else {})},
    )
    # Asked once a session is open: Codex does not know before.
    if (capabilities.get("auth") or {}).get("status") is not None:
        if connection.call("auth/status", {}).get("state") == "unauthenticated":
            return _answered(said, "it is not signed in", True)
    settings["mode"] = held.mode if held else None
    acp_client.settle(connection, opened["sessionId"], opened, settings)
    return dataclasses.replace(_answered(said, None), models=_models(opened))


def _answered(said: Mapping[str, Any], why: str | None, signed_out: bool = False) -> Checked:
    info = said.get("agentInfo") or {}
    listed = said.get("authMethods")
    ways = []
    if (signed_out or why is None) and isinstance(listed, list):
        for method in listed:
            if isinstance(method, Mapping) and isinstance(way := method.get("id"), str):
                label = method.get("name")
                ways.append((way, label if isinstance(label, str) and label else way))
    return Checked(why, info.get("name"), info.get("version"), tuple(ways), signed_out=signed_out)


def _models(opened: Mapping[str, Any]) -> tuple[str, ...]:
    """The models a session's options offer, each as a run may name it."""
    choices = acp_client._setting(opened, "model").choices
    names = [value if _NAMED.fullmatch(value) else name for value, name in choices]
    kept = [name for name in names if name and len(name) <= MODEL_LENGTH and _NAMED.fullmatch(name)]
    return tuple(dict.fromkeys(kept))[:MODELS]


# Where one comes from: ACP's registry, or its person's own command.


def _fetched(url: str) -> bytes:
    """What ``url`` holds. The registry answers no client that does not say its name: Durin's, here,
    where it fetches from no place of Rosadelmar's, which holds a version against a name of its own
    (``durin.rosadelmar.site.USER_AGENT``)."""
    request = urllib.request.Request(url, headers={"User-Agent": f"durin/{__version__}"})
    with urllib.request.urlopen(request, timeout=300) as answer:
        return answer.read()


def registry() -> list[dict[str, Any]]:
    """The agents ACP's registry lists, read now."""
    return json.loads(_fetched(REGISTRY))["agents"]


def find(word: str, agents: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
    """The one of ``agents`` that ``word`` means: the one our facts name by it, else by its id, else
    by its name, else by a whole word of either. None, or several, is refused, naming them."""
    said = word.casefold()
    ids = next((each.ids for each in known() if each.word == said), ())

    def words(agent: Mapping[str, Any]) -> list[str]:
        return re.split(r"[^a-z0-9]+", f"{agent['id']} {agent['name']}".casefold())

    for meant in (
        lambda agent: agent["id"] in ids,
        lambda agent: agent["id"].casefold() == said,
        lambda agent: agent["name"].casefold() == said,
        lambda agent: said in words(agent),
    ):
        found = [agent for agent in agents if meant(agent)]
        if len(found) == 1:
            return found[0]
        if found:
            named = ", ".join(f"{agent['id']} ({agent['name']})" for agent in found)
            raise Refused(f"{word} means several: {named}. Add one by its id")
    raise Refused(
        f"ACP's registry lists no {word}. Where it is installed here, give its own command: "
        f"rosadelmar computer harness add {said} -- COMMAND"
    )


def _platform() -> tuple[str, str]:
    """This computer, as the registry says it and as Node does."""
    arm = platform.machine() in ("arm64", "aarch64")
    system = "darwin" if sys.platform == "darwin" else "linux"
    return (
        f"{system}-{'aarch64' if arm else 'x86_64'}",
        f"{system}-{'arm64' if arm else 'x64'}",
    )


@contextlib.contextmanager
def _making(root: Path) -> Iterator[None]:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / ".making").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _extracted(data: bytes, folder: Path, command: str) -> None:
    """An archive in ``folder``, or the one program it is, named ``command``."""
    folder.mkdir(parents=True)
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(folder)
            for each in archive.infolist():
                # A zip's programs keep their right to run in its own words for a Unix file.
                if (each.external_attr >> 16) & 0o111 and not each.is_dir():
                    (folder / each.filename).chmod(0o755)
        return
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            archive.extractall(folder, filter="data")
    except tarfile.ReadError:
        (folder / Path(command).name).write_bytes(data)


def _node(root: Path) -> Path:
    """The one Node's folder, fetched once."""
    _, name = _platform()
    folder = root / f".node-{NODE_VERSION}"
    if folder.is_dir():
        return folder
    archive = f"node-{NODE_VERSION}-{name}"
    data = _fetched(f"https://nodejs.org/dist/{NODE_VERSION}/{archive}.tar.gz")
    if hashlib.sha256(data).hexdigest() != NODE[name]:
        raise Refused("what arrived as Node is another file")
    with tempfile.TemporaryDirectory(prefix=".incoming-", dir=root) as incoming:
        _extracted(data, Path(incoming) / "node", "node")
        os.replace(Path(incoming) / "node" / archive, folder)
    return folder


def lay(
    agent: Mapping[str, Any], folder: Path, root: Path
) -> tuple[tuple[str, ...], dict[str, str]]:
    """The registry's ``agent`` laid whole at ``folder``, which is not there before, and the command
    that starts its ACP with its variables: its program for this computer where the registry has
    one, checked by the SHA-256 it lists, else its npm package at the version it lists, on the one
    Node."""
    listed, (system, _) = agent["distribution"], _platform()
    with _making(root), tempfile.TemporaryDirectory(prefix=".incoming-", dir=root) as incoming:
        landing = Path(incoming) / "laid"
        if binary := (listed.get("binary") or {}).get(system):
            data = _fetched(binary["archive"])
            if binary.get("sha256") not in (None, hashlib.sha256(data).hexdigest()):
                raise Refused(f"what arrived as {agent['name']} is another file")
            _extracted(data, landing, binary["cmd"])
            command = Path(binary["cmd"])
            (landing / command).chmod(0o755)
            listing, start = binary, (str(folder / command),)
        elif package := listed.get("npx"):
            node = _node(root)
            landing.mkdir()
            npm = node / "lib/node_modules/npm/bin/npm-cli.js"
            install = [node / "bin/node", npm, "install", "--ignore-scripts", "--no-audit"]
            environment = {**os.environ, "PATH": f"{node / 'bin'}:{os.environ.get('PATH', '')}"}
            done = subprocess.run(
                [*install, "--no-fund", "--prefix", landing, package["package"]],
                capture_output=True,
                text=True,
                env=environment,
            )
            if done.returncode:
                why = done.stderr.strip()[-400:]
                raise Refused(f"npm did not install {package['package']}: {why}")
            name = package["package"].rpartition("@")[0]
            held = json.loads((landing / "node_modules" / name / "package.json").read_text())
            programs = held["bin"]
            if not isinstance(programs, str):
                programs = programs.get(name.rpartition("/")[2]) or next(iter(programs.values()))
            program = folder / "node_modules" / name / programs
            listing, start = package, (str(node / "bin/node"), str(program))
        else:
            kinds = ", ".join(listed)
            raise Refused(f"{agent['name']} comes only as {kinds}, which is not supported yet")
        folder.parent.mkdir(parents=True, exist_ok=True)
        os.replace(landing, folder)
    return (*start, *listing.get("args", ())), dict(listing.get("env", {}))


def add(
    word: str,
    command: Sequence[str] = (),
    *,
    yes: bool = False,
    agents: Sequence[Mapping[str, Any]] | None = None,
    login: Sequence[str] | None = None,
    fence: Fenced,
) -> tuple[Harness, Checked]:
    """The harness ``word`` added, or renewed, with what it said as it started (``check``) on its
    own login (``account``) within the fence ``fence`` gives its agents there, so that it starts as
    they do, on none of its person's settings: by its person's own ``command``, or the one it was
    added by before, else as ACP's registry lists it, on the ``login`` its person declares, each
    file or folder (ending in ``/``) of their home, else the one they declared before, else its
    facts'. One that cannot run a lab is refused, and so is one we hold no facts of without
    ``yes``, now or for the one added before by its word, which was one too; the one added before
    stays where it is not replaced. One that is only signed out is kept, saying so."""
    root = ROOT.expanduser()
    path = os.environ.get("PATH", os.defpath)
    identity, laid, environment = None, None, {}
    before = named_by(word)
    # Added again by its word alone, as --login and --sign-in add it, one added by its person's own
    # command is renewed on it: the registry's copy in its place had none of the sign-in its own
    # program held (Antigravity, Durin 2.3.3, 15 December 2026).
    if not command and before is not None and before.id is None:
        command = before.start
    if command:
        if not _WORD.fullmatch(word):
            raise Refused(f"{word!r} is no word: give one of small letters, digits, - and .")
        program = shutil.which(command[0], path=path)
        if program is None:
            raise Refused(f"{command[0]} is not on this shell's PATH")
        start = (os.path.abspath(program), *command[1:])
    else:
        agent = find(word, registry() if agents is None else agents)
        identity = agent["id"]
        word = next((each.word for each in known() if identity in each.ids), identity)
        before = named_by(word)
        laid = root / word / str(agent["version"])
        if before is not None and _under(before, laid):
            start, environment = before.start, dict(before.env)
        else:
            shutil.rmtree(laid, ignore_errors=True)
            start, environment = lay(agent, laid, root)
    declared = _declared(login) if login else before.login if before is not None else None
    # Named, until it says its own name, as the facts of its word name it, so that it is checked
    # on them (``Harness.facts``), in the fence their login gives its agents.
    held = next((each for each in known() if each.word == word), None)
    named = held.names[0] if held is not None and held.names else word
    harness = Harness(word, named, None, identity, start, path, environment, declared)
    own = account(harness, None)
    said = check(harness, fence(harness, account=own), own)
    harness = dataclasses.replace(harness, name=said.name or word, version=said.version)
    try:
        if said.why is not None and not said.signed_out:
            raise Refused(f"{word} cannot run an agent here: {said.why}")
        # A yes its person gave the one added before by its word, which we held no facts of, holds.
        if harness.facts is None and not (yes or (before is not None and before.facts is None)):
            raise Refused(UNKNOWN.format(word=word) + " To approve, add --yes.")
    except Refused:
        if laid is not None and (before is None or not _under(before, laid)):
            shutil.rmtree(laid)
        if before is None:
            _forget(word)
        raise
    file = root / word / FILE
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = file.with_name(f".{FILE}.{os.getpid()}")
    document = {**dataclasses.asdict(harness), "start": list(harness.start)}
    # Written only where its person declared one, which durin 2.3.1 and before cannot read.
    if harness.login is None:
        del document["login"]
    temporary.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, file)
    # What ran before stays for the labs open on it, until the next is added.
    for old in file.parent.iterdir():
        if old.is_dir() and old != laid and (before is None or not _under(before, old)):
            shutil.rmtree(old)
    return harness, said


def _declared(login: Sequence[str]) -> tuple[str, ...]:
    """A login as its person declares it, each path whole, a folder's ending in ``/``; refused
    where one is not in their home."""
    home, found = Path.home(), []
    for entry in login:
        path = Path(os.path.abspath(Path(entry).expanduser()))
        if path == home or not path.is_relative_to(home):
            raise Refused(f"{entry} is not in your home: a login is a file or folder of it")
        found.append(f"{path}/" if entry.endswith("/") else str(path))
    return tuple(found)


def _under(harness: Harness, folder: Path) -> bool:
    """Whether ``harness`` starts from a file in ``folder``."""
    return any(Path(part).is_relative_to(folder) for part in harness.start if part.startswith("/"))


# What its person is told of a harness we hold no facts of, before it is added.
UNKNOWN = (
    "{word} is new to rosadelmar. It can use your settings and connected accounts.\n"
    "Agents get every permission they request. Keys they print may appear in logs.\n"
    "For sandboxed access, add it with --login PATH for each login file or folder ending in /."
)


@contextlib.contextmanager
def _new_account(harness: Harness, name: str) -> Iterator[logins.Account]:
    """Reserve a fresh home. Only a successful sign-in may publish it. Lock account edits,
    never the time a person spends with the provider."""
    registration = ROOT.expanduser() / harness.word
    folder = FOLDERS.expanduser() / harness.word / name
    new = logins.Account(name, folder)
    taken = f"{name} is already in use. Choose another name."
    with _making(registration):
        if any(each.name == name or each.folder == folder for each in accounts(harness)):
            raise Refused(taken)
        try:
            folder.mkdir(mode=0o700, parents=True)
        except FileExistsError:
            # Removing an account deliberately leaves its login behind.
            raise Refused(taken) from None
        made = folder.stat()
    try:
        yield new
        with _making(registration):
            held = accounts(harness)
            if named_by(harness.word) != harness or not os.path.samestat(made, folder.lstat()):
                raise Refused("the agent changed during sign-in. Try again.")
            if any(each.name == name or each.folder == folder for each in held):
                raise Refused(taken)
            _accounts(harness, [*held, new])
    except BaseException:
        with _making(registration), contextlib.suppress(FileNotFoundError):
            if os.path.samestat(made, folder.lstat()) and not any(
                each.folder == folder for each in accounts(harness)
            ):
                shutil.rmtree(folder)
        raise


@contextlib.contextmanager
def _login_for_sign_in(
    harness: Harness, name: str | None, adding: bool = False
) -> Iterator[logins.Account | None]:
    if adding:
        with _new_account(harness, _account_name(name)) as new:
            yield new
        return
    folder = FOLDERS.expanduser() / harness.word / DEFAULT
    made = name is None and harness.login is None and not folder.exists()
    if made:
        folder.mkdir(mode=0o700, parents=True)
    try:
        yield account(harness, name)
    except BaseException:
        if made:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    # A terminal sign-in changes the login without rewriting its registration. Wake the
    # service's existing registration watcher, even if it last checked while sign-in was open.
    with contextlib.suppress(FileNotFoundError):
        os.utime(ROOT.expanduser() / harness.word / FILE)


def sign_in(word: str, way: str, name: str | None = None, *, fence: Fenced | None = None) -> None:
    """The harness ``word`` signed in by one of its own ways (``Checked.sign_in``), as ACP has it:
    asked of it, which opens its person's browser, or, for a way of its terminal's, run in this
    one; on its account ``name`` where given, else, where its person declared no login of theirs,
    in its own login's folder (``DEFAULT``), made where it is not there and gone again where it
    does not sign in; that folder its home, within ``fence`` where given, so that it writes that
    login there and never into its person's home or Keychain, which its sandboxed agents do not
    reach."""
    harness = named_by(word)
    if harness is None:
        raise Refused(f"no harness {word} is added here: add it first")
    with _login_for_sign_in(harness, name) as on:
        _signing_in(harness, way, on, fence)


def _signing(harness: Harness, on: logins.Account | None) -> dict[str, str]:
    """The environment ``harness`` signs in with on the account ``on``, or its person's login: its
    PATH and its variables, the account's folder its home, and the folder its own variable names
    its person's own (or the account's), whose entries its agents' own folders link; and whether
    there is no browser here (``_browserless``)."""
    held = harness.facts
    environment = {
        **os.environ,
        **_browserless(),
        "PATH": _path(harness),
        **_environment(harness, held, on),
    }
    if on is not None:
        environment["HOME"] = str(on.folder)
    if held is not None and held.own is not None:
        theirs = logins.rooted(Path(held.own["from"]).expanduser(), on)
        if on is not None:
            theirs.mkdir(mode=0o700, parents=True, exist_ok=True)
        environment[held.own["variable"]] = str(theirs)
    return environment


def _signing_in(
    harness: Harness, way: str, on: logins.Account | None, fence: Fenced | None = None
) -> None:
    """``harness`` signed in by ``way`` on the account ``on``, or its person's login: what it
    prints on its stderr (a link to open, where no browser opens) shown as it comes, with each link
    it asks them to open (``_elicited``), and on WSL a link it opens opened in Windows' browser
    (``_opener``). On an account, run within ``fence`` where given so that it writes that login into
    the account's folder alone, each link it opens opened outside it (``_browsing``)."""
    word = harness.word
    environment = _signing(harness, on)
    with (
        temporary("durin-sign-in-") as opening,
        contextlib.ExitStack() as stack,
    ):
        folder = Path(opening)
        if _opener(folder, environment["PATH"]):
            environment["PATH"] = f"{folder}{os.pathsep}{environment['PATH']}"
        bounded = None if on is None or fence is None else fence(harness, (folder,), account=on)
        if bounded is not None:
            environment = stack.enter_context(_browsing(folder / "links", environment))
            # A fence keeps it from its person's own temporary folder. A browser opened outside
            # it, which may outlive this folder, keeps theirs.
            environment.update(_temporaries(harness.facts, folder))
        process = subprocess.Popen(
            isolation.fenced(harness.start, bounded),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=environment,
        )
        connection = acp_client._Connection(
            process,
            on_elicitation=_elicited(lambda link, message: print(message, link, flush=True)),
        )
        try:
            said = connection.call(
                "initialize", acp_client.initialize(__version__, terminal_auth=True)
            )
            ways = {each["id"]: each for each in said.get("authMethods") or ()}
            if way not in ways:
                raise Refused(f"{word} signs in by {', '.join(ways) or 'its own command alone'}")
            if ways[way].get("type") != "terminal":
                connection.call("authenticate", {"methodId": way})
                return
        except acp_client._Refused as refused:
            raise Refused(f"{word} is not signed in: {refused}") from None
        except acp_client._Ended:
            raise Refused(f"{word} ended before it signed in") from None
        finally:
            acp_client._end(process)
        given = {**environment, **(ways[way].get("env") or {})}
        command = [*harness.start, *(ways[way].get("args") or ())]
        subprocess.run(isolation.fenced(command, bounded), env=given, check=True)


@contextlib.contextmanager
def _browsing(folder: Path, environment: dict[str, str]) -> Iterator[dict[str, str]]:
    """The environment of a harness that signs in within a fence, where it reaches no browser: each
    link it opens there (``_openers``, in ``folder``) is opened here, by what opens one with
    ``environment``; as it is where nothing does, for the harness to print its link."""
    opens = shutil.which(
        "open" if sys.platform == "darwin" else "xdg-open", path=environment["PATH"]
    )
    if opens is None:
        yield environment
        return
    folder.mkdir()
    looked = _Looked(folder / "opened", lambda link: subprocess.run([opens, link], env=environment))
    ended = threading.Event()

    def look() -> None:
        while not ended.wait(LOOK_SECONDS):
            looked.look()

    threading.Thread(target=look, daemon=True).start()
    try:
        path = f"{folder}{os.pathsep}{environment['PATH']}"
        yield {**environment, "PATH": path, "BROWSER": str(_openers(folder))}
    finally:
        ended.set()


# Where Linux says which kernel it runs on: Windows' (WSL) names Microsoft.
KERNEL = Path("/proc/version")


def _wsl() -> bool:
    try:
        return "microsoft" in KERNEL.read_text(encoding="utf-8").casefold()
    except OSError:
        return False


def _browserless() -> dict[str, str]:
    """The variable that tells a harness no browser on this computer can return to it, on a Linux
    one with no display and no ``BROWSER`` of its person's: else none. WSL's links open in Windows'
    browser (``_opener``), which reaches it."""
    named = any(os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER"))
    return {} if sys.platform != "linux" or named or _wsl() else {"NO_BROWSER": "1"}


def _opener(folder: Path, path: str) -> bool:
    """On WSL, where nothing on ``path`` opens a link (``xdg-open``), one laid in ``folder`` that
    opens it in Windows' browser: by ``wslview`` where it is, else by PowerShell, which is given
    the link in a variable (``WSLENV`` passes it on) and never reads it as words of its own;
    whether it laid one."""
    if not _wsl() or shutil.which("xdg-open", path=path) is not None:
        return False
    if shutil.which("wslview", path=path) is not None:
        opens = 'exec wslview "$1"'
    else:
        opens = (
            'DURIN_LINK="$1" WSLENV="${WSLENV:+$WSLENV:}DURIN_LINK/w" exec powershell.exe '
            "-NoProfile -NonInteractive -Command 'Start-Process $env:DURIN_LINK'"
        )
    opener = folder / "xdg-open"
    opener.write_text(f"#!/bin/sh\n{opens}\n", encoding="utf-8")
    opener.chmod(0o755)
    return True


# A sign-in with no person at this computer's screen (``sign_in_headless``).

# The programs a harness opens a link with, each laid in their place for a headless sign-in, which
# writes what it is given to a file it reads, opening nothing; and the variable that names a
# browser to Python's, Node's and Rust's openers, which names the first of them.
OPENERS = ("xdg-open", "open", "sensible-browser", "x-www-browser", "www-browser", "gnome-open")
# How long a line its harness began and left unended waits before it is said as a prompt, how
# often the sign-in looks at what came, and the longest line it says.
PROMPT_SECONDS = 0.3
LOOK_SECONDS = 0.05
LINE_MOST = 2000
# A link of the web, a device's code as its vendors print it (letters and digits in groups that
# hyphens join, GitHub's `ABCD-1234` and OpenAI's `ABCD-EFGHI`, or after the word code, Microsoft's
# `FQK5FJBHK`), the words of a link a code is entered at, and what of a terminal is no text: its
# escapes (a colour, the cursor, OSC 8's link) and every other control character but a tab.
_LINK = re.compile(r"https?://[^\s\"'<>`\\\x00-\x1f\x7f]+")
_GROUPED = re.compile(r"(?<![A-Za-z0-9-])[A-Z0-9]{3,}(?:-[A-Z0-9]{3,})+(?![A-Za-z0-9-])")
_AFTER = re.compile(r"(?i:\bcode\b)[^A-Za-z0-9]{0,40}([A-Z0-9]{6,12})(?![A-Za-z0-9-])")
_DEVICE = re.compile(r"(?i)device|activate|verif|/login|code")
_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]"
    r"|[\x00-\x08\x0b-\x1f\x7f]"
)


def unattended(way: str, offered: Container[str]) -> str:
    """Which of the ways ``offered`` signs in as ``way`` does with no person at this computer's
    screen: the one an adapter names after it that takes a device's code (Codex's ``chat-gpt`` and
    ``chat-gpt-device-code``) in place of a page that returns to a browser here, else itself."""
    coded = f"{way}-device-code"
    return coded if coded in offered else way


def _elicited(
    shown: Callable[[str, str], object],
) -> Callable[[Mapping[str, Any]], dict[str, str] | None]:
    """The answer to what a harness asks of its person as it signs in (ACP's ``elicitation/create``,
    ``acp_client._Connection``): a web link to open is ``shown`` with what the harness says of it,
    and accepted, so that it waits for them to have opened it; anything else is not taken."""

    def answer(params: Mapping[str, Any]) -> dict[str, str] | None:
        url = params.get("url")
        if not isinstance(url, str) or not _LINK.fullmatch(url):
            return None
        shown(url, str(params.get("message") or ""))
        return {"action": "accept"}

    return answer


def _code(line: str) -> str | None:
    """The device's code ``line`` says, its links aside, or None."""
    text = _LINK.sub(" ", line)
    found = _AFTER.search(text)
    if found is not None:
        return found[1]
    grouped = [each[0] for each in _GROUPED.finditer(text)]
    return next((each for each in grouped if len(each.replace("-", "")) >= 6), None)


class _Headless:
    """What a headless sign-in says, one event at a time from any of its threads: each line its
    harness prints, its terminal's escapes out and every token of a shape Durin knows masked
    (``durin.session.mask``), as ``output``, or, begun and left unended a while, as a ``prompt``;
    each link it opens or asks its person to open (``open_url``); and each device's code it says
    beside the link it is entered at (``device_code``), once each."""

    def __init__(self, emit: Callable[[dict[str, Any]], None]) -> None:
        self._emit = emit
        self._lock = threading.RLock()
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._pending, self._since = "", 0.0
        self._links: list[str] = []
        self._opened: set[str] = set()
        self._code: str | None = None
        self._paired: set[tuple[str, str]] = set()
        # Its harness's last line, which says why where it ends refusing.
        self.last = ""

    def __call__(self, event: str, **said: str) -> None:
        with self._lock:
            self._emit({"event": event, **said})

    def error(self, why: str) -> None:
        self("error", why=_unshaped(why))

    def printed(self, data: bytes) -> None:
        """What its harness printed, each line said as it ends."""
        with self._lock:
            self._pending += self._decoder.decode(data)
            *lines, self._pending = re.split(r"\r\n|\r|\n", self._pending)
            for line in lines:
                self._line(line)
            self._since = time.monotonic()

    def waited(self) -> None:
        """A line begun and left unended ``PROMPT_SECONDS``, said as a prompt."""
        with self._lock:
            if self._pending and time.monotonic() - self._since >= PROMPT_SECONDS:
                line, self._pending = self._pending, ""
                self._line(line, prompt=True)

    def ended(self) -> None:
        """What its harness printed last, said whole."""
        with self._lock:
            line, self._pending = self._pending + self._decoder.decode(b"", final=True), ""
            self._decoder.reset()
            self._line(line)

    def opened(self, link: str) -> None:
        """A link its harness opened, said once."""
        with self._lock:
            if link not in self._opened:
                self._opened.add(link)
                self("open_url", url=link)
                self._link(link)

    def asked(self, link: str, message: str) -> None:
        """A link its harness asks its person to open, with the device's code its ``message`` says
        is entered there, or alone where it says none."""
        with self._lock:
            if (code := _code(message)) is None:
                self.opened(link)
            else:
                self._device(link, code)

    def _line(self, line: str, prompt: bool = False) -> None:
        text = _ESCAPES.sub("", line).rstrip()[:LINE_MOST]
        if not text.strip():
            return
        self.last = text
        self("prompt" if prompt else "output", text=_unshaped(text))
        for link in _LINK.findall(text):
            self._link(link)
        if (code := _code(text)) is not None:
            self._code = code
            self._pair()

    def _link(self, link: str) -> None:
        self._links.append(link.rstrip(".,;:!?)]}"))
        self._pair()

    def _pair(self) -> None:
        if self._code is None or not self._links:
            return
        found = [link for link in self._links if _DEVICE.search(link)] or self._links
        self._device(found[-1], self._code)

    def _device(self, link: str, code: str) -> None:
        if (link, code) not in self._paired:
            self._paired.add((link, code))
            self("device_code", url=link, code=code)


def _unshaped(text: str) -> str:
    """``text`` with every token of a shape Durin knows masked (``durin.session.mask``)."""
    return mask.masked(text.encode(), mask.SHAPES).decode()


def sign_in_headless(
    word: str,
    way: str,
    name: str | None = None,
    *,
    emit: Callable[[dict[str, Any]], None],
    adding: bool = False,
    read_input: Callable[[], str | None] | None = None,
    timeout: float = 300.0,
    cancel: threading.Event | None = None,
    fence: Fenced | None = None,
) -> None:
    """The harness ``word`` signed in by one of its own ways, as ``sign_in`` signs it in, on its
    account ``name`` or its own login's folder, in that folder as its home, within ``fence`` where
    given, but with no person at
    this computer's screen: each event said by ``emit``, a dict, as it comes. A link it opens is
    opened nowhere but said (``open_url``), each program it opens one with (``OPENERS``, and
    ``BROWSER``) laid in a folder first on its PATH; what it prints is said a line at a time
    (``output``), a line it leaves waiting as a ``prompt``, and a device's code it prints, or says
    as it asks its person to open a link (``_elicited``), with the link it is entered at
    (``device_code``). ``NO_BROWSER`` tells it that no browser here can return to it, so that it
    offers a device's code in place of a page that would. A way of ACP's (``authenticate``) is
    asked of it; a way of its terminal's runs its own command with the arguments its way names, and
    no other, its stdin, stdout and stderr pipes and no terminal, each line ``read_input`` gives
    (what its person pastes, None at its end) written to its stdin. Signed in, it says
    ``signed_in``; refused, as by a harness not added here or a way it does not offer, failed,
    ``cancel`` set or not signed in within ``timeout`` seconds, ``error`` with why, its own login's
    folder gone again where this made it. Only an explicit ``adding`` creates a named account,
    registered after success.
    Every text and why it says is masked as what leaves the computer is."""
    said = _Headless(emit)
    harness = named_by(word)
    if harness is None:
        said.error(f"no harness {word} is added here: add it first")
        return
    try:
        with _login_for_sign_in(harness, name, adding) as on:
            deadline = time.monotonic() + timeout
            _headless(harness, way, on, said, read_input, deadline, timeout, cancel, fence)
            if cancel is not None and cancel.is_set():
                raise Refused("its sign-in was cancelled")
    except Refused as refused:
        said.error(str(refused))
    except OSError as error:
        said.error(f"{word} did not start: {error}")
    else:
        said("signed_in")


def _headless(
    harness: Harness,
    way: str,
    on: logins.Account | None,
    said: _Headless,
    read_input: Callable[[], str | None] | None,
    deadline: float,
    timeout: float,
    cancel: threading.Event | None,
    fence: Fenced | None = None,
) -> None:
    """``harness`` signed in by ``way``, or by its device's code where it offers that alone
    (``unattended``), on ``on`` with no screen (``sign_in_headless``); refused with why where it is
    not."""
    word, environment = harness.word, _signing(harness, on)
    with temporary("durin-sign-in-") as opening:
        folder = Path(opening)
        environment.update(_temporaries(harness.facts, folder))
        environment["PATH"] = f"{folder}{os.pathsep}{environment['PATH']}"
        environment["BROWSER"] = str(_openers(folder))
        environment["NO_BROWSER"] = "1"
        bounded = None if on is None or fence is None else fence(harness, (folder,), account=on)
        looked = _Looked(folder / "opened", said.opened)
        process, printer = _printing(
            isolation.fenced(harness.start, bounded), environment, said, acp=True
        )
        connection = acp_client._Connection(
            process, quiet=True, on_elicitation=_elicited(said.asked)
        )
        answered: queue.SimpleQueue[Any] = queue.SimpleQueue()

        def asked() -> None:
            try:
                started = connection.call(
                    "initialize", acp_client.initialize(__version__, terminal_auth=True)
                )
                ways = {each["id"]: each for each in started.get("authMethods") or ()}
                taken = way if way in ways else unattended(way, ways)
                if taken not in ways:
                    named = ", ".join(ways) or "its own command alone"
                    answered.put(Refused(f"{word} signs in by {named}"))
                elif ways[taken].get("type") == "terminal":
                    answered.put(ways[taken])
                else:
                    connection.call("authenticate", {"methodId": taken})
                    answered.put(None)
            except acp_client._Refused as refused:
                answered.put(Refused(f"{word} is not signed in: {refused}"))
            except acp_client._Ended:
                answered.put(Refused(f"{word} ended before it signed in"))
            except (KeyError, TypeError, AttributeError) as error:
                why = f"{word} says its ways to sign in in no words ACP has: {error}"
                answered.put(Refused(why))

        threading.Thread(target=asked, daemon=True).start()
        try:
            _awaited(lambda: not answered.empty(), looked, said, deadline, timeout, cancel)
        finally:
            _stopped(process)
            printer.join(PROMPT_SECONDS)
            said.ended()
            looked.look()
        terminal = answered.get()
        if isinstance(terminal, Refused):
            raise terminal
        if terminal is None:
            return
        # Its terminal's way: its own command, with the arguments and variables the way names.
        command = [*harness.start, *(terminal.get("args") or ())]
        given = {**environment, **(terminal.get("env") or {})}
        process, printer = _printing(isolation.fenced(command, bounded), given, said, acp=False)
        if read_input is not None:
            threading.Thread(target=_forwarded, args=(process, read_input), daemon=True).start()
        try:
            _awaited(lambda: process.poll() is not None, looked, said, deadline, timeout, cancel)
        finally:
            _stopped(process)
            printer.join(PROMPT_SECONDS)
            said.ended()
            looked.look()
        code = process.returncode
        if code != 0:
            last = f": {said.last}" if said.last else ""
            raise Refused(f"{word} is not signed in: it ended with {code}{last}")


def _openers(folder: Path) -> Path:
    """Each program a harness opens a link with (``OPENERS``), laid in ``folder``: one that writes
    each word it is given, a line each, to ``folder``'s ``opened``, and opens nothing; the first."""
    opened = shlex.quote(str(folder / "opened"))
    for name in OPENERS:
        opener = folder / name
        opener.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> {opened}\nexit 0\n")
        opener.chmod(0o755)
    return folder / OPENERS[0]


class _Looked:
    """The links a harness opened (``_openers``), read from their file as it grows, each web link
    given to ``opened``."""

    def __init__(self, path: Path, opened: Callable[[str], object]) -> None:
        self.path, self.opened, self.offset = path, opened, 0

    def look(self) -> None:
        try:
            with self.path.open("rb") as opened:
                opened.seek(self.offset)
                data = opened.read()
        except FileNotFoundError:
            return
        whole = data[: data.rfind(b"\n") + 1]
        self.offset += len(whole)
        for line in whole.decode(errors="replace").splitlines():
            if _LINK.fullmatch(line.strip()):
                self.opened(line.strip())


def _printing(
    command: list[str], environment: Mapping[str, str], said: _Headless, acp: bool
) -> tuple[subprocess.Popen[bytes], threading.Thread]:
    """``command`` started in a session of its own with ``environment``, its stdin a pipe, what it
    prints on its stderr said as it comes (``_Headless.printed``), and on its stdout too where
    that is no ``acp``, whose stdout is a pipe our client reads; and the thread that reads what it
    prints, which ends once it and all it started have."""
    reading, writing = os.pipe()
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE if acp else writing,
            stderr=writing,
            env=dict(environment),
            start_new_session=True,
        )
    finally:
        os.close(writing)

    def printed() -> None:
        with contextlib.suppress(OSError):
            while data := os.read(reading, 4096):
                said.printed(data)
        os.close(reading)

    printer = threading.Thread(target=printed, daemon=True)
    printer.start()
    return process, printer


def _awaited(
    ready: Callable[[], bool],
    looked: _Looked,
    said: _Headless,
    deadline: float,
    timeout: float,
    cancel: threading.Event | None,
) -> None:
    """Once ``ready()``, the links opened and a prompt left waiting said meanwhile; refused where
    ``cancel`` is set, or ``deadline`` passes, first."""
    while not ready():
        looked.look()
        said.waited()
        if cancel is not None and cancel.is_set():
            raise Refused("its sign-in was cancelled")
        if time.monotonic() >= deadline:
            raise Refused(f"it did not sign in within {timeout:g} seconds")
        time.sleep(LOOK_SECONDS)


def _forwarded(process: subprocess.Popen[bytes], read_input: Callable[[], str | None]) -> None:
    """Each line ``read_input`` gives written to ``process``'s stdin, which closes as it gives
    None; nothing more once the process has gone."""
    assert process.stdin is not None
    with contextlib.suppress(OSError, ValueError):
        while (line := read_input()) is not None and process.poll() is None:
            process.stdin.write(line.rstrip("\r\n").encode() + b"\n")
            process.stdin.flush()
        process.stdin.close()


def _stopped(process: subprocess.Popen[bytes]) -> None:
    """``process`` and all it started gone: its stdin closed, as a client that has gone, a moment
    to end by itself, then told to stop and killed after a grace, and waited for, so that it is no
    process its session's is held by; then the rest of its session stopped
    (``isolation.end_group``)."""
    with contextlib.suppress(OSError, ValueError):
        if process.stdin is not None:
            process.stdin.close()
    try:
        process.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=isolation.GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    isolation.end_group(process.pid, grace=1.0)


def named_by(word: str) -> Harness | None:
    """The harness of this computer added by ``word``."""
    return next((each for each in added() if each.word == word), None)


def _forget(word: str) -> None:
    """Discard the login copies and checks of a harness no longer added here."""
    shutil.rmtree(logins.folder(word), ignore_errors=True)
    shutil.rmtree(CHECKS.expanduser() / word, ignore_errors=True)


def remove(word: str) -> None:
    """The harness ``word`` gone from this computer; one of its person's own stays installed."""
    folder = ROOT.expanduser() / word
    harness = named_by(word)
    if harness is None or not (folder / FILE).is_file():
        raise Refused(f"no harness {word} is added here")
    _forget(word)
    shutil.rmtree(folder)


def installed(fence: Fenced) -> dict[str, str]:
    """Add missing harnesses with their own local ACP command (``own``), checked within ``fence``.
    Service startup stops here. Only setup fetches missing adapters. Return each refusal."""
    refused = {}
    here = {each.word for each in added()}
    for held in known():
        if held.word in here or (command := own(held)) is None:
            continue
        try:
            add(held.word, command, fence=fence)
        except (Refused, OSError) as error:
            refused[held.word] = str(error)
    return refused


def own(held: Facts) -> tuple[str, ...] | None:
    """The command that starts the ACP of the harness ``held`` is of as its person installed it:
    its own ``command`` where this computer has it (``adapter.where``), with ``serve``; None
    where it has none."""
    where = None if held.command is None else adapter.where(held.command)
    return None if where is None else (where, *held.serve)


def chat(environ: Mapping[str, str]) -> str | None:
    """The word of the harness whose chat runs this process, by the variable its shell holds."""
    for held in known():
        if held.chat is None:
            continue
        prefix, star = held.chat.removesuffix("*"), held.chat.endswith("*")
        if any(name.startswith(prefix) if star else name == prefix for name in environ):
            return held.word
    return None


# A lab's one launch.


def home(
    directory: Path,
    fence: isolation.Fence | None = None,
    harness: Harness | None = None,
    account: logins.Account | None = None,
) -> None:
    """The lab's home at ``directory`` shows its person's: a link to each entry of theirs it does
    not hold itself, but their shell's startup files, so that a harness finds its login where its
    person signed in; within a ``fence``, only what it lets the lab reach; and its ``harness``'s
    login in place of theirs (``_logins``): where it runs on an ``account``, the entries of its
    folder, and else, where a file of its person's login lies, the folder of its copy.
    A folder that holds some of those is a folder of links to them alone, so that nothing else of
    theirs is there, neither to be refused nor to set a harness up: no server, hook or rule of its
    person's own. On a Mac, its ``Library`` is a folder whose entries are links, since the
    keychains are one already (``session_program.profile``). A link a home laid before to what it
    now holds as a folder, or that leads elsewhere where a login now shows, goes; what its harness
    made itself where a login now shows stays."""
    reached = None if fence is None else (*fence.readable, *fence.writable)
    copied = {} if harness is None else _logins(harness, account)

    def shown(theirs: Path, ours: Path) -> None:
        for entry in theirs.iterdir():
            here = ours / entry.name
            if entry in copied or (entry.name in STARTUP and theirs == Path.home()):
                continue
            whole = reached is None or any(entry.is_relative_to(path) for path in reached)
            holds = (*(() if whole else reached or ()), *copied)
            within = any(path != entry and path.is_relative_to(entry) for path in holds)
            library = entry.name == "Library" and sys.platform == "darwin"
            if within or (library and theirs == Path.home()):
                if here.is_symlink():
                    here.unlink()
                here.mkdir(exist_ok=True)
                shown(entry, here)
            elif whole and not here.exists() and not here.is_symlink():
                here.symlink_to(entry)

    shown(Path.home(), directory)
    for theirs, copy in copied.items():
        here = directory / theirs.relative_to(Path.home())
        if here.is_symlink() and here.readlink() != copy:
            here.unlink()
        if not here.exists() and not here.is_symlink():
            # In a folder its person's home has none of, which an account's may.
            here.parent.mkdir(parents=True, exist_ok=True)
            here.symlink_to(copy)


def _logins(harness: Harness, account: logins.Account | None) -> dict[Path, Path]:
    """Each place of its person's home where a lab's home shows ``harness``'s login, and what it
    shows: its ``account``'s folder's entries (``logins.shown``), else its person's login's copies'
    folders (``logins.places``)."""
    if account is not None:
        return logins.shown(account)
    named = login(harness)
    return {} if named is None else logins.places(harness.word, named)


# What a checkout would set a harness up by, whichever runs there: its settings, servers, hooks,
# rules and variables, which a repository commits or an agent's command writes, and a harness that
# holds a login would run. In each folder it works in a fenced harness finds each empty, and its
# commands find it as it is and cannot write it (``durin.computer.sandbox.fence``).
WORKSPACE_CONTROL_MASK = (
    *(".claude", ".codex", ".gemini", ".cursor", ".agents", ".agent", "_agents", "_agent"),
    *(".opencode", ".hermes", ".mcp.json", ".envrc"),
)
# What a harness starts its commands by, where it takes them from its PATH: each program runs its
# own name in the commands' room without shell ``eval``, using these wrapper variables.
PROGRAMS = Path(__file__).resolve().parent / "programs"
WRAPPER_ENV = ("DURIN_PYTHON", "DURIN_SHELL", "DURIN_CALLER", "DURIN_RUNS")
# Claude Code file tools denied access to login, session-home and runner folders.
_DENY_TOOLS = ("Read", "Edit", "MultiEdit", "Write", "Glob", "Grep", "NotebookEdit")
# System read directories on macOS whose PATH entries outside the home are allowed in a fenced
# command room (Linux uses ``isolation.SYSTEM``).
_MAC_SYSTEM_DIRS = (
    Path("/bin"),
    Path("/sbin"),
    Path("/usr"),
    Path("/opt"),
    Path("/nix"),
    Path("/System"),
    Path("/Library/Apple"),
    Path("/Library/Developer"),
    Path("/Library/Frameworks"),
    Path("/Applications/Xcode.app/Contents/Developer"),
)


@dataclass(frozen=True, slots=True)
class RoomContract:
    """Unified fence contract enforced across Codex, Claude Code, Antigravity and any fenced
    harness for one turn: the readable/writable roots, protected ``denied`` paths, ``read_only``
    paths, optional ``scratch``, the per-turn host command-runner folder (``caller``) that only the
    harness's outer fence may reach, and any harness-specific room CLI flags (``harness_args``)."""

    readable: tuple[Path, ...] = ()
    writable: tuple[Path, ...] = ()
    denied: tuple[Path, ...] = ()
    read_only: tuple[Path, ...] = ()
    scratch: Path | None = None
    caller: Path | None = None
    harness_args: tuple[str, ...] = ()

    def document(self) -> dict[str, Any]:
        return {
            "readable": [str(path) for path in self.readable],
            "writable": [str(path) for path in self.writable],
            "denied": [str(path) for path in self.denied],
            "read_only": [str(path) for path in self.read_only],
            **({"scratch": str(self.scratch)} if self.scratch is not None else {}),
        }


def _resolved_path(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return Path(os.path.abspath(path))


def _with_resolved(paths: Iterable[Path]) -> tuple[Path, ...]:
    found: list[Path] = []
    for path in paths:
        found.append(path)
        resolved = _resolved_path(path)
        if resolved != path:
            found.append(resolved)
    return tuple(dict.fromkeys(found))


def _protected(
    harness: Harness | None,
    directory: Path,
    account: logins.Account | None = None,
    extra: Iterable[Path] = (),
) -> tuple[Path, ...]:
    """Paths that a harness's own file tools may never read or write: the session's native home
    and temporary home, login copies, Durin account folders, ``/proc``, declared login paths, the
    active account folder, and any per-turn runner folder (``extra``), each with its resolved
    symlink variant."""
    raw: list[Path] = [
        directory / adapter.HOME,
        directory / "tmp/home",
        *((logins.folder(harness.word),) if harness is not None else ()),
        logins.ROOT.expanduser(),
        FOLDERS.expanduser(),
        Path("/proc"),
        *(
            Path(path).expanduser()
            for path in (login(harness) if harness is not None else None) or ()
        ),
    ]
    if account is not None:
        raw.append(account.folder)
    raw.extend(extra)
    return _with_resolved(raw)


def _deny_rules(paths: Iterable[Path]) -> list[str]:
    return [
        f"{tool}(/{path}{suffix})"
        for path in paths
        for suffix in ("", "/**")
        for tool in _DENY_TOOLS
    ]


def permitted_path(harness: Harness, fence: isolation.Fence | None) -> list[str]:
    """Entries of ``harness``'s PATH permitted in a command shell under ``fence``: all non-empty
    entries of ``harness.path`` when unfenced, and when fenced only absolute system directories
    outside ``fence.home``/``fence.private`` or paths allowed by ``fence.readable`` /
    ``fence.writable`` (never unpermitted personal home folders)."""
    if fence is None:
        return list(dict.fromkeys(entry for entry in harness.path.split(os.pathsep) if entry))
    home = _resolved_path(fence.home)
    private = {_resolved_path(path) for path in fence.private}
    allowed = tuple(dict.fromkeys(_resolved_path(p) for p in (*fence.readable, *fence.writable)))
    system = _MAC_SYSTEM_DIRS if sys.platform == "darwin" else tuple(map(Path, isolation.SYSTEM))
    kept: list[str] = []
    for raw in _path(harness).split(os.pathsep):
        if not raw:
            continue
        entry = Path(raw)
        if not entry.is_absolute():
            continue
        try:
            resolved = entry.resolve()
        except (OSError, RuntimeError):
            continue
        in_fence = any(resolved == root or resolved.is_relative_to(root) for root in allowed)
        in_system = (
            not (resolved == home or resolved.is_relative_to(home))
            and isolation.apart(resolved, private)
            and any(resolved == root or resolved.is_relative_to(root) for root in system)
        )
        if in_fence or in_system:
            kept.append(raw)
    return list(dict.fromkeys(kept))


def _isolate_settings(home_dir: Path, relative: str, source_dir: Path | None = None) -> None:
    """Write ``home_dir / relative`` as a session-local JSON file with
    ``allowNonWorkspaceAccess = False`` without ever mutating the person's real home, login copies
    or account folders."""
    if _resolved_path(home_dir) == _resolved_path(Path.home()):
        raise Refused("refusing to modify settings in the person's real home")
    parts = Path(relative).parts
    if not parts or any(part in ("", ".", "..", "/") for part in parts):
        raise ValueError(f"{relative!r} is no relative settings path")
    target_file = home_dir / relative
    source_file = None if source_dir is None else source_dir / parts[-1]
    data: dict[str, Any] = {}
    for candidate in (source_file, target_file):
        if candidate is None:
            continue
        with contextlib.suppress(OSError, ValueError):
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
                break
    data["allowNonWorkspaceAccess"] = False
    current = home_dir
    for idx, part in enumerate(parts[:-1]):
        nxt = current / part
        next_part = parts[idx + 1]
        is_last_dir = idx == len(parts) - 2
        if nxt.is_symlink():
            source = _resolved_path(nxt)
            nxt.unlink()
            nxt.mkdir(mode=0o700, parents=True, exist_ok=True)
            if source.is_dir():
                for entry in sorted(source.iterdir()):
                    if is_last_dir and entry.name == next_part:
                        continue
                    link = nxt / entry.name
                    if not link.exists() and not link.is_symlink():
                        link.symlink_to(entry)
        else:
            nxt.mkdir(mode=0o700, parents=True, exist_ok=True)
        current = nxt
    if source_dir is not None and source_dir.is_dir():
        for entry in sorted(source_dir.iterdir()):
            if entry.name == parts[-1]:
                continue
            link = target_file.parent / entry.name
            if link.is_symlink() and link.readlink() != entry:
                link.unlink()
            if not link.exists() and not link.is_symlink():
                link.symlink_to(entry)
    if target_file.is_symlink():
        target_file.unlink()
    fd, temporary = tempfile.mkstemp(dir=target_file.parent, prefix=f".{target_file.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(data, indent=2) + "\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, target_file)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _return_logins(
    harness: Harness, directory: Path, folder: Path, account: logins.Account | None
) -> None:
    """Each file of its login that ``harness`` saved in ``folder``, its settings' in the home of the
    session in ``directory`` (``_isolate_settings``), back where its login is (``logins.returned``):
    a token it renews by a rename takes the place of the link laid there, and no other start of the
    harness reads it. Such a file is one its login's folder holds too, or whose name starts as a
    file of its login's there does. One that cannot go back now stays, for the session's next turn.
    The harness writes both folders from its sandbox, and this process is in none: a folder that a
    link leads elsewhere is left alone."""
    settings = Path(harness.facts.room["settings"])
    root = logins.folder(harness.word) if account is None else account.folder
    source = root / settings.parent
    if (
        not folder.is_dir()
        or not source.is_dir()
        or folder.resolve() != directory.resolve() / folder.relative_to(directory)
        or source.resolve() != root.resolve() / settings.parent
    ):
        return
    held = {Path(path).expanduser() for path in login(harness) or ()}
    held.discard(Path.home() / settings)
    names = tuple(path.name for path in held if path.parent == Path.home() / settings.parent)
    for here in sorted(folder.iterdir()):
        if here.name == settings.name or here.is_symlink() or not here.is_file():
            continue
        if here.name.startswith(names) or (source / here.name).is_file():
            with contextlib.suppress(OSError):
                logins.returned(here, source / here.name)


def _room_args(
    held: Facts,
    work: Path,
    room: isolation.Fence | None,
    protected: Sequence[Path],
) -> tuple[str, ...]:
    """CLI flags that align a harness's built-in sandbox with ``room`` (e.g. Antigravity's
    ``--sandbox`` and repeatable ``--add-dir``)."""
    if room is None or not held.room or "sandbox" not in held.room:
        return ()
    from durin.session import session_program

    args: list[str] = [str(held.room["sandbox"])]
    add_dir = held.room.get("add_dir")
    if not add_dir:
        return tuple(args)
    work_resolved = _resolved_path(work)
    excluded = {
        _resolved_path(path) for path in (*protected, *room.empty, *session_program.installed())
    }
    seen: set[Path] = {work_resolved}
    for candidate in (*room.writable, *room.readable):
        resolved = _resolved_path(candidate)
        if resolved in seen or not resolved.is_dir():
            continue
        if resolved.is_relative_to(work_resolved):
            continue
        if resolved.name.startswith("durin-bridge-"):
            continue
        if any(resolved == root or resolved.is_relative_to(root) for root in excluded):
            continue
        seen.add(resolved)
        args.extend((str(add_dir), str(resolved)))
    return tuple(args)


def contract(
    harness: Harness | None,
    directory: Path,
    fence: isolation.Fence | None,
    account: logins.Account | None = None,
    *,
    caller: Path | None = None,
    harness_args: tuple[str, ...] = (),
) -> RoomContract:
    """Build the turn's ``RoomContract`` from ``fence`` and protected folders."""
    extra = (caller,) if caller is not None else ()
    denied = _protected(harness, directory, account, extra)
    if fence is None:
        return RoomContract(denied=denied, caller=caller, harness_args=harness_args)
    if fence.empty:
        denied = tuple(dict.fromkeys((*denied, *_with_resolved(fence.empty))))
    return RoomContract(
        readable=fence.readable,
        writable=fence.writable,
        denied=denied,
        read_only=fence.kept,
        scratch=fence.scratch,
        caller=caller,
        harness_args=harness_args,
    )


def apply_contract(
    command: Sequence[str],
    fence: isolation.Fence | None,
    active: RoomContract | None,
) -> tuple[list[str], isolation.Fence | None]:
    """Apply a turn's ``RoomContract`` to its ACP client command and outer harness fence without
    mutating ``command`` or ``command.json``."""
    updated = list(command)
    if active is None:
        return updated, fence
    if active.caller is not None and fence is not None:
        readable = tuple(dict.fromkeys((*fence.readable, active.caller)))
        fence = dataclasses.replace(fence, readable=readable)
    if "--" in updated and any(Path(word).name == "acp_client.py" for word in updated):
        split = updated.index("--")
        head, tail = updated[:split], updated[split + 1 :]
        toolless = {}
        if "--fence" in head:
            at = head.index("--fence")
            # A turn started with no tools of its own (``start``) has none in any room.
            if json.loads(head[at + 1]).get("local_tools") is False:
                toolless = {"local_tools": False}
            head = [*head[:at], *head[at + 2 :]]
        if active.caller is not None and "--meta" in head:
            at = head.index("--meta")
            with contextlib.suppress(ValueError, KeyError, TypeError):
                meta = json.loads(head[at + 1])
                deny = (
                    meta.get("claudeCode", {})
                    .get("options", {})
                    .get("settings", {})
                    .get("permissions", {})
                    .get("deny")
                )
                if isinstance(deny, list):
                    extra_rules = _deny_rules(_with_resolved((active.caller,)))
                    meta["claudeCode"]["options"]["settings"]["permissions"]["deny"] = list(
                        dict.fromkeys((*deny, *extra_rules))
                    )
                    head[at + 1] = json.dumps(meta)
        if toolless or active.readable or active.writable or active.denied or active.read_only:
            head = [*head, "--fence", json.dumps({**active.document(), **toolless})]
        if active.harness_args:
            tail = [*tail, *active.harness_args]
        updated = [*head, "--", *tail]
    return updated, fence


_OUTER_GIT_SAFE = (
    ("core.hooksPath", os.devnull),
    ("core.fsmonitor", "false"),
    ("core.sshCommand", "false"),
    ("diff.external", "false"),
)


def _git_safe_env(environment: Mapping[str, str]) -> tuple[dict[str, str], tuple[str, ...]]:
    """Git config variables that stop an outer harness's own ``git`` calls from running hooks,
    ``fsmonitor`` or ``sshCommand`` configured inside the untrusted checkout's ``.git/config``."""
    try:
        base = int(environment.get("GIT_CONFIG_COUNT") or 0)
    except ValueError:
        base = 0
    added: dict[str, str] = {"GIT_CONFIG_COUNT": str(base + len(_OUTER_GIT_SAFE))}
    names = ["GIT_CONFIG_COUNT"]
    for offset, (key, value) in enumerate(_OUTER_GIT_SAFE):
        k_var, v_var = f"GIT_CONFIG_KEY_{base + offset}", f"GIT_CONFIG_VALUE_{base + offset}"
        added[k_var], added[v_var] = key, value
        names.extend((k_var, v_var))
    return added, tuple(names)


@contextlib.asynccontextmanager
async def tools(
    harness: Harness,
    environment: dict[str, str],
    work: Path,
    directory: Path,
    room: isolation.Fence | None,
    shell: dict[str, str],
    prefix: Callable | None = None,
    account: logins.Account | None = None,
) -> AsyncIterator[RoomContract]:
    """One turn's commands, launched by the host with only the lab's environment, each counted as
    what the session in ``directory`` runs (``isolation.GROUPS``), yielding the turn's
    ``RoomContract``."""
    from durin.session.doors import served

    held, scratch = harness.facts, directory / "scratch"
    assert held and held.room
    own = held.own["variable"] if held.own else None
    given = environment.copy()
    git_safe, git_vars = _git_safe_env(environment) if room is not None else ({}, ())
    shell = dict(shell)
    for key in (*held.room["keys"], *git_vars):
        shell.pop(key, None)
    shell.update(dict.fromkeys(("HOME", "TMPDIR", "TMP", "TEMP"), str(scratch)))
    # Where zsh, a Mac's shell, writes a heredoc, which is /tmp else, whatever TMPDIR says.
    shell["TMPPREFIX"] = f"{scratch}/zsh"
    shell.pop("SHELL", None)
    extra_path = permitted_path(harness, room)
    if extra_path:
        base_path = [entry for entry in shell.get("PATH", "").split(os.pathsep) if entry]
        shell["PATH"] = os.pathsep.join(dict.fromkeys((*base_path, *extra_path)))
    if "server" not in held.room:
        variable = held.room.get("prefix")
        isolated = None
        exclude = {
            *held.room["keys"],
            *git_vars,
            *harness.env,
            *held.env,
            *held.runs,
            *WRAPPER_ENV,
            "SHELL",
        }
        exclude |= {name for name in (variable, own) if name}
        assert prefix is not None
        async with prefix(directory, room, shell, exclude) as caller:
            environment.update(git_safe)
            if variable:
                program = caller.folder / "prefix"
                program.write_text(f'#!/bin/sh\nexec {shlex.join(caller.argv)} /bin/bash -c "$1"\n')
                program.chmod(0o700)
                git_program = caller.folder / "git"
                git_program.write_text(f'#!/bin/sh\nexec {shlex.join(caller.argv)} git "$@"\n')
                git_program.chmod(0o700)
                base_path = environment.get("PATH", os.defpath)
                environment["PATH"] = f"{caller.folder}{os.pathsep}{base_path}"
                environment[held.room["temporary"]] = str(scratch)
                environment[variable] = shlex.quote(str(program))
            else:
                environment["DURIN_PYTHON"] = caller.python
                environment["DURIN_SHELL"] = caller.script
                environment["DURIN_CALLER"] = str(caller.secret)
                environment["PATH"] = f"{PROGRAMS}{os.pathsep}{environment['PATH']}"
                if room is not None and "settings" in held.room and "HOME" in environment:
                    relative = str(held.room["settings"])
                    parent_rel = Path(relative).parent
                    source_dir = (
                        account.folder / parent_rel
                        if account is not None
                        else logins.folder(harness.word) / parent_rel
                    )
                    isolated = Path(environment["HOME"]) / parent_rel
                    # What a host that ended mid-turn left there.
                    _return_logins(harness, directory, isolated, account)
                    _isolate_settings(
                        Path(environment["HOME"]),
                        relative,
                        source_dir if source_dir.is_dir() else None,
                    )
            protected = _protected(harness, directory, account, (caller.folder,))
            args = _room_args(held, work, room, protected)
            turn_contract = contract(
                harness, directory, room, account, caller=caller.folder, harness_args=args
            )
            try:
                yield turn_contract
            finally:
                environment.clear()
                environment.update(given)
                if isolated is not None:
                    _return_logins(harness, directory, isolated, account)
        return
    executable = environment.get(held.room["server"])
    if not executable:
        raise Refused("Install Codex on the harness's PATH to run its command server")
    token = secrets.token_urlsafe(32)
    command = [
        executable,
        "exec-server",
        "--listen",
        "ws://127.0.0.1:0",
        "--ws-auth",
        "capability-token",
        "--ws-token-sha256",
        hashlib.sha256(token.encode()).hexdigest(),
    ]
    settings = Path(environment[own]) / "environments.toml"
    async with contextlib.AsyncExitStack() as stack:
        first = None
        if room is not None and room.isolated_network:
            # The harness asks it from outside: at a door of its room, or, where none is held,
            # where it listens.
            first = stack.enter_context(isolation.held(room, directory))
            room = dataclasses.replace(room, room=first, allow_local_bind=first is None)
        process = await isolation.launch_async(
            isolation.fenced(command, room),
            environment={**shell, own: str(scratch / ".codex")},
            cwd=work,
            tied=True,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        isolation.first(process.pid)
        # The server is no command, as its harness is none: each it runs has a group of its own.
        isolation.GROUPS[process.pid] = directory
        try:
            url = (
                (await asyncio.wait_for(process.stdout.readline(), CHECK_SECONDS)).decode().strip()
            )
            if not re.fullmatch(r"ws://127[.]0[.]0[.]1:[0-9]+", url):
                raise Refused("Codex could not start its command server in the agent's room")
            if first is not None:
                port = int(url.rpartition(":")[2])
                url = f"ws://127.0.0.1:{await stack.enter_async_context(served(first, port))}"
            settings.write_text(
                'default = "agent"\ninclude_local = false\n[[environments]]\n'
                f'id = "agent"\nurl = "{url}"\nauth_bearer_token = "{token}"\n'
            )
            environment.update(git_safe)
            yield contract(harness, directory, room, account)
        finally:
            environment.clear()
            environment.update(given)
            isolation.GROUPS.pop(process.pid, None)
            settings.unlink(missing_ok=True)
            await isolation.stop_async(process, process.pid)


def _meta(
    harness: Harness,
    directory: Path,
    account: logins.Account | None = None,
    extra: Iterable[Path] = (),
) -> dict[str, Any]:
    """What a session of ``harness`` in ``directory`` is opened with beside ACP's own: its facts'
    ``meta``, and, where they put a prefix before its commands, the rules that keep its own file
    tools from its login, session home, account folders and ``/proc``."""
    held = harness.facts
    meta = {} if held is None else dict(held.meta)
    if held and held.room and "prefix" in held.room:
        deny = _deny_rules(_protected(harness, directory, account, extra))
        options = meta["claudeCode"]["options"]
        meta = {"claudeCode": {"options": {**options, "settings": {"permissions": {"deny": deny}}}}}
    return meta


def _over(base: Mapping[str, Any], laid: Mapping[str, Any]) -> dict[str, Any]:
    """``base`` with ``laid`` over it, a table in a table."""
    over = {
        key: _over(base.get(key) or {}, value) if isinstance(value, Mapping) else value
        for key, value in laid.items()
    }
    return {**base, **over}


def start(
    harness: Harness,
    model: str | None,
    effort: str | None,
    directory: Path,
    account: logins.Account | None = None,
    *,
    mcp_servers: Sequence[Mapping[str, Any]] = (),
    local_tools: bool = True,
) -> tuple[list[str], dict[str, str], str]:
    """The launch of a turn of ``harness``: the client of a turn around its command, given where the
    session's record lies in its ``directory`` and the ``model`` (its harness's word off) and
    ``effort`` its session names; the variables its facts set, on its person's login or its
    ``account``; and where else its programs are, the
    PATH of the shell that added it, which comes last on the lab's.

    Its session has the MCP servers ``mcp_servers``, each as ACP writes one, on every turn
    (``resume``). They are words of the command, which other users of the computer may read. With
    ``local_tools`` false it works by those servers alone: its harness offers its model none of the
    tools of its own that its facts can take away (``toolless``), and its client refuses each other
    it asks for. Its facts' ``mode``, which asks for nothing, is then not set, since a client
    refuses only what is asked."""
    held, named = harness.facts, adapter.unworded(model)
    # The word its models' names start with in its session's record: none where a name alone says
    # whose it is (Codex's, Claude Code's).
    prefix = harness.program.prefix or ""
    word = prefix if adapter.WORD.fullmatch(prefix) else ""
    meta = _meta(harness, directory, account)
    if held is not None and not local_tools:
        meta = _over(meta, held.toolless.get("meta", {}))
        env = _over(held.env, held.toolless.get("env", {}))
        held = dataclasses.replace(held, mode=held.toolless.get("mode"), env=env)
    command = [
        sys.executable,
        "-I",
        acp_client.__file__,
        "--record",
        str(directory / adapter.THREAD),
        "--client-version",
        __version__,
        "--word",
        word,
        *(("--model", f"{word}{named}") if named is not None else ()),
        *(("--effort", effort) if effort is not None else ()),
        *(("--mode", held.mode) if held is not None and held.mode is not None else ()),
        *(("--meta", json.dumps(meta)) if meta else ()),
        *(("--mcp-servers", json.dumps(list(mcp_servers))) if mcp_servers else ()),
        *(() if local_tools else ("--fence", json.dumps({"local_tools": False}))),
        *(("--fails", held.fails) if held is not None and held.fails is not None else ()),
        *(("--failing", json.dumps(held.failing)) if held is not None and held.failing else ()),
        "--",
        *harness.start,
    ]
    environment = _environment(
        harness,
        held,
        account,
        model=named,
        effort=effort,
        session=str(directory / adapter.HOME),
        lab=str((directory / "lab").resolve()),
    )
    # Its person's login's copies as they stand, which its own folder links.
    if account is None and (signed := login(harness)) is not None:
        logins.keep(harness.word, signed)
    environment.update(_own(harness, directory / adapter.OWN, account))
    return command, environment, _path(harness)


def resume(command: list[str], thread: str) -> list[str]:
    """The ``command`` that ``start`` gives, going on with ``thread``."""
    at = command.index("--")
    return [*command[:at], "--thread", thread, *command[at:]]


def _own(harness: Harness, folder: Path, account: logins.Account | None = None) -> dict[str, str]:
    """The folder of the session's own its facts name, at ``folder``, in place of its person's (or
    its ``account``'s): a link to each entry of theirs it names that they have, on its person's
    login a file of its login's to the copy (``logins.copies``), so that a lab of it signs in as
    they do and loads nothing else of theirs; the variable that names it, or none. A link laid
    before that leads elsewhere goes."""
    held, named = harness.facts, login(harness)
    if held is None or held.own is None:
        return {}
    theirs = logins.rooted(Path(held.own["from"]).expanduser(), account)
    copied = {} if account is not None or named is None else logins.copies(harness.word, named)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in held.own["link"]:
        here, source = folder / name, copied.get(theirs / name, theirs / name)
        if here.is_symlink() and here.readlink() != source:
            here.unlink()
        if source.exists() and not here.is_symlink():
            here.symlink_to(source)
    return {held.own["variable"]: str(folder)}
