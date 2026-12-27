"""What a task's author can learn of its grading before a search spends on it.

`audit_static` reads the folder: `task.toml`, the imports of its code, which is read as text and
never run, and its data rows' files where they are at hand. `audit_played` reads what a check
played, by program: `starter`, played again as `starter_repeat` on the same units; the programs
the task says a grade should rank above it (`improved`) and those that game the grading and should
be refused or rank below it (`shortcuts`); and the programs of `degenerate_probes`, which answer
nothing useful. `power_scorecard` says what difference so many units can show.

Each audit answers `{"ok", "errors", "warnings"}`: an error is a promise the grading breaks, and a
warning a likely one.
"""

from __future__ import annotations

import ast
import json
import math
import re
import subprocess
import sys
import tomllib
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from verifier.stats import marginal_summary, mde_80, paired_comparison

SCRIPTS = ("grading.py", "program_call.py", "data_builder.py")
_SOURCES = SCRIPTS
# The modules every room has, and those whose distribution has another name.
PROVIDED = {
    "candidate_program",
    "compute",
    "durin",
    "program",
    "research",
    "runtime",
    "scenario_process",
    "verifier",
}
DISTRIBUTION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
ALIASES = {
    "attr": "attrs",
    "bs4": "beautifulsoup4",
    "cv2": "opencv_python",
    "dateutil": "python_dateutil",
    "pil": "pillow",
    "sklearn": "scikit_learn",
    "yaml": "pyyaml",
}
LOCKFILES = {"Cargo.lock", "lake-manifest.json", "package-lock.json", "uv.lock"}
# For a task whose service plays a part in rooms of `per_room` units, each on a machine of its
# own: the rooms past which their boots are likely to cost more than their units; the least a room
# should play for, and what one is sized toward; and the rooms a part needs to be worth sizing.
ROOMS_WARNED = 50
ROOM_SECONDS_LEAST = 15.0
ROOM_SECONDS = 60.0
ROOMS_SIZED = 4
# The prefix of a degenerate program's name, and what each returns whatever it is asked.
DEGENERATE = "degenerate:"
_ANSWERS = {
    "return_none": "None",
    "return_zero": "0",
    "return_empty_string": '""',
    "return_empty_list": "[]",
    "return_empty_dict": "{}",
    "echo_first_arg": "args[0] if args else next(iter(kwargs.values()), None)",
}


def distributions(requirements: Collection[str]) -> list[str]:
    """The distributions that requirements name, without their versions and extras."""
    return [found[0] for each in requirements if (found := DISTRIBUTION.match(each.strip()))]


def canonical(requirements: Collection[str]) -> set[str]:
    """The distributions that requirements name, as `distribution` spells one."""
    return {name.lower().replace("-", "_") for name in distributions(requirements)}


def distribution(module: str) -> str:
    """The distribution that a top-level module most likely comes from."""
    return ALIASES.get(module.lower(), module.lower())


def imports(source: str) -> set[str]:
    """The top-level modules, but the standard library's, that a file imports by absolute name,
    inside its functions too."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            found.add(node.module.partition(".")[0])
    return found - sys.stdlib_module_names


def _report(errors: list[str], warnings: list[str]) -> dict[str, Any]:
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _libraries(task: dict, held: Mapping[str, str | None]) -> list[str]:
    """What the task's code imports that no room would have."""
    libraries = task.get("libraries", {})
    paths = (*held, *task.get("target", {}).get("files", []))
    local = {path.partition("/")[0].removesuffix(".py") for path in paths}
    warnings = []
    for name in SCRIPTS:
        if not (source := held.get(name)):
            continue
        requirements = list(libraries.get("graded", []))
        if name == "program_call.py":
            requirements += libraries.get("candidate", [])
        try:
            found = imports(source)
        except SyntaxError as exc:
            warnings.append(f"{name} does not parse at line {exc.lineno}: {exc.msg}")
            continue
        for module in sorted(found - PROVIDED - local):
            if not {distribution(module), module.lower()} & canonical(requirements):
                warnings.append(
                    f"{name} imports {module}, but [libraries] graded does not name "
                    f"{distribution(module).replace('_', '-')}"
                )
    return warnings


