"""Build and verify a program in processes of their own, and say how it went.

This is the host's side, which runs no code of a task or a program and imports none: it reads the
task's folder as text (`program.read_task`), starts the confined processes (`room`), and reads what
they say. A verification fails before it is expensive: a grading that defines too little starts no
process, and a program that is refused or does not load ends on one core, before any other worker
starts.
"""

from __future__ import annotations

import contextlib
import functools
import inspect
import json
import os
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from verifier.confine import ONE_THREAD, can_confine, exit_reason, seatbelt_command, task_data
from verifier.contract import Data
from verifier.program import (
    GRADING,
    ORACLE,
    PROGRAM_CALL,
    TARGET,
    TASK_TOML,
    UNGRADED,
    BadTask,
    Task,
    read_task,
)
from verifier.protocol import OversizeFrame, recv_frame, send_frame
from verifier.room import AUTHORS, BOOT, CANDIDATE, PACKAGE, TASK, images
from verifier.stats import marginal_summary

TIMEOUT = "CANDIDATE_TIMEOUT"
# Whether a process forks its workers, which a Mac's system frameworks do not survive.
FORK = sys.platform == "linux"
# How much of what a process printed last a failure holds.
TAIL_BYTES = 4096
# How long processes that were told to end may take before they are killed from outside.
GRACE_SECONDS = 10
# What of the host's environment reaches a process when its caller names none.
INHERITED = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "LD_LIBRARY_PATH")
# What every process on Linux may read beside its own files: the system's programs and settings,
# its random devices, and what the kernel says of processes, which `harden` closes for ours.
SYSTEM = (
    *("/bin", "/sbin", "/usr", "/lib", "/lib32", "/lib64", "/opt", "/nix", "/etc"),
    *("/home/linuxbrew/.linuxbrew", "/proc", "/sys"),
    *("/dev/random", "/dev/urandom", "/dev/zero", "/dev/full"),
)
# What a Python says of the folders it reads its libraries from.
ROOTS = """
import json, pathlib, sys
home = pathlib.Path(sys.executable).resolve().parents[1]
print(json.dumps([sys.prefix, sys.base_prefix, str(home), *filter(None, sys.path)]))
"""


@dataclass(frozen=True, slots=True)
class Failure:
    """Why there is no score. `kind` is whose failure it is: `CANDIDATE_EXCEPTION`,
    `CANDIDATE_TIMEOUT` or the kind the grading gave its `Invalid` are the program's, and
    `TASK_FAILURE` is the task's own. `refused` is whether the task's code or the program raised
    `Invalid`, and not an exception nobody meant, an exit or a deadline. The tails are what the
    process that failed printed last."""

    kind: str
    message: str
    public: dict[str, float] = field(default_factory=dict)
    seed: int | None = None
    stdout_tail: str = ""
    stderr_tail: str = ""
    refused: bool = False


@dataclass(frozen=True, slots=True)
class BuildOutcome:
    """A program's build: the folder it left, read-only, None for a task that builds nothing."""

    ok: bool
    built_dir: Path | None = None
    failure: Failure | None = None
    cpu_seconds: float = 0.0
    wall_seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class VerifyOutcome:
    """A program's verification: its `score`, and the `rows` it is made of in the units' order,
    each unit by its id and its group; `marginal` is the mean of the rows' compared number with
    its error. `evaluate_seconds` is the units' share of the wall time, on `workers` cores."""

    ok: bool
    graded: bool
    mode: str
    score: float | None = None
    rows: list[dict[str, float]] = field(default_factory=list)
    unit_ids: list[str | int] = field(default_factory=list)
    groups: list[str | int | None] = field(default_factory=list)
    marginal: dict[str, float] | None = None
    failure: Failure | None = None
    cpu_seconds: float = 0.0
    wall_seconds: float = 0.0
    prepare_seconds: float = 0.0
    evaluate_seconds: float = 0.0
    workers: int = 0


class _Stopped(Exception):
    """A failure the host found, before its tails are read."""

    def __init__(self, kind: str, message: str, **more: Any) -> None:
        super().__init__(message)
        self.words = {"kind": kind, "message": message, **more}


