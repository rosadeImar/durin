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
The launcher applies Seatbelt on a Mac and Landlock on Linux, before any task code runs.
A build runs separately so that its output is read-only during play. On Linux a subreaper
ends what a play started (`_swept`), and elsewhere the launcher ends its process group. A
task that builds an environment plays on this computer's own tools, and says so.

What it cannot play it refuses by name: a task that calls a model or reads runs, whose grading
only our machines can run (`task.check`). What it does not test it says: our Linux machines, our
library versions and the rest of a room. A local score is never sent anywhere: a run's first grade,
of the starter, is ours.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from collections.abc import Collection
from pathlib import Path

PLAY = """\
rosadelmar play FOLDER [--seeds N] [--part feedback|holdout] [--data FOLDER] [--target FOLDER]
    [--python PYTHON] [--audit]

Plays an offered task's folder on this computer, before you offer it: its starter and each program
its [target] names, each in a process of its own, with its grading.py and the stand-in for our
harness every room of ours runs, scenario_process.py. Each program plays the same seeds, which it
draws, and it prints each one's score, ± the standard error of its [score] compare over the seeds,
or why it was refused, broke or ran past the task's deadline. It sends nothing anywhere.

The starter is a file or a folder. A program [target] names, found in the task's folder or else
in the target's, is laid over the starter's files: a file in place of the [program] file, or a
folder's files at their own paths.

  --seeds N        how many seeds each program plays: 20 unless set
  --part P         feedback, unless holdout: the part data.part names to the grading
  --data FOLDER    where the task's [[data]] rows' files are, each found by its size and SHA-256,
                   as `rosadelmar upload` finds them
  --target FOLDER  the folder of the target's files, for a [target] in another repository; else
                   the Git repository FOLDER is in
  --python PYTHON  the Python to play on: the one that has the task's [libraries], 3.11 or newer
  --audit          check the task's data, imports and scores, repeat the starter on the same
                   seeds and try trivial answers for a [program] call. Exit 1 on audit errors;
                   an audit without them ends with its receipt. Naming improved or shortcuts in
                   [target] runs the checks and repeats the starter even without --audit.

Past any build, each program and the grading run as a room's processes do: they can write no file
but /dev/null and start no process or thread, or, for a task whose rooms run tools, write only
beneath a scratch folder of their own, $TMPDIR. This uses the Mac sandbox or Linux's Landlock.
Where neither is available, play says so. A task that builds an [environment] plays on your
tools, as your PATH finds them, and says so. A task that calls a model or reads runs is refused by
name: task.check plays it on our machines. It ends with what it did not test, and with status 1
when the starter does not score or the grading itself fails.
"""
# The stand-in for our harness, beside this module: research's rooms run the same file.
SCENARIO_PROCESS = Path(__file__).with_name("scenario_process.py")
# The task's own files a room holds, beside its target.zip.
TASK_FILES = ("task.toml", "grading.py", "program_call.py")
STARTER, STARTER_FOLDER, ENTRY = "starter.py", "starter", "program.py"
# A name a program's file or folder may have (`program_tree.path_allowed`): it begins with a
# letter, a digit or an underscore, and is no cache's. A folder's program leaves out the rest.
NAME = re.compile(r"(?!__pycache__$)[A-Za-z0-9_][A-Za-z0-9_.-]*")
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
# The last lines of a play's own output that a failure shows.
TAIL = 12
# What the room's process prints of the Python it runs on and the libraries it lacks.
PROBE = """
import importlib.metadata, json, pathlib, sys
lacks = []
for name in sys.argv[1:]:
    try:
        importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        lacks.append(name)
roots = list(dict.fromkeys([
    sys.prefix,
    sys.base_prefix,
    str(pathlib.Path(sys.executable).resolve().parents[1]),
    *(p for p in sys.path if p),
]))
print(json.dumps({"version": list(sys.version_info[:3]), "lacks": lacks, "roots": roots}))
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
    from durin.session import isolation

    folder = options.folder
    if not (folder / "task.toml").is_file():
        raise Refused(f"{folder} holds no task.toml: name a task's folder")
    text = (folder / "task.toml").read_text()
    task = tomllib.loads(text)
    if found := [why for table, why in UNPLAYABLE.items() if table in task]:
        raise Refused(f"{'; '.join(found)}. Offer it and ask task.check, which plays it on ours")
    if options.seeds < 1:
        raise Refused("--seeds is 1 or more")
    python = os.path.abspath(shutil.which(options.python) or options.python)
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
    confined = isolation.can_grade()
    print(f"{task['name']}: {len(seeds)} seeds of its {options.part} part, on Python {version}")
    if confined:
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
        # Each data row is a link. Grant its target alone, never its containing folder.
        readable = (
            Path(__file__).resolve(),
            room,
            # Itself too, since a virtual environment's Python can be a link through others.
            Path(python),
            *map(Path, probed["roots"]),
            *(path.resolve() for path in room.rglob("*") if path.is_symlink()),
        )
        failed = False
        scores = {}
        per_seed_seconds = starter_se = None
        call = task.get("program", {}).get("call", "")
        probes = task_audit.degenerate_probes(call) if options.audit and call.isidentifier() else []
        programs = _programs(folder, target, root, entry, repeat=audit, probes=probes, task=task)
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
                python,
                room,
                place,
                entry,
                options.part,
                seeds,
                limit,
                readable if confined else (),
                tools,
            )
            if number == 0 and "score" in said:
                per_seed_seconds = (time.monotonic() - started) / len(seeds)
                starter_se = said.get("se")
            scores[name if number else "starter"] = said.get("score")
            print(f"  {name}: {_said(said)}")
            failed |= "failed" in said or (number == 0 and "score" not in said)
            for line in said.get("tail", []):
                print(f"      {line}")
    untested = ["our Linux machines", "our library versions"]
    if "environment" in task:
        untested.append("the task's [environment]")
    if not confined:
        untested.append("room limits, which need a Mac, or Linux 6.7, or Linux 6.2 with bubblewrap")
    untested.append("a process of its own for each scenario")
    if not confined or sys.platform == "linux":
        untested.append("full network isolation")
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
        if not failed and static["ok"] and played["ok"]:
            # What the audit checked. A trivial answer that matches the starter is only warned of.
            matched = sum(w.startswith(task_audit.DEGENERATE) for w in played["warnings"])
            rows = task.get("data", [])
            private = sum(row["scope"] == "private" for row in rows)
            spread = "" if starter_se is None else f" ± {starter_se:.3g} standard error"
            print(
                f"  audit receipt: starter {scores['starter']:.6g}{spread} (repeat identical); "
                f"improved ({len(improved)}) beat it; shortcuts rejected ({len(shortcuts)}, and "
                f"{len(probes) - matched} of {len(probes)} trivial answers, scored lower or "
                f"refused); [[data]] split disjoint ({len(rows) - private} public, {private} "
                f"private, no shared file)"
            )
    return 1 if failed else 0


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
    folder: Path,
    target: dict,
    root: Path | None,
    entry: str,
    *,
    repeat=False,
    probes=(),
    task: dict | None = None,
):
    """The starter, then each program ``[target]`` names, each its name and its files by their
    paths in its folder, ``entry`` among them, or None for one that is not there. The starter is
    a file, laid at ``entry``, or a folder (`_tree`). A program ``[target]`` names, in the task's
    folder or else the target's, is laid over the starter's files: a file at ``entry``, or a
    folder's files at their own paths, as each trivial answer of ``probes`` is laid at ``entry``."""
    # A folder of the target holds more than a program: the task's own folder, any check program
    # `[target]` names outside `checks/`, and the files of its ``task``'s [[data]] rows.
    names = tuple(
        dict.fromkeys(
            name for key in ("try", "improved", "shortcuts") for name in target.get(key, [])
        )
    )
    rows = (task or {}).get("data", [])
    left_out = [folder.resolve(), *(root.resolve() / row["path"] for row in rows)] if root else []
    starter_out = [*left_out, *(root.resolve() / name for name in names)] if root else []
    if "starter" in target:
        starter, path = target["starter"], (root / target["starter"] if root else None)
    elif (folder / STARTER).is_file():
        starter, path = STARTER, folder / STARTER
    else:
        starter, path = f"{STARTER_FOLDER}/", folder / STARTER_FOLDER
    files = (
        None
        if path is None
        else {entry: path.read_bytes()}
        if path.is_file()
        else _tree(path, starter_out)
    )
    if files is not None and entry not in files:
        files = None
    yield starter, files
    if repeat:
        yield "starter_repeat", files
    base = files or {}
    for name in names:
        path = folder / name if (folder / name).exists() or root is None else root / name
        if path.is_file():
            yield name, {**base, entry: path.read_bytes()}
        elif patch := _tree(path, left_out):
            yield name, {**base, **patch}
        else:
            yield name, None
    for name, source in probes:
        yield name, {**base, entry: source.encode()}


