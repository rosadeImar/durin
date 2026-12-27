"""`rmd-verifier play FOLDER`: a task's folder played on this computer, before a search on it.

It lays the folder as a room holds it, with its target zipped from the files `[target]` names and
its data rows' files found by their size and SHA-256. Then it plays the starter, and each program
`[target]` names, on one draw of seeds, and says each one's score or why it has none.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Collection, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from verifier.audit import DEGENERATE, SCRIPTS, audit_played, audit_static, degenerate_probes
from verifier.audit import distributions as named_distributions
from verifier.confine import can_confine, settings
from verifier.engine import BuildOutcome, VerifyOutcome, build_candidate, verify_candidate
from verifier.program import (
    GRADING,
    PROGRAM_CALL,
    TARGET,
    TASK_TOML,
    UNGRADED,
    BadTask,
    Task,
    read_task,
)
from verifier.room import CANDIDATE, TASK

USAGE = """\
rmd-verifier play FOLDER [--seeds N] [--workers W] [--part feedback|holdout] [--data FOLDER]
    [--target FOLDER] [--python PYTHON] [--audit] [--json]

Plays a task's folder on this computer: its starter and each program its [target] names, on the
same seeds, which it draws. It prints each one's score, ± the standard error of its [score] compare
over the units, or why it was refused, broke or ran past the task's deadline.

The starter is a file or a folder. A program [target] names, found in the task's folder or else in
the target's, is laid over the starter's files: a file in place of the [program] file, or a
folder's files at their own paths.

  --seeds N        how many seeds each program plays: 20, or the part's count if that is less
  --workers W      how many units are played at once: a core each, all of this computer's
  --part P         feedback, unless holdout: the part the grading is told
  --data FOLDER    where the files of the task's [[data]] rows are, each found by its size and
                   SHA-256: the task's folder unless set
  --target FOLDER  the folder of the target's files, for a [target] in another repository; else
                   the Git repository FOLDER is in
  --python PYTHON  the Python to play on, 3.11 or newer: one that has the task's [libraries]
  --audit          check the task's data, imports and scores, play the starter twice, try trivial
                   answers for a [program] call, and say what difference the units can show. Exit
                   1 on an audit's error. Naming improved or shortcuts in [target] runs the checks
                   even without it
  --json           print one JSON object in place of words

Exit 0 when the starter scores, 1 when it does not or the grading itself fails, and 2 for a folder
that cannot be played here.
"""
STARTER, STARTER_FOLDER = "starter.py", "starter"
# A name a program's file or folder may have. A folder's program leaves out the rest.
NAME = re.compile(r"(?!__pycache__$)[A-Za-z0-9_][A-Za-z0-9_.-]*")
SEEDS, SEEDS_BELOW = 20, 2**62
# The tables of task.toml whose grading needs what only a service has, and why.
UNPLAYABLE = {
    "model": "its grading calls a model ([model]): play it from Python, with an ask_model of yours",
    "reads": "its data is earlier runs ([reads]), which only the service that keeps them lends",
}
PROBE = """
import importlib.metadata, json, sys
def held(name):
    try:
        return bool(importlib.metadata.distribution(name))
    except importlib.metadata.PackageNotFoundError:
        return False
