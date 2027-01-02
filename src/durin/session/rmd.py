"""A session's verbs in Python: ``import rmd``.

    import rmd

    rmd.board()                                   # the board, as data
    rmd.board(view="frontier", limit=5)           # the island's five best grades
    rmd.sql("SELECT lab, score FROM grades ORDER BY score DESC LIMIT 5")
    rmd.parallel([("lab", {"name": name}) for name in names])
    rmd.work("python bench.py", cores=4)          # one job: its exit_code, stdout and files
    rmd.parallel([("work", {"command": line, "cores": 12}) for line in lines])
    job = rmd.work("make data", detach=True)["request_id"]
    rmd.result(job, wait=True)                    # its result, its files laid in the folder

A reply is data, its values JSON's own, and what a command cuts to a turn's worth comes whole
(``raw``). A refusal raises ``Refused``, which holds its reply. ``call`` asks any verb by its name,
its arguments as the verb's listing names them (``tools``), ``parallel`` asks many at once, and a
verb the session lists that has no function here is one all the same (``__getattr__``).

It is the one client of a session's socket. A session's client's configuration holds a copy of this
file beside its settings (`durin.session.lab_cli.configure`), which any Python of its shell imports,
so it uses the standard library alone; and the shell's commands of the same verbs
(`durin.session.lab_cli`) ask through it. Each call is a connection of its own, and says that it
came from a script (``via``) and from which shell command (``SHELL_ID``).
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import io
import json
import math
import os
import re
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any

# What a session's client's configuration, a folder its shell's PATH holds, keeps: its settings,
# and beside them the listing of the verbs its session answers.
SETTINGS = "client.json"
LISTING = "tools.json"
# The variable that names the shell command a call came from, as its shell sets it
# (`durin.session.isolation.SHELL_ID`): spelt here too, since this file imports nothing of ours.
SHELL_ID = "RMD_SHELL_ID"
# What a client says on a call's connection once it has the result its reply handed over, where the
# reply asked (``"read": false``): the one sign our end (the run's server side) takes for the
# result's read. It is said nowhere else, since a session that asked for nothing may have closed its
# side already. A result whose client goes without it is left to its lab's wake.
READ = b'{"read": true}\n'
# What a session's lines name of what a job made: each push's files under its place, and at its
# result the files of its output, beside their names. A place is a path, or one from the lab's
# folder where the lab's folder is on its person's computer, as our end gives it.
PUSHED = ("path", "files")
ENDED = ("output_path", "output_digests")
# What a job prints, by the name of each stream; the most bytes of one that its caller is given at
# its job's end; and where, from the lab's folder, a longer one is kept whole, the newest so many.
STREAMS = ("stdout", "stderr")
STREAM_TAIL_BYTES = 64 * 1024
OUTPUT, OUTPUTS_KEPT = ".rmd/output", 50
# Where a work command's client keeps its index and what it knows of its folder's large files, in
# its lab's clone's Git folder, so that Git's record of each file holds from command to command.
STAGED = "durin"
# Where every job of the run sees its task, read-only, as a lab's room does: a link there leads
# where it led.
TASK = "/task"
# What a shell keeps of its own among its variables, which a work command's job's shell sets again:
# its own name among them, and what a Python sets as it starts where the locale is C (PEP 538).
_SHELLS_OWN = frozenset({"PWD", "OLDPWD", "SHLVL", "_", "LC_CTYPE", SHELL_ID})
# What a snapshot of the folder leaves out as bulk alone (the listing's ``leave_out``), and so not
# where --with names it. The rest it leaves out holds keys, logins and caches, which never cross.
_BULK = ("data", "datasets")
# Why a path that is there may add no file to its job.
_NONE = "it is empty, in a submodule, or what work never sends (a key, a login, a cache, .git)"
_DISABLED = "work is not enabled for this session"
_SIZES = {"": 1, "K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}
# What ``work`` says of its job's end beside its exit, what it printed and its files, where known.
_FACTS = ("state", "status", "cause", "error", "attempt", "usage", "profile")


class Refused(Exception):
    """A verb's refusal: its words, and the whole reply (``reply``)."""

    def __init__(self, reply: Mapping[str, Any]) -> None:
        super().__init__(reply.get("error"))
        self.reply = dict(reply)


def _refused(words: str) -> Refused:
    """A refusal in this client's own words."""
    return Refused({"error": words})


def _given(**arguments: Any) -> dict[str, Any]:
    return {name: value for name, value in arguments.items() if value is not None}


def _listed(items: Iterable[Any] | None) -> list[Any] | None:
    return None if items is None else list(items)


def _named() -> str:
    """A request's name, its own: a stem no other request holds and its number, the first."""
    return f"{uuid.uuid4().hex[:16]}-1"


# --- the session, and a call of it


def _configured(name: str) -> Any:
    """What the file ``name`` of the session's client's configuration holds, None where there is
    none: the first folder of the shell's PATH that holds its settings, else this file's own."""
    folders = (Path(each or ".") for each in os.environ.get("PATH", "").split(os.pathsep))
    holding = (folder for folder in folders if (folder / SETTINGS).is_file())
    path = next(holding, Path(__file__).resolve().parent) / name
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _tool(verb: str) -> dict[str, Any] | None:
    """A verb as the session lists it, None where it does not."""
    return next((tool for tool in _configured(LISTING) or () if tool["name"] == verb), None)


def address() -> str:
    """The session's socket, as its client's settings name it."""
    settings = _configured(SETTINGS) or {}
    if "socket" not in settings:
        raise RuntimeError(f"no {SETTINGS} on PATH names this session's socket")
    return settings["socket"]


class _Call:
    """One call of the session, on a connection of its own: its request, a line, then each line its
    session answers (``said``) and the word that the result it handed over was taken (``taken``)."""

    def __init__(
        self, address: str, verb: str, arguments: Mapping[str, Any], via: str | None = "sdk"
    ) -> None:
        request = {
            **arguments,
            "operation": verb,
            "call_id": uuid.uuid4().hex,
            **_given(via=via, shell_id=os.environ.get(SHELL_ID) or None),
        }
        self.verb, self.asks = verb, False
        self.connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.reader = _Reader(self.connection)
        try:
            self.connection.connect(address)
            self.connection.sendall(json.dumps(request).encode() + b"\n")
        except BaseException:
            self.connection.close()
            raise

    def __enter__(self) -> _Call:
        return self

    def __exit__(self, *_: object) -> None:
        self.connection.close()

    def said(self, *, watch_caller: bool = False, until: float = math.inf) -> dict[str, Any]:
        """The next line its session says, and whether it asks for a word back (``asks``);
        ``TimeoutError`` where none has come by ``until``, a moment of ``time.monotonic``."""
        line = self.reader.readline(watch_caller=watch_caller, until=until)
        if not line:
            raise ConnectionError(f"the session closed before it answered {self.verb}")
        said = json.loads(line)
        said.pop("call_id", None)
        self.asks = said.pop("read", None) is False
        return said

    def taken(self) -> None:
        """Say its result was taken (``READ``), where its session asked."""
        if self.asks:
            self.hang_up(READ)

    def hang_up(self, word: bytes = b"") -> None:
        """End this side of it, after a last ``word``, and wait until its session has heard, which
        ends its own side then and holds nothing more for it. One that has gone hears nothing, and
        the call ends as it would have."""
        with contextlib.suppress(OSError):
            self.connection.sendall(word)
            self.connection.shutdown(socket.SHUT_WR)
            while self.connection.recv(4096):
                pass


