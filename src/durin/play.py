"""`rosadelmar play FOLDER`: an offered task's folder played on this computer, before it is offered.

The command's side (`main`) reads the folder's `task.toml`, makes the target as an offer makes it,
from the files its `[target]` names, and lays a room: the task's own files, its `target.zip`, its
data rows' files, and `scenario_process.py`, the file every room and agent of ours is given, which
stands in for our harness here as it does there. Then it plays the starter and each program
`[target]` names, each in a process of its own on the Python it runs on (the release's own, or
the one `--python` names), on seeds it draws: the same seeds for every program, never a grade's,
which stay ours. A program that breaks, is refused by the grading or runs past the task's deadline
for those seeds ends its own play, and the next one plays.

The room's side is this same file, run by its path in that process (`_room`): it imports nothing
of the command, so any Python with the standard library from 3.11 runs it.

Past any build, the program and the grading run as a room's processes do: `scenario_process`'s
`confine` takes their rights, so they write no file but `/dev/null` and start no process or thread,
or, for a task whose rooms run tools, write only beneath a scratch folder of their own, `$TMPDIR`.
That is Landlock's, so on Linux alone, and only where the kernel takes it; elsewhere it says it
could not. Every process a program's play starts ends with it: on Linux, wherever it went, as a
room's sweep ends what a scenario started (`_swept`), and elsewhere with its process group. A task
that builds an environment plays on this computer's own tools, and says so.

What it cannot play it refuses by name: a task that calls a model or reads runs, whose grading
only our machines can run (`task.check`). What it does not test it says: our Linux machines, our
library versions and the rest of a room. A local score is never sent anywhere: a run's first grade,
of the starter, is ours.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import traceback
import zipfile
from collections.abc import Callable
from pathlib import Path

PLAY = """\
rosadelmar play FOLDER [--seeds N] [--part feedback|holdout] [--data FOLDER] [--target FOLDER]
    [--python PYTHON] [--audit]

Plays an offered task's folder on this computer, before you offer it: its starter and each program
its [target] names, each in a process of its own, with its grading.py and the stand-in for our
harness every room of ours runs, scenario_process.py. Each program plays the same seeds, which it
draws, and it prints each one's score, or why it was refused, broke or ran past the task's deadline.
It sends nothing anywhere.

  --seeds N        how many seeds each program plays: 20 unless set
  --part P         feedback, unless holdout: the part data.part names to the grading
  --data FOLDER    where the task's [[data]] rows' files are, each found by its size and SHA-256,
                   as `rosadelmar upload` finds them
  --target FOLDER  the folder of the target's files, for a [target] in another repository; else
                   the Git repository FOLDER is in
  --python PYTHON  the Python to play on: the one that has the task's [libraries], 3.11 or newer
  --audit          check the task's data, imports and scores, repeat the starter on the same
                   seeds and try trivial answers for a [program] call. Exit 1 on audit errors.
                   Naming improved or shortcuts in [target] runs the checks and repeats the
                   starter even without --audit.