print(json.dumps([sys.version_info[:3], [name for name in sys.argv[1:] if not held(name)]]))
"""


class Refused(Exception):
    """What cannot be played here, said to the person as it is."""


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help") or argv[1:2] in (["-h"], ["--help"]):
        print(USAGE)
        return 0 if argv else 2
    parser = argparse.ArgumentParser(prog="rmd-verifier", add_help=False)
    parser.add_argument("command", choices=("play",))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seeds", type=int)
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--part", choices=("feedback", "holdout"), default="feedback")
    parser.add_argument("--data", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args(argv)
    try:
        return play(options)
    except (Refused, BadTask) as refused:
        print(f"rmd-verifier play: {refused}", file=sys.stderr)
        return 2


def play(options: argparse.Namespace) -> int:
    """Play each program and say how it went, the starter first."""
    folder = options.folder
    if not (folder / TASK_TOML).is_file():
        raise Refused(f"{folder} holds no {TASK_TOML}: name a task's folder")
    task, document = read_task(folder), settings(folder)
    if found := [why for table, why in UNPLAYABLE.items() if table in document]:
        raise Refused("; ".join(found))
    if (options.seeds is not None and options.seeds < 1) or options.workers < 1:
        raise Refused("--seeds and --workers are 1 or more")
    say = (lambda *_: None) if options.json else functools.partial(print, flush=True)
    name = document.get("name", folder.resolve().name)
    if task.mode == UNGRADED:
        say(f"{name} has no grader, so there is nothing to score")
        if options.json:
            print(json.dumps({"task": name, "mode": task.mode, "programs": []}))
        return 0
    target, scenarios = document.get("target", {}), document.get("scenarios", {})
    count = scenarios.get(options.part)
    seeds = [
        random.SystemRandom().randrange(SEEDS_BELOW)
        for _ in range(options.seeds or min(SEEDS, count or SEEDS))
    ]
    python = os.path.abspath(shutil.which(options.python) or options.python)
    graded = named_distributions(document.get("libraries", {}).get("graded", []))
    version, lacks = probe(python, graded)
    root = target_root(folder, target, options.target)
    improved, shortcuts = target.get("improved", []), target.get("shortcuts", [])
    audited = options.audit or bool(improved or shortcuts)
    confined = can_confine()
    say(f"{name}: {len(seeds)} seeds of its {options.part} part, on Python {version}")
    say(f"  {task.mode} mode, {options.workers} at once; {_limits(task, confined)}")
    if lacks:
        say(f"  this Python lacks {', '.join(lacks)}, which [libraries] graded lists: --python")
    if "environment" in document:
        say("  its [environment] is not built here: this computer's own tools are used, by PATH")
    call = document.get("program", {}).get("call", "")
    probes = degenerate_probes(call) if options.audit and call.isidentifier() else []
    results: dict[str, VerifyOutcome | None] = {}
    failed = False
    with tempfile.TemporaryDirectory(prefix="verifier-play-") as scratch:
        room = Path(scratch) / "room"
        lay_room(folder, document, root, options.data or folder, room)
        options_of_all: dict[str, Any] = {
            "python": python,
            "timeout": _deadline(document, options.part, len(seeds)),
            "confine_fs": confined,
            "env": os.environ,
        }
        programs = named_programs(folder, document, root, task.entry, audited, probes)
        last: tuple[Any, BuildOutcome] | None = None
        for number, (program, files) in enumerate(programs):
            if files is None:
                say(f"  {program}: no such file")
                failed |= number == 0
                results[program] = None
                continue
            place = Path(scratch) / f"program-{number}"
            for path, content in files.items():
                (place / path).parent.mkdir(parents=True, exist_ok=True)
                (place / path).write_bytes(content)
            # The starter's repeat plays what the starter's build left.
            if last is None or last[0] != files:
                made = build_candidate(
                    room,
                    place,
                    place.with_suffix(".built"),
                    cores=options.workers,
                    **options_of_all,
                )
                last = files, made
            made = last[1]
            if made.ok:
                outcome = verify_candidate(
                    room,
                    place,
                    seeds,
                    part=options.part,
                    built_dir=made.built_dir,
                    workers=options.workers,
                    **options_of_all,
                )
            else:
                outcome = VerifyOutcome(False, True, task.mode, failure=made.failure)
            results["starter" if number == 0 else program] = outcome
            say(f"  {program}: {said(outcome)}")
            if outcome.failure is not None:
                failed |= number == 0 or outcome.failure.kind == TASK
                tail = (outcome.failure.stdout_tail + outcome.failure.stderr_tail).splitlines()
                for line in tail[-12:]:
                    say(f"      {line}")
    reports = {}
    if audited:
        reports = _audited(folder, options, task, document, results, workers=options.workers)
        for report in reports.values():
            for word in ("warning", "error"):
                for line in report[f"{word}s"]:
                    say(f"  audit {word}: {line}")
            failed |= options.audit and not report["ok"]
        if card := reports["played"].get("power"):
            say(f"  audit power: {_power(card, task.compare)}")
        if not failed and all(report["ok"] for report in reports.values()):
            say(f"  audit receipt: {_receipt(document, results, reports, len(probes))}")
    if options.json:
        print(
            json.dumps(
                {
                    "task": name,
                    "mode": task.mode,
                    "part": options.part,
                    "seeds": seeds,
                    "python": version,
                    "confined": confined,
                    "programs": [_record(each, found) for each, found in results.items()],
                    "audit": reports or None,
                    "ok": not failed,
                }
            )
        )
    return 1 if failed else 0


def _limits(task: Task, confined: bool) -> str:
    if not confined:
        return "its files are not confined, which needs a Mac or Landlock 3 (Linux 6.2)"
    if task.tools:
        return "each writes only beneath its $TMPDIR, and may start processes"
    return "each writes no file but /dev/null, and starts no process or thread"


def _deadline(document: Mapping[str, Any], part: str, seeds: int) -> float | None:
    """The seconds a program may take: its seeds' share of the task's deadline for its part, and a
    build's own for a task that builds."""
    resources = document.get("resources", {})
    count = document.get("scenarios", {}).get(part)
    if "inference_deadline" not in resources or not count:
        return None
    return resources["inference_deadline"] / count * seeds + resources.get("wall_time", 0)