def call(verb: str, /, **arguments: Any) -> dict[str, Any]:
    """The reply to one call of ``verb``, its ``arguments`` as its listing names them, or ``work``'s
    for a work command; a refusal raises ``Refused``. The files a job's ``result`` brings are laid
    first, in the lab's folder or ``into`` another, and what it printed is cut as ``work`` cuts
    it."""
    if verb == "work":
        return work(**arguments)
    into = arguments.pop("into", None) if verb == "result" else None
    with _Call(address(), verb, arguments) as asked:
        reply = asked.said()
        if verb == "result" and ENDED[1] in reply:
            folder = _folder(_configured(SETTINGS) or {})
            _brought(reply, folder, into)
            reply |= {stream: _printed(folder, reply, stream) for stream in _named_streams(reply)}
        asked.taken()
    if "error" in reply:
        raise Refused(reply)
    return reply


def tools() -> list[dict[str, Any]]:
    """The session's verbs, each with its description and its arguments' schema."""
    return call("tools")["tools"]


def __getattr__(name: str) -> Callable[..., dict[str, Any]]:
    """A verb the session lists that has no function here, as one: its description, and its
    arguments as its schema names them, those it requires first."""
    tool = None if name.startswith("_") else _tool(name)
    if tool is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import inspect

    schema = tool["inputSchema"]
    required = schema.get("required", ())
    signature = inspect.Signature(
        inspect.Parameter(
            each,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            default=inspect.Parameter.empty if each in required else None,
        )
        for each in sorted(schema.get("properties", {}), key=lambda each: each not in required)
    )

    def verb(*args: Any, **arguments: Any) -> dict[str, Any]:
        return call(name, **_given(**signature.bind(*args, **arguments).arguments))

    verb.__name__ = verb.__qualname__ = name
    verb.__doc__ = tool.get("description")
    verb.__signature__ = signature
    return verb


def __dir__() -> list[str]:
    return sorted({*globals(), *(tool["name"] for tool in _configured(LISTING) or ())})


# --- many calls at once


def parallel(
    calls: Iterable[tuple[str, Mapping[str, Any]]], workers: int = 16
) -> list[dict[str, Any] | Refused]:
    """The replies to many calls at once, each ``(verb, arguments)``, in their order: a refusal in
    its call's place as its ``Refused``, so that one does not lose the rest. At most ``workers``
    are asked at once, each work command held until its job has ended.

    Work commands beside each other all run over the folder as it stands now, staged before the
    first is asked, and leave it as it is until the last has ended: then what each job made is laid,
    in the calls' order. One that names a folder of its own (``into``) lays its files there as its
    job ends, and one alone is followed as ``work`` follows it."""
    calls = list(calls)
    works = [index for index, (verb, _) in enumerate(calls) if verb == "work"]
    commits: dict[Any, str] = {}

    def staged(arguments: Mapping[str, Any]) -> Callable[[], Any]:
        job = _Job(_Script(), _tool("work"), **arguments)
        job.stage(commits)
        return job.held if job.into is None else job.done

    steps = [
        _next(partial(staged, arguments))
        if verb == "work" and len(works) > 1
        else partial(call, verb, **arguments)
        for verb, arguments in calls
    ]
    return [_next(step) for step in _at_once(steps, workers, works[0] if len(works) == 1 else None)]


def _next(step: Any) -> Any:
    """What a call's next step gives, or its refusal; a call that has its reply keeps it."""
    if not callable(step):
        return step
    try:
        return step()
    except Refused as refused:
        return refused


def _at_once(steps: Sequence[Any], workers: int, here: int | None) -> list[Any]:
    """What each of ``steps`` gives (``_next``), at most ``workers`` of them at once, each on a
    thread that ends with the process, where a pool's would hold an interrupted script until its
    last job's end; and the one at ``here`` on this thread, the one that hears an interrupt. What
    cuts one short, or this wait, leaves those not yet asked unasked."""
    given = [concurrent.futures.Future() for _ in steps]
    left = deque(index for index in range(len(steps)) if index != here)

    def take() -> None:
        with contextlib.suppress(IndexError):  # none is left
            while True:
                index = left.popleft()
                try:
                    given[index].set_result(_next(steps[index]))
                except BaseException as error:  # noqa: BLE001 - raised where its reply is read
                    given[index].set_exception(error)
                    while True:
                        given[left.popleft()].set_exception(error)

    for _ in range(min(max(workers, 1), len(left))):
        threading.Thread(target=take, daemon=True).start()
    try:
        if here is not None:
            given[here].set_result(_next(steps[here]))
        concurrent.futures.wait(given)
    finally:
        left.clear()
    return [each.result() for each in given]


# --- a lab's verbs