Past any build, each program and the grading run as a room's processes do: they can write no file
but /dev/null and start no process or thread, or, for a task whose rooms run tools, write only
beneath a scratch folder of their own, $TMPDIR. That takes Linux's Landlock: on a Mac, or a kernel
without it, it says it could not. A task that builds an [environment] plays on this computer's own
tools, as your PATH finds them, and says so. A task that calls a model or reads runs is refused by
name: task.check plays it on our machines. It ends with what it did not test, and with status 1
when the starter does not score or the grading itself fails.
"""
# The stand-in for our harness, beside this module: research's rooms run the same file.
SCENARIO_PROCESS = Path(__file__).with_name("scenario_process.py")
# The task's own files a room holds, beside its target.zip.
TASK_FILES = ("task.toml", "grading.py", "program_call.py")
STARTER, STARTER_FOLDER, ENTRY = "starter.py", "starter", "program.py"
# What a seed is: a whole number below 2^62.
SEEDS_BELOW = 2**62
# The Python the stand-in needs: tomllib's.
OLDEST = (3, 11)
# The tables of task.toml whose grading only our machines can play, and why.
UNPLAYABLE = {
    "model": "its grading calls a model ([model]), which only our grading reaches",
    "reads": "its data is our runs ([reads]), which only our machines are lent",
}
# What a room's processes may do, past any build, without and with tools.
LIMITS = "can write no file but /dev/null and start no process or thread"
TOOLS_LIMITS = "can write only beneath a scratch folder of their own, $TMPDIR, and start processes"
# A room runs one thread, which a library told nothing would try more of: a process confined
# without tools can start none, so OpenBLAS's second would hang it.
ONE_THREAD = {
    name: "1"
    for name in (
        "BLIS_NUM_THREADS",
        "GOMAXPROCS",
        "MKL_NUM_THREADS",
        "NUMBA_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "OMP_NUM_THREADS",
        "OMP_THREAD_LIMIT",
        "OPENBLAS_NUM_THREADS",
        "POLARS_MAX_THREADS",
        "TF_NUM_INTEROP_THREADS",
        "TF_NUM_INTRAOP_THREADS",
        "VECLIB_MAXIMUM_THREADS",
    )
}
# Whether the Python a play runs on can take a room's rights: run with scenario_process.py's path.
CONFINES = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("scenario_process", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.confine()
"""
# The last lines of a play's own output that a failure shows.
TAIL = 12
# Linux's prctl option that makes a process the parent of each orphan below it, so that
# whatever a play started stays below its first process (`_swept`).
PR_SET_CHILD_SUBREAPER = 36
# How long a play past its deadline has to end what it started, before its process group is killed.
SWEPT_SECONDS = 5
# What the room's process prints of the Python it runs on and the libraries it lacks.
PROBE = """
import importlib.metadata, json, sys
lacks = []
for name in sys.argv[1:]:
    try:
        importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        lacks.append(name)
print(json.dumps({"version": list(sys.version_info[:3]), "lacks": lacks}))
"""


class Refused(Exception):
    """What cannot be played, said to the person as it is."""