def said(outcome: VerifyOutcome) -> str:
    """A program's verification in words."""
    failure = outcome.failure
    if failure is None:
        spread = f" ± {outcome.marginal['standard_error']:.3g}" if outcome.marginal else ""
        units = len(outcome.rows)
        return f"{outcome.score:.6g}{spread} over {units} unit{'s' * (units != 1)}"
    on = "" if failure.seed is None else f" on seed {failure.seed}"
    public = f" {json.dumps(failure.public)}" if failure.public else ""
    if failure.kind == TASK:
        return f"the grading failed{on}: {failure.message} (the task's failure, not the program's)"
    kind = "refused" if failure.refused and failure.kind == CANDIDATE else failure.kind
    return f"{kind}{on}: {failure.message}{public}"


def _record(name: str, outcome: VerifyOutcome | None) -> dict[str, Any]:
    if outcome is None:
        return {"program": name, "score": None, "failure": {"message": "no such file"}}
    failure = outcome.failure
    fields = ("kind", "message", "public", "seed", "refused", "stdout_tail", "stderr_tail")
    return {
        "program": name,
        "score": outcome.score,
        "marginal": outcome.marginal,
        "rows": outcome.rows,
        "unit_ids": outcome.unit_ids,
        "failure": failure and {each: getattr(failure, each) for each in fields},
        "cpu_seconds": outcome.cpu_seconds,
        "wall_seconds": outcome.wall_seconds,
        "prepare_seconds": outcome.prepare_seconds,
    }


# The audit.


def _audited(folder, options, task, document, results, *, workers: int) -> dict[str, Any]:
    """The folder's own audit, and that of what was played."""
    sources = {
        path.name: path.read_text() if path.name in SCRIPTS else "" for path in folder.iterdir()
    }
    data = options.data or folder
    static = audit_static((folder / TASK_TOML).read_text(), data, folder_files=sources)
    target, scenarios = document.get("target", {}), document.get("scenarios", {})
    starter = results.get("starter")
    seconds = groups = None
    if starter is not None and starter.ok:
        seconds = starter.evaluate_seconds * starter.workers / len(starter.rows)
        groups = starter.groups
    counts = {part: scenarios[part] for part in ("feedback", "holdout") if part in scenarios}
    played = audit_played(
        {
            name: {"score": outcome.score, "rows": outcome.rows}
            for name, outcome in results.items()
            if outcome is not None
        },
        higher_is_better=task.higher_is_better,
        improved=target.get("improved", []),
        shortcuts=target.get("shortcuts", []),
        per_seed_seconds=seconds,
        per_room=scenarios.get("per_room"),
        max_scenarios=max(counts.values(), default=None),
        compare=task.compare,
        groups=groups,
        scenarios=counts,
        workers=workers,
    )
    return {"static": static, "played": played}