def board(
    about: str | None = None,
    item: str | None = None,
    after: int | None = None,
    view: str | None = None,
    kind: str | None = None,
    paths: Sequence[str] | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """The board as data: its items and labs, a page of them from ``after`` (its ``cursor`` and
    ``more``) with ``counts`` of what is new, or one item's whole thread (``item``). ``view``
    "frontier" lists the island's valid grades by score, the best first; ``kind`` keeps one kind of
    item, ``paths`` the items that touched those files or folders, and ``limit`` lists at most
    that many."""
    listed = {"about": about, "item": item, "after": after, "view": view, "kind": kind}
    return call("board", json=True, **_given(**listed, paths=_listed(paths), limit=limit))


def post(text: str, to: str | None = None, refs: Sequence[str] | None = None) -> dict[str, Any]:
    """A post on the board, or to one lab alone (``to``), naming the items it rests on
    (``refs``)."""
    return call("post", text=text, **_given(to=to, refs=_listed(refs)))


def grade(
    commit: str = "HEAD",
    why: str | None = None,
    refs: Sequence[str] | None = None,
    *,
    wait: bool = True,
) -> dict[str, Any]:
    """A grade of a commit you pushed, by its name in your clone: its result, waited for, or with
    ``wait`` false its acceptance, whose ``request_id`` ``result`` reads later. Its acceptance is
    said on stderr as its command says it (``[grade] ID accepted``)."""
    named = _named()
    reply = call(
        "grade",
        commit=_commit(commit) or commit,
        request_id=named,
        **_given(why=why, refs=_listed(refs)),
    )
    named = reply.get("request_id", named)
    _tell(f"[grade] {named} accepted\n")
    return result(named, wait=True) if wait and reply.get("state") == "pending" else reply


def result(
    request_id: str | None = None, *, wait: bool = False, into: str | Path | None = None
) -> dict[str, Any]:
    """A request's result, or its reading while it is pending (held until it has its result with
    ``wait``); with none named, the first result not yet read. The files a work command's job ended
    with are laid first, in the lab's folder or below ``into``, as ``work`` lays them."""
    return call("result", **_given(request_id=request_id, wait=wait or None, into=into))


def status() -> dict[str, Any]:
    return call("status")


def cancel(request_id: str, why: str | None = None) -> dict[str, Any]:
    return call("cancel", request_id=request_id, **_given(why=why))


def wake(
    on: Sequence[str] | None = None, *, best: bool = False, minutes: int | None = None
) -> dict[str, Any]:
    """What wakes the lab once it ends its turn: the next post or grade of each lab ``on`` names,
    a new best on its island (``best``), and at the latest after ``minutes``."""
    return call("wake", **_given(on=_listed(on), best=best or None, minutes=minutes))


def work(
    command: str,
    *,
    why: str | None = None,
    cores: int | None = None,
    gpus: int = 0,
    memory: str | int | None = None,
    wall_seconds: int | None = None,
    at: str | None = None,
    with_paths: Sequence[str] = (),
    detach: bool = False,
    detach_after: float | None = None,
    into: str | Path | None = None,
) -> dict[str, Any]:
    """``command``, as a shell runs it, on a job of its own over the lab's folder as it stands, or
    over the commit ``at`` of its clone, with each of ``with_paths`` as it stands here whatever Git
    says of it (an ignored file, or one in a ``data`` folder, crosses only so). It holds ``cores``
    (1 unless given), ``gpus`` graphics cards (none unless given) and up to ``memory`` (``8G``, or
    bytes), for up to ``wall_seconds`` where given; the verb's listing says whether it needs a
    ``why``.

    Once its job has ended: its ``request_id``, its ``exit_code``, what it printed (``stdout``,
    ``stderr``), and the ``files`` it made or changed, by their names in the lab's folder, laid
    there, or below ``into`` in place of it. Of a stream longer than ``STREAM_TAIL_BYTES`` it gives
    the end, and names the file below ``OUTPUT`` that holds it whole. With ``detach``, its
    acceptance, at once; with ``detach_after``, where its job has not ended that many seconds after
    it was asked, its ``request_id`` with ``detached`` true, the folder as it was: ``result`` reads
    the rest later. A refusal raises ``Refused``."""
    job = _Job(
        _Script(),
        _tool("work"),
        command,
        why=why,
        cores=cores,
        gpus=gpus,
        memory=memory,
        wall_seconds=wall_seconds,
        at=at,
        with_paths=with_paths,
        detach=detach,
        detach_after=detach_after,
        into=into,
    )
    job.stage({})
    return job.done()


def sql(query: str, limit: int | None = None) -> dict[str, Any]:
    """One read-only SQLite query of the run and the earlier runs of its search."""
    return call("sql", query=query, **_given(limit=limit))


# --- a work command's job


class _Script:
    """Who asks for a job and hears of it: a script, this module's caller, as a command is
    (`durin.session.lab_cli`), which says each of these its own way. Where its session is, and how
    its calls say they came; what it is told on stderr; and what its job prints, kept whole
    (``heard``) for its end to give."""

    via: str | None = "sdk"
    # Its job as its session accepts it, by which a reader of what its shell printed names the
    # request (`lab_cli.requests`), attached or detached; its job begun again; its wait over
    # before its job; and its job's end, before what ``_ended`` says of it.
    RUNS = DETACHED = (
        "[work] {id} runs on {cores} cores: rmd.result({id!r}, wait=True) waits for its result and "
        "lays its files.\n"
    )
    AGAIN = "[work] {id} began again (attempt {attempt}).\n"
    LEFT = (
        "[work] {id} is still running in the background: call rmd.result({id!r}, wait=True) when "
        "you want its output, or if you end your turn, you'll be woken when it finishes.\n"
    )
    END = "[work] {id} ended"
    # Whether what its job printed found no reader.
    gone = False

    def __init__(self) -> None:
        self.settings: Mapping[str, Any] = _configured(SETTINGS) or {}
        self.again()

    def address(self) -> str:
        return address()

    def again(self) -> None:
        """Its job prints from its start: what of each stream it was told, and how many bytes of
        that it has shown already."""
        self.heard = {stream: bytearray() for stream in STREAMS}
        self.shown = dict.fromkeys(STREAMS, 0)

    def hear(self, said: Mapping[str, Any]) -> None:
        """What its job printed since, as it runs."""
        for stream in STREAMS:
            self.heard[stream] += _bytes(said, stream)

    def show(self, printed: Mapping[str, str]) -> None:
        """What of each stream it has not shown, as its job's end gives it (``_printed``): a
        script's is ``work``'s to return."""


class _Job:
    """A work command's job, from its asking to its end, for the ``caller`` that asks it.

    A job is a run of a commit, and the lab's folder is one way to make that commit: the folder as
    Git stages it (``_committed``), every file Git tracks or neither tracks nor ignores, each path
    it is given with, the one way an ignored file crosses, and a repository of its own in the folder
    as its files, less what the verb's listing says a hand-over leaves out, whose bulk alone
    (``_BULK``) crosses where a path names it; a file over the listing's line as the pointer that
    names its bytes. It is staged into an index of its own, kept in the clone's Git folder
    (``STAGED``), so that Git rereads only what changed since the last command, and one command of
    the lab at a time stages there, under a lock beside it; committed on ``HEAD``, moving no branch;
    and pushed to ``refs/work/COMMIT``, so that the run's store holds it. ``at`` a commit of the
    clone, it is that commit, pushed as it is, or with paths a commit on it whose tree is its own
    with each path over it as the folder holds it.

    Its request carries the command, the reason where the listing names one (``why``), the commit,
    the folder it was asked in from the lab's folder and its shell's variables but the room's own
    (``_variables``). Its session asks on the same connection for the bytes of each large file the
    run holds nowhere, which it is sent only where the folder's file holds the bytes the commit's
    pointer names (``_sent``). Accepted, the job is followed on that connection to its end: each
    push says what it printed since and brings the files it made or changed, laid in the lab's
    folder as they come (``_Pushed``), and its result what is left of both (``_ended``)."""

    def __init__(
        self,
        caller: _Script,
        tool: Mapping[str, Any] | None,
        command: str,
        *,
        why: str | None = None,
        cores: int | None = None,
        gpus: int = 0,
        memory: str | int | None = None,
        wall_seconds: int | None = None,
        at: str | None = None,
        with_paths: Sequence[str] = (),
        detach: bool = False,
        detach_after: float | None = None,
        into: str | Path | None = None,
    ) -> None:
        if tool is None:
            raise _refused(_DISABLED)
        if cores is not None and (type(cores) is not int or cores < 1):
            raise _refused(f"work takes cores as a whole number above 0, not {cores!r}")
        if type(gpus) is not int or gpus < 0:
            raise _refused(f"work takes gpus as a whole number, 0 or above, not {gpus!r}")
        if wall_seconds is not None and (type(wall_seconds) is not int or wall_seconds < 1):
            raise _refused(
                f"work takes wall_seconds as a whole number above 0, not {wall_seconds!r}"
            )
        if detach_after is not None and (
            type(detach_after) not in (int, float) or not 0 <= detach_after < math.inf
        ):
            raise _refused(f"work takes detach_after as seconds, 0 or above, not {detach_after!r}")
        self.caller, self.tool = caller, tool
        self.at, self.with_paths, self.into = at, with_paths, into
        # How long after it is asked its caller stays for its end: not at all where it is detached.
        self.stays = 0 if detach else math.inf if detach_after is None else detach_after
        size = None if memory is None else _size(memory)
        # None is said as nothing: a session that has none to give may not know the word.
        asked = _given(
            why=_reason(tool, why),
            cores=cores,
            gpus=gpus or None,
            memory_bytes=size,
            wall_seconds=wall_seconds,
        )
        self.request = {"command": command, **asked}

    def stage(self, commits: dict[Any, str]) -> None:
        """Finish its request with the commit it runs, made and pushed now, or that of ``commits``
        made of the same paths at the same commit."""
        if (place := self.caller.settings.get("work")) is None:
            raise _refused(_DISABLED)
        self.folder, here = place["folder"], os.getcwd()
        below, given = os.path.relpath(here, self.folder), []
        most, asked = place.get("cores"), self.request.get("cores", 1)
        try:
            if most is not None and asked > most:
                raise ValueError(f"your work holds up to {most} cores, not {asked}")
            if _leaves(below):
                raise ValueError(f"run it in your folder or one below it, not {here}")
            for path in self.with_paths:
                if not str(path).strip():
                    raise ValueError("--with names no path")
                relative = os.path.relpath(os.path.join(here, path), self.folder)
                if _leaves(relative):
                    raise ValueError(f"--with {path} is outside your folder")
                if not os.path.lexists(os.path.join(self.folder, relative)):
                    raise ValueError(f"--with {path}: there is no {relative} in your folder")
                given.append(relative)
            of = (self.at, *given)
            if of not in commits:
                commits[of] = _snapshot(self.folder, given, self.tool["staging"], self.at)
        except subprocess.CalledProcessError as error:
            words = error.stderr.decode(errors="replace").strip()
            raise _refused(f"work: git: {words}") from None
        except ValueError as error:
            raise _refused(f"work: {error}") from None
        self.request |= {
            "request_id": _named(),
            "folder": below,
            "variables": _variables(place),
            "commit": commits[of],
        }

    def done(self) -> dict[str, Any]:
        """Its acceptance where it is detached, else its end: its files laid, and then its result
        taken, unless what it printed found no reader; or that it runs on, past ``stays``."""
        with self._asked("work", self.request) as asked:
            accepted = self._accepted(asked)
            if not self.stays:
                return accepted
            ended = self._followed(asked)()
            if not self.caller.gone:
                asked.taken()
        return ended

    def held(self) -> dict[str, Any] | Callable[[], dict[str, Any]]:
        """As ``done``, but its end is left to a function, which lays its files as it is called. Its
        session holds the job's cores until this side of its connection ends, so that ends here,
        with nothing said, before the next job is asked; its result is taken by a read of its own,
        once its files are laid."""
        with self._asked("work", self.request) as asked:
            accepted = self._accepted(asked)
            if not self.stays:
                return accepted
            end = self._followed(asked)
            asked.hang_up()

        def ended() -> dict[str, Any]:
            given = end()
            if asked.asks:
                read = {"request_id": self.identity}
                with contextlib.suppress(OSError), self._asked("result", read) as again:
                    again.said()
            return given

        return ended

    def _asked(self, verb: str, arguments: Mapping[str, Any]) -> _Call:
        return _Call(self.caller.address(), verb, arguments, self.caller.via)

    def _accepted(self, asked: _Call) -> dict[str, Any]:
        """Its session's acceptance, once it has the bytes it asks for."""
        self.started = time.monotonic()
        while "send" in (accepted := asked.said()):
            form, commit = self.tool["staging"]["pointer"], self.request["commit"]
            _sent(asked.connection, self.folder, commit, form, accepted["send"])
        if "error" in accepted or "request_id" not in accepted:
            words = accepted.get("error") or "the session refused it"
            raise Refused({**accepted, "error": f"work: {words}"})
        self.identity = accepted["request_id"]
        said = self.caller.RUNS if self.stays else self.caller.DETACHED
        said = said.format(id=self.identity, cores=accepted.get("cores"))
        _tell(_waiting(accepted) + said if self.stays else said)
        return accepted

    def _followed(self, asked: _Call) -> Callable[[], dict[str, Any]]:
        """Wait for its end, saying what it prints and laying what its pushes bring as they come,
        and give what ends it (``_ended``). Cut short, by an interrupt, because who asked has gone
        or because its caller stays no longer (``stays``), it leaves the folder as it was before the
        pushes and the job running, and says so; in the last case that is what it gives.

        A push is laid only on the main thread, the one a signal reaches, so that a stop always
        puts it back, and only where the end is laid in its place."""
        caller, attempt = self.caller, None
        live = self.into is None and threading.current_thread() is threading.main_thread()
        try:
            with _stoppable(), _Pushed(Path(self.folder)) as pushes:
                while True:
                    line = asked.said(watch_caller=True, until=self.started + self.stays)
                    said = line.get("pushed", line)
                    if attempt is not None and said.get("attempt") not in (None, attempt):
                        _tell(caller.AGAIN.format(id=self.identity, attempt=said["attempt"]))
                        caller.again()
                    attempt = said.get("attempt") or attempt
                    if said is line:
                        break
                    # A file a push holds that does not come back now comes with a later push or at
                    # the end.
                    if live:
                        pushes.lay(_at(self.folder, said[PUSHED[0]]), said[PUSHED[1]])
                    caller.hear(said)
                # A file a push laid that the job's end does not hold, as it ended, is as it was.
                pushes.undo(said.get(ENDED[1]) or ())
        except (KeyboardInterrupt, SystemExit):
            with contextlib.suppress(SystemExit):
                _tell(caller.LEFT.format(id=self.identity))
            raise
        except TimeoutError:
            # Its session hears that this side has ended as it hears of an interrupt's, and is not
            # waited for, which may be out of reach.
            asked.connection.close()
            _tell(caller.LEFT.format(id=self.identity))
            return partial(dict, request_id=self.identity, status="running", detached=True)
        except (ConnectionError, ValueError):
            raise ConnectionError(f"the session closed before {self.identity} ended") from None
        seconds = time.monotonic() - self.started
        result = {"request_id": self.identity, **said}
        return partial(_ended, caller, result, seconds, self.folder, self.into)


def _reason(tool: Mapping[str, Any], why: str | None) -> str | None:
    """The reason a work command's request gives: none where the listing names no ``why``, since an
    older session refuses a field it does not name."""
    schema = tool.get("inputSchema", {})
    if "why" not in schema.get("properties", {}):
        return None
    missing = "why" in schema.get("required", ()) if why is None else not why.strip()
    if missing:
        raise _refused("work requires --why (why= in a script), and one that is not blank")
    return why


def _size(memory: str | int) -> int:
    """A size as a lab gives it: bytes, or a number with K, M, G or T (binary, ``iB`` or ``B``
    after it allowed), ``8G`` or ``512MiB``."""
    found = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([KMGT]?)(?:i?B)?", str(memory).strip(), re.IGNORECASE)
    size = int(float(found[1]) * _SIZES[found[2].upper()]) if found else 0
    if size < 1:
        raise _refused(f"work takes memory as 8G, 512M or bytes, not {memory!r}")
    return size


def _variables(place: Mapping[str, Any]) -> dict[str, str]:
    """The variables a work command's job is given, since it runs the command as typed: every one
    its shell has, one it exported or its command line set among them, but those the room and its
    program gave the shell (``place["given"]``: its home, its temporary folder, its proxy, who it
    is, its program's own words), other than the lab's own (``place["variables"]``, its PATH among
    them), and what a shell keeps of its own (``_SHELLS_OWN``)."""
    lab = set(place["variables"])
    return {
        name: value
        for name, value in os.environ.items()
        if name in lab or not _among(name, (*place["given"], *_SHELLS_OWN))
    }


def _among(name: str, names: Collection[str]) -> bool:
    """Whether a variable is one of ``names``, each a name or a prefix ending in ``*``."""
    return any(name.startswith(each[:-1]) if each.endswith("*") else name == each for each in names)


# --- the commit a job runs


def _snapshot(folder: str, given: Sequence[str], staging: Mapping[str, Any], at: str | None) -> str:
    """The commit a job runs (``_Job``), pushed to the run's store, which one it holds already moves
    nothing of; saying what of it its job will lack."""
    base = None if at is None else _commit(at)
    if at is not None and base is None:
        raise ValueError(
            f"--at {at}: your clone holds no such commit; fetch it first (git fetch origin)"
        )
    commit = _committed(folder, given, staging, base) if base is None or given else base
    _git(folder, "push", "-q", "origin", f"{commit}:refs/work/{commit}")
    lacks = [
        f"--with {path} adds no file: {_NONE}"
        for path in given
        if not _git(folder, "ls-tree", "--name-only", commit, "--", *_literal([path]))
    ]
    _tell("".join(f"work: {said}\n" for said in (*lacks, *_outside(folder, commit))))
    return commit


def _leaves(relative: str) -> bool:
    """Whether a path from a folder leads out of it."""
    return relative == ".." or relative.startswith("../")


def _commit(name: str) -> str | None:
    """A commit's full hash in the lab's own clone, where the command runs; None where the clone
    holds no such commit."""
    found = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}"],
        capture_output=True,
        text=True,
    )
    return found.stdout.strip() if found.returncode == 0 else None


