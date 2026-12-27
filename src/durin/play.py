"""`rosadelmar play FOLDER`: an offered task's folder played on this computer, before it is offered.

The playing is the verifier's, the package Durin carries beside itself (`release/verifier.toml`). It
reads what the task's folder defines, lays it as a room holds it, builds and grades each program in
confined processes of their own on the Python the task runs on, and audits what was played. This is
the command over it: what a person types, what is refused, and the words each play is told in.

It plays the starter and each program `[target]` names on seeds it draws: the same seeds for every
program, never a grade's, which stay ours. A program that breaks, is refused by the grading or runs
past the task's deadline for those seeds ends its own play, and the next one plays.

What it cannot play it refuses by name: a task that calls a model or reads runs, whose grading
only our machines can run (`task.check`). What it does not test it says: our Linux machines, our
library versions and the rest of a room. A local score is never sent anywhere: a run's first grade,
of the starter, is ours.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import random
import shutil
import sys
import tempfile
from collections.abc import Collection, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from verifier import VerifyOutcome, build_candidate, verify_candidate
from verifier.audit import DEGENERATE, degenerate_probes, distributions
from verifier.cli import (
    Refused,
    _audited,
    _deadline,
    _power,
    lay_room,
    named_programs,
    probe,
    target_root,
)
from verifier.confine import can_confine, settings
from verifier.engine import TIMEOUT
from verifier.program import UNGRADED, BadTask, Task, read_task
from verifier.room import TASK

PLAY = """\
rosadelmar play FOLDER [--seeds N] [--workers W] [--part feedback|holdout] [--data FOLDER]
    [--target FOLDER] [--python PYTHON] [--audit]

Plays an offered task's folder on this computer, before you offer it: its starter and each program
its [target] names, each graded by its grading.py in processes of its own. Each program plays the
same seeds, which it draws, and it prints each one's score, ± the standard error of its [score]
compare over the seeds, or why it was refused, broke or ran past the task's deadline. It sends
nothing anywhere.

The starter is a file or a folder. A program [target] names, found in the task's folder or else
in the target's, is laid over the starter's files: a file in place of the [program] file, or a
folder's files at their own paths.

  --seeds N        how many seeds each program plays: 20 unless set
  --workers W      how many seeds are played at once: a core each, all of this computer's unless set
  --part P         feedback, unless holdout: the part data.part names to the grading
  --data FOLDER    where the task's [[data]] rows' files are, each found by its size and SHA-256,
                   as `rosadelmar upload` finds them: the task's folder unless set
  --target FOLDER  the folder of the target's files, for a [target] in another repository; else
                   the Git repository FOLDER is in
  --python PYTHON  the Python to play on: the one that has the task's [libraries], 3.11 or newer
  --audit          check the task's data, imports and scores, repeat the starter on the same
                   seeds, try trivial answers for a [program] call, and say what difference so many
                   seeds can show. Exit 1 on audit errors; an audit without them ends with its
                   receipt. Naming improved or shortcuts in [target] runs the checks and repeats the
                   starter even without --audit.