def main(argv: list[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        print(PLAY)
        return 0
    parser = argparse.ArgumentParser(prog="rosadelmar play", add_help=False)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--part", choices=("feedback", "holdout"), default="feedback")
    parser.add_argument("--data", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--audit", action="store_true")
    options = parser.parse_args(argv)
    try:
        return play(options)
    except Refused as refused:
        print(f"rosadelmar play: {refused}", file=sys.stderr)
        return 2


def play(options: argparse.Namespace) -> int:
    """Each program's play, said on stdout: the starter's first."""
    from durin import task_audit

    folder = options.folder
    if not (folder / "task.toml").is_file():
        raise Refused(f"{folder} holds no task.toml: name a task's folder")
    text = (folder / "task.toml").read_text()
    task = tomllib.loads(text)
    if found := [why for table, why in UNPLAYABLE.items() if table in task]:
        raise Refused(f"{'; '.join(found)}. Offer it and ask task.check, which plays it on ours")
    if options.seeds < 1:
        raise Refused("--seeds is 1 or more")
    python = shutil.which(options.python) or options.python
    probed = _probe(python, task_audit.distributions(task.get("libraries", {}).get("graded", [])))
    target = task.get("target", {})
    root = _target_root(folder, target, options.target)
    improved, shortcuts = target.get("improved", []), target.get("shortcuts", [])
    audit = options.audit or bool(improved or shortcuts)
    if audit:
        # The scripts can be separate from --data. Only names are needed for local imports.
        sources = {
            path.name: path.read_text() if path.name in task_audit.SCRIPTS else ""
            for path in folder.iterdir()
            if path.suffix == ".py" or path.is_dir()
        }
        static = task_audit.audit_static(text, options.data or folder, folder_files=sources)
    seeds = [random.SystemRandom().randrange(SEEDS_BELOW) for _ in range(options.seeds)]
    limit = _limit(task, options.part, len(seeds))
    entry = task.get("program", {}).get("file", ENTRY)
    version = ".".join(map(str, probed["version"]))
    tools = task.get("program", {}).get("tools", False)
    unconfined = _unconfined(python)
    print(f"{task['name']}: {len(seeds)} seeds of its {options.part} part, on Python {version}")
    if unconfined is None:
        limits = TOOLS_LIMITS if tools else LIMITS
        print(f"  past any build, each program and the grading {limits}, as in a room")
    if probed["lacks"]:
        print(
            f"  this Python lacks {', '.join(probed['lacks'])}, which [libraries] graded lists: "
            "name one that has them with --python"
        )
    if "environment" in task:
        toolchains = task["environment"].get("toolchains", [])
        named = f" ({', '.join(toolchains)})" if toolchains else ""
        print(
            f"  its [environment]{named} is not built here: its programs build and run on this "
            "computer's own tools, as your PATH finds them"
        )
    with tempfile.TemporaryDirectory(prefix="rosadelmar-play-") as scratch:
        room = Path(scratch) / "room"
        _lay_room(folder, task, root, options.data, room)
        failed = False
        scores = {}
        per_seed_seconds = None
        call = task.get("program", {}).get("call", "")
        probes = task_audit.degenerate_probes(call) if options.audit and call.isidentifier() else []
        programs = _programs(folder, target, root, entry, repeat=audit, probes=probes)
        for number, (name, files) in enumerate(programs):
            if files is None:
                print(f"  {name}: no such file")
                failed |= number == 0
                continue
            place = Path(scratch) / f"program-{number}"
            for path, data in files.items():
                (place / path).parent.mkdir(parents=True, exist_ok=True)
                (place / path).write_bytes(data)
            started = time.monotonic()
            said = _played(
                python, room, place, entry, options.part, seeds, limit, unconfined is None, tools
            )
            if number == 0 and "score" in said:
                per_seed_seconds = (time.monotonic() - started) / len(seeds)
            scores[name if number else "starter"] = said.get("score")
            print(f"  {name}: {_said(said)}")
            failed |= "failed" in said or (number == 0 and "score" not in said)
            for line in said.get("tail", []):
                print(f"      {line}")
    untested = ["our Linux machines", "our library versions"]
    if "environment" in task:
        untested.append("the task's [environment]")
    if unconfined is not None:
        untested.append(f"a room's limits, since {unconfined}")
    untested.append("a process of its own for each scenario, and no network")
    print(f"Not tested here: {', '.join(untested)}. task.check plays it on ours.")
    if audit:
        scenarios = task["scenarios"]
        played = task_audit.audit_played(
            scores,
            higher_is_better=task.get("score", {}).get("higher_is_better", True),
            improved=improved,
            shortcuts=shortcuts,
            per_seed_seconds=per_seed_seconds,
            per_room=scenarios.get("per_room"),
            max_scenarios=max(scenarios.get(part, 0) for part in ("feedback", "holdout")),
        )
        for report in (static, played):
            for warning in report["warnings"]:
                print(f"  audit warning: {warning}")
            for error in report["errors"]:
                print(f"  audit error: {error}")
            failed |= options.audit and not report["ok"]
    return 1 if failed else 0


def _unconfined(python: str) -> str | None:
    """Why ``python`` cannot take a room's rights here, or None when it can."""
    if sys.platform != "linux":
        return "they are Linux's Landlock, which this computer has not"
    done = subprocess.run(
        [python, "-I", "-c", CONFINES, str(SCENARIO_PROCESS)],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        said = done.stderr.strip().splitlines()
        return f"this computer's kernel refuses Landlock ({said[-1] if said else done.returncode})"
    return None


def _probe(python: str, graded: list[str]) -> dict:
    """The Python's version and the libraries of ``graded`` it lacks, as it says them."""
    try:
        done = subprocess.run(
            [python, "-I", "-c", PROBE, *graded], capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise Refused(f"{python} does not run: {exc}") from None
    if done.returncode:
        raise Refused(f"{python} does not run: {done.stderr.strip()[-500:]}")
    probed = json.loads(done.stdout)
    if tuple(probed["version"][:2]) < OLDEST:
        older = ".".join(map(str, probed["version"]))
        raise Refused(
            f"{python} is Python {older}, and scenario_process.py needs 3.11 or newer: name one "
            "with --python"
        )
    return probed


def _target_root(folder: Path, target: dict, named: Path | None) -> Path | None:
    """The folder the target's files are read from: the one ``--target`` names, else, for a
    target that names no repository, the Git repository the task's folder is in, as an offer reads
    the folder's own repository. None for a task with no target."""
    if not target:
        return None
    if named is not None:
        if not named.is_dir():
            raise Refused(f"{named} is not a folder")
        return named
    if "repository" in target:
        raise Refused(f"its target is in {target['repository']}: name a folder of it with --target")
    done = subprocess.run(
        ["git", "-C", str(folder), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise Refused(f"{folder} is in no Git repository: name its target's folder with --target")
    return Path(done.stdout.strip())


def _target_zip(root: Path | None, target: dict) -> bytes:
    """The target as an offer zips it: each file under the paths ``[target] files`` names, stored,
    in name order, with fixed dates (``snapshot_builder.zipped``). A link is refused, as an offer
    refuses it; Git's own folder and Python's caches are left out."""
    files: dict[str, bytes] = {}
    for name in target.get("files", []):
        top = root / name
        if not top.exists():
            raise Refused(f"the target's {name} is not in {root}")
        paths = [top] if top.is_file() else sorted(top.rglob("*"))
        for path in paths:
            relative = path.relative_to(root)
            if {".git", "__pycache__"} & set(relative.parts) or path.is_dir():
                continue
            if path.is_symlink():
                raise Refused(f"the target's {relative.as_posix()} is a link, not a file")
            files[relative.as_posix()] = path.read_bytes()
    out = tempfile.SpooledTemporaryFile()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:
        for name in sorted(files):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, files[name])
    out.seek(0)
    return out.read()


def _lay_room(folder: Path, task: dict, root: Path | None, data: Path | None, room: Path) -> None:
    """The room a program plays in: the task's own files, its target, its data rows' files, the
    public ones under ``data/`` and the private ones under ``private/`` (``task_data``), each found
    in ``data`` by its size and SHA-256, and the stand-in for our harness."""
    room.mkdir()
    for name in TASK_FILES:
        if (folder / name).is_file():
            shutil.copyfile(folder / name, room / name)
    (room / "target.zip").write_bytes(_target_zip(root, task.get("target", {})))
    shutil.copyfile(SCENARIO_PROCESS, room / SCENARIO_PROCESS.name)
    rows = task.get("data", [])
    if rows and data is None:
        raise Refused("its [[data]] rows' files are played from a folder: name it with --data")
    from durin.cli import _found

    missing, digests = [], {}
    for row in rows:
        entry = {"paths": [row["path"]], "bytes": row["bytes"], "sha256": row["sha256"]}
        found = _found(data, entry, digests)
        if found is None:
            missing.append(row["path"])
            continue
        laid = room / ("private" if row["scope"] == "private" else "data") / row["path"]
        laid.parent.mkdir(parents=True, exist_ok=True)
        laid.symlink_to(found.resolve())
    if missing:
        raise Refused(f"no file in {data} of the size and SHA-256 of {', '.join(missing)}")


def _programs(
    folder: Path, target: dict, root: Path | None, entry: str, *, repeat=False, probes=()
):
    """The starter, then each program ``[target]`` names, each its name and its files by their
    paths in its folder (its one file as ``entry``), or None for one that is not there."""
    if "starter" in target:
        path = root / target["starter"]
        starter = target["starter"]
        files = {entry: path.read_bytes()} if path.is_file() else None
    elif (folder / STARTER).is_file():
        starter, files = STARTER, {entry: (folder / STARTER).read_bytes()}
    else:
        own = folder / STARTER_FOLDER
        starter = f"{STARTER_FOLDER}/"
        files = {
            path.relative_to(own).as_posix(): path.read_bytes()
            for path in sorted(own.rglob("*"))
            if path.is_file() and "__pycache__" not in path.parts
        }
    yield starter, files or None
    if repeat:
        yield "starter_repeat", files or None
    names = (name for key in ("try", "improved", "shortcuts") for name in target.get(key, []))
    for name in dict.fromkeys(names):
        path = root / name
        yield name, {entry: path.read_bytes()} if path.is_file() else None
    for name, source in probes:
        yield name, {entry: source.encode()}


def _limit(task: dict, part: str, seeds: int) -> float:
    """The seconds a program's play may take: its seeds' share of the task's deadline for its part,
    as a room's share is, and a build's own for a task that builds."""
    resources = task.get("resources", {})
    share = resources["inference_deadline"] / task["scenarios"][part]
    return share * seeds + resources.get("wall_time", 0)


def _played(
    python: str,
    room: Path,
    place: Path,
    entry: str,
    part: str,
    seeds: list[int],
    limit: float,
    confined: bool,
    tools: bool,
) -> dict:
    """One program's play, in a process of its own (``_room``), ended with all it started past
    ``limit``: what it said, or why it said nothing, with the last lines it printed. ``confined``,
    it takes a room's rights past the program's build, with a scratch folder of its own when the
    task's rooms run ``tools``."""
    out, log = place.with_suffix(".json"), place.with_suffix(".log")
    built = place.with_name(f"{place.name}-built")
    built.mkdir()
    scratch = ""
    if confined and tools:
        scratch = str(place.with_name(f"{place.name}-scratch"))
        Path(scratch).mkdir()
    argv = [python, "-I", str(Path(__file__).resolve()), str(room), str(place / entry)]
    argv += [part, str(built), str(out), "1" if confined else "", scratch, *map(str, seeds)]
    with log.open("wb") as printed:
        process = subprocess.Popen(
            argv,
            cwd=place,
            env={**os.environ, **ONE_THREAD},
            stdin=subprocess.DEVNULL,
            stdout=printed,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            process.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            # Told to stop, it ends the play and all the play started (`_swept`).
            process.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=SWEPT_SECONDS)
            return {"hung": limit}
        finally:
            # Whatever is left in its process group is ended with it.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    # The room opens it as it starts and writes it once, as it ends.
    if out.is_file() and (written := out.read_text()):
        said = json.loads(written)
    else:
        said = {"failed": f"its process ended with status {process.returncode}, saying nothing"}
    if "score" not in said:
        said["tail"] = log.read_text(errors="replace").splitlines()[-TAIL:]
    return said


def _said(said: dict) -> str:
    """One program's play in words."""
    seed = f" on seed {said['seed']}" if said.get("seed") is not None else ""
    if "score" in said:
        return f"{said['score']:.6g} over {said['seeds']} seeds"
    if "refused" in said:
        public = f" {json.dumps(said['public'])}" if said.get("public") else ""
        return f"refused{seed}: {said['refused']}{public}"
    if "broke" in said:
        return f"broke{seed}: {said['broke']}"
    if "hung" in said:
        return f"ran past the task's deadline for these seeds, {said['hung']:.0f} s"
    return f"the grading failed{seed}: {said['failed']} (a failure of the task, not the program)"


class _Broke(BaseException):
    """The program's own failure, carried through the grading, which it may not catch."""


def _room(
    room: Path,
    entry: Path,
    part: str,
    built: Path,
    out: Path,
    confined: bool,
    scratch: Path | None,
    seeds: list[int],
) -> None:
    """A program's play in this process, as a room plays it: the task's grading and program call
    with ``scenario_process`` standing in for our harness where a room's does, and no sooner, the
    program loaded afresh for each seed, its build once, before them, for a task that builds.
    ``confined``, this process takes a room's rights once the program is built, before the grading
    is imported and the program loaded, as a room's processes take them before either, with its
    ``scratch`` folder for a task whose rooms run tools. What it says is written to ``out``, held
    open from the start: its score over the seeds, or the first seed's failure, the program's
    (``broke``, or ``refused`` by the grading) or the task's own (``failed``)."""
    sys.path[:0] = [str(room)]
    sys.path.append(str(room / "target.zip"))
    import scenario_process

    written = out.open("w")

    def said(**words) -> None:
        written.write(json.dumps(words))
        written.close()

    data = scenario_process.task_data(room)
    given = () if data is None else (data._replace(part=part),)
    try:
        calls = scenario_process.program_calls(room, built)
    except BaseException as exc:  # noqa: BLE001 - the task's own code
        return said(failed=scenario_process.describe(exc, room / "program_call.py"), seed=None)
    try:
        if calls.build is not None:
            calls.build(entry)
            if calls.check is not None:
                calls.check(entry)
    except BaseException as exc:  # noqa: BLE001 - the program's build
        return said(broke=f"its build: {scenario_process.describe(exc, entry)}", seed=None)
    if confined:
        if scratch is not None:
            os.chdir(scratch)
        scenario_process.confine(scratch)
    # As the grading's room stands in, once confined; `program_calls` stood in for the program's.
    scenario_process.stand_in_for_the_harness()
    try:
        import grading
    except BaseException as exc:  # noqa: BLE001 - the task's own code
        return said(failed=scenario_process.describe(exc, room / "grading.py"), seed=None)
    rows = []
    for seed in seeds:
        try:
            program = calls.load(entry)
        except BaseException as exc:  # noqa: BLE001 - the program's own code
            return said(broke=scenario_process.describe(exc, entry), seed=seed)

        def ask(request, program=program):
            try:
                return calls.answer(program, request)
            except BaseException as exc:  # noqa: BLE001 - the program's own code
                raise _Broke(scenario_process.describe(exc, entry)) from None

        try:
            rows.append(grading.run_scenario(seed, room / "target.zip", ask, *given))
        except _Broke as broke:
            return said(broke=str(broke), seed=seed)
        except scenario_process.CandidateInvalid as exc:
            return said(refused=str(exc), public=exc.public, seed=seed)
        except BaseException as exc:  # noqa: BLE001 - the task's own code
            return said(failed=scenario_process.describe(exc, room / "grading.py"), seed=seed)
    try:
        score = float(grading.score(rows))
    except BaseException as exc:  # noqa: BLE001 - the task's own code
        return said(failed=scenario_process.describe(exc, room / "grading.py"), seed=None)
    return said(score=score, seeds=len(seeds))


def _swept(play: Callable[[], None]) -> int:
    """On Linux, ``play`` in a child of this process, which then ends every process the play
    started that still runs, however the play ended and wherever they went, a process that left
    its session among them, as a room's sweep ends what a scenario started
    (``scenario_process.sweep``, which only a room's own pid namespace bounds). Each orphan of the
    play's becomes this process's child (``PR_SET_CHILD_SUBREAPER``), so it finds them all below
    it. Asked to stop (SIGTERM, past the deadline), it ends the play first. It runs none of the
    task's code. Elsewhere the play is this process, and what it started ends with its process
    group. Its exit status, the play's."""
    if sys.platform != "linux":
        play()
        return 0
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_CHILD_SUBREAPER)")
    child = os.fork()
    if child == 0:
        status = 1
        try:
            play()
            status = 0
        except BaseException:  # noqa: BLE001 - said in the play's log, as Python would say it
            traceback.print_exc()
        finally:
            for stream in (sys.stdout, sys.stderr):
                with contextlib.suppress(Exception):
                    stream.flush()
            os._exit(status)

    def stop(*_) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.kill(child, signal.SIGKILL)

    signal.signal(signal.SIGTERM, stop)
    status = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    while below := _below(os.getpid()):
        for pid in below:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        with contextlib.suppress(ChildProcessError):
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        time.sleep(0.01)
    return status


def _below(top: int) -> set[int]:
    """Every process below ``top`` that has not ended, as Linux's ``/proc`` says it."""
    parents = {}
    for name in filter(str.isdigit, os.listdir("/proc")):
        try:
            text = Path(f"/proc/{name}/stat").read_text()
        except (FileNotFoundError, ProcessLookupError):
            continue
        # The name is in parentheses and may hold anything; the fields after its last one are fixed.
        state, parent = text[text.rindex(")") + 2 :].split()[:2]
        if state != "Z":
            parents[int(name)] = int(parent)
    below, last = set(), {top}
    while last := {pid for pid, parent in parents.items() if parent in last} - below:
        below |= last
    return below


if __name__ == "__main__":
    room, entry, part, built, out, confined, scratch, *seeds = sys.argv[1:]
    sys.exit(
        _swept(
            lambda: _room(
                Path(room),
                Path(entry),
                part,
                Path(built),
                Path(out),
                bool(confined),
                Path(scratch) if scratch else None,
                [int(seed) for seed in seeds],
            )
        )
    )