def _git(folder: str, *words: str, data: bytes = b"", index: str | None = None) -> bytes:
    return subprocess.run(
        ["git", *words],
        cwd=folder,
        input=data,
        capture_output=True,
        check=True,
        env={**os.environ, **({"GIT_INDEX_FILE": index} if index else {})},
    ).stdout


def _names(listed: bytes) -> list[str]:
    return [os.fsdecode(name) for name in listed.split(b"\0") if name]


def _under(name: str, paths: Iterable[str]) -> bool:
    """Whether ``name`` is one of ``paths`` or lies in one, ``.`` the whole folder."""
    return any(each in (".", name) or name.startswith(f"{each}/") for each in paths)


def _literal(names: Iterable[str]) -> list[str]:
    return [f":(literal){name}" for name in names]


def _committed(
    folder: str, given: Sequence[str], staging: Mapping[str, Any], at: str | None = None
) -> str:
    """The commit of the lab's folder as it stands (``_Job``), staged into the index kept at
    ``STAGED``, from what Git says changed since that index recorded it. The verb's listing gives
    ``staging``: its pathspecs that leave out what a hand-over leaves out, the size over which a
    file is its pointer and the pointer's form. One command of the lab at a time stages there. With
    ``at``, a commit of the clone (``work --at``), it is that commit's tree with each of ``given``
    over it as the folder holds it, on that commit, staged in an index of its own that starts from
    the commit's tree."""
    import fcntl

    clone = _git(folder, "rev-parse", "--absolute-git-dir").decode().strip()
    kept = os.path.join(clone, STAGED)
    os.makedirs(kept, exist_ok=True)
    with open(os.path.join(kept, "lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _staged(folder, clone, given, staging, at)


def _staged(
    folder: str,
    clone: str,
    given: Sequence[str],
    staging: Mapping[str, Any],
    at: str | None,
) -> str:
    """``_committed``'s commit, staged in an index kept in the ``clone``'s Git folder and with the
    record of its large files kept there, under its lock."""
    kept = os.path.join(clone, STAGED)
    if at is None:
        index = os.path.join(kept, "index")
        if not os.path.exists(index) and os.path.exists(os.path.join(clone, "index")):
            # The clone's own index records each file Git checked out: its first command rereads
            # none.
            with open(os.path.join(clone, "index"), "rb") as source, open(index, "wb") as copy:
                copy.write(source.read())
        asked = ["git", "rev-parse", "--verify", "--quiet", "HEAD"]
        head = subprocess.run(asked, cwd=folder, capture_output=True, text=True).stdout.strip()
    else:
        index, head = os.path.join(kept, "index-at"), at
        _git(folder, "read-tree", at, index=index)
    leave_out = list(staging["leave_out"])
    # A --with path crosses with the bulk a snapshot leaves out, and with nothing else it does.
    bulk = {f":(exclude,glob)**/{name}/**": f":(glob)**/{name}/**" for name in _BULK}
    never = [spec for spec in leave_out if spec not in bulk]

    def listed(*paths: str, out: Sequence[str], ignored: bool = False) -> list[str]:
        """What changed under ``paths`` since the index recorded it, and what it does not hold, an
        ignored file only when asked, less what ``out`` leaves out; a repository of its own as one
        name ending in a slash."""
        standard = () if ignored else ("--exclude-standard",)
        words = ("ls-files", "-z", "-m", "-o", *standard, "--", *paths, *out)
        return _names(_git(folder, *words, index=index))

    def staged(*words: str, specs: Iterable[str]) -> None:
        listing = "".join(f"{spec}\0" for spec in specs).encode()
        words = (*words, "--pathspec-from-file=-", "--pathspec-file-nul")
        _git(folder, *words, data=listing, index=index)

    # The folder as it stands, but under --at, where only the --with paths are its.
    changed = listed(".", out=leave_out) if at is None else []
    # An ignored file an earlier --with sent is in the index, a large one as its pointer, so Git
    # lists it as changed once its bytes are not the index's. It leaves the index here, before
    # --with's paths are listed, which stages it again below if it is still there: named among
    # those to leave out, Git would refuse it as ignored.
    kept_ignored = set(
        _names(_git(folder, "ls-files", "-z", "-c", "-i", "--exclude-standard", index=index))
    )
    if kept_ignored and head:
        # One the lab committed itself stays: Git stages it as any file it tracks.
        kept_ignored -= set(_names(_git(folder, "ls-tree", "-r", "-z", "--name-only", head)))
    again = [name for name in changed if name in kept_ignored]
    if again:
        staged("rm", "--cached", "-f", "-q", specs=_literal(again))
        changed = [name for name in changed if name not in kept_ignored]
    named = listed(*_literal(given), out=never, ignored=True) if given else []
    # A repository of its own in the folder is one entry to Git, which takes none of its files: the
    # tool stages them itself, each time, as that repository lists them.
    nested = sorted({name[:-1] for name in (*changed, *named) if name.endswith("/")})
    inside = []

    def list_inside(each: str, *specs: str) -> None:
        names = _names(_git(os.path.join(folder, each), "ls-files", "-z", "-c", "-o", *specs))
        inside.extend(f"{each}/{name}" for name in names)

    for each in nested:
        list_inside(each, "--exclude-standard", "--", ".", *leave_out)
        if any(_under(each, [path]) for path in given):
            list_inside(each, "--", ".", *never)
    for path in given:
        # Of a path in such a repository Git says nothing from the folder, whose commit holds a
        # submodule as one entry and none of its files.
        above = next(
            (
                str(each)
                for each in PurePosixPath(path).parents[:-1]
                if os.path.lexists(os.path.join(folder, each, ".git"))
            ),
            None,
        )
        if above is not None and not _git(
            folder, "ls-files", "-s", "--", *_literal([above]), index=index
        ).startswith(b"160000 "):
            list_inside(above, "--", *_literal([os.path.relpath(path, above)]), *never)
    large = {}
    for name in dict.fromkeys((*changed, *named, *inside)):
        try:
            status = os.lstat(os.path.join(folder, name))
        except FileNotFoundError:
            continue
        if stat.S_ISREG(status.st_mode) and status.st_size > staging["over"]:
            large[name] = status

    # What Git would stage itself, but the tool stages otherwise: an ignored path it never stages,
    # and naming one, even to leave it out, Git refuses.
    shut = [
        f":(exclude,literal){name.rstrip('/')}"
        for name in changed
        if name.endswith("/") or name in large
    ]
    if at is None:
        staged("add", "-A", specs=[".", *leave_out, *shut])
    # A --with path crosses whatever Git says of it: its files as they changed, each by its name.
    forced = [name for name in named if not name.endswith("/") and name not in large]
    if forced:
        staged("add", "-A", "-f", specs=_literal(forced))
    # What an earlier command sent with --with goes only with --with: an ignored file leaves the
    # index, and one of the bulk is there as HEAD has it, if it does.
    stale = _names(_git(folder, "ls-files", "-z", "-c", "-i", "--exclude-standard", index=index))
    if stale and head:
        held = set(_names(_git(folder, "ls-tree", "-r", "-z", "--name-only", head)))
        stale = [name for name in stale if name not in held]
    if left := [bulk[spec] for spec in leave_out if spec in bulk]:
        words = (
            ("diff-index", "--cached", "--name-only", "-z", head) if head else ("ls-files", "-z")
        )
        stale += _names(_git(folder, *words, "--", *left, index=index))
    if stale := [name for name in dict.fromkeys(stale) if not _under(name, given)]:
        out = ("reset", "-q", head) if head else ("rm", "--cached", "-f", "-q")
        staged(*out, specs=_literal(stale))
    if nested:
        staged("rm", "--cached", "-f", "-r", "-q", "--ignore-unmatch", specs=_literal(nested))
    if small := "".join(f"{name}\0" for name in inside if name not in large).encode():
        words = ("update-index", "--add", "--remove", "-z", "--stdin")  # Git lists a file now gone
        _git(folder, *words, data=small, index=index)
    memory = os.path.join(kept, "large.json")
    try:
        with open(memory, encoding="utf-8") as stream:
            known = json.load(stream)
    except (OSError, ValueError):
        known = {}
    lines, now = [], {}
    for name, status in large.items():
        record = [status.st_size, status.st_mtime_ns, status.st_ino]
        if known.get(name, [])[:3] == record:
            record = known[name]
        else:
            with open(os.path.join(folder, name), "rb") as stream:
                record.append(hashlib.file_digest(stream, "sha256").hexdigest())
        now[name] = record
        text = staging["pointer"].format(sha256=record[3], size=status.st_size).encode()
        blob = _git(folder, "hash-object", "-w", "--stdin", data=text).decode().strip()
        mode = "100755" if status.st_mode & stat.S_IXUSR else "100644"
        lines.append(f"{mode} {blob}\t{name}\0")
    if lines:
        _git(
            folder, "update-index", "-z", "--index-info", data="".join(lines).encode(), index=index
        )
    with open(memory, "w", encoding="utf-8") as stream:
        json.dump({**known, **now}, stream)
    tree = _git(folder, "write-tree", index=index).decode().strip()
    parents = ("-p", head) if head else ()
    # The lab's shell names its author to Git; a shell that does not still commits.
    named = ("-c", "user.name=lab", "-c", "user.email=lab@lab")
    # Others can read the run's Git history. Keep the command and the reason out of it.
    made = _git(folder, *named, "commit-tree", tree, *parents, "-m", "Work snapshot")
    return made.decode().strip()


def _outside(folder: str, commit: str) -> list[str]:
    """What the tool says of each link of the commit whose job will lack what it leads to here: one
    that leads, from where it sits in the lab's folder, to something that is here, outside the
    folder and outside the task (``TASK``), which its job has as the room does. A link to nothing
    here is no loss, and is not named: a dead link, said at every command, would fill what the lab
    reads."""
    top, said = os.path.realpath(folder), []
    links = [
        (head.split()[2], name)
        for head, _, name in (
            entry.partition("\t") for entry in _names(_git(folder, "ls-tree", "-r", "-z", commit))
        )
        if head.startswith("120000 ")
    ]
    if not links:
        return said
    # Each link as the commit holds it, which its job checks out.
    texts = _git(
        folder, "cat-file", "--batch", data="".join(f"{blob}\n" for blob, _ in links).encode()
    )
    for _, name in links:
        header, _, texts = texts.partition(b"\n")
        size = int(header.split()[2])
        text, texts = os.fsdecode(texts[:size]), texts[size + 1 :]
        target = os.path.realpath(os.path.join(top, os.path.dirname(name), text))
        if (
            os.path.exists(target)
            and os.path.commonpath([top, target]) != top
            and os.path.commonpath([TASK, target]) != TASK
        ):
            said.append(f"{name} -> {text} leads out of your folder: in its job it leads nowhere")
    return said


# --- who asked, while a job runs


@contextlib.contextmanager
def _stoppable() -> Iterator[None]:
    """A signal that would end the process at once raises ``SystemExit`` in its place, as an
    interrupt raises ``KeyboardInterrupt``, so that what it cuts short is put back first. Python
    hears one on its main thread alone."""

    def stop(number: int, _frame: Any) -> None:
        raise SystemExit(128 + number)

    main = threading.current_thread() is threading.main_thread()
    ending = [
        number
        for number in (signal.SIGTERM, signal.SIGHUP)
        if main and signal.getsignal(number) is signal.SIG_DFL
    ]
    for number in ending:
        signal.signal(number, stop)
    try:
        yield
    finally:
        for number in ending:
            signal.signal(number, signal.SIG_DFL)


def _tell(text: str) -> None:
    """``text`` on stderr at once. One that has lost its reader, as when a harness gives up on its
    shell's command, ends who speaks."""
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except BrokenPipeError:
        _silence(sys.stderr)
        raise SystemExit(1) from None


def _silence(stream: Any) -> None:
    """Point a stream whose reader has gone at /dev/null (Python's own recipe for a closed pipe), so
    that what it still holds fails nothing as the process ends."""
    os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())


def _waiting(reply: Mapping[str, Any]) -> str:
    """The line of what waits for the lab, when anything does."""
    return f"waiting: {reply['waiting']}\n" if isinstance(reply.get("waiting"), str) else ""


def _pipe_fd(stream) -> int | None:
    """The file descriptor of ``stream`` when it is a pipe or socket whose reader's exit can be
    watched by ``poll``; None otherwise (e.g. a tty, file or in-memory test stream)."""
    try:
        fd = stream.fileno()
        mode = os.fstat(fd).st_mode
    except (AttributeError, OSError, ValueError):
        return None
    return fd if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) else None