Past any build, each program and the grading run as a room's processes do: they can write no file
but /dev/null and start no process or thread, or, for a task whose rooms run tools, write only
beneath a scratch folder of their own, $TMPDIR. A grading's evaluate_batch may start processes. This
uses the Mac sandbox or Linux's Landlock. Where neither is available, play says so. A task that
builds an [environment] plays on your tools, as your PATH finds them, and says so. A task that calls
a model or reads runs is refused by name: task.check plays it on our machines. It ends with what it
did not test, and with status 1 when the starter does not score or the grading itself fails, and 2
for a folder that cannot be played here.
"""
# What a seed is: a whole number below 2^62.
SEEDS_BELOW = 2**62
# The tables of task.toml whose grading only our machines can play, and why.
UNPLAYABLE = {
    "model": "its grading calls a model ([model]), which only our grading reaches",
    "reads": "its data is our runs ([reads]), which only our machines are lent",
}
# What a room's processes may do, past any build: without tools, for a grading that plays its units
# itself on all the cores, and with tools.
LIMITS = "can write no file but /dev/null and start no process or thread"
BATCH_LIMITS = "can write no file but /dev/null"
TOOLS_LIMITS = "can write only beneath a scratch folder of their own, $TMPDIR, and start processes"
# The last lines of a play's own output that a failure shows.
TAIL = 12


def main(argv: list[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        print(PLAY)
        return 0
    parser = argparse.ArgumentParser(prog="rosadelmar play", add_help=False)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--part", choices=("feedback", "holdout"), default="feedback")
    parser.add_argument("--data", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--audit", action="store_true")
    options = parser.parse_args(argv)
    try:
        return play(options)
    except (Refused, BadTask) as refused:
        print(f"rosadelmar play: {refused}", file=sys.stderr)
        return 2


def play(options: argparse.Namespace) -> int:
    """Each program's play, said on stdout: the starter's first."""
    folder = options.folder
    if not (folder / "task.toml").is_file():
        raise Refused(f"{folder} holds no task.toml: name a task's folder")
    task, document = read_task(folder), settings(folder)
    if found := [why for table, why in UNPLAYABLE.items() if table in document]:
        raise Refused(f"{'; '.join(found)}. Offer it and ask task.check, which plays it on ours")
    if options.seeds < 1 or options.workers < 1:
        raise Refused("--seeds and --workers are 1 or more")
    title = document.get("name", folder.resolve().name)
    if task.mode == UNGRADED:
        print(f"{title} has no grader, so there is nothing to score")
        return 0
    python = os.path.abspath(shutil.which(options.python) or options.python)
    graded = distributions(document.get("libraries", {}).get("graded", []))
    version, lacks = probe(python, graded)
    target = document.get("target", {})
    root = target_root(folder, target, options.target)
    audit = options.audit or bool(target.get("improved") or target.get("shortcuts"))
    seeds = [random.SystemRandom().randrange(SEEDS_BELOW) for _ in range(options.seeds)]
    limit = _deadline(document, options.part, len(seeds))
    confined = can_confine()
    print(f"{title}: {len(seeds)} seeds of its {options.part} part, on Python {version}")
    if confined:
        print(f"  past any build, each program and the grading {_limits(task)}, as in a room")
    if lacks:
        print(
            f"  this Python lacks {', '.join(lacks)}, which [libraries] graded lists: "
            "name one that has them with --python"
        )
    if "environment" in document:
        toolchains = document["environment"].get("toolchains", [])
        named = f" ({', '.join(toolchains)})" if toolchains else ""
        print(
            f"  its [environment]{named} is not built here: its programs build and run on this "
            "computer's own tools, as your PATH finds them"
        )
    call = document.get("program", {}).get("call", "")
    probes = degenerate_probes(call) if options.audit and call.isidentifier() else []
    results: dict[str, VerifyOutcome | None] = {}
    failed = False
    with tempfile.TemporaryDirectory(prefix="rosadelmar-play-") as scratch:
        room = Path(scratch) / "room"
        lay_room(folder, document, root, options.data or folder, room)
        programs = _programs(
            folder, target, root, task.entry, repeat=audit, probes=probes, task=document
        )
        for number, (name, files) in enumerate(programs):
            outcome = None
            if files is None:
                print(f"  {name}: no such file")
                failed |= number == 0
            else:
                place = Path(scratch) / f"program-{number}"
                for path, data in files.items():
                    (place / path).parent.mkdir(parents=True, exist_ok=True)
                    (place / path).write_bytes(data)
                outcome = _played(room, place, seeds, options, python, limit, confined)
                print(f"  {name}: {_said(outcome, seeds, limit)}")
                if failure := outcome.failure:
                    failed |= number == 0 or failure.kind == TASK
                    for line in (failure.stdout_tail + failure.stderr_tail).splitlines()[-TAIL:]:
                        print(f"      {line}")
            results[name if number else "starter"] = outcome
    untested = ["our Linux machines", "our library versions"]
    if "environment" in document:
        untested.append("the task's [environment]")
    if not confined:
        untested.append("room limits, which need a Mac, or Linux 6.2 or newer")
    if not confined or sys.platform == "linux":
        untested.append("full network isolation")
    print(f"Not tested here: {', '.join(untested)}. task.check plays it on ours.")
    if audit:
        reports = _audited(folder, options, task, document, results, workers=options.workers)
        for report in reports.values():
            for warning in report["warnings"]:
                print(f"  audit warning: {warning}")
            for error in report["errors"]:
                print(f"  audit error: {error}")
            failed |= options.audit and not report["ok"]
        if card := reports["played"].get("power"):
            print(f"  audit power: {_power(card, task.compare)}")
        if not failed and all(report["ok"] for report in reports.values()):
            warnings = reports["played"]["warnings"]
            print(f"  audit receipt: {_receipt(document, results['starter'], warnings, probes)}")
    return 1 if failed else 0


def _limits(task: Task) -> str:
    if task.tools:
        return TOOLS_LIMITS
    return BATCH_LIMITS if task.evaluator == "evaluate_batch" else LIMITS


def _programs(
    folder: Path,
    target: Mapping[str, Any],
    root: Path | None,
    entry: str,
    *,
    repeat: bool = False,
    probes: Sequence[tuple[str, str]] = (),
    task: Mapping[str, Any] | None = None,
) -> Iterator[tuple[str, dict[str, bytes] | None]]:
    """The starter, then each program ``target`` names and each of ``probes``: its name and its
    files by their paths, None for one that is not there (`verifier.cli.named_programs`). ``task``
    is the task's document, whose [[data]] rows' files are no program's."""
    return named_programs(folder, {**(task or {}), "target": target}, root, entry, repeat, probes)


