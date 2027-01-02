"""What runs inside a verification's processes, each started by the host (`engine`), which runs none
of a task's or a program's code itself.

A process reads its order from its standard input, takes its fence, and only then imports anything
that is not ours. There are four kinds. A `build` and a `check` make and check what a program
builds. The `verifier` holds the grading: it prepares once, on one core, then plays the units in as
many workers as the host gives it cores, forked so that each has what `prepare` made without a
copy. A `program` loads the program for a grading that asks it, and holds nothing of the grading,
of its private data or of the seeds.

On Linux the process the host started stays behind as a keeper, outside the fence, and the work
goes on in its child: when the child ends, or the host lets go, the keeper ends everything that is
left, and then ends as its child did. A Mac forks no process that has run a system framework, so
there each worker is a fresh process that prepares again, and the host ends each process group.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import importlib
import json
import math
import numbers
import os
import resource
import select
import selectors
import signal
import site
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from verifier.confine import (
    NULL,
    confine,
    describe,
    exit_reason,
    harden,
    restrict,
    subreaper,
    sweep_local,
    use_scratch,
    wipe,
)
from verifier.contract import Context, Data, Invalid, Unit, install_harness_alias
from verifier.program import (
    GRADING,
    PROGRAM_CALL,
    TARGET,
    WORKER,
    import_ahead,
    load_module,
    program_calls,
)
from verifier.protocol import MAX_REQUEST_BYTES, OversizeFrame, plain, recv_frame, send_frame

CANDIDATE, TASK = "CANDIDATE_EXCEPTION", "TASK_FAILURE"
PACKAGE = str(Path(__file__).resolve().parent)
# How a Python that may not have this package runs it: the package alone is loaded from where it
# lies, so nothing installed beside it reaches that Python.
BOOT = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location(
    "verifier", sys.argv[1] + "/__init__.py", submodule_search_locations=[sys.argv[1]])
sys.modules["verifier"] = module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
from verifier.room import main
main(sys.argv[2])
"""
# How long an `ask_model` waits for the calls of a grading's other threads, to send them together.
GATHER_SECONDS = 0.003
# Where a task's image lies: the tools and libraries that were built for the task. `COMPUTE_TASK`
# names another folder. In it, `environment.json` says what a process's environment gains, one
# folder holds the libraries of the task's programs and grading, and another those that only the
# programs' authors have, which no process of ours reads.
IMAGE = Path("/task")
ENVIRONMENT, LIBRARIES, AUTHORS = "environment.json", "python/program", "python/lab"


class Failed(BaseException):
    """The end of a verification, in its outcome's words. No `except Exception` of a grading's
    stops it."""

    def __init__(
        self,
        kind: str,
        message: str,
        public: dict | None = None,
        seed: int | None = None,
        refused: bool = False,
    ) -> None:
        super().__init__(message)
        self.kind, self.message, self.public, self.seed = kind, message, public or {}, seed
        self.refused = refused

    @property
    def words(self) -> dict[str, Any]:
        names = ("kind", "message", "public", "seed", "refused")
        return {name: getattr(self, name) for name in names}


def judged(kind: str, file: Path, call: Callable, *given: Any, seed: int | None = None) -> Any:
    """`call(*given)`, code that is not ours: what it raises is a failure of `kind`, but `Invalid`,
    which says its own."""
    try:
        return call(*given)
    except Failed as failed:
        failed.seed = seed if failed.seed is None else failed.seed
        raise
    except Invalid as exc:
        raise Failed(exc.kind, str(exc), exc.public, seed, refused=True) from None
    except BaseException as exc:  # noqa: BLE001 - whatever that code raises is its own
        raise Failed(kind, describe(exc, file), None, seed) from None


def checked_row(row: Any, compare: str | None) -> dict[str, float]:
    """A unit's numbers, each finite, by name."""
    if not isinstance(row, dict) or (compare is not None and compare not in row):
        among = "" if compare is None else f", {compare} among them"
        raise ValueError(f"a unit gives a dict of its numbers by name{among}, not {row!r:.200}")
    found = {name: _number(value) for name, value in row.items()}
    for name, number in found.items():
        if not isinstance(name, str) or number is None:
            raise ValueError(f"a unit's numbers are finite, and {name!r} is {row[name]!r:.200}")
    return found