class _Reader:
    """Line reader over a work socket that also detects caller stderr pipe closure while waiting,
    and waits no longer than it is told."""

    def __init__(self, connection) -> None:
        self._connection = connection
        self._buffer = bytearray()

    def detached(self) -> bool:
        """Whether the caller's stderr pipe has already closed."""
        stderr_fd = _pipe_fd(sys.stderr)
        if stderr_fd is None:
            return False
        watcher = select.poll()
        # macOS XNU checks PIPE_EOF on the write end of a pipe only when POLLOUT is requested.
        watcher.register(stderr_fd, select.POLLOUT)
        return any(
            events & (select.POLLERR | select.POLLHUP | select.POLLNVAL)
            for _, events in watcher.poll(0)
        )

    def _wait_readable(self, stderr_fd: int | None, until: float = math.inf) -> None:
        """Until the socket can be read: ``SystemExit(1)`` once the pipe ``stderr_fd`` closes, where
        one is watched, and ``TimeoutError`` at ``until``."""
        conn_fd = self._connection.fileno()
        if hasattr(select, "kqueue"):
            kq = select.kqueue()
            try:
                watched = [select.kevent(conn_fd, select.KQ_FILTER_READ, select.KQ_EV_ADD)]
                if stderr_fd is not None:
                    edge = select.KQ_EV_ADD | select.KQ_EV_CLEAR
                    watched.append(select.kevent(stderr_fd, select.KQ_FILTER_WRITE, edge))
                kq.control(watched, 0, 0)
                while True:
                    if stderr_fd is not None and self.detached():
                        raise SystemExit(1)
                    try:
                        events = kq.control(None, 2, _remaining(until))
                    except InterruptedError:
                        continue
                    if any(
                        ev.ident == stderr_fd
                        and (ev.flags & (select.KQ_EV_EOF | select.KQ_EV_ERROR))
                        for ev in events
                    ) or (stderr_fd is not None and self.detached()):
                        raise SystemExit(1)
                    if any(ev.ident == conn_fd for ev in events):
                        return
            finally:
                kq.close()
        watcher = select.poll()
        watcher.register(conn_fd, select.POLLIN)
        if stderr_fd is not None:
            watcher.register(stderr_fd, 0)
        while True:
            left = _remaining(until)
            ready = dict(watcher.poll(None if left is None else math.ceil(left * 1000)))
            if ready.get(stderr_fd, 0) & (select.POLLERR | select.POLLHUP | select.POLLNVAL):
                raise SystemExit(1)
            if ready.get(conn_fd):
                return

    def readline(self, *, watch_caller: bool = False, until: float = math.inf) -> bytes:
        """Next newline-terminated line from the socket, raising ``SystemExit(1)`` if
        ``watch_caller`` is true and the caller's stderr pipe closes, and ``TimeoutError`` if none
        is whole by ``until``."""
        stderr_fd = _pipe_fd(sys.stderr) if watch_caller else None
        while True:
            if stderr_fd is not None and self.detached():
                raise SystemExit(1)
            at = self._buffer.find(b"\n")
            if at >= 0:
                line = bytes(self._buffer[: at + 1])
                del self._buffer[: at + 1]
                return line
            self._wait_readable(stderr_fd, until)
            chunk = self._connection.recv(65536)
            if not chunk:
                line = bytes(self._buffer)
                self._buffer.clear()
                return line
            self._buffer.extend(chunk)


