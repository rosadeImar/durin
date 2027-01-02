"""A lab's work on its own computer: our end's hold of a session's jobs (``Jobs``) and the
computer's (``Runs``), over one kind of the session's frames, ``job``.

Our end decides a job, names it, keeps its record and reads its bytes; the computer runs it, as
the lab's own person's processes, and says how it went. A job is the cluster's: its ``argv`` runs,
from its ``source``, the job body a lab's helpers hold, which checks the commit out and runs the
command, so the command sees what it sees on our machines and the same files come back. What our
end sends a computer of it, and what comes up:

    down  {job, cores, bound, source, argv, environment, logs, large, held, trees, output, place,
           home, wall_seconds, store_puts}                                start it
          {job, links}                     the links of the large files it asked for
          {job, put_links}                 the links its large outputs go to its run's store by
          {job, fetch}                     send the file at ``fetch`` that a job left here
          {job, cancel}                                                   cancel it
          {job, taken}                     our end holds its end and every byte of it
    up    {job, lacks}                     the large files of ``held`` it holds nowhere
          {job, running}                                                  it started
          {job, log, offset, data}          what a log of it gained, as it runs and at its end
          {job, puts}                      the large outputs it would send its run's store
          {job, file, offset, data}         each output that comes home, a file in pieces
          {job, ended}                      last: its status, its outputs' sizes, those it kept

``source`` is the folder, from the session's, whose files the job's source holds at its top;
``environment`` the variables a job of its cores has on our machines, but where its sandbox puts
its folders, which the computer gives its own; ``logs`` the names of its stdout and its stderr, as
compute names a job's; ``large`` each large file of its commit by path, whose bytes the computer
finds by their SHA-256 where it holds them, with no network: its cache
(``durin.computer.host.Cache``), which holds a view's files by it, checked as they landed, else the
lab's own folder at that path, where its file there is those bytes (a pointer the run committed,
as a task's starter network, stands in the lab's folder as the pointer, its bytes the run's data);
``held`` the SHA-256s of those the run holds, which the computer asks for only where it holds them
nowhere, as the job is about to run (``lacks``), and our end answers with their links (``links``,
each ``durin.rosadelmar.links``'s ``FILE``, and ``error`` where it could not send them), which it
fetches into its cache, where every later job finds it; one whose answer does not come within
``ASK_SECONDS`` goes without, and a file held nowhere is refused, unasked. An end that sends no
``held`` is never asked. ``trees`` the tree objects of the commit's tree that its
clone lacks (``work --at`` over a commit holding what a hand-over leaves out); ``output`` the folder
of the job's output, which lands at ``place``, from the session's folder, where the lab's client
lays it from. ``bound`` is what its logs and outputs may hold together: past it, the job ends
``output_limit``. ``wall_seconds``, where it says them, else ``WORK_WALL_SECONDS`` for a job an
agent asked for, is how long it may run: past it, the job ends ``timed_out``. Once the computer has
under ``FREE_DISK_BYTES`` of disk left, a job that runs ends ``disk_limit`` and none starts. Each
piece is masked (``durin.session.mask``) and at most ``CHUNK`` bytes, so that
its frame is one of the relay's and neither end holds a file whole; a piece at offset 0 starts its
file again, whatever landed of it before.

Our end may be another by the time a job ends, its board having moved: it then sends the job again
under its name, which starts nothing the computer holds. The computer says again that it runs and
what it waits for, and sends its logs from their start, or all an ended one had sent.

An output of at most ``home`` bytes comes home at the job's end: what a commit holds itself. A
larger one, which a commit names by its pointer, stays at its place on the computer, where its lab
works, named in the job's end by the SHA-256 the computer gave it (``on_computer``), and goes up
only when our end asks for it (``fetch``), as a grade does once a pointer names it: a fetch is
answered as a job's end is, the file its one output. A job sent with no ``home`` sends every output.

Where the job says ``store_puts``, each larger output goes to its run's store as the job ends, by
no frame: the computer asks for their links, each file once by its SHA-256 with its size (``puts``),
our end answers with those of its store, ``None`` for one the store holds already (``put_links``,
and ``error`` where it could not), and the computer sends each owed one by its link (``Cache.put``)
and names in the job's end those the store has (``on_computer``). One with no entry, or that did
not go, comes home in pieces as a small one does, so that no output is lost; so does one that holds
a login (``durin.session.mask``), which only a piece masks.

The computer runs its jobs one queue for all its sessions, each in its turn as its cores fit its
logical CPUs, and keeps each under its run's ``KEEP`` until our end says ``taken``: a computer that
starts again sends each job that had ended again, whole, and says each that had not ``lost``.
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from durin import _json as json
from durin.session import mask as masks
from durin.session.clone import ENVIRONMENT
from durin.session.doors import RoomDoors
from durin.session.frames import decoded, encoded
from durin.session.isolation import (
    GROUPS,
    JOBS,
    Fence,
    fenced,
    first,
    launch_process,
    wait4_async,
)
from durin.session.isolation import (
    groups as descendant_groups,
)
from durin.session.session_program import GRADER, Grader, Network, Session, below

KIND = "job"
# The SHA-256 a computer names an output it kept by.
_SHA256 = re.compile(r"[0-9a-f]{64}")
# The most bytes of one piece, whose frame, in base64 and JSON, is then one of the relay's
# (`relay.WHOLE`).
CHUNK = 2**19
# Where a computer keeps its jobs, under its run's folder: one folder for each, by its session's
# folder's name and its own, until our end has taken it.
KEEP = ".jobs"
JOB, END = "job.json", "end.json"
# How often what a running job's logs gained goes up, and how long a stopped job is given to end.
LIVE_SECONDS = 10.0
STOP_SECONDS = 10.0
# How long a job waits for its run's links to the large files it lacks, before it goes without
# them. Our end signs them as it is asked, after holding in the run's store what the store lacks,
# so a silence this long is an end that has gone, and the job holds its turn of this computer's
# queue while it waits.
ASK_SECONDS = 600.0
# How long an agent's job runs where its frame says no other, and the disk this computer keeps free
# for its person, below which no job starts and one that runs ends.
WORK_WALL_SECONDS = 7200
FREE_DISK_BYTES = 2 * 2**30
_FULL = f"this computer has under {FREE_DISK_BYTES // 2**30} GiB of disk left, too little for a job"


def _iso(at: float) -> str:
    """A moment as compute writes it: in UTC, without saying so."""
    return datetime.fromtimestamp(at, timezone.utc).replace(tzinfo=None).isoformat()


class Jobs:
    """Our end's hold of one session's jobs on its computer: ``run`` sends one and waits until its
    computer says it ended and its bytes have landed, its logs in ``logs`` and the outputs that come
    home in ``files``, each hashed as it lands; ``fetch`` brings one a job left on the computer. A
    session that ends here first ends each job it still waits on, ``lost``. Our end's session's
    loop gives it the way down (``bind``) and each frame of a job that comes up
    (``received``)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, _Landing] = {}
        self._down: Callable[[Mapping[str, Any]], object] | None = None
        self._bound = threading.Event()
        self._closed: str | None = None

    def bind(self, down: Callable[[Mapping[str, Any]], object]) -> None:
        """How a frame goes down from any thread, once the session's loop runs."""
        self._down = down
        self._bound.set()

    def run(
        self,
        job: Mapping[str, Any],
        *,
        logs: Path,
        files: Path,
        links: Callable[[list[str]], Mapping[str, Any]] | None = None,
        puts: Callable[[dict[str, int]], Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Run ``job`` on the computer and wait for it: ``{status, outputs, on_computer, error,
        landed}``, its outputs by name with the SHA-256 this end gave each that came home as it
        landed, and the computer's of each it kept (``home``), whose sizes ``on_computer`` gives,
        and how many bytes of it landed in all. ``links`` gives the link of each large file of its
        ``held`` that its computer asks for, by its SHA-256, as it is asked; and ``puts``, for a job
        that says ``store_puts``, those by which each large output its computer names, by its
        SHA-256 with its size, goes to its run's store."""
        landing = _Landing(job, logs, files, links, puts)
        with self._lock:
            if self._closed is not None:
                return _lost(self._closed)
            self._jobs[job["job"]] = landing
        try:
            self._bound.wait()
            assert self._down is not None
            self._down({"kind": KIND, **job})
            landing.done.wait()
            assert landing.result is not None
            return landing.result
        finally:
            with self._lock:
                self._jobs.pop(job["job"], None)

    def fetch(self, place: str, files: Path, size: int) -> dict[str, Any]:
        """Have the computer send the file at ``place``, from the session's folder, that a job of
        its run left there (``home``), and wait for it to land in ``files`` under its own name: as
        ``run`` returns, the SHA-256 this end gave it as it landed its one output."""
        name = f"fetch-{os.urandom(6).hex()}"
        return self.run(
            {"job": name, "fetch": place, "bound": size, "logs": []}, logs=files, files=files
        )

    def cancel(self, name: str, why: str) -> None:
        """Ask the computer to end the job ``name``, which still says how it ended."""
        with self._lock:
            waiting = name in self._jobs and self._down is not None
        if waiting:
            assert self._down is not None
            self._down({"kind": KIND, "job": name, "cancel": why})

    def received(self, frame: Mapping[str, Any]) -> list[dict[str, Any]]:
        """A frame of a job from the computer, acted on; what goes down in answer: ``taken`` once a
        job has ended, even one this end waits on no more (a computer that started again sends it
        again); and ``links`` to what it ``lacks``, each of them its job said its run holds and no
        other, and ``put_links`` to what it ``puts``, none larger than the job's bound, from a
        thread of its own, so that the session's loop waits on no store; an ask with none of them
        at once, since a job waits for its answer."""
        name = frame["job"]
        with self._lock:
            landing = self._jobs.get(name)
        if "lacks" in frame:
            held = frozenset() if landing is None else landing.held
            asked = sorted({sha for sha in frame["lacks"] if isinstance(sha, str) and sha in held})
            return self._linked(name, "links", asked, landing and landing.links)
        if "puts" in frame:
            bound = 0 if landing is None else landing.bound
            puts = {
                sha: size
                for sha, size in frame["puts"].items()
                if _SHA256.fullmatch(sha) and isinstance(size, int) and 0 <= size <= bound
            }
            return self._linked(name, "put_links", puts, landing and landing.puts)
        if "ended" in frame:
            if landing is not None:
                landing.end(frame["ended"])
            return [{"kind": KIND, "job": name, "taken": True}]
        if landing is not None:
            if "running" in frame:
                landing.running = time.time()
            elif "log" in frame or "file" in frame:
                landing.write(frame)
        return []

    def _linked(
        self, name: str, said: str, asked: Any, give: Callable[[Any], Mapping[str, Any]] | None
    ) -> list[dict[str, Any]]:
        """The links of the files ``asked`` for, as ``said`` names them: none at once where none is
        asked for or nothing gives them, else sent down from a thread of its own, those ``give``
        gives, and why where it could not, so that the job says why it goes without them."""
        answer: dict[str, Any] = {"kind": KIND, "job": name, said: {}}
        if not asked or give is None:
            return [answer]

        def down() -> None:
            try:
                answer[said] = dict(give(asked))
            except Exception as error:  # noqa: BLE001 - why is the job's, which says it
                answer["error"] = f"{type(error).__name__}: {error}"
            assert self._down is not None
            self._down(answer)

        threading.Thread(target=down, daemon=True).start()
        return []

    def reading(self, name: str) -> dict[str, Any] | None:
        """Where a job this end waits on stands, ``{where, since}``: queued, running, or copying its
        outputs home; None for one it waits on no more."""
        with self._lock:
            landing = self._jobs.get(name)
        if landing is None:
            return None
        if landing.copying is not None:
            return {"where": "copying", "since": landing.copying}
        if landing.running is not None:
            return {"where": "running", "since": landing.running}
        return {"where": "queued", "since": landing.asked}

    def logged(self, name: str) -> int | None:
        """How many bytes of a waiting job's logs have landed, None for one this end waits on no
        more: what changes as they grow."""
        with self._lock:
            landing = self._jobs.get(name)
        return None if landing is None else landing.logged

    def close(self, why: str) -> None:
        """The session has ended here: each job still waited on ends ``lost``, with ``why``."""
        with self._lock:
            self._closed = why
            waiting = list(self._jobs.values())
        for landing in waiting:
            landing.lose(why)


def _lost(why: str) -> dict[str, Any]:
    return {
        "status": {"state": "lost"},
        "outputs": {},
        "on_computer": {},
        "error": why,
        "landed": 0,
    }


class _Landing:
    """What of one job has landed at our end: each log and output by its size, and each output's
    hash as it lands."""

    def __init__(
        self,
        job: Mapping[str, Any],
        logs: Path,
        files: Path,
        links: Callable[[list[str]], Mapping[str, Any]] | None,
        puts: Callable[[dict[str, int]], Mapping[str, Any]] | None,
    ) -> None:
        self.bound, self.logs, self.files = job["bound"], logs, files
        # The large files its run holds, by SHA-256, which this end links once its computer asks.
        self.held = frozenset(job.get("held") or ()) if links is not None else frozenset()
        self.links, self.puts = links, puts
        self.named = tuple(job["logs"])
        self.asked, self.running, self.copying = time.time(), None, None
        self.sizes: dict[tuple[str, str], int] = {}
        self.hashes: dict[str, Any] = {}
        # Why what came of each file cannot be kept, a piece that does not go on from what landed,
        # until it starts again; and whether the job passed its bound.
        self.broken: dict[tuple[str, str] | None, str] = {}
        self.over = False
        self.result: dict[str, Any] | None = None
        self.done = threading.Event()

    @property
    def logged(self) -> int:
        return sum(size for (kind, _), size in self.sizes.items() if kind == "log")

    def write(self, frame: Mapping[str, Any]) -> None:
        if self.over:
            return
        try:
            if "log" in frame:
                if frame["log"] not in self.named:
                    raise ValueError(f"{frame['log']!r} is no log of a job")
                key, path = ("log", frame["log"]), self.logs / frame["log"]
            else:
                name = below(frame["file"])
                key, path = ("file", name), self.files / name
                self.copying = self.copying or time.time()
            offset, data = frame["offset"], decoded(frame["data"])
        except (KeyError, ValueError) as error:
            self.broken[None] = str(error)
            return
        if offset == 0:
            self.broken.pop(key, None)
        elif offset != self.sizes.get(key):
            at = self.sizes.get(key, 0)
            self.broken.setdefault(key, f"{key[1]} goes on at {offset}, not at {at}")
        if key in self.broken:
            return
        others = sum(size for each, size in self.sizes.items() if each != key)
        if others + offset + len(data) > self.bound:
            self.over = True
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb" if offset == 0 else "ab") as stream:
            stream.write(data)
        if key[0] == "file":
            if offset == 0:
                self.hashes[key[1]] = hashlib.sha256()
            self.hashes[key[1]].update(data)
        self.sizes[key] = offset + len(data)

    def end(self, ended: Mapping[str, Any]) -> None:
        status = dict(ended.get("status") or {})
        outputs: Mapping[str, int] = ended.get("outputs") or {}
        # Each output the computer kept, by the SHA-256 it gave it.
        there: Mapping[str, str] = ended.get("on_computer") or {}
        error = ended.get("error")
        landed = {name: size for (kind, name), size in self.sizes.items() if kind == "file"}
        if self.over or status.get("state") == "output_limit":
            # Past its bound nothing of its outputs is kept: its logs to the bound are.
            status["state"] = "output_limit"
            shutil.rmtree(self.files, ignore_errors=True)
            self.files.mkdir(parents=True, exist_ok=True)
            digests, there = {}, {}
        elif (
            self.broken
            or any(landed.get(n) != s for n, s in outputs.items() if n not in there)
            or any(n not in outputs or not _SHA256.fullmatch(str(d)) for n, d in there.items())
        ):
            status["state"] = "failed"
            error = next(iter(self.broken.values()), "its outputs did not land whole")
            digests, there = {}, {}
        else:
            digests = {
                name: there.get(name) or self.hashes[name].hexdigest() for name in sorted(outputs)
            }
        self.result = {
            "status": status,
            "outputs": digests,
            "on_computer": {name: outputs[name] for name in sorted(there)},
            "error": error,
            "landed": sum(self.sizes.values()),
        }
        self.done.set()

    def lose(self, why: str) -> None:
        if not self.done.is_set():
            self.result = _lost(why)
            self.done.set()


class _Queue:
    """This computer's one queue: a job starts in its turn once its cores fit the computer's
    logical CPUs beside those its jobs hold; one that asks more than it has runs alone."""

    def __init__(self) -> None:
        self.total = os.cpu_count() or 1
        self.held = 0
        self.turns: collections.deque[object] = collections.deque()
        self.changed = asyncio.Condition()

    async def take(self, cores: int) -> int:
        cores = max(1, min(cores, self.total))
        turn = object()
        async with self.changed:
            self.turns.append(turn)
            try:
                await self.changed.wait_for(
                    lambda: self.turns[0] is turn and self.held + cores <= self.total
                )
            finally:
                self.turns.remove(turn)
                self.changed.notify_all()
            self.held += cores
        return cores

    async def give(self, cores: int) -> None:
        async with self.changed:
            self.held -= cores
            self.changed.notify_all()


# One queue for each loop that serves sessions: a host's process has one.
_QUEUES: dict[asyncio.AbstractEventLoop, _Queue] = {}
# How many jobs this computer holds, queued, running or going up: a host holds its update for them.
_HELD = 0


def busy() -> bool:
    """Whether this computer holds a job, which its update waits for as for a turn."""
    return _HELD > 0


def _queue() -> _Queue:
    loop = asyncio.get_running_loop()
    if loop not in _QUEUES:
        _QUEUES[loop] = _Queue()
    return _QUEUES[loop]


class Cache(Protocol):
    """What this computer keeps of its runs' files, each once by its SHA-256
    (``durin.computer.host.Cache``)."""

    root: Path

    def path(self, sha: str) -> Path:
        """Where the file of ``sha`` is kept, if it is."""
        ...

    def fetch(self, wanted: Mapping[str, Mapping[str, Any]]) -> None:
        """Each of ``wanted``, ``{SHA: {"file"}}``, fetched by its link and kept."""
        ...

    def put(self, wanted: Mapping[str, Mapping[str, Any]], sources: Mapping[str, Path]) -> None:
        """Each of ``wanted``, ``{SHA: {"file"}}``, kept from its path in ``sources`` and sent by
        its link."""
        ...

    def hold_file(self, sha: str) -> None:
        """The file of ``sha`` held for its run, which uses it."""
        ...


class Runs:
    """A session's jobs on this computer: each it is sent, run in its turn of the computer's queue,
    its large files' bytes found by their SHA-256 where this computer holds them, its ``cache``
    among them, and each file a job left here that our end asks for, sent (``handle``); those it
    kept when its computer last stopped, sent again (``resume``); and, as the session ends, each it
    holds ended and sent (``close``). Each runs within the fence its lab's turns run in, which
    ``fence()`` gives as it starts, where it gives one (``isolation``), since it runs what its lab
    wrote, and reaches of the network what ``doors`` opens. A grader has no clone or lab fence. Its
    trusted driver starts separate fenced rooms for the task and the program."""

    def __init__(
        self,
        session: Session | Grader,
        root: Path,
        send: Callable[[Mapping[str, Any]], Awaitable[None]],
        mask: masks.Mask,
        cache: Cache | None = None,
        fence: Callable[[], Fence | None] | None = None,
        doors: RoomDoors = RoomDoors(Network(())),
    ) -> None:
        self.directory, self.send, self.mask, self.fence = session.directory, send, mask, fence
        self.doors = doors
        # This computer's cache, which keeps each file once by its SHA-256, checked as it landed:
        # where a large file's bytes are when its lab's folder holds only their pointer, and where
        # one its run sends by its link is kept. A computer given none finds them in its lab's
        # folder alone, and asks for none.
        self.cache = cache
        self.environment = {"PATH": os.environ.get("PATH", os.defpath)}
        if isinstance(session, Grader):
            self.root = session.directory.resolve()
            self.keep = self.root / KEEP
            self.clone = None
            # Never load task packages (including executable .pth files) in the trusted
            # driver. Only the rooms it launches use the task interpreter.
            self.python = sys.executable
            self.environment.update(session.environment)
            self.environment["RESEARCH_ROOM_PYTHON"] = (
                str(session.python[0] / "python") if session.python else sys.executable
            )
            self.environment["PATH"] = os.pathsep.join(
                (
                    *map(str, session.python or (Path(sys.executable).parent,)),
                    *session.path,
                    os.defpath,
                )
            )
        else:
            self.root = root.resolve()
            self.keep = root / KEEP / session.directory.name
            self.clone = (session.directory / "lab").resolve()
            self.python = (
                str(session.lab.python[0] / "python") if session.lab.python else sys.executable
            )
        self.tasks: dict[str, asyncio.Task[None]] = {}
        # Why each job asked to end does, each running one's process group, and, of each that has
        # started and has not gone up, how far each of its logs has.
        self.stopping: dict[str, str] = {}
        self.groups: dict[str, int] = {}
        self.sent: dict[str, dict[str, int]] = {}
        # What each job waits for of our end, its ask and what answers it: as it is about to run,
        # the links of what it lacks, and as it ends, those its large outputs go to its run's store
        # by.
        self.asking: dict[str, tuple[Mapping[str, Any], asyncio.Future[Mapping[str, Any]]]] = {}

    async def handle(self, frame: Mapping[str, Any]) -> None:
        name = below(frame["job"])
        if "cancel" in frame:
            self._stop(name, "cancelled")
        elif "links" in frame or "put_links" in frame:
            self._answered(name, frame)
        elif frame.get("taken"):
            await asyncio.to_thread(shutil.rmtree, self.keep / name, True)
        elif (ended := _read(self.keep / name / END)) is not None:
            if (going := self.tasks.get(name)) is not None:
                going.cancel()
                await asyncio.wait([going])
            self._ends(name, ended)
        elif name in self.sent:
            self.sent[name] = {}
            await self.send({"kind": KIND, "job": name, "running": True})
            if name in self.asking:
                await self.send(self.asking[name][0])
        elif name not in self.tasks and not (self.keep / name).exists():
            if "fetch" not in frame:
                self._within(frame)
            self.tasks[name] = asyncio.ensure_future(self._job(frame))

    def _within(self, frame: Mapping[str, Any]) -> None:
        """A job's names, refused, with ``ValueError``, where one leaves what it is joined to: its
        logs and output below its folder (``below``), and its source and place, from the session's
        folder, in the run's."""
        for name in (frame["output"], *frame["logs"]):
            below(name)
        for name in (frame["source"], frame["place"]):
            if not self._allowed((self.directory / name).resolve()):
                raise ValueError(f"{name!r} is no folder of this run")

    def _allowed(self, path: Path) -> bool:
        if not path.is_relative_to(self.root):
            return False
        if self.clone is None:
            return True
        return (
            path != self.root
            and not path.is_relative_to(self.root / GRADER)
            and (self.cache is None or not path.is_relative_to(self.cache.root.resolve()))
        )

    async def resume(self) -> None:
        """After this computer started again: each job it kept goes up again as it first went, a
        fetch among them, one that had not ended as ``lost``, its process group ended first where
        it outlived its host."""
        for kept in sorted(self.keep.glob(f"*/{JOB}")) if self.keep.is_dir() else ():
            folder, name = kept.parent, kept.parent.name
            ended = _read(folder / END)
            if ended is None:
                job = _read(kept) or {}
                if job.get("group") is not None:
                    _signal(job["group"], signal.SIGKILL)
                ended = {
                    "status": {"state": "lost"},
                    "outputs": {},
                    "logs": job["logs"],
                    "place": job["place"],
                    "error": "its computer's durin started again while it ran",
                }
                _write(folder / END, ended)
            self._ends(name, ended)

    def _ends(self, name: str, ended: Mapping[str, Any]) -> None:
        """A kept job's end goes up, all of it from its start."""
        self.sent.pop(name, None)
        self.tasks[name] = asyncio.ensure_future(
            self._held(self._up(name, self.keep / name, ended))
        )

    def _answered(self, name: str, answer: Mapping[str, Any]) -> None:
        _, waiting = self.asking.get(name, (None, None))
        if waiting is not None and not waiting.done():
            waiting.set_result(answer)

    async def close(self) -> None:
        """The session ends: each job it holds is ended, and its end goes up."""
        for name in list(self.tasks):
            self._stop(name, "cancelled")
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)

    def abandon(self) -> None:
        """The session ended here by a failure: each job's process group ends, and nothing goes."""
        for name in list(self.groups):
            for each in descendant_groups(self.groups[name]):
                _signal(each, signal.SIGKILL)
        for task in self.tasks.values():
            task.cancel()

    def _stop(self, name: str, why: str) -> None:
        self.stopping.setdefault(name, why)
        self._answered(name, {})
        group = self.groups.get(name)
        if group is None:
            return
        held = descendant_groups(group)
        for each in held:
            _signal(each, signal.SIGTERM)

        def finish() -> None:
            for each in held | descendant_groups(group):
                _signal(each, signal.SIGKILL)

        asyncio.get_running_loop().call_later(STOP_SECONDS, finish)

    async def _held(self, work: Awaitable[None]) -> None:
        global _HELD
        _HELD += 1
        try:
            await work
        finally:
            _HELD -= 1

    def _job(self, frame: Mapping[str, Any]) -> Awaitable[None]:
        return self._held(self._fetch(frame) if "fetch" in frame else self._run(frame))

    async def _fetch(self, frame: Mapping[str, Any]) -> None:
        """The file at ``fetch``, from the session's folder, that a job of the run left on this
        computer (``home``), sent as a job's output goes, from its place, and kept as an ended job
        is until our end has taken it; or, where no file of the run is there, an end saying so."""
        name, asked = frame["job"], str(frame["fetch"])
        folder = self.keep / name
        folder.mkdir(parents=True)
        _write(folder / JOB, {"fetch": asked, "logs": [], "place": ""})
        path = (self.directory / asked).resolve()
        if self._allowed(path) and path.is_file():
            ended = {
                "status": {"state": "succeeded"},
                "outputs": {path.name: path.stat().st_size},
                "logs": [],
                "place": os.path.relpath(path.parent, self.directory),
            }
        else:
            ended = {
                "status": {"state": "failed"},
                "outputs": {},
                "logs": [],
                "place": "",
                "error": f"{asked} is no file of this run on its computer",
            }
        _write(folder / END, ended)
        await self._up(name, folder, ended)

    async def _run(self, frame: Mapping[str, Any]) -> None:
        name = frame["job"]
        folder = self.keep / name
        folder.mkdir(parents=True)
        asked = time.time()
        _write(
            folder / JOB,
            {
                "asked": asked,
                "cores": frame["cores"],
                "logs": frame["logs"],
                "place": frame["place"],
                "store_puts": bool(frame.get("store_puts")),
            },
        )
        status: dict[str, Any] = {"submitted_at": _iso(asked), "allocated_cpus": frame["cores"]}
        error = None
        queue = _queue()
        held = await queue.take(frame["cores"])
        try:
            if name in self.stopping:
                status["state"] = self.stopping[name]
            else:
                started = time.time()
                self.sent[name] = {}
                await self.send({"kind": KIND, "job": name, "running": started})
                status |= {"started_at": _iso(started), "queue_wait_seconds": started - asked}
                ran, error = await self._ran(frame, folder, started)
                status |= ran
        except Exception as exc:  # noqa: BLE001 - how it failed is its end, which goes up
            status["state"], error = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            await queue.give(held)
        ended = await asyncio.to_thread(self._ended, frame, folder, status, error)
        await self._up(name, folder, ended)

    async def _ran(
        self, frame: Mapping[str, Any], folder: Path, started: float
    ) -> tuple[dict[str, Any], str | None]:
        """Prepare its source, run it to its end, its logs going up as they grow, and say how it
        ended: its status words and facts, and why it could not run, where it could not."""
        name = frame["job"]
        refused = await asyncio.to_thread(self._prepared, frame, folder)
        if refused is None:
            refused = await self._large(frame, folder)
        if name in self.stopping:
            return {"state": self.stopping[name], "finished_at": _iso(time.time())}, None
        if refused is not None:
            return {"state": "failed", "finished_at": _iso(time.time())}, refused
        fence = await asyncio.to_thread(self._room, folder, frame["logs"])
        async with self.doors.opened(fence, self.directory) as (fence, reached):
            process = await asyncio.to_thread(self._started, frame, folder, fence, reached)
            self.groups[name] = process.pid
            _write(folder / JOB, {**(_read(folder / JOB) or {}), "group": process.pid})
            if name in self.stopping:
                self._stop(name, self.stopping[name])
            live = asyncio.ensure_future(self._live(frame, folder))
            JOBS[process.pid] = self.clone is not None
            GROUPS[process.pid] = self.directory
            try:
                _, waited, usage = await wait4_async(process.pid)
            finally:
                GROUPS.pop(process.pid, None)
                JOBS.pop(process.pid, None)
                live.cancel()
                self.groups.pop(name, None)
            process.returncode = code = os.waitstatus_to_exitcode(waited)
            for each in descendant_groups(process.pid):
                _signal(each, signal.SIGKILL)
        finished = time.time()
        peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
        state = self.stopping.get(name) or ("succeeded" if code == 0 else "failed")
        why = {
            "timed_out": f"it ran longer than the {self._wall(frame):.0f} seconds a job has here",
            "disk_limit": _FULL,
        }
        return {
            "state": state,
            "returncode": code,
            "finished_at": _iso(finished),
            "cpu_seconds": usage.ru_utime + usage.ru_stime,
            "peak_memory_bytes": peak,
            "allocated_seconds": finished - started,
            "core_seconds": 0,
            "collector": "rusage",
            "charge_basis": "computer",
            "attempt": 1,
            "attempts": 1,
            "restarts": 0,
        }, why.get(state)

    async def _live(self, frame: Mapping[str, Any], folder: Path) -> None:
        """Every ``LIVE_SECONDS`` while it runs, what its logs gained goes up; a job whose logs and
        output pass its bound is ended, as is one past its time, or that fills the disk."""
        name, began = frame["job"], time.monotonic()
        while True:
            await asyncio.sleep(LIVE_SECONDS)
            # Afresh each time: our end, once it is another, has none of it.
            sent = self.sent[name]
            for log in frame["logs"]:
                sent[log] = await self._piece(name, folder / log, "log", log, sent.get(log, 0))
            size = await asyncio.to_thread(_size, folder, frame["logs"])
            if size > frame["bound"]:
                self._stop(name, "output_limit")
            if time.monotonic() - began > self._wall(frame):
                self._stop(name, "timed_out")
            if await asyncio.to_thread(_full, folder):
                self._stop(name, "disk_limit")

    def _wall(self, frame: Mapping[str, Any]) -> float:
        """How many seconds a job may run: a grade its run says nothing of is its run's to end."""
        if (said := frame.get("wall_seconds")) is not None:
            return said
        return math.inf if self.clone is None else WORK_WALL_SECONDS

    def _prepared(self, frame: Mapping[str, Any], folder: Path) -> str | None:
        """Its source, as a job's on our machines holds it, but its large files (``_large``): the
        files of its ``source`` folder at its top and the objects of the lab's clone with the trees
        it lacks; None, or why it cannot run."""
        if _full(folder):
            return _FULL
        source = folder / "source"
        shutil.rmtree(source, ignore_errors=True)
        source.mkdir()
        for entry in sorted((self.directory / frame["source"]).iterdir()):
            if entry.is_file():
                (source / entry.name).symlink_to(entry.resolve())
        for each in ("tmp", "output"):
            (folder / each).mkdir(exist_ok=True)
        for log in frame["logs"]:  # a room holds what is there as it is made
            (folder / log).touch()
        if self.clone is None:
            return None
        objects = source / "git" / "objects"
        (objects / "info").mkdir(parents=True)
        clone = self.clone / ".git" / "objects"
        (objects / "info" / "alternates").write_text(f"{clone}\n", encoding="utf-8")
        if not frame.get("trees"):
            return None
        room = self.fence() if self.fence else None
        if room:
            room = replace(room, writable=(*room.writable, objects))
        git = ["git", "-C", "/", "--git-dir", str(self.clone / ".git"), "hash-object", "-t", "tree"]
        for tree in frame["trees"]:
            made = subprocess.run(
                fenced([*git, "-w", "--stdin"], room),
                input=decoded(tree["data"]),
                env={**ENVIRONMENT, "GIT_OBJECT_DIRECTORY": str(objects)},
                capture_output=True,
                check=True,
            )
            if made.stdout.decode().strip() != tree["id"]:
                return f"the tree {tree['id']} its run sent is not what its id names"
        return None

    async def _large(self, frame: Mapping[str, Any], folder: Path) -> str | None:
        """Each large file's bytes in its source, by SHA-256 (``large/SHA``), from where this
        computer holds them (``_found``); and, of those it holds nowhere, each its job says its run
        holds (``held``), from its cache once our end has sent it by its link, asked for only now,
        as the job is about to run, since a link lasts a short while (``lacks``), and waited for
        no longer than ``ASK_SECONDS``. None, or why it cannot run."""
        name, large = frame["job"], dict(frame.get("large") or {})
        found = await asyncio.to_thread(self._found, large)
        held = set(frame.get("held") or ())
        # A computer with no cache has nowhere to keep what its run would send, and asks for none.
        lacking = () if self.cache is None else {s for s in large.values() if s not in found}
        asked = sorted(sha for sha in lacking if sha in held)
        # Why what was asked for did not come, where it did not.
        failed = None
        if asked and name not in self.stopping:
            assert self.cache is not None
            linked, failed = await self._links(name, "lacks", asked, "links")
            try:
                await asyncio.to_thread(
                    self.cache.fetch, {sha: {"file": linked[sha]} for sha in asked if sha in linked}
                )
            except (OSError, ValueError, KeyError, TypeError) as error:
                # What did not arrive whole, and what was no link at all.
                failed = f"{type(error).__name__}: {error}"
            for sha in asked:
                if self.cache.path(sha).is_file():
                    found[sha] = self.cache.path(sha)
        into = folder / "source" / "large"
        into.mkdir()
        for path, sha in sorted(large.items()):
            kept = found.get(sha)
            if kept is None and sha in asked:
                return (
                    f"its run holds the bytes (sha256:{sha}) its commit names at {path}, but they "
                    f"did not come here ({failed or 'its run sent none'}): run the command again"
                )
            if kept is None:
                # Its run holds none of it where its frame names what the run holds and not this.
                nowhere = "on this computer" + (
                    " or in its run" if "held" in frame and sha not in held else ""
                )
                return (
                    f"your folder's {path} is not the bytes (sha256:{sha}) its commit names, and "
                    f"they are nowhere else {nowhere}: if you changed {path} after the commit was "
                    "made, run the command again; else a job that makes it again gives you its "
                    "bytes"
                )
            if not (into / sha).exists():
                try:
                    os.link(kept, into / sha)
                except OSError:
                    shutil.copyfile(kept, into / sha)
        return None

    async def _links(
        self, name: str, ask: str, asked: Any, said: str
    ) -> tuple[Mapping[str, Any], str | None]:
        """The links our end answers the job ``name``'s ``ask`` with, as ``said`` names them, by
        SHA-256; and why some do not come, where it says why or does not answer."""
        asks = {"kind": KIND, "job": name, ask: asked}
        waiting = asyncio.get_running_loop().create_future()
        self.asking[name] = asks, waiting
        try:
            await self.send(asks)
            answer = await asyncio.wait_for(waiting, ASK_SECONDS)
        except TimeoutError:
            # An end that has gone, or whose store does not answer: a job about to run holds its
            # turn of this computer's queue while it waits, so it waits no longer.
            answer = {"error": "its run did not answer"}
        finally:
            del self.asking[name]
        linked = answer.get(said)
        return linked if isinstance(linked, Mapping) else {}, answer.get("error")

    def _found(self, large: Mapping[str, str]) -> dict[str, Path]:
        """Where this computer holds the bytes of each of ``large``, by its SHA-256, with no
        network: its cache, whose files were checked as they landed, else its lab's folder at its
        path, where the file there is those bytes."""
        found: dict[str, Path] = {}
        for name, sha in sorted(large.items()):
            if sha in found:
                continue
            kept = None if self.cache is None else self.cache.path(sha)
            if kept is not None and kept.is_file():
                self.cache.hold_file(sha)
                found[sha] = kept
            elif (
                self.clone is not None
                and (path := self.clone / below(name)).is_file()
                and not path.is_symlink()
                and self._allowed(path.resolve())
            ):
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() == sha:
                        found[sha] = path
        return found

    def _room(self, folder: Path, logs: Sequence[str]) -> Fence | None:
        """The fence of the job in ``folder``, its lab's with what is the job's alone."""
        fence = None if self.fence is None else self.fence()
        if fence is None:
            return None
        # A turn never needs the job spool. Each job sees its own inputs and helper,
        # and writes only its own scratch and output beside the agent's folders.
        source = folder / "source"
        helpers = (path.resolve() for path in source.iterdir() if path.is_symlink())
        return replace(
            fence,
            readable=(*fence.readable, source, *filter(self._allowed, helpers)),
            # Its logs too: on a Mac a program asks what its own output is, by its path.
            writable=(*fence.writable, *(folder / name for name in ("tmp", "output", *logs))),
        )

    def _started(
        self,
        frame: Mapping[str, Any],
        folder: Path,
        fence: Fence | None,
        reached: Mapping[str, str],
    ) -> subprocess.Popen[bytes]:
        """Its process, in a group of its own: its ``argv``'s program from its source, by the
        interpreter its lab's shell runs, which the job body puts first on its command's PATH, so
        that the command's ``python`` is its shell's, with its task's libraries; with its
        ``environment``, the variables that say how the network is ``reached``, and this computer's
        folders where a sandbox puts its own; the lab's own
        inputs are where its command's variables name them; within ``fence``. On Linux it and
        all it starts are killed first as memory runs out (``isolation.first``), before its lab."""
        environment = {
            **frame["environment"],
            **self.environment,
            **reached,
            "HOME": str(folder / "tmp"),
            "TMPDIR": str(folder / "tmp"),
            "COMPUTE_OUTPUT": str(folder / "output"),
            "COMPUTE_PLACE": "computer",
        }
        program, *words = frame["argv"]
        source = folder / "source"
        stdout, stderr = frame["logs"]
        with (folder / stdout).open("wb") as out, (folder / stderr).open("wb") as err:
            process = launch_process(
                fenced(
                    [self.python, "-I", str(source / program), *words],
                    fence,
                ),
                cwd=source,
                environment=environment,
                stdout=out,
                stderr=err,
                tied=True,
            ).process
            process.stdin.close()
        first(process.pid)
        return process

    def _ended(
        self,
        frame: Mapping[str, Any],
        folder: Path,
        status: Mapping[str, Any],
        error: str | None,
    ) -> dict[str, Any]:
        """How it ended, kept before it goes up: its output moved to its ``place``, where the
        lab's client lays it from, each file by its size, each over ``home`` by its SHA-256 too,
        and its scratch gone. Its logs and outputs past its ``bound`` end it ``output_limit``,
        though it ran to its end."""
        place = self.directory / frame["place"]
        made = folder / "output" / frame["output"]
        if made.is_dir() and not place.exists():
            place.parent.mkdir(parents=True, exist_ok=True)
            made.rename(place)
        outputs = (
            {
                path.relative_to(place).as_posix(): path.stat().st_size
                for path in sorted(place.rglob("*"))
                if path.is_file() and not path.is_symlink()
            }
            if place.is_dir()
            else {}
        )
        for each in ("source", "tmp", "output"):
            shutil.rmtree(folder / each, ignore_errors=True)
        status = dict(status)
        if _size(folder, frame["logs"]) + sum(outputs.values()) > frame["bound"]:
            status["state"] = "output_limit"
        if status.get("state") == "output_limit":
            outputs = {}
        there = {}
        if (home := frame.get("home")) is not None:
            for name, size in outputs.items():
                if size > home:
                    with (place / name).open("rb") as stream:
                        there[name] = hashlib.file_digest(stream, "sha256").hexdigest()
        ended = {
            "status": status,
            "outputs": outputs,
            **({"on_computer": there} if there else {}),
            "logs": frame["logs"],
            "place": frame["place"],
            **({"error": error} if error else {}),
        }
        _write(folder / END, ended)
        return ended

    async def _up(self, name: str, folder: Path, ended: Mapping[str, Any]) -> None:
        """Its logs from where they last went up (from their start after a restart), its
        outputs but those it keeps, which go to its run's store where the job says so, then how it
        ended."""
        sent = self.sent.pop(name, {})
        for log in ended["logs"]:
            await self._piece(name, folder / log, "log", log, sent.get(log, 0), final=True)
        place = self.directory / str(ended.get("place", ""))
        kept = ended.get("on_computer") or {}
        if kept and self.cache is not None and (_read(folder / JOB) or {}).get("store_puts"):
            ended = await self._stored(name, folder, place, ended)
            kept = ended["on_computer"]
        for output in ended.get("outputs") or {}:
            if output not in kept:
                await self._piece(name, place / output, "file", output, 0, final=True, empty=True)
        await self.send({"kind": KIND, "job": name, "ended": dict(ended)})

    async def _stored(
        self, name: str, folder: Path, place: Path, ended: Mapping[str, Any]
    ) -> dict[str, Any]:
        """``ended``, kept so, with each output its computer keeps in its run's store too, and none
        that is not there, which then comes home as a small one does."""
        assert self.cache is not None
        kept, sizes, sources = ended["on_computer"], {}, {}
        for output, sha in kept.items():
            if sha not in sources and not await asyncio.to_thread(self._login, name, place, output):
                sizes[sha], sources[sha] = ended["outputs"][output], place / output
        stored = set()
        linked, failed = await self._links(name, "puts", sizes, "put_links") if sizes else ({}, "")
        for sha in sources:
            if sha in linked and linked[sha] is None:
                stored.add(sha)
                continue
            try:
                await asyncio.to_thread(self.cache.put, {sha: {"file": linked[sha]}}, sources)
                stored.add(sha)
            except (OSError, ValueError, KeyError, TypeError) as error:
                why = f"{type(error).__name__}: {error}" if sha in linked else failed or "no link"
                said = f"durin job {name}: {sha} comes home in pieces: {why}"
                print(said, file=sys.stderr, flush=True)
        there = {output: sha for output, sha in kept.items() if sha in stored}
        ended = {**ended, "on_computer": there}
        _write(folder / END, ended)
        return ended

    def _login(self, name: str, place: Path, output: str) -> bool:
        """Whether an output holds a login, which no store of its run's takes; one that has gone
        holds none."""
        try:
            with (place / output).open("rb") as stream:
                chunks = iter(lambda: stream.read(CHUNK), b"")
                return self.mask.holds(chunks, f"file {output} of job {name}")
        except FileNotFoundError:
            return False

    async def _piece(
        self,
        name: str,
        path: Path,
        kind: str,
        said: str,
        offset: int,
        *,
        final: bool = False,
        empty: bool = False,
    ) -> int:
        """What ``path`` holds from ``offset`` up, in pieces of at most ``CHUNK``, each masked: but,
        unless it is ``final``, its trailing run of a token's characters, held for the next; an
        ``empty`` file as one piece of nothing. Returns how far it went."""
        try:
            stream = path.open("rb")
        except FileNotFoundError:
            return offset
        with stream:
            first = True
            while True:
                stream.seek(offset)
                block = await asyncio.to_thread(stream.read, CHUNK)
                last = len(block) < CHUNK
                # A token's run is at most `mask.TOKEN_MOST`, far less than a piece, so a full
                # piece always goes on.
                cut = len(block) if final and last else len(block) - masks.held(block)
                if cut or (empty and first):
                    data = self.mask.bytes(block[:cut], f"{kind} {said} of job {name}")
                    await self.send(
                        {
                            "kind": KIND,
                            "job": name,
                            kind: said,
                            "offset": offset,
                            "data": encoded(data),
                        }
                    )
                offset += cut
                first = False
                if last:
                    return offset


def _size(folder: Path, logs: tuple[str, ...] | list[str]) -> int:
    """What a running job's logs and output hold."""
    total = sum((folder / log).stat().st_size for log in logs if (folder / log).is_file())
    output = folder / "output"
    for top, _, files in os.walk(output):
        for each in files:
            try:
                total += os.lstat(os.path.join(top, each)).st_size
            except FileNotFoundError:
                pass
    return total


def _full(folder: Path) -> bool:
    """Whether the disk that holds ``folder`` has under ``FREE_DISK_BYTES`` left."""
    return shutil.disk_usage(folder).free < FREE_DISK_BYTES


def _signal(group: int, number: int) -> None:
    try:
        os.killpg(group, number)
    except (ProcessLookupError, PermissionError):
        pass  # it has ended


def _read(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _write(path: Path, document: Mapping[str, Any]) -> None:
    beside = path.with_name(f".{path.name}.new")
    beside.write_text(json.dumps(document), encoding="utf-8")
    beside.replace(path)