def _number(value: Any) -> float | None:
    """A finite number, Python's or a library's own, as a float. None for anything else, a boolean
    among them."""
    value = plain(value)
    if isinstance(value, bool) or not isinstance(value, numbers.Real) or not math.isfinite(value):
        return None
    return float(value)


# Processes: each kind's own, and those it starts.


def main(role: str) -> None:
    """The process that the host, or another of these processes, started as `role`."""
    harden()
    order = json.load(sys.stdin.buffer)
    nothing = os.open(NULL, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    if (tie := order.pop("tie", None)) is not None:
        if sys.platform == "linux":
            _keep(tie)
        os.close(tie)
        if order["fence"]:
            restrict(map(Path, order["readable"]), map(Path, order["writable"]))
    _take_environment(order.get("site_dirs", ()))
    if role == "build" or role == "check":
        _build(role, order)
    elif role == "verifier":
        _verify(order)
    elif role == "worker":
        _work(None, order, order["number"], order["wire"])
    elif role == "program":
        _serve(order)
    elif role == "session":
        _session(None, order, order["wire"])


def images(environment: Mapping[str, str]) -> list[Path]:
    """The folders that may be the task's image, for a process of `environment`."""
    named = environment.get("COMPUTE_TASK")
    return [each for each in (IMAGE, *([Path(named)] if named else ())) if each.exists()]


def _take_environment(site_dirs: Sequence[str]) -> None:
    """Take on, for this process and all it starts, the environment the task's image says, and,
    for this process, the image's libraries and those in `site_dirs`. The image's `world` is the
    environment of the system it was built on, which gives way to the caller's own."""
    folders = list(site_dirs)
    for image in images(os.environ):
        said, libraries = image / ENVIRONMENT, image / LIBRARIES
        if not said.is_file() and not libraries.is_dir():
            continue
        told = json.loads(said.read_text()) if said.is_file() else {}
        world = told.get("world", {})
        if path := [*told.get("path", ()), *world.get("path", ())]:
            os.environ["PATH"] = os.pathsep.join([*path, os.environ.get("PATH", os.defpath)])
        for name, value in world.get("variables", {}).items():
            os.environ.setdefault(name, value)
        os.environ.update(told.get("variables", {}))
        folders.insert(0, str(libraries))
        break
    for folder in filter(os.path.isdir, folders):
        site.addsitedir(folder)


def _keep(tie: int) -> None:
    """Go on in a child. This process stays, and once the child ends, or the host closes its end
    of `tie`, as it does when it is killed, ends all that is left. It then ends as a child that
    ended by itself did, so that the host learns how."""
    subreaper()
    child = os.fork()
    if child == 0:
        return
    ended = os.pidfd_open(child)
    by_itself = ended in _ready(ended, tie)
    os.kill(child, signal.SIGKILL)
    _, status = os.waitpid(child, 0)
    sweep_local()
    _end_as(os.waitstatus_to_exitcode(status) if by_itself else 0)


def _end_as(code: int) -> None:
    """End this process by `code`, an exit status or, negative, the signal that kills it."""
    if code < 0:
        with contextlib.suppress(OSError):  # SIGKILL has no handler to take away.
            signal.signal(-code, signal.SIG_DFL)
        os.kill(os.getpid(), -code)
        code = 128 - code  # The first process of a PID namespace outlives its own signals.
    os._exit(code)


def _ready(*descriptors: int) -> set[int]:
    """Wait until one of them can be read or its other end is closed, and say which."""
    poll = select.poll()
    for each in descriptors:
        poll.register(each, select.POLLIN)
    return {descriptor for descriptor, _ in poll.poll()}


class Child:
    """`work(*given)` in a process of its own: forked, or, where a fork is unsafe, a fresh one that
    starts as `role` with the same order and the descriptors `held`."""

    def __init__(self, fork: bool, role: str, order: dict, held: Sequence[int], work, *given):
        self._process = self._status = None
        if not fork:
            argv = [sys.executable, "-I", "-B", "-c", BOOT, PACKAGE, role]
            self._process = subprocess.Popen(argv, stdin=subprocess.PIPE, pass_fds=held)
            with contextlib.suppress(BrokenPipeError), self._process.stdin as told:
                told.write(json.dumps(order).encode())
            self.pid = self._process.pid
            return
        flush()
        self.pid = os.fork()
        if self.pid == 0:
            status = 1
            try:
                work(*given)
                status = 0
            except BaseException as exc:  # noqa: BLE001 - it ends here, whatever it was
                with contextlib.suppress(BaseException):
                    print(describe(exc, Path(__file__)), file=sys.stderr)
            finally:
                flush()
                os._exit(status)

    def wait(self) -> str | None:
        """How it ended, None when it ended well."""
        if self._status is None:
            if self._process is not None:
                self._status = self._process.wait()
            else:
                self._status = os.waitstatus_to_exitcode(os.waitpid(self.pid, 0)[1])
        return exit_reason(self._status)

    def kill(self) -> None:
        if self._status is None:  # after which its number may be another process's
            with contextlib.suppress(ProcessLookupError):
                os.kill(self.pid, signal.SIGKILL)


def _forks(order: dict) -> bool:
    """Whether this process may fork its workers. A fork copies only the thread that calls it, so
    what a library runs in threads of its own would be half there."""
    if not order["fork"]:
        return False
    try:
        return len(os.listdir("/proc/self/task")) == 1
    except PermissionError:
        return threading.active_count() == 1


def flush() -> None:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):  # code that is not ours may have broken it
            stream.flush()