def _remaining(until: float) -> float | None:
    """The seconds a wait may take yet, a day at a time, since a poll takes no more than its own
    count holds; None where nothing ends it, and ``TimeoutError`` where ``until`` has come."""
    if until == math.inf:
        return None
    if (left := until - time.monotonic()) <= 0:
        raise TimeoutError
    return min(left, 86400.0)


def _sent(connection, folder: str, commit: str, form: str, asked: Iterable[str]) -> None:
    """The bytes of each file of the lab's folder the session asks for, by its path, as it is now,
    when they are the bytes the pointer at that path of ``commit`` names (the pointer's ``form``):
    a line of their size, then the bytes; a line of null size for a file it cannot read or whose
    bytes are others, as a folder's may be under ``work --at``."""
    for name in asked:
        try:
            with open(Path(folder) / name, "rb", opener=_unlinked) as stream:
                data = stream.read()
            named = _git(folder, "cat-file", "blob", f"{commit}:{name}")
        except (OSError, subprocess.CalledProcessError):
            named, data = b"", b""
        digest = hashlib.sha256(data).hexdigest()
        if named != form.format(sha256=digest, size=len(data)).encode():
            connection.sendall(b'{"size": null}\n')
            continue
        connection.sendall(json.dumps({"size": len(data)}).encode() + b"\n" + data)