def _tree(directory: Path, left_out: Collection[Path] = ()) -> dict[str, bytes]:
    """A folder's program, its files by their paths in it, as an offer takes a folder's: each
    named as a program's file may be (``NAME``), and none beneath its ``checks/``, a crate's build
    (``target/`` beside its ``Cargo.toml``) or a resolved path of ``left_out``. A link is refused,
    as an offer refuses it. A folder that is not there holds none."""
    top = directory.resolve()
    out = {top / "checks", *left_out}
    if (top / "Cargo.toml").is_file():
        out.add(top / "target")
    files = {}
    for here, folders, names in top.walk():
        folders[:] = [name for name in folders if NAME.fullmatch(name) and here / name not in out]
        for path in (here / name for name in filter(NAME.fullmatch, names)):
            relative = path.relative_to(top).as_posix()
            if path in out:
                continue
            if path.is_symlink():
                raise Refused(f"the program's {relative} is a link, not a file")
            files[relative] = path.read_bytes()
    return files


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
    readable: tuple[Path, ...],
    tools: bool,
) -> dict:
    """Build and play with one deadline. Only the build may write its output folder."""
    from durin.session import isolation

    out, log = place.with_suffix(".json"), place.with_suffix(".log")
    built = place.with_name(f"{place.name}-built")
    built.mkdir()
    deadline = time.monotonic() + limit
    stages = ("build", part) if (room / "program_call.py").is_file() else (part,)
    for stage in stages:
        building = stage == "build"
        scratch = place.with_name(f"{place.name}-{stage}") if building or tools else None
        if scratch is not None:
            scratch.mkdir()
        argv = [python, "-I", str(Path(__file__).resolve()), str(room), str(place / entry)]
        argv += [stage, str(built), "1" if readable else "", str(scratch or ""), *map(str, seeds)]
        if readable:
            writable = (() if scratch is None else (scratch,)) + ((built,) if building else ())
            fence = isolation.Fence(
                Path.home(), (*readable, place, built), writable, deny_network=True
            )
            argv = isolation.fenced(argv, fence)
        if sys.platform == "linux":
            # Only the subreaper, outside the fence, needs to see the process table.
            argv = [sys.executable, "-I", str(Path(__file__).resolve()), "--sweep", *argv]
        with log.open("ab") as printed, out.open("wb") as result:
            running = isolation.launch_process(
                argv,
                cwd=place,
                environment={**os.environ, **ONE_THREAD, "RESEARCH_ROOM_ROOT": str(room)},
                stdout=result,
                stderr=printed,
            )
            try:
                running.process.stdin.close()
                running.process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                return {"hung": limit}
            finally:
                isolation.stop_process(running)
        if written := out.read_text():
            said = json.loads(written)
        else:
            status = running.process.returncode
            said = {"failed": f"its process ended with status {status}, saying nothing"}
        if "built" not in said:
            break
    if "score" not in said:
        said["tail"] = log.read_text(errors="replace").splitlines()[-TAIL:]
    return said