def _enter(scratch: str | Path | None) -> Path | None:
    """Work in `scratch`, made if it is not there."""
    if scratch is None:
        return None
    folder = Path(scratch)
    folder.mkdir(exist_ok=True)
    os.chdir(folder)
    use_scratch(folder)
    return folder


# Builds.


def _build(role: str, order: dict) -> None:
    """Build the program into its folder, or check what a build made there, and say how it went."""
    folder, built, builder = Path(order["folder"]), Path(order["built"]), order["builder"]
    _enter(order["scratch"])
    _import_from(folder)
    entry = Path(order["entry"])
    try:
        module = judged(TASK, folder / builder, load_module, builder[:-3], folder / builder)
        judged(CANDIDATE, entry, getattr(module, f"{role}_program"), entry, built)
        said = {}
    except Failed as failed:
        said = {"failure": failed.words}
    flush()
    send_frame(order["control"], said)


def _import_from(folder: Path) -> None:
    """The task's own modules first, its target's last, and ours whatever this Python has."""
    install_harness_alias()
    sys.path.insert(0, str(folder))
    sys.path.append(str(folder / TARGET))


# The verifier: the grading, prepared once, and its workers.


class Grading:
    """The task's `grading.py`, imported, with the units it plays and what it is handed."""

    def __init__(self, order: dict, model: Model | None) -> None:
        self.order, self.folder = order, Path(order["folder"])
        self.file, self.compare = self.folder / GRADING, order["compare"]
        _import_from(self.folder)
        self.module = self.run(importlib.import_module, "grading")
        for name in ("score", order["evaluator"]):
            if not callable(getattr(self.module, name, None)):
                raise Failed(TASK, f"{GRADING} defines no {name}")
        public, private = order["data"] or (None, None)
        self.data = order["data"] and Data(
            None if public is None else Path(public),
            None if private is None else Path(private),
            order["part"],
        )
        self.context = Context(
            part=order["part"],
            target=self.folder / TARGET,
            built=None if order["built"] is None else Path(order["built"]),
            data=self.data,
            scratch=None if order["scratch"] is None else Path(order["scratch"]),
            workers=1,
            ask_model=model,
        )
        self.units = self.run(self._units)

    def run(self, call: Callable, *given: Any, seed: int | None = None) -> Any:
        return judged(TASK, self.file, call, *given, seed=seed)

    def _units(self) -> list[Unit]:
        seeds = self.order["seeds"]
        chosen = getattr(self.module, "units", None)
        found = seeds if chosen is None else chosen(self.order["part"], self.data, seeds)
        units = [each if isinstance(each, Unit) else Unit(id=each, seed=each) for each in found]
        if not units:
            raise ValueError("there are no units to play")
        for unit in units:
            if not isinstance(unit.id, str | int) or not isinstance(unit.seed, int):
                raise ValueError(
                    f"a unit is a seed, or a Unit of an id and a seed, not {unit!r:.200}"
                )
        return units

    def prepare(self, scratch: Path | None) -> Any:
        """What every unit is played on: the program's file, or what the grading makes of it."""
        entry = Path(self.order["entry"])
        prepare = getattr(self.module, "prepare", None)
        if prepare is None or self.order["evaluator"] == "run_scenario":
            return entry
        return self.run(prepare, entry, dataclasses.replace(self.context, scratch=scratch))

    def rungs(self) -> list[int]:
        """How many units have been played at each point where the grading may stop early."""
        count, rungs = len(self.units), getattr(self.module, "rungs", None)
        if rungs is None or not hasattr(self.module, "early_stop"):
            return [count]
        found = [min(int(each), count) for each in self.run(rungs, count)]
        if found != sorted(set(found)) or not found or found[0] < 1:
            raise Failed(TASK, f"rungs({count}) gives counts of units that grow, not {found}")
        return found if found[-1] == count else [*found, count]