# --- what a job printed


def _bytes(said: Mapping[str, Any], stream: str) -> bytes:
    return (said.get(stream) or "").encode(errors="replace")


def _named_streams(result: Mapping[str, Any]) -> list[str]:
    """The streams of its job a result says anything of."""
    return [each for each in STREAMS if each in result or f"{each}_file" in result]


def _printed(
    folder: str, result: Mapping[str, Any], stream: str, heard: bytes = b"", shown: int = 0
) -> str:
    """What a job's end gives of a ``stream`` of it past the ``shown`` bytes its caller has: all of
    it, or, of one longer than ``STREAM_TAIL_BYTES``, its end and the line that names the file of
    the lab's ``folder`` that now holds it whole (``_kept``). It is read from the file the
    ``result`` names it by (``STREAM_file``, a place as ``_at`` takes it), or else is what was
    ``heard`` of it and what the result says after that."""
    source: Any = io.BytesIO(heard + _bytes(result, stream))
    if (whole := _at(folder, result.get(f"{stream}_file"))) is not None:
        try:
            source = open(whole, "rb")
        except OSError as error:
            _tell(f"the whole {stream} did not come back: {error}\n")
    with source:
        size = source.seek(0, os.SEEK_END)
        start = max(shown, size - STREAM_TAIL_BYTES)
        source.seek(start)
        # A character the cut split is left out.
        text = source.read().decode(errors="ignore")
        if size <= STREAM_TAIL_BYTES:
            return text
        skipped = f"\n[{start - shown} bytes left out]\n" if 0 < shown < start else ""
        name = f"{OUTPUT}/{result['request_id']}.{stream}.log"
        try:
            _kept(folder, name, source)
            said = f"saved to {name}"
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            said = f"not saved: {error}"
    return f"{skipped}{text}\n[full {stream} ({size} bytes) {said}]\n"