@functools.lru_cache
def _roots(python: str) -> tuple[Path, ...]:
    """The folders that `python` reads itself and its libraries from, as it says them."""
    said = subprocess.run([python, "-I", "-c", ROOTS], capture_output=True, text=True, check=True)
    return Path(python), *map(Path, dict.fromkeys(json.loads(said.stdout)))


def _exclude_paths(path: Path, excluded: Sequence[Path]) -> Iterator[Path]:
    """What to grant of `path` so that nothing of `excluded`, paths with their links followed, is.
    A fence takes nothing back from a folder it grants, so one that holds any of them is granted by
    its entries, but for links, each of which would grant what it leads to. One whose entries this
    user may not list grants none."""
    real = path.resolve()
    if any(real.is_relative_to(each) for each in excluded):
        return
    within: dict[str, list[Path]] = {}  # by the entry that is or holds it
    for each in excluded:
        if each.is_relative_to(real):
            within.setdefault(each.relative_to(real).parts[0], []).append(each)
    if not within:
        yield path
        return
    with contextlib.suppress(PermissionError):
        for entry in path.iterdir():
            if not entry.is_symlink():
                yield from _exclude_paths(entry, within.get(entry.name, ()))


def _taken(call: Callable, **named: Any) -> dict[str, Any]:
    """Those of `named` that `call` takes."""
    takes = inspect.signature(call).parameters
    if any(each.kind is each.VAR_KEYWORD for each in takes.values()):
        return named
    return {name: value for name, value in named.items() if name in takes}


class _Tails(threading.Thread):
    """The last of what the processes print, by whose it is. Each `whose` has two pipes."""

    def __init__(self, *whose: str) -> None:
        super().__init__(daemon=True)
        self.kept = {(name, stream): b"" for name in whose for stream in ("stdout", "stderr")}
        self.written: dict[tuple[str, str], int] = {}
        self._reading = selectors.DefaultSelector()
        for key in self.kept:
            read, self.written[key] = os.pipe()
            self._reading.register(read, selectors.EVENT_READ, key)
        self.start()

    def run(self) -> None:
        while self._reading.get_map():
            for each, _ in self._reading.select():
                if data := os.read(each.fd, 65536):
                    self.kept[each.data] = (self.kept[each.data] + data)[-TAIL_BYTES:]
                else:
                    self._reading.unregister(each.fd)
                    os.close(each.fd)
        self._reading.close()

    def close(self) -> None:
        for descriptor in self.written.values():
            os.close(descriptor)
        # A process that escaped the sweep on a Mac may still hold a pipe.
        self.join(GRACE_SECONDS)

    def of(self, whose: str) -> dict[str, str]:
        return {
            f"{stream}_tail": self.kept[whose, stream].decode(errors="replace")
            for stream in ("stdout", "stderr")
        }