@contextlib.contextmanager
def _alone(tools: bool) -> Iterator[None]:
    """One core's work: within it this process starts no other and no thread, unless its task runs
    tools, and yet it may afterwards."""
    if tools:
        yield
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_NPROC)
    resource.setrlimit(resource.RLIMIT_NPROC, (0, hard))
    try:
        yield
    finally:
        # A Mac lowers an infinite hard limit to the user's cap when `setrlimit` first touches it.
        _, hard = resource.getrlimit(resource.RLIMIT_NPROC)
        kept = hard if soft < 0 or soft > hard else soft
        resource.setrlimit(resource.RLIMIT_NPROC, (kept, hard))


def _verify(order: dict) -> None:
    control = order["control"]
    try:
        _grade(order, lambda **said: send_frame(control, said))
    except Failed as failed:
        flush()
        send_frame(control, {"failure": failed.words})


def _grade(order: dict, say: Callable[..., None]) -> None:
    """The whole verification: the gate on one core, then the units on all of them, the score."""
    tools, scratch = order["tools"], order["scratch"]
    model = Model(order["models"][0]) if order["models"] else None
    with _alone(tools):
        place = _enter(scratch and f"{scratch}/prepare")
        grading = Grading(order, model)
        for some in _parts([[unit.id, unit.seed, unit.group] for unit in grading.units]):
            say(units=some)
        started = time.monotonic()
        prepared = grading.prepare(place)
        # A program that does not load fails here, before any other worker starts.
        first = Session(order["programs"][0]) if order["programs"] else None
    say(prepared=time.monotonic() - started)
    workers = min(order["workers"], len(grading.units))
    evaluator = order["evaluator"]
    pool = None if evaluator == "evaluate_batch" else Pool(grading, prepared, first, workers)
    rows: list[dict[str, float]] = []
    started = time.monotonic()
    try:
        for rung, bound in enumerate(bounds := grading.rungs()):
            span = range(len(rows), bound)
            if pool is not None:
                found = pool.rows(span)
            else:
                context = dataclasses.replace(
                    grading.context,
                    scratch=_enter(scratch and f"{scratch}/batch-{rung}"),
                    workers=order["workers"],
                )
                units = grading.units[span.start : span.stop]
                found = grading.run(_batch, grading, units, prepared, context)
            rows += found
            for some in _parts(found):
                say(rows=some)
            if bound != bounds[-1] and grading.run(grading.module.early_stop, list(rows), rung):
                break
    finally:
        # A worker prints nothing once the host is told how the verification went.
        if pool is not None:
            pool.close()
    seconds = time.monotonic() - started
    with _alone(tools):
        score = grading.run(_score, grading, rows)
    say(score=score, seconds=seconds)


def _parts(items: list) -> Iterator[list]:
    """A long list in frames that hold it."""
    return (items[start : start + 1000] for start in range(0, len(items), 1000))