def _said(said: dict) -> str:
    """One program's play in words."""
    seed = f" on seed {said['seed']}" if said.get("seed") is not None else ""
    if "score" in said:
        spread = f" ± {said['se']:.3g}" if "se" in said else ""
        return f"{said['score']:.6g}{spread} over {said['seeds']} seeds"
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
    confined: bool,
    scratch: Path | None,
    seeds: list[int],
) -> None:
    """A program's play in this process, as a room plays it: the task's grading and program call
    with ``scenario_process`` standing in for our harness where a room's does, and no sooner, the
    program loaded afresh for each seed, its build once, before them, for a task that builds.
    ``confined``, this process takes a room's rights once the program is built, before the grading
    is imported and the program loaded, as a room's processes take them before either, with its
    ``scratch`` folder for a task whose rooms run tools. What it says goes to the result descriptor
    from the launcher: its score over the seeds and their standard error (``se``), or the first
    seed's failure, the program's (``broke``, or ``refused`` by the grading) or the task's own
    (``failed``)."""
    sys.path[:0] = [str(room)]
    sys.path.append(str(room / "target.zip"))
    import scenario_process

    written = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)

    def said(**words) -> None:
        written.write(json.dumps(words))
        written.close()

    data = scenario_process.task_data(room)
    given = () if data is None else (data._replace(part=part),)
    if confined and part != "build":
        if scratch is not None:
            os.chdir(scratch)
        scenario_process.confine(scratch)
    elif scratch is not None:
        os.environ["TMPDIR"] = tempfile.tempdir = str(scratch)
    try:
        calls = scenario_process.program_calls(room, built)
    except BaseException as exc:  # noqa: BLE001 - the task's own code
        return said(failed=scenario_process.describe(exc, room / "program_call.py"), seed=None)
    try:
        if part == "build":
            if calls.build is not None:
                calls.build(entry)
            return said(built=True)
        if calls.check is not None:
            calls.check(entry)
    except BaseException as exc:  # noqa: BLE001 - the program's build
        return said(broke=f"its build: {scenario_process.describe(exc, entry)}", seed=None)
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
    # The standard error of the seeds' mean [score] compare, as a grade's judge reads it, where
    # every row holds that number.
    compare = tomllib.loads((room / "task.toml").read_text()).get("score", {}).get("compare")
    compared = [row.get(compare) if isinstance(row, dict) else None for row in rows]
    numbers = all(isinstance(v, int | float) and not isinstance(v, bool) for v in compared)
    if len(rows) < 2 or not numbers:
        return said(score=score, seeds=len(seeds))
    mean = sum(compared) / len(compared)
    variance = sum((value - mean) ** 2 for value in compared) / (len(compared) - 1)
    return said(score=score, se=math.sqrt(variance / len(compared)), seeds=len(seeds))


def _swept(command: list[str]) -> int:
    """On Linux, run a play below this subreaper so even processes that leave the play's
    session become its children. Asked to stop, end the play first, then reap its children."""
    from durin import scenario_process

    scenario_process.subreaper()
    child = subprocess.Popen(command)
    signal.signal(signal.SIGTERM, lambda *_: child.kill())
    status = child.wait()
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    scenario_process.sweep_local()
    return status


if __name__ == "__main__":
    if sys.platform == "linux" and sys.argv[1] == "--sweep":
        sys.exit(_swept(sys.argv[2:]))
    room, entry, part, built, confined, scratch, *seeds = sys.argv[1:]
    _room(
        Path(room),
        Path(entry),
        part,
        Path(built),
        bool(confined),
        Path(scratch) if scratch else None,
        [int(seed) for seed in seeds],
    )