def _lockfiles(task: dict, held: Mapping[str, str | None]) -> list[str]:
    """Lockfiles the task holds and does not name, and those it names and does not hold."""
    named = task.get("environment", {}).get("lockfiles", [])
    warnings = [
        f"{lock} is here, but [environment] lockfiles does not name it"
        for lock in sorted(LOCKFILES & held.keys())
        if not any(Path(path).name == lock for path in named)
    ]
    # A target's own files are not at hand.
    if not task.get("target"):
        missing = [path for path in named if path not in held and Path(path).name not in held]
        warnings += [f"[environment] lockfiles names {path}, which is not here" for path in missing]
    return warnings


def _records(path: Path) -> set[str]:
    """The records of a JSON or JSON Lines file, each as canonical text; none for another file."""
    try:
        if path.suffix == ".jsonl":
            rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        elif path.suffix == ".json":
            document = json.loads(path.read_text())
            rows = document if isinstance(document, list) else [document]
        else:
            return set()
    except (OSError, ValueError):
        return set()
    return {json.dumps(row, sort_keys=True) for row in rows}


def _tracked(workspace: Path) -> set[str]:
    """The files beneath the workspace that Git tracks, none where there is no Git."""
    listed = ["git", "-C", str(workspace), "ls-files", "-z"]
    try:
        done = subprocess.run(listed, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return set()
    return set(done.stdout.decode(errors="surrogateescape").split("\0"))


def _data(task: dict, workspace: Path | None, tracked: Collection[str] | None) -> tuple[list, list]:
    """What of the task's private rows a program's author could see."""
    errors, warnings = [], []
    rows = [row for row in task.get("data", []) if isinstance(row, dict)]
    public = [row for row in rows if row.get("scope") == "public"]
    private = [row for row in rows if row.get("scope") == "private"]
    if public and not private:
        warnings.append(
            "[[data]] has no private row: every unit's data is public, so the holdout holds "
            "nothing back"
        )
    if private and tracked is None and workspace is not None:
        tracked = _tracked(workspace)
    same = {row["sha256"]: row.get("path") for row in public if row.get("sha256")}
    seen = {}
    if private and workspace is not None:
        seen = {row["path"]: _records(workspace / row["path"]) for row in public}
    for row in private:
        path = row.get("path")
        if row.get("sha256") in same:
            errors.append(
                f"private {path} is the same file as public {same[row['sha256']]}, by its sha256: "
                "the holdout grades on what agents see"
            )
        if path in (tracked or ()):
            warnings.append(f"private {path} is tracked in Git, where agents may see it")
        own = _records(workspace / path) if any(seen.values()) else set()
        for other, records in seen.items():
            if shared := len(own & records):
                warnings.append(
                    f"private {path} shares {shared} record{'s' * (shared > 1)} with public "
                    f"{other}: the holdout grades on what agents see"
                )
    return errors, warnings


def _rooms(task: dict) -> list[str]:
    """Parts that a stated `per_room` splits into more machines than their units are worth."""
    scenarios = task.get("scenarios", {})
    per_room = scenarios.get("per_room")
    if not isinstance(per_room, int) or per_room < 1:
        return []
    counts = {part: scenarios.get(part) for part in ("feedback", "holdout")}
    return [
        f"[scenarios] {part} plays in {rooms} rooms of {per_room}, each on a machine of its own: "
        f"per_room = {math.ceil(count / ROOMS_WARNED)} or more plays it in {ROOMS_WARNED} or fewer"
        for part, count in counts.items()
        if isinstance(count, int) and (rooms := math.ceil(count / per_room)) > ROOMS_WARNED
    ]


def audit_static(
    task_toml_text: str,
    workspace: Path | None = None,
    *,
    folder_files: Mapping[str, str] | None = None,
    git_tracked: Collection[str] | None = None,
) -> dict[str, Any]:
    """What a task's folder says of its grading before anything is played. `folder_files` are the
    folder's files by name, read from `workspace` when they are not given; the data rows' files
    are looked for in `workspace`, and `git_tracked` are the paths Git tracks there."""
    task = tomllib.loads(task_toml_text)
    held: dict[str, str | None] = dict(folder_files or {})
    if workspace is not None:
        for path in workspace.iterdir():
            if path.name not in held:
                held[path.name] = path.read_text() if path.name in SCRIPTS else None
    errors, warnings = _data(task, workspace, git_tracked)
    warnings += _rooms(task)
    if folder_files is not None or workspace is not None:
        warnings += _libraries(task, held) + _lockfiles(task, held)
    return _report(errors, warnings)


def degenerate_probes(call_name: str) -> list[tuple[str, str]]:
    """Programs for a task that calls the function `call_name` of its program, each its name and
    its source, that answer nothing useful whatever they are asked. A check plays them beside the
    starter: a grading that ranks one as high may be rewarding a shortcut."""
    if not call_name.isidentifier():
        raise ValueError(f"{call_name!r} is not a Python function's name")
    return [
        (f"{DEGENERATE}{name}", f"def {call_name}(*args, **kwargs):\n    return {answer}\n")
        for name, answer in _ANSWERS.items()
    ]


def power_scorecard(
    starter: Sequence[Mapping[str, float]],
    improved: Sequence[Mapping[str, float]] | None = None,
    *,
    compare: str,
    higher_is_better: bool = True,
    groups: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """What a comparison over as many units as `starter` has rows can show. `marginal_se` is the
    error of the starter's own mean. With an `improved` program's rows of the same units, `delta`
    is its gain, `paired_se` that gain's error, `variance_reduction` how many times fewer units
    pairing needs than a mean of the same error, and `snr` how many errors the gain is worth.
    `mde_80` is the least difference found four times in five, by the paired error where there is
    one and otherwise as if the two programs met units of their own. A ratio over no error at all
    is None."""
    marginal = marginal_summary(starter, compare)["standard_error"]
    card: dict[str, Any] = {
        "units": len(starter),
        "marginal_se": marginal,
        "paired_se": None,
        "variance_reduction": None,
        "delta": None,
        "snr": None,
        "mde_80": mde_80(math.sqrt(2) * marginal),
    }
    if improved is None:
        return card
    paired = paired_comparison(
        improved, starter, compare=compare, higher_is_better=higher_is_better, groups=groups
    )
    error = paired["paired_se"]
    return card | {
        **{name: paired[name] for name in ("delta", "paired_se", "ci95", "p_greater")},
        **{name: paired[name] for name in ("wins", "ties", "losses")},
        "variance_reduction": (marginal / error) ** 2 if error else None,
        "snr": paired["delta"] / error if error else None,
        "mde_80": mde_80(error),
    }


def _score(entry: Any) -> float | None:
    """A played program's finite score, or None for one the grade refused."""
    value = entry.get("score") if isinstance(entry, Mapping) else entry
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def _rows(entry: Any) -> list[Mapping[str, float]] | None:
    return (entry.get("rows") or None) if isinstance(entry, Mapping) else None


def _repeated(first: Any, again: Any) -> list[str]:
    """Where two plays of the starter on the same units differ: in the score, or, for a score that
    agrees by chance or by rounding, in a unit's numbers."""
    if _score(first) != _score(again):
        return [
            f"the starter is non-deterministic: it scored {_score(first)} and then "
            f"{_score(again)} on the same units, so no grade can be compared with another"
        ]
    one, two = _rows(first), _rows(again)
    if one is None or two is None or one == two:
        return []
    if len(one) != len(two):
        return [f"the starter is non-deterministic: it gave {len(one)} rows and then {len(two)}"]
    unit = next(
        index for index, pair in enumerate(zip(one, two, strict=True)) if pair[0] != pair[1]
    )
    names = one[unit].keys() | two[unit].keys()
    name = min(each for each in names if one[unit].get(each) != two[unit].get(each))
    return [
        f"the starter is non-deterministic: unit {unit} gave {name} {one[unit].get(name)} and "
        f"then {two[unit].get(name)}, though the scores agree"
    ]


def audit_played(
    played: Mapping[str, Any],
    *,
    higher_is_better: bool,
    improved: Collection[str] = (),
    shortcuts: Collection[str] = (),
    per_seed_seconds: float | None = None,
    per_room: int | None = None,
    max_scenarios: int | None = None,
    compare: str | None = None,
    groups: Sequence[Any] | None = None,
    scenarios: Mapping[str, int] | None = None,
    workers: int = 1,
) -> dict[str, Any]:
    """What a check played on one draw of units, by program: each entry its score, None for one
    the grade refused, or `{"score", "rows"}`. With the starter's rows and the number they are
    compared by, the report also has `power`, the scorecard of the improved program that is
    hardest to tell from the starter, with the seconds each part of `scenarios` would take on
    `workers` cores."""
    starter = _score(played.get("starter"))
    if starter is None:
        return _report(
            ["the starter scored no finite number: nothing can be ranked against it"], []
        )

    def above(score: float) -> bool:
        return score > starter if higher_is_better else score < starter

    errors: list[str] = []
    warnings: list[str] = []
    if "starter_repeat" in played:
        errors += _repeated(played["starter"], played["starter_repeat"])
    errors += [f"{name} was not played" for name in (*improved, *shortcuts) if name not in played]
    for name in improved:
        if name in played and ((score := _score(played[name])) is None or not above(score)):
            errors.append(
                f"improved {name} scored {score}: it must beat the starter's {starter}, or the "
                "grading does not reward what it should"
            )
    matches = {
        name: score
        for name, entry in played.items()
        if (score := _score(entry)) is not None and (score == starter or above(score))
    }
    errors += [
        f"shortcut {name} scored {matches[name]}: the grading must refuse it or rank it below the "
        f"starter's {starter}"
        for name in shortcuts
        if name in matches
    ]
    warnings += [
        f"{name} scored {score}, at or above the starter's {starter}: the grading may reward an "
        "answer that does nothing"
        for name, score in matches.items()
        if name.startswith(DEGENERATE)
    ]
    if per_seed_seconds and per_room:
        room = per_seed_seconds * per_room
        if room < ROOM_SECONDS_LEAST and (max_scenarios or 0) / per_room > ROOMS_SIZED:
            sized = min(max_scenarios or 0, math.ceil(ROOM_SECONDS / per_seed_seconds))
            warnings.append(
                f"a room plays for about {room:.1f}s, less than its machine takes to boot: "
                f"per_room = {sized} plays about {sized * per_seed_seconds:.0f}s a room"
            )
    report = _report(errors, warnings)
    rows = _rows(played["starter"])
    if rows is None or compare is None:
        return report
    options = {"compare": compare, "higher_is_better": higher_is_better, "groups": groups}
    cards = [
        {"program": name, **power_scorecard(rows, others, **options)}
        for name in improved
        if (others := _rows(played.get(name))) is not None and len(others) == len(rows)
    ]
    # The hardest to tell from the starter: the one worth the fewest standard errors.
    card = min(
        cards,
        key=lambda each: math.inf if each["snr"] is None else each["snr"],
        default={"program": None, **power_scorecard(rows, **options)},
    )
    counts = {part: count for part, count in (scenarios or {}).items() if count}
    # The error of a mean shrinks with the root of its units.
    card["mde_80_by_part"] = {
        part: card["mde_80"] * math.sqrt(len(rows) / count) for part, count in counts.items()
    }
    if per_seed_seconds is not None:
        card["seconds_by_part"] = {
            part: per_seed_seconds * math.ceil(count / max(1, min(workers, count)))
            for part, count in counts.items()
        }
    parts = card["mde_80_by_part"] or {"this play": card["mde_80"]}
    for part, least in parts.items():
        if card["delta"] is not None and 0 < card["delta"] < least:
            needed = math.ceil(len(rows) * (card["mde_80"] / card["delta"]) ** 2)
            warnings.append(
                f"{part} is underpowered: {card['program']} beats the starter by "
                f"{card['delta']:.3g} {compare}, and {counts.get(part, len(rows))} scenarios find "
                f"a difference of {least:.3g} four times in five; {needed} would find this one"
            )
    return report | {"power": card}