def _power(card: Mapping[str, Any], compare: str | None) -> str:
    """The scorecard in words."""
    if card["mde_80"] == 0:
        return f"{card['units']} units that do not differ state no error: play more with --seeds"
    if card["program"] is None:
        words = [
            f"no improved program to compare; the starter's error is {card['marginal_se']:.3g}"
        ]
    else:
        words = [
            f"{card['program']} gains {card['delta']:.3g} ± {card['paired_se']:.3g} {compare}, "
            f"paired ({card['wins']} won, {card['ties']} tied, {card['losses']} lost)"
        ]
        if card["snr"] is not None:
            words.append(
                f"{card['snr']:.1f} standard errors; pairing divides the variance by "
                f"{card['variance_reduction']:.3g}"
            )
    words.append(f"{card['units']} units find {card['mde_80']:.3g} four times in five")
    for part, least in card["mde_80_by_part"].items():
        seconds = card.get("seconds_by_part", {}).get(part)
        takes = "" if seconds is None else f", in about {seconds:.3g} s here"
        words.append(f"all of {part} finds {least:.3g}{takes}")
    return "; ".join(words)


def _receipt(document, results, reports, probes: int) -> str:
    """What a clean audit checked. A trivial answer that matches the starter is only warned of."""
    warned = sum(each.startswith(DEGENERATE) for each in reports["played"]["warnings"])
    target, rows = document.get("target", {}), document.get("data", [])
    private = sum(row.get("scope") == "private" for row in rows)
    starter = results["starter"]
    error = "" if not starter.marginal else f" ± {starter.marginal['standard_error']:.3g}"
    return (
        f"starter {starter.score:.6g}{error}, the same twice; improved "
        f"({len(target.get('improved', []))}) beat it; shortcuts "
        f"({len(target.get('shortcuts', []))}) and {probes - warned} of {probes} trivial answers "
        f"scored lower or were refused; {len(rows) - private} public and {private} private rows "
        "share no file"
    )


# The task's folder, as a room and its programs.


def probe(python: str, wanted: Sequence[str]) -> tuple[str, list[str]]:
    """The Python's version, and the distributions of `wanted` it lacks, as it says them."""
    try:
        done = subprocess.run(
            [python, "-I", "-c", PROBE, *wanted], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise Refused(f"{python} does not run: {exc}") from None
    version, lacks = json.loads(done.stdout)
    if version < [3, 11]:
        raise Refused(f"{python} is older than Python 3.11: name one with --python")
    return ".".join(map(str, version)), lacks


def target_root(folder: Path, target: Mapping[str, Any], named: Path | None) -> Path | None:
    """The folder the target's files are read from: the one `--target` names, else, for a target
    that names no repository, the Git repository the task's folder is in."""
    if not target:
        return None
    if named is not None:
        if not named.is_dir():
            raise Refused(f"{named} is not a folder")
        return named
    if "repository" in target:
        raise Refused(f"its target is in {target['repository']}: name a folder of it with --target")
    top = ["git", "-C", str(folder), "rev-parse", "--show-toplevel"]
    done = subprocess.run(top, capture_output=True, text=True, check=False)
    if done.returncode:
        raise Refused(f"{folder} is in no Git repository: name its target's folder with --target")
    return Path(done.stdout.strip())


def target_zip(root: Path | None, target: Mapping[str, Any], out: Path) -> None:
    """The target's files as one archive: each under the paths `[target] files` names, stored, in
    name order, with fixed dates, so that the same files make the same bytes."""
    files: dict[str, Path] = {}
    for name in target.get("files", []):
        top = root / name
        if not top.exists():
            raise Refused(f"the target's {name} is not in {root}")
        for path in [top] if top.is_file() else sorted(top.rglob("*")):
            relative = path.relative_to(root)
            if {".git", "__pycache__"} & set(relative.parts) or path.is_dir():
                continue
            if path.is_symlink():
                raise Refused(f"the target's {relative.as_posix()} is a link, not a file")
            files[relative.as_posix()] = path
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:
        for name in sorted(files):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, files[name].read_bytes())