class _Crew:
    """The processes of one build or verification: started with one fence each, held to one
    deadline, and all ended before it closes, with what they used."""

    def __init__(
        self,
        *whose: str,
        python: str,
        cwd: Path,
        timeout: float | None,
        confine_fs: bool,
        readable_roots: Iterable[Path],
        site_dirs: Iterable[Path],
        env: Mapping[str, str] | None,
        wrap_command: Callable[..., Sequence[str]] | None,
    ) -> None:
        if confine_fs and not can_confine():
            raise OSError(
                "this computer cannot confine a process's files, which needs Landlock 3 (Linux "
                "6.2) or a Mac: pass confine_fs=False where a container does it"
            )
        found = os.environ if env is None else env
        names = INHERITED if env is None else env.keys()
        self._environment = {name: found[name] for name in names if name in found}
        searched = [
            folder
            for name in ("PATH", "LD_LIBRARY_PATH")
            for folder in self._environment.get(name, "").split(os.pathsep)
        ]
        python = shutil.which(python, path=self._environment.get("PATH")) or python
        self.python = os.path.abspath(python)
        self._site_dirs = list(map(os.path.abspath, site_dirs))
        held = images(self._environment)
        self._shared = [
            *map(Path, SYSTEM),
            *_roots(self.python),
            *(Path(folder) for folder in searched if os.path.isabs(folder)),
            *map(Path, readable_roots),
            *map(Path, self._site_dirs),
            *held,
            Path(PACKAGE),
        ]
        self._apart = [each.resolve() for image in held if (each := image / AUTHORS).exists()]
        self._cwd, self._fence, self._wrap = cwd, confine_fs, wrap_command
        self.work = Path(tempfile.mkdtemp(prefix="verifier-")).resolve()
        self._tie, self._tied = os.pipe()
        self.tails = _Tails(*whose)
        self._processes: list[subprocess.Popen] = []
        self._lock = threading.Lock()
        self._stopping = False
        self.error: BaseException | None = None
        self.expired, self._timeout = False, timeout
        self._timer = None if timeout is None else threading.Timer(timeout, self._expire)
        self._listening: list[socket.socket] = []
        self.cpu_seconds = 0.0

    def __enter__(self) -> _Crew:
        if self._timer is not None:
            self._timer.daemon = True
            self._timer.start()
        return self

    def start(
        self,
        role: str,
        order: dict[str, Any],
        *,
        said: str,
        readable: Iterable[Path],
        writable: Iterable[Path] = (),
        hidden: Iterable[Path] = (),
        held: Sequence[int] = (),
        cores: int = 1,
        threads: int = 1,
    ) -> subprocess.Popen:
        """The process of `role`, with its `order` on its standard input, where no other process
        can read it, and the descriptors `held`. It reads what every process may and `readable`,
        less what is `hidden` from it. It has `cores` with all it starts, and a library starts
        `threads` in each."""
        writable = list(writable)
        for folder in writable:
            folder.mkdir(parents=True, exist_ok=True)
        excluded = [*self._apart, *(path.resolve() for path in hidden)]
        named = [path for path in (*self._shared, *readable) if path.exists()]
        granted = list(
            dict.fromkeys(part for path in named for part in _exclude_paths(path, excluded))
        )
        order = order | {
            "tie": self._tie,
            "fence": self._fence,
            "fork": FORK,
            "readable": list(map(str, granted)),
            "writable": list(map(str, writable)),
            "site_dirs": self._site_dirs,
        }
        argv = [self.python, "-I", "-B", "-c", BOOT, PACKAGE, role]
        wrap = self._wrap
        if wrap is None and self._fence and sys.platform == "darwin":
            wrap = seatbelt_command
        if wrap is not None:
            more = _taken(wrap, role=role, cores=cores)
            argv = list(wrap(argv, readable=granted, writable=writable, **more))
        with tempfile.TemporaryFile() as told, self._lock:
            told.write(json.dumps(order).encode())
            told.seek(0)
            process = subprocess.Popen(
                argv,
                stdin=told,
                stdout=self.tails.written[said, "stdout"],
                stderr=self.tails.written[said, "stderr"],
                cwd=self._cwd,
                env=self._environment | {name: str(threads) for name in ONE_THREAD},
                pass_fds=(self._tie, *held),
                start_new_session=True,
            )
            self._processes.append(process)
            if self._stopping:
                self._end(process)
        return process

    def listen(self) -> tuple[socket.socket, socket.socket]:
        """A socket whose other end one of the processes holds, closed when they are stopped."""
        ours, theirs = socket.socketpair()
        self._listening.append(ours)
        return ours, theirs

    def heard(self, wire: socket.socket) -> dict[str, Any]:
        """The next frame of a process. EOFError once it has ended; what stopped it, if we did."""
        try:
            if isinstance(said := recv_frame(wire), dict):
                return said
        except (EOFError, OSError, OversizeFrame, ValueError):
            pass
        if self.error is not None:
            raise self.error
        if self.expired:
            raise _Stopped(TIMEOUT, f"it ran past its {self._timeout:g} s")
        raise EOFError

    def fail(self, error: BaseException) -> None:
        """End it all for a failure that is the host's own, which `heard` then raises."""
        self.error = self.error or error
        self.stop()

    def _expire(self) -> None:
        self.expired = True
        self.stop()

    def stop(self) -> None:
        """Let go of the processes: on Linux each one's keeper then ends all it started."""
        with self._lock:
            if self._stopping:
                return
            self._stopping = True
            os.close(self._tied)
            for process in self._processes:
                self._end(process)
        for wire in self._listening:
            try:
                wire.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # Its other end closed first.

    def _end(self, process: subprocess.Popen) -> None:
        # The keeper outlives its child to sweep, so on Linux it is asked, by the tie, and only
        # `ended` kills it.
        if not FORK and process.returncode is None:
            _kill(process)

    def ended(self, process: subprocess.Popen) -> str | None:
        """Wait for a process that was told to end, count what it used with all it started, and say
        how it ended, None when it ended well."""
        deadline, pause = time.monotonic() + GRACE_SECONDS, 0.0005
        while process.returncode is None:
            try:
                pid, status, used = os.wait4(process.pid, os.WNOHANG)
            except ChildProcessError:  # another part of the host reaped it
                process.returncode = 0
                break
            if pid:
                process.returncode = os.waitstatus_to_exitcode(status)
                self.cpu_seconds += used.ru_utime + used.ru_stime
                break
            if time.monotonic() > deadline:
                _kill(process)
            time.sleep(pause)
            pause = min(2 * pause, 0.05)
        if not FORK:
            _kill(process)  # What it left in its group.
        return exit_reason(process.returncode)

    def __exit__(self, *_: object) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self.stop()
        for process in self._processes:
            self.ended(process)
        for wire in self._listening:
            wire.close()
        os.close(self._tie)
        self.tails.close()
        _remove(self.work)