def _played(
    room: Path,
    place: Path,
    seeds: list[int],
    options: argparse.Namespace,
    python: str,
    limit: float | None,
    confined: bool,
) -> VerifyOutcome:
    """The program at ``place``, built and graded with one deadline for the two."""
    common = {"python": python, "confine_fs": confined, "env": os.environ}
    built = place.with_name(f"{place.name}-built")
    made = build_candidate(room, place, built, cores=options.workers, timeout=limit, **common)
    if failure := made.failure:
        if failure.kind != TASK:
            failure = dataclasses.replace(failure, message=f"its build: {failure.message}")
        return VerifyOutcome(ok=False, graded=True, mode="", failure=failure)
    return verify_candidate(
        room,
        place,
        seeds,
        part=options.part,
        built_dir=made.built_dir,
        workers=options.workers,
        timeout=None if limit is None else max(0.0, limit - made.wall_seconds),
        **common,
    )


def _said(outcome: VerifyOutcome, seeds: list[int], limit: float | None) -> str:
    """One program's play in words."""
    failure = outcome.failure
    if failure is None:
        units = len(outcome.rows)
        over = _counted(units, "seed")
        if outcome.unit_ids != seeds[:units]:  # the grading makes units of its own of the seeds
            over = f"{_counted(units, 'unit')} of {_counted(len(seeds), 'seed')}"
        return f"{outcome.score:.6g}{_spread(outcome)} over {over}"
    seed = f" on seed {failure.seed}" if failure.seed is not None else ""
    if failure.kind == TASK:
        whose = "a failure of the task, not the program"
        return f"the grading failed{seed}: {failure.message} ({whose})"
    if failure.refused:
        public = f" {json.dumps(failure.public)}" if failure.public else ""
        return f"refused{seed}: {failure.message}{public}"
    if failure.kind == TIMEOUT:
        return f"ran past the task's deadline for these seeds, {limit:.0f} s"
    return f"broke{seed}: {failure.message}"


def _counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _spread(outcome: VerifyOutcome) -> str:
    """The standard error of the mean of the task's [score] compare. One row has none."""
    if outcome.marginal is None or len(outcome.rows) < 2:
        return ""
    return f" ± {outcome.marginal['standard_error']:.3g}"


def _receipt(
    document: Mapping[str, Any],
    starter: VerifyOutcome,
    warnings: Collection[str],
    probes: Collection[tuple[str, str]],
) -> str:
    """What a clean audit checked. A trivial answer that matches the starter is only warned of."""
    target, rows = document.get("target", {}), document.get("data", [])
    matched = sum(warning.startswith(DEGENERATE) for warning in warnings)
    private = sum(row.get("scope") == "private" for row in rows)
    spread = f"{error} standard error" if (error := _spread(starter)) else ""
    return (
        f"starter {starter.score:.6g}{spread} (repeat identical); "
        f"improved ({len(target.get('improved', []))}) beat it; "
        f"shortcuts rejected ({len(target.get('shortcuts', []))}, and "
        f"{len(probes) - matched} of {len(probes)} trivial answers, scored lower or refused); "
        f"[[data]] split disjoint ({len(rows) - private} public, {private} private, "
        "no shared file)"
    )