def lay_room(
    folder: Path, document: Mapping[str, Any], root: Path | None, data: Path, room: Path
) -> None:
    """The task as `verify_candidate` takes it: its own files, its target, and its data rows'
    files, the public ones under `data/` and the private ones under `private/`."""
    room.mkdir()
    for name in (TASK_TOML, GRADING, PROGRAM_CALL):
        if (folder / name).is_file():
            shutil.copyfile(folder / name, room / name)
    target_zip(root, document.get("target", {}), room / TARGET)
    missing, digests = [], {}
    for row in document.get("data", []):
        found = find_row(data, row, digests)
        if found is None:
            missing.append(row["path"])
            continue
        laid = room / ("private" if row.get("scope") == "private" else "data") / row["path"]
        laid.parent.mkdir(parents=True, exist_ok=True)
        laid.symlink_to(found.resolve())
    if missing:
        raise Refused(
            f"{data} holds no file of the size and SHA-256 of {', '.join(missing)}: name the "
            "folder that does with --data"
        )


def find_row(data: Path, row: Mapping[str, Any], digests: dict[Path, str]) -> Path | None:
    """The file of a data row in `data`: at its own path, or wherever its bytes lie."""
    own = data / row["path"]
    if "sha256" not in row:
        return own if own.is_file() else None
    beside = (Path(top) / name for top, _, names in os.walk(data) for name in names)
    for path in (own, *beside):
        if path.is_file() and row.get("bytes", path.stat().st_size) == path.stat().st_size:
            if path not in digests:
                with path.open("rb") as opened:
                    digests[path] = hashlib.file_digest(opened, "sha256").hexdigest()
            if digests[path] == row["sha256"]:
                return path
    return None


def named_programs(
    folder: Path,
    document: Mapping[str, Any],
    root: Path | None,
    entry: str,
    repeat: bool,
    probes: Sequence[tuple[str, str]] = (),
) -> Iterator[tuple[str, dict[str, bytes] | None]]:
    """The starter, again when `repeat` says so, and each program `[target]` names: its name and
    its files by their paths, None for one that is not there. A program is laid over the starter's
    files: a file at `entry`, a folder's files at their own paths."""
    target = document.get("target", {})
    names = dict.fromkeys(
        name for key in ("try", "improved", "shortcuts") for name in target.get(key, [])
    )
    # A folder of the target may hold more than a program: the task's own folder, the files of its
    # data rows, and, beside the starter, the programs it is checked with.
    left_out = [folder.resolve()]
    if root is not None:
        left_out += [(root / row["path"]).resolve() for row in document.get("data", [])]
    if "starter" in target:
        starter, path = target["starter"], root / target["starter"]
    elif (folder / STARTER).is_file():
        starter, path = STARTER, folder / STARTER
    else:
        starter, path = f"{STARTER_FOLDER}/", folder / STARTER_FOLDER
        left_out.remove(folder.resolve())
    if path.is_file():
        files = {entry: path.read_bytes()}
    else:
        checks = [] if root is None else [(root / name).resolve() for name in names]
        files = program_files(path, [*left_out, *checks])
    if entry not in files:
        files = None
    yield starter, files
    if repeat:
        yield "starter_repeat", files
    base = files or {}
    for name in names:
        path = folder / name if (folder / name).exists() or root is None else root / name
        if path.is_file():
            yield name, {**base, entry: path.read_bytes()}
        else:
            over = program_files(path, [each for each in left_out if not path.is_relative_to(each)])
            yield name, {**base, **over} if over else None
    for name, source in probes:
        yield name, {**base, entry: source.encode()}


def program_files(folder: Path, left_out: Collection[Path] = ()) -> dict[str, bytes]:
    """A folder's program: its files by their paths in it, but what no program's file is named,
    its `checks/`, a crate's build and what is `left_out`. One that is not there holds none."""
    top = folder.resolve()
    out = {top / "checks", *left_out}
    if (top / "Cargo.toml").is_file():
        out.add(top / "target")
    files = {}
    for here, folders, names in os.walk(top):
        at = Path(here)
        folders[:] = [name for name in folders if NAME.fullmatch(name) and at / name not in out]
        for path in (at / name for name in names if NAME.fullmatch(name) and at / name not in out):
            relative = path.relative_to(top).as_posix()
            if path.is_symlink():
                raise Refused(f"the program's {relative} is a link, not a file")
            files[relative] = path.read_bytes()
    return files