def _kill(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # It has ended; a Mac refuses a signal to a group that has.


def _remove(folder: Path) -> None:
    """Remove a folder of ours, whatever its files' modes were left as."""
    for top, folders, _ in os.walk(folder):
        os.chmod(top, 0o700)
        for each in folders:
            if not os.path.islink(path := os.path.join(top, each)):
                os.chmod(path, 0o700)
    shutil.rmtree(folder, ignore_errors=True)


def _links(folder: Path | None) -> dict[Path, Path]:
    """Each link beneath a folder and where it leads: a fence grants files, not names."""
    if folder is None:
        return {}
    found = {}
    for top, folders, files in os.walk(folder):
        for name in (*folders, *files):
            if os.path.islink(path := os.path.join(top, name)):
                found[Path(path)] = Path(path).resolve()
    return found


@dataclass(frozen=True, slots=True)
class _Folder:
    """A task's folder as its processes see it, with one program of it."""

    task: Task
    part: str
    data: Data | None
    candidate: Path
    entry: Path

    @property
    def hidden(self) -> list[Path]:
        """What no process of the program may read: the grading and the private data."""
        private = [self.task.folder / "private"]
        if self.data is not None and self.data.private is not None:
            private += [self.data.private, *_links(self.data.private).values()]
        return [path.resolve() for path in (self.task.folder / GRADING, *private)]

    @property
    def public(self) -> list[Path]:
        """What every process may read of the task and the program."""
        folder = None if self.data is None else self.data.public
        shown = [] if folder is None else [folder, *_links(folder).values()]
        return [self.candidate, self.task.folder / TARGET, *shown]

    def refuse_links(self, folder: Path) -> None:
        """A program's file may not be a name for what is hidden from it: the grading, which may
        read both, would read it as the program's own."""
        hidden = self.hidden
        for link, target in _links(folder).items():
            if any(target.is_relative_to(each) or each.is_relative_to(target) for each in hidden):
                name = link.relative_to(folder)
                raise _Stopped(CANDIDATE, f"{name} is a link to files the task keeps to itself")

    def lay(self, room: Path, *also: str) -> Path:
        """The task as the program's processes see it: a copy of the files that load it and links
        to the target and the public data, and nothing of the grading."""
        room.mkdir()
        for name in (TASK_TOML, PROGRAM_CALL, *also):
            if (self.task.folder / name).is_file():
                shutil.copyfile(self.task.folder / name, room / name)
        if (self.task.folder / TARGET).is_file():
            (room / TARGET).symlink_to(self.task.folder / TARGET)
        if self.data is not None and self.data.public is not None:
            (room / "data").symlink_to(self.data.public.resolve())
        return room


def _opened(task_dir: Path, candidate_dir: Path, entry: str | None, data: Data | None, part: str):
    folder, candidate = Path(task_dir).resolve(), Path(candidate_dir).resolve()
    task = read_task(folder)
    seen = task_data(folder, part=part) if data is None else data._replace(part=part)
    opened = _Folder(task, part, seen, candidate, candidate / (entry or task.entry))
    runs = task.mode == ORACLE or task.builder is not None
    if runs and any(each.is_relative_to(candidate) for each in opened.hidden):
        raise ValueError(f"{candidate} holds what the task hides from its program")
    return opened


def _checked_program(folder: _Folder) -> None:
    if not folder.entry.is_file():
        raise _Stopped(CANDIDATE, f"there is no {folder.entry.relative_to(folder.candidate)}")
    folder.refuse_links(folder.candidate)


def build_candidate(
    task_dir: Path,
    candidate_dir: Path,
    built_dir: Path,
    *,
    entry: str | None = None,
    python: str = sys.executable,
    data: Data | None = None,
    cores: int = 1,
    timeout: float | None = None,
    confine_fs: bool = True,
    readable_roots: Iterable[Path] = (),
    site_dirs: Iterable[Path] = (),
    env: Mapping[str, str] | None = None,
    wrap_command: Callable[..., Sequence[str]] | None = None,
) -> BuildOutcome:
    """Build the program in `candidate_dir` into `built_dir` with the task's `build_program`, on
    `cores` cores, then make what it left read-only and, for a task that defines `check_program`,
    check it in a process that starts once every process of the build has ended.

    The options are `verify_candidate`'s. A task that builds nothing succeeds with no folder."""
    started = time.monotonic()
    try:
        folder = _opened(task_dir, candidate_dir, entry, data, "feedback")
    except BadTask as exc:
        return BuildOutcome(ok=False, failure=Failure(TASK, str(exc)))
    task, built = folder.task, Path(built_dir).resolve()
    if task.builder is None:
        return BuildOutcome(ok=True)
    built.mkdir(parents=True, exist_ok=True)
    failure = None
    with _Crew(
        "build",
        python=python,
        cwd=folder.candidate,
        timeout=timeout,
        confine_fs=confine_fs,
        readable_roots=readable_roots,
        site_dirs=site_dirs,
        env=env,
        wrap_command=wrap_command,
    ) as crew:
        try:
            _checked_program(folder)
            # A grading that builds is there for the build to import, and its private data is not.
            grading = [GRADING] if task.builder == GRADING else []
            room = folder.lay(crew.work / "room", *grading)
            for role in ("build", "check") if task.checks else ("build",):
                _built(crew, folder, role, room, built, cores)
                if role == "build":
                    folder.refuse_links(built)
                    _make_read_only(built)
        except _Stopped as stopped:
            failure = stopped.words
    if failure is not None:
        failure = Failure(**failure, **crew.tails.of("build"))
    return BuildOutcome(
        ok=failure is None,
        built_dir=built if failure is None else None,
        failure=failure,
        cpu_seconds=crew.cpu_seconds,
        wall_seconds=time.monotonic() - started,
    )


def _built(crew: _Crew, folder: _Folder, role: str, room: Path, built: Path, cores: int) -> None:
    """One step of a build, whole: its process and all it started have ended."""
    ours, theirs = crew.listen()
    scratch = crew.work / role
    with theirs:
        process = crew.start(
            role,
            {
                "folder": str(room),
                "built": str(built),
                "builder": folder.task.builder,
                "entry": str(folder.entry),
                "scratch": str(scratch),
                "control": theirs.fileno(),
            },
            said="build",
            readable=[room, built, *folder.public],
            writable=[scratch, *([built] if role == "build" else [])],
            hidden=folder.hidden,
            held=[theirs.fileno()],
            cores=cores,
            threads=cores,
        )
    try:
        said = crew.heard(ours)
    except EOFError:
        crew.stop()  # One that lives on and only fell silent is not waited for.
        how = crew.ended(process) or "ended before it was done"
        raise _Stopped(CANDIDATE, f"its {role} {how}") from None
    try:
        while True:
            crew.heard(ours)
    except EOFError:
        crew.ended(process)
    if "failure" in said:
        raise _Stopped(**said["failure"])


def _make_read_only(folder: Path) -> None:
    """No file of it is written again; what the build made executable still runs."""
    for top, _, files in os.walk(folder):
        for name in files:
            if not os.path.islink(path := os.path.join(top, name)):
                os.chmod(path, 0o444 | os.stat(path).st_mode & 0o111)
    for top, _, _ in os.walk(folder, topdown=False):
        os.chmod(top, 0o555)


def verify_candidate(
    task_dir: Path,
    candidate_dir: Path,
    seeds: Sequence[int],
    *,
    part: str = "feedback",
    entry: str | None = None,
    built_dir: Path | None = None,
    data: Data | None = None,
    python: str = sys.executable,
    workers: int = 1,
    timeout: float | None = None,
    confine_fs: bool = True,
    readable_roots: Iterable[Path] = (),
    site_dirs: Iterable[Path] = (),
    env: Mapping[str, str] | None = None,
    ask_model: Callable[[Any], Any] | None = None,
    ask_models: Callable[[list[Any]], Sequence[Any]] | None = None,
    unit_model: Callable[[str | int | None], Any] | None = None,
    wrap_command: Callable[..., Sequence[str]] | None = None,
) -> VerifyOutcome:
    """Verify the program in `candidate_dir` with the grading of `task_dir`, on `seeds` or on the
    units the grading makes of them.

    - `built_dir`: what `build_candidate` made of this program. A task that builds is built first
      where it is None.
    - `data`: the task's data, else the `data/` and `private/` folders beside its files.
    - `python`: the Python that has the task's libraries, 3.11 or newer. It needs no `verifier`.
    - `workers`: how many units are played at once, a core each.
    - `timeout`: the seconds it may all take. Past them the program has failed.
    - `confine_fs`: False where a container already holds what its processes read and write.
    - `readable_roots`: folders the task's code and its programs read beyond the system's, the
      Python's and their own.
    - `site_dirs`: folders of libraries that `python` lacks, which they import from.
    - `env`: the processes' environment, else a few variables of this one. A task's image, at
      `/task` or where the `COMPUTE_TASK` in it says, adds its own to it (`room.images`).
    - `ask_model`: answers a request the grading makes of its model, for a task with a `[model]`,
      or `ask_models`, a list of them. What it raises ends the verification and is raised here.
    - `unit_model`: in place of both, `unit_model(ID)` gives what answers the calls of one unit,
      made when it first calls: a function of a request, or an object with `answer(request)` and
      perhaps `answer_all(requests)`, for calls that come together. The `numbers` it then has join
      the unit's row, and `score(rows)` does not see them. ID is None for the calls of no unit
      alone, those of `prepare` and of a batch of several units.
    - `wrap_command`: `wrap_command(argv, readable=PATHS, writable=PATHS)` gives the command that
      runs `argv` in a sandbox of the caller's, with those paths where they are and the inherited
      descriptors open, in place of a Mac's Seatbelt or around Linux's Landlock. One that takes
      them is told the process's `role` (`build`, `check`, `verifier` or `program`) and how many
      `cores` it and all it starts have.
    """
    started, workers = time.monotonic(), max(1, workers)
    try:
        folder = _opened(task_dir, candidate_dir, entry, data, part)
    except BadTask as exc:
        return VerifyOutcome(ok=False, graded=True, mode="", failure=Failure(TASK, str(exc)))
    task = folder.task
    if task.mode == UNGRADED:
        return VerifyOutcome(ok=True, graded=False, mode=UNGRADED)
    if task.model and ask_model is None and ask_models is None and unit_model is None:
        raise ValueError("the task's grading calls a model: give ask_model")
    models = _Models(ask_model, ask_models, unit_model)
    options: dict[str, Any] = {
        "python": python,
        "confine_fs": confine_fs,
        "readable_roots": readable_roots,
        "site_dirs": tuple(site_dirs),
        "env": env,
        "wrap_command": wrap_command,
    }
    made, place = BuildOutcome(ok=True, built_dir=built_dir), None
    said: dict[str, Any] = {"units": [], "rows": []}
    failure = None
    try:
        if task.builder is not None and built_dir is None:
            place = Path(tempfile.mkdtemp(prefix="verifier-built-"))
            made = build_candidate(
                task_dir,
                candidate_dir,
                place,
                entry=entry,
                data=data,
                cores=workers,
                timeout=timeout,
                **options,
            )
            if not made.ok:
                return VerifyOutcome(
                    ok=False,
                    graded=True,
                    mode=task.mode,
                    failure=made.failure,
                    cpu_seconds=made.cpu_seconds,
                    wall_seconds=made.wall_seconds,
                )
            timeout = None if timeout is None else max(0.0, timeout - made.wall_seconds)
        built = None if made.built_dir is None else Path(made.built_dir).resolve()
        with _Crew("verifier", "program", cwd=folder.candidate, timeout=timeout, **options) as crew:
            try:
                _checked_program(folder)
                if built is not None:
                    folder.refuse_links(built)
                _verified(crew, folder, built, list(map(int, seeds)), workers, said, models)
            except _Stopped as stopped:
                failure = stopped.words
    finally:
        if place is not None:
            _remove(place)
    common = {
        "graded": True,
        "mode": task.mode,
        "cpu_seconds": crew.cpu_seconds + made.cpu_seconds,
        "wall_seconds": time.monotonic() - started,
        "prepare_seconds": said.get("prepared", 0.0),
    }
    if failure is not None:
        # The program's own process printed what the program's failure is about, when it has one.
        theirs = task.mode == ORACLE and failure["kind"] != TASK
        tails = crew.tails.of("program" if theirs else "verifier")
        return VerifyOutcome(ok=False, failure=Failure(**failure, **tails), **common)
    played = said["units"][: len(said["rows"])]
    rows = [models.counted(unit[0], row) for unit, row in zip(played, said["rows"], strict=True)]
    return VerifyOutcome(
        ok=True,
        score=said["score"],
        rows=rows,
        unit_ids=[unit[0] for unit in played],
        groups=[unit[2] for unit in played],
        marginal=None if task.compare is None else marginal_summary(rows, task.compare),
        evaluate_seconds=said["seconds"],
        workers=min(workers, len(played)),
        **common,
    )


def _verified(
    crew: _Crew,
    folder: _Folder,
    built: Path | None,
    seeds: list[int],
    workers: int,
    said: dict[str, Any],
    answering: _Models,
) -> None:
    """Start the verifier and, for a grading that asks the program, the programs, and gather what
    the verifier says into `said`."""
    task = folder.task
    ours, control = crew.listen()
    models = [crew.listen() for _ in range(workers if task.model else 0)]
    programs = [socket.socketpair() for _ in range(workers if task.mode == ORACLE else 0)]
    private = [] if folder.data is None or folder.data.private is None else [folder.data.private]
    scratch = [crew.work / "scratch"] if task.tools else []
    shared = {
        "entry": str(folder.entry),
        "built": None if built is None else str(built),
        "tools": task.tools,
    }
    order = shared | {
        "folder": str(task.folder),
        "part": folder.part,
        "seeds": seeds,
        "data": folder.data and [each and str(each) for each in folder.data[:2]],
        "compare": task.compare,
        "evaluator": task.evaluator,
        "isolation": task.isolation,
        "workers": workers,
        "scratch": str(scratch[0]) if scratch else None,
        "control": control.fileno(),
        "models": [theirs.fileno() for _, theirs in models],
        "programs": [mine.fileno() for mine, _ in programs],
    }
    reads = [*folder.public, *([] if built is None else [built])]
    process = crew.start(
        "verifier",
        order,
        said="verifier",
        readable=[task.folder, *reads, *private, *(_links(private[0]).values() if private else ())],
        writable=scratch,
        held=[control.fileno(), *order["models"], *order["programs"]],
        cores=workers,
    )
    for each in (control, *(theirs for _, theirs in models), *(mine for mine, _ in programs)):
        each.close()
    for mine, _ in models:
        threading.Thread(target=_answer_models, args=(crew, mine, answering), daemon=True).start()
    room = folder.lay(crew.work / "room") if programs else None

    def start_program(number: int) -> None:
        shares = programs[number][1]
        scratch = [crew.work / f"program-{number}"] if task.tools else []
        with shares:
            crew.start(
                "program",
                shared
                | {
                    "folder": str(room),
                    "scratch": str(scratch[0]) if scratch else None,
                    "program": shares.fileno(),
                },
                said="program",
                readable=[room, *reads],
                writable=scratch,
                hidden=folder.hidden,
                held=[shares.fileno()],
            )

    if programs:
        start_program(0)
    try:
        while "score" not in said:
            heard = crew.heard(ours)
            if "failure" in heard:
                raise _Stopped(**heard["failure"])
            for name in ("units", "rows"):
                said[name] += heard.pop(name, [])
            said |= heard
            if "prepared" in heard and programs:
                for number in range(1, min(workers, len(said["units"]))):
                    start_program(number)
    except EOFError:
        crew.stop()  # One that lives on and only fell silent is not waited for.
        how = crew.ended(process) or "ended, saying nothing"
        raise _Stopped(TASK, f"the grading's process {how}") from None
    except _Stopped as stopped:
        if stopped.words["kind"] == TIMEOUT and not said["units"]:
            # The program had not been touched.
            raise _Stopped(TASK, f"{GRADING} did not load in time") from None
        raise
    finally:
        for _, shares in programs:
            shares.close()


class _Models:
    """Who answers a grading's model calls: the caller's one function for all of them, or what its
    `unit_model` gives for each unit, once."""

    def __init__(
        self,
        ask_model: Callable[[Any], Any] | None,
        ask_models: Callable[[list[Any]], Sequence[Any]] | None,
        unit_model: Callable[[str | int | None], Any] | None,
    ) -> None:
        self._ask_model, self._ask_models, self._unit_model = ask_model, ask_models, unit_model
        self._handlers: dict[str | int | None, Any] = {}
        self._lock = threading.Lock()

    def answers(self, unit: str | int | None, requests: list[Any]) -> list[Any]:
        """The answers to the calls of `unit` that came together."""
        if self._unit_model is not None:
            with self._lock:
                if unit not in self._handlers:
                    self._handlers[unit] = self._unit_model(unit)
                handler = self._handlers[unit]
            if len(requests) > 1 and hasattr(handler, "answer_all"):
                return list(handler.answer_all(requests))
            return list(map(getattr(handler, "answer", handler), requests))
        if self._ask_models is not None:
            return list(self._ask_models(requests))
        if len(requests) == 1:
            return [self._ask_model(requests[0])]
        with ThreadPoolExecutor(len(requests)) as pool:
            return list(pool.map(self._ask_model, requests))

    def counted(self, unit: str | int, row: dict[str, float]) -> dict[str, float]:
        """The row of `unit`, with the `numbers` of what answered its calls."""
        numbers = getattr(self._handlers.get(unit), "numbers", None)
        if not isinstance(numbers, Mapping):
            return row
        return row | {name: float(value) for name, value in numbers.items()}


def _answer_models(crew: _Crew, wire: socket.socket, models: _Models) -> None:
    """Answer the model calls of one worker."""
    while True:
        try:
            asked = recv_frame(wire)
        except (EOFError, OSError, ValueError):
            return
        try:
            unit, requests = asked["unit"], asked["requests"]
            answers = models.answers(unit, requests)
            if len(answers) != len(requests):
                raise ValueError(f"the model gave {len(answers)} answers to {len(requests)}")
        except BaseException as exc:  # noqa: BLE001 - the caller's own, raised to it
            crew.fail(exc)
            return
        try:
            send_frame(wire, answers)
        except OSError:
            return
        except Exception as exc:  # an answer that no frame holds is the caller's too
            crew.fail(exc)
            return