def _kept(folder: str, name: str, source: Any) -> None:
    """All of ``source`` in the file ``name`` of the lab's ``folder``, beside which only the
    ``OUTPUTS_KEPT`` newest stay. Git is told first to ignore them, so that no commit of the folder,
    a work command's snapshot among them, holds one."""
    if os.path.lexists(os.path.join(folder, ".git")):
        listed = _git(folder, "rev-parse", "--git-path", "info/exclude")
        exclude = Path(folder, os.fsdecode(listed.removesuffix(b"\n")))
        exclude.parent.mkdir(exist_ok=True)
        ignored = f"/{OUTPUT.partition('/')[0]}/".encode()
        with open(exclude, "ab+") as rules:
            rules.seek(0)
            if ignored not in (held := rules.read()).splitlines():
                ended = not held or held.endswith(b"\n")
                rules.write((b"" if ended else b"\n") + ignored + b"\n")
    target = _inside(folder, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    beside = target.with_name(f".{target.name}.{uuid.uuid4().hex}")
    try:
        source.seek(0)
        with open(beside, "xb") as copy:
            shutil.copyfileobj(source, copy)
        os.replace(beside, target)
    finally:
        beside.unlink(missing_ok=True)
    with contextlib.suppress(FileNotFoundError):  # another command of the lab removed it first
        logs = sorted(target.parent.glob("*.log"), key=lambda log: log.stat().st_mtime_ns)
        for old in logs[:-OUTPUTS_KEPT]:
            old.unlink()


# --- the files a job made


def _folder(settings: Mapping[str, Any]) -> str:
    """The lab's folder, from which a job's files are named: this process's where its session's
    settings name none."""
    return (settings.get("work") or {}).get("folder") or os.getcwd()


def _at(folder: str, kept: str | None) -> str | None:
    """A place a line of a work command's call gives: a path, or one from the lab's folder."""
    return None if kept is None else os.path.join(folder, kept)


def _brought(result: Mapping[str, Any], folder: str, into: str | Path | None) -> list[str]:
    """Lay what a job ended with, each file by its name in the lab's ``folder``, or below ``into``
    in place of it. Returns the names of those that came back."""
    names = result.get(ENDED[1]) or ()
    return _laid(folder if into is None else into, _at(folder, result.get(ENDED[0])), names)


def _ended(
    caller: _Script,
    result: Mapping[str, Any],
    seconds: float | None,
    folder: str,
    into: str | Path | None = None,
) -> dict[str, Any]:
    """A work job's end, as ``caller`` hears it whether it waited for it or read it later: what
    waits for the lab first, as every reply starts, the files it ended with laid, what it printed
    shown, then its end line: its exit, its time (``seconds`` since it was asked, or its job's own
    for a result read later, where it is known), its cores, CPU and peak memory, the files that came
    back, the attempt it ended in where its job ran again, and, for a job that ended before its
    command did, the cause in words; and its reply's note, which its session says once (the run's
    last hour among them). Returns what ``work`` gives of it."""
    _tell(_waiting(result))
    back = _brought(result, folder, into)
    printed = {
        stream: _printed(folder, result, stream, caller.heard[stream], caller.shown[stream])
        for stream in STREAMS
    }
    caller.show(printed)
    usage, status = result.get("usage") or {}, result.get("returncode")
    # As its shell gives a command's: one a signal ended ends with 128 and its number.
    code = 1 if type(status) is not int else status if status >= 0 else 128 - status
    facts = [f"exit {code}", *(() if seconds is None else (f"{seconds:.0f} s",))]
    if (cores := (result.get("profile") or {}).get("cores")) is not None:
        facts.append(f"{cores} cores")
    if (cpu := usage.get("cpu_seconds")) is not None:
        facts.append(f"{cpu:.0f} CPU-seconds")
    if (peak := usage.get("step_peak_memory_gib")) is not None:
        facts.append(f"peak memory {peak:g} GiB")
    facts.append(f"{len(back)} file{'' if len(back) == 1 else 's'} back")
    if type(attempt := result.get("attempt")) is int and attempt > 1:
        facts.append(f"run again: attempt {attempt}")
    end = f"{caller.END.format(id=result['request_id'])}: {', '.join(facts)}."
    if type(status) is not int:
        # The job ended before its command did, or never ran it.
        words = result.get("cause") or result.get("error") or result.get("status")
        end += f" Its job ended before the command did: {words}."
    note = result.get("note")
    _tell(f"{end}\nnote: {note}\n" if isinstance(note, str) else f"{end}\n")
    return {
        "request_id": result["request_id"],
        "exit_code": code,
        **printed,
        "files": back,
        **{name: result[name] for name in _FACTS if name in result},
    }


def _inside(folder: str | Path, name: object) -> Path:
    """Where a file a work command's job made goes in the lab's ``folder``, by the ``name`` the
    session gives: refused, with ``ValueError``, where it would leave the folder, a name that is
    absolute, empty, or has a ``.`` or ``..`` part (``durin.session.session_program.below``'s rule,
    which this tool, of the standard library alone, does not import), or a folder of it a link out
    of the lab's folder."""
    path = PurePosixPath(str(name))
    if path.is_absolute() or not path.parts or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"{name!r} is no path below the lab's folder")
    target, top = Path(folder) / path, os.path.realpath(folder)
    if os.path.commonpath([top, os.path.realpath(target.parent)]) != top:
        raise ValueError(f"{name} leads out of the lab's folder")
    return target


def _unlinked(path: str, flags: int) -> int:
    """A file opened as it is, never through a link, and never waiting on a pipe."""
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


class _Pushed:
    """What a work command's client laid in the lab's ``folder`` from its job's pushes, and what
    each such file was before, a copy of it kept in a folder of its own (``before``), so that its
    end leaves the folder as the job ended it: a file the job made, changed, then removed, renamed
    or put back is as it was before the push laid it. A block that raises puts back every one."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        # Each file a push laid, by its name in the folder: whether it was there before, and the
        # folders laying it made.
        self.laid: dict[str, bool] = {}
        self.made: set[Path] = set()

    def __enter__(self) -> _Pushed:
        self.before = Path(tempfile.mkdtemp(prefix="work-"))
        return self

    def __exit__(self, kind: type[BaseException] | None, *_: object) -> None:
        if kind is not None:
            self.undo(())
        shutil.rmtree(self.before, ignore_errors=True)

    def lay(self, path: str | None, names: Iterable[str]) -> None:
        """Lay ``names`` from a push's copy at ``path``, keeping first what each was before."""
        taken = []
        for name in names:
            if name not in self.laid:
                try:
                    target = _inside(self.folder, name)
                    there = os.path.lexists(target)
                    if there:
                        (self.before / name).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(target, self.before / name, follow_symlinks=False)
                except (OSError, ValueError):
                    # Refused, or what it was cannot be kept: the end brings it if it changed.
                    continue
                self.laid[name] = there
                self.made.update(
                    each
                    for each in target.parents
                    if each.is_relative_to(self.folder) and not each.exists()
                )
            taken.append(name)
        _laid(str(self.folder), path, taken, said=False)

    def undo(self, back: Iterable[str]) -> None:
        """Put each file a push laid that the end does not bring back, ``back``, as it was before:
        its copy back in its place, or none where there was none, and the folders laying made
        removed while empty."""
        ended, left = set(back), []
        for name, there in self.laid.items():
            if name in ended:
                continue
            try:
                target = _inside(self.folder, name)
            except ValueError as error:
                left.append(f"{name} is as its job last pushed it: {error}\n")
                continue
            beside = target.with_name(f".{target.name}.{uuid.uuid4().hex}")
            try:
                if not there:
                    target.unlink(missing_ok=True)
                    continue
                shutil.copy2(self.before / name, beside, follow_symlinks=False)
                os.replace(beside, target)
            except OSError as error:
                beside.unlink(missing_ok=True)
                left.append(f"{name} is as its job last pushed it: {error}\n")
        for each in sorted(self.made, key=lambda folder: len(folder.parts), reverse=True):
            try:
                each.rmdir()
            except OSError:
                pass  # it holds a file
        _tell("".join(left))


def _laid(
    place: str | Path, kept: str | None, names: Iterable[str], *, said: bool = True
) -> list[str]:
    """Put each of ``names`` from ``kept`` in its place below ``place``, each a new file in place
    of what was there: a link there, to an earlier job's output say, is replaced and never written
    through. Returns those that came back; one that did not is ``said`` on stderr, or left for a
    later push. A push's copy is replaced by the next, so a file of it may be gone."""
    back = []
    for name in names:
        try:
            target = _inside(place, name)
        except ValueError as error:
            if said:
                _tell(f"{name} did not come back: {error}\n")
            continue
        beside = target.with_name(f".{target.name}.{uuid.uuid4().hex}")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(Path(str(kept)) / name, "rb") as made, open(beside, "xb") as copy:
                shutil.copyfileobj(made, copy)
                # A job's output keeps no mode: what it built, or a script, runs here as there.
                made.seek(0)
                start = made.read(4)
                if start == b"\x7fELF" or start[:2] == b"#!":
                    os.fchmod(copy.fileno(), 0o755)
            os.replace(beside, target)
            back.append(name)
        except OSError as error:
            beside.unlink(missing_ok=True)
            if said:
                _tell(f"{name} did not come back: {error}\n")
    return back