def _calling_for(unit: str | int | None, context: Context) -> Context:
    """`context`, with the calls of its model made for `unit`."""
    if context.ask_model is None:
        return context
    return dataclasses.replace(context, ask_model=context.ask_model.for_unit(unit))


def _batch(grading: Grading, units: list[Unit], prepared: Any, context: Context) -> list[dict]:
    context = _calling_for(units[0].id if len(units) == 1 else None, context)
    rows = list(grading.module.evaluate_batch(units, prepared, context))
    if len(rows) != len(units):
        raise ValueError(f"evaluate_batch gave {len(rows)} rows for {len(units)} units")
    return [checked_row(row, grading.compare) for row in rows]


def _score(grading: Grading, rows: list[dict[str, float]]) -> float:
    if any(row.keys() != rows[0].keys() for row in rows):
        raise ValueError("every unit gives the same numbers")
    score = grading.module.score(rows)
    if (number := _number(score)) is None:
        raise ValueError(f"score(rows) gives a finite number, not {score!r:.200}")
    return number


class Pool:
    """Workers that each play one unit at a time and answer its row, until one fails."""

    def __init__(self, grading: Grading, prepared: Any, first: Session | None, workers: int):
        order, fork = grading.order, _forks(grading.order)
        self.grading, self.children, self.playing = grading, {}, {}
        self.wires = selectors.DefaultSelector()
        for number in range(workers):
            ours, theirs = socket.socketpair()
            wire = theirs.fileno()
            told = order | {"number": number, "wire": wire}
            held = [wire, *(order[each][number] for each in ("programs", "models") if order[each])]
            session = first if number == 0 else None
            if session is not None:
                told["session"] = session.wire.fileno()
                held.append(told["session"])
            ready = (grading, prepared, session)
            self.children[ours] = Child(
                fork, "worker", told, held, _work, ready, told, number, wire
            )
            theirs.close()
            if session is not None:
                session.wire.close()
            self.wires.register(ours, selectors.EVENT_READ)

    def rows(self, span: range) -> list[dict[str, float]]:
        """The rows of the units of `span`, in their order. The first to fail ends the rest."""
        left, found = iter(span), {}
        for wire in self.children:
            self._next(wire, left)
        while self.playing:
            for key, _ in self.wires.select():
                wire = key.fileobj
                index = self.playing.pop(wire, None)
                try:
                    said = recv_frame(wire)
                except EOFError:
                    how = self.children[wire].wait() or "ended"
                    seed = None if index is None else self.grading.units[index].seed
                    raise Failed(TASK, f"the grading's process {how}", None, seed) from None
                if "failure" in said:
                    raise Failed(**said["failure"])
                found[index] = said["row"]
                self._next(wire, left)
        return [found[index] for index in span]

    def _next(self, wire: socket.socket, left: Iterator[int]) -> None:
        if (index := next(left, None)) is not None:
            with contextlib.suppress(BrokenPipeError):  # read next, as a worker that ended
                send_frame(wire, index)
            self.playing[wire] = index

    def close(self) -> None:
        for child in self.children.values():
            child.kill()
        for child in self.children.values():
            child.wait()


def _work(ready: tuple | None, order: dict, number: int, wire: int) -> None:
    """A worker: play each unit it is sent, in a scratch folder of its own that is empty for each,
    under the last of the limits. A forked one has the grading `ready`. A fresh one makes it."""
    scratch, tools = order["scratch"], order["tools"]
    try:
        model = Model(order["models"][number]) if order["models"] else None
        if ready is not None:
            grading, prepared, session = ready
        else:
            with _alone(tools):
                place = _enter(scratch and f"{scratch}/prepare-{number}")
                grading = Grading(order, model)
                prepared = grading.prepare(place)
            session = None
            if "session" in order:
                session = Session(order["programs"][0], socket.socket(fileno=order["session"]))
        place = _enter(scratch and f"{scratch}/unit-{number}")
        confine(place, files=order["fence"])
        context = dataclasses.replace(grading.context, scratch=place, ask_model=model)
        program = order["programs"][number] if order["programs"] else None
        play = Player(grading, prepared, context, program, session)
    except Failed as failed:
        flush()
        send_frame(wire, {"failure": failed.words})
        return
    while True:
        try:
            unit = grading.units[recv_frame(wire)]
        except EOFError:
            return
        try:
            said = {"row": grading.run(play, unit, seed=unit.seed)}
        except Failed as failed:
            said = {"failure": failed.words}
        if place is not None:
            sweep_local()
            os.chdir(place)
            wipe(place)
        flush()
        send_frame(wire, said)


class Player:
    """How a worker plays one unit: `evaluate_unit`, or `run_scenario` with the program at hand."""

    def __init__(self, grading, prepared, context, program: int | None, session) -> None:
        self.grading, self.prepared, self.context = grading, prepared, context
        self.program, self.session = program, session

    def __call__(self, unit: Unit) -> dict[str, float]:
        module, compare = self.grading.module, self.grading.compare
        context = _calling_for(unit.id, self.context)
        if self.program is None:
            return checked_row(module.evaluate_unit(unit, self.prepared, context), compare)
        session = self.session or Session(self.program)
        given = () if context.data is None else (context.data,)
        named = {} if context.ask_model is None else {"ask_model": context.ask_model}
        try:
            row = module.run_scenario(unit.seed, context.target, session.ask, *given, **named)
        finally:
            # The program's failure ends the unit, whatever the grading did with it.
            if session.failed is not None:
                raise session.failed
        keep = self.grading.order["isolation"] == WORKER
        self.session = session if keep else None
        if not keep:
            session.close()
        return checked_row(row, compare)


# The program, for a grading that asks it.


class Session:
    """One process of the program, reached by a socket that is its alone, so that nothing it sends
    can be read as another's. The `program` it is one of, its loader, says on the socket they
    share that it started, and how it ended. A loader that itself ends before it says the first is
    the task's failure, and after it the program's, whose process may have killed it."""

    def __init__(self, program: int, wire: socket.socket | None = None) -> None:
        self.program, self.failed, self.asked = program, None, 0
        self._turn, self._started = threading.Lock(), wire is not None
        if wire is not None:
            self.wire = wire
            return
        self.wire, theirs = socket.socketpair()
        try:
            with theirs:
                with socket.socket(fileno=os.dup(program)) as shared:
                    with contextlib.suppress(BrokenPipeError):  # read next, as a program that ended
                        socket.send_fds(shared, [b"+"], [theirs.fileno()])
                # A Mac closes a passed socket whose sender closes it before `recv_fds` takes it.
                self._ended()
                self._started = True
            self._answer()
        except BaseException:
            self.wire.close()
            raise

    def ask(self, request: Any) -> Any:
        """The program's answer to `request`."""
        with self._turn:
            if self.failed is not None:
                raise self.failed
            try:
                send_frame(self.wire, request, max_bytes=MAX_REQUEST_BYTES)
            except OversizeFrame as exc:
                if not self.asked:
                    raise
                self._fail(
                    f"the grading's next request, made from your answers, is too large: {exc}"
                )
            except BrokenPipeError:
                pass  # The program's process ended, which `_answer` reads.
            self.asked += 1
            return self._answer()

    def _answer(self) -> Any:
        try:
            if self.wire.fileno() in _ready(self.wire.fileno(), self.program):
                said = recv_frame(self.wire)
                if "failure" not in said:
                    return said["answer"]
                self.failed = self._refused(**said["failure"])
                raise self.failed
        except EOFError:
            pass  # How it ended follows.
        except (OversizeFrame, ValueError, KeyError, TypeError) as exc:
            self._fail(f"the program's process sent no answer: {exc}")
        self._ended()
        self._fail("the program's process ended")

    def _ended(self) -> None:
        """Read what the loader says of the program's process, and fail if it did not end well."""
        try:
            said = recv_frame(self.program)
        except EOFError:
            if self._started:
                self._fail("the program's process ended")
            raise Failed(TASK, "the process that loads the program ended") from None
        if "failure" in said:
            raise Failed(**said["failure"])
        if said.get("ended") is not None:
            self._fail(f"the program's process {said['ended']}")

    def close(self) -> None:
        self.wire.close()
        self._ended()

    def _fail(self, message: str) -> None:
        self.failed = Failed(CANDIDATE, message)
        raise self.failed

    @staticmethod
    def _refused(kind: str, message: str, public: dict, refused: bool, **_: Any) -> Failed:
        """What the program's process says of its own failure, which is never the task's."""
        kind = CANDIDATE if kind == TASK else str(kind)
        return Failed(kind, str(message), dict(public), refused=bool(refused))


def _serve(order: dict) -> None:
    """The program's side: import what loads it, once, then for each socket the verifier sends,
    a process that loads the program and answers there until the socket closes."""
    shared, folder = socket.socket(fileno=order["program"]), Path(order["folder"])
    entry, scratch = Path(order["entry"]), order["scratch"]
    _import_from(folder)
    built = None if order["built"] is None else Path(order["built"])
    try:
        calls = judged(TASK, folder / PROGRAM_CALL, program_calls, folder, built)
    except Failed as failed:
        # The one frame that is not of a process of the program: read in place of one.
        send_frame(shared, {"failure": failed.words})
        return
    if not order["tools"]:
        with _alone(tools=False):
            import_ahead(folder, entry)
    fork = _forks(order)
    if scratch is not None:
        subreaper()
    while True:
        try:
            _, sent, _, _ = socket.recv_fds(shared, 1, 1)
        except ConnectionResetError:  # the verifier ended with a word of ours unread
            return
        if not sent:
            return
        wire = sent[0]
        try:
            send_frame(shared, {"started": True})
        except BrokenPipeError:
            os.close(wire)
            return
        told = order | {"wire": wire}
        child = Child(fork, "session", told, [wire], _session, calls, told, wire, shared)
        os.close(wire)
        ended = child.wait()
        if scratch is not None:
            sweep_local()
            wipe(Path(scratch))
        try:
            send_frame(shared, {"ended": ended})
        except BrokenPipeError:  # the verifier ended first
            return


def _session(calls, order: dict, wire: int, shared: socket.socket | None = None) -> None:
    """One process of the program: its answers, until the verifier closes the socket."""
    if shared is not None:
        shared.close()  # It is the verifier's and the parent's, and no program's.
    folder, entry = Path(order["folder"]), Path(order["entry"])
    try:
        if calls is None:
            _import_from(folder)
            built = None if order["built"] is None else Path(order["built"])
            calls = judged(TASK, folder / PROGRAM_CALL, program_calls, folder, built)
        confine(_enter(order["scratch"]), files=order["fence"])
        program = judged(CANDIDATE, entry, calls.load, entry)
        answer = None
        while True:
            try:
                send_frame(wire, {"answer": answer})
            except BrokenPipeError:
                return
            except (OversizeFrame, TypeError, ValueError) as exc:
                raise Failed(CANDIDATE, f"the program's answer cannot be sent: {exc}") from None
            try:
                request = recv_frame(wire)
            except EOFError:
                return
            answer = judged(CANDIDATE, entry, calls.answer, program, request)
    except Failed as failed:
        with contextlib.suppress(BrokenPipeError):
            send_frame(wire, {"failure": failed.words})


class Model:
    """A grading's `ask_model`: the host makes the call, and is told the unit it is for, None for
    one of no unit alone. Calls that a grading's threads make at once travel together."""

    def __init__(self, wire: int) -> None:
        self._wire, self._unit, self._waiting = wire, None, []
        self._list, self._turn = threading.Lock(), threading.Lock()

    def for_unit(self, unit: str | int | None) -> Model:
        """This model for the calls of `unit`, which travel on the same wire, a turn each, and
        never with another unit's."""
        bound = copy.copy(self)
        bound._unit, bound._waiting = unit, []
        return bound

    def __call__(self, request: Any) -> Any:
        call = {"request": request}
        with self._list:
            self._waiting.append(call)
        if threading.active_count() > 2:
            time.sleep(GATHER_SECONDS)
        with self._turn:
            if "answer" not in call:
                with self._list:
                    calls, self._waiting = self._waiting, []
                requests = [each["request"] for each in calls]
                send_frame(self._wire, {"unit": self._unit, "requests": requests})
                for each, answer in zip(calls, recv_frame(self._wire), strict=True):
                    each["answer"] = answer
        return call["answer"]
