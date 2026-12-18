"""Checks on a task's files and on the scores of programs played on the same seeds.

Only the standard library is needed. The checks read the task's code as text and never run it.
"""

from __future__ import annotations

import ast
import json
import math
import re
import subprocess
import sys
import tomllib
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

ROOMS_WARNED = 50
ROOM_SECONDS_LEAST = 15.0
ROOM_SECONDS = 60.0
ROOMS_SIZED = 4
DEGENERATE = "degenerate:"

SCRIPTS = ("grading.py", "program_call.py", "data_builder.py")
PROVIDED = {"research", "runtime", "candidate_program", "program", "scenario_process"}
DISTRIBUTION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
ALIASES = {
    "pil": "pillow",
    "yaml": "pyyaml",
    "sklearn": "scikit_learn",
    "cv2": "opencv_python",
    "bs4": "beautifulsoup4",
    "attr": "attrs",
    "dateutil": "python_dateutil",
}


def distributions(requirements: Collection[str]) -> list[str]:
    """The distribution names, without version constraints or extras."""
    return [match[0] for name in requirements if (match := DISTRIBUTION.match(name.strip()))]


def _imports(source: str) -> set[str]:
    """The roots of absolute imports, including imports inside functions."""
    roots = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            roots.add(node.module.partition(".")[0])
    return roots - sys.stdlib_module_names - PROVIDED


def _libraries(task: dict, workspace: Path | None, folder_files: Mapping[str, str]) -> list[str]:
    """Imports that the room would have to find outside the task and its target."""
    libraries = task.get("libraries", {})
    local = {
        path.partition("/")[0].removesuffix(".py")
        for path in (*folder_files, *task.get("target", {}).get("files", []))
        if "/" in path or path.endswith(".py") or "." not in path
    }
    warnings = []
    for name in SCRIPTS:
        source = folder_files.get(name)
        if source is None and workspace and (workspace / name).is_file():
            source = (workspace / name).read_text(encoding="utf-8")
        if not source:
            continue
        requirements = libraries.get("graded", [])
        if name == "program_call.py":
            requirements = requirements + libraries.get("candidate", [])
        declared = {dist.lower().replace("-", "_") for dist in distributions(requirements)}
        try:
            imports = _imports(source)
        except SyntaxError as exc:
            warnings.append(f"Cannot check imports in {name} at line {exc.lineno}: {exc.msg}")
            continue
        for module in sorted(imports - local):
            if workspace and (
                (workspace / f"{module}.py").is_file() or (workspace / module).is_dir()
            ):
                continue
            root = module.lower()
            package = ALIASES.get(root, root)
            if package not in declared and root not in declared:
                warnings.append(
                    f"{name} imports {module}, but [libraries] graded does not list "
                    f"{package.replace('_', '-')}"
                )
    return warnings


def _records(workspace: Path, name: str) -> set[str]:
    """Canonical records where the file is available as JSON or JSON lines."""
    path = workspace / name
    if path.suffix not in {".json", ".jsonl"}:
        return set()
    try:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".jsonl":
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            value = json.loads(text)
            rows = value if isinstance(value, list) else [value]
    except (OSError, ValueError):
        return set()
    return {json.dumps(row, sort_keys=True) for row in rows}


def _tracked(workspace: Path) -> set[str]:
    """Paths relative to the workspace, which may itself be a folder in a repository."""
    root = workspace.resolve()
    if not any((path / ".git").exists() for path in (root, *root.parents)):
        return set()
    try:
        done = subprocess.run(
            ["git", "-C", str(workspace), "ls-files", "-z"], capture_output=True, check=False
        )
    except OSError:
        return set()
    if done.returncode:
        return set()
    return set(done.stdout.decode(errors="surrogateescape").split("\0"))


def audit_static(
    task_toml_text: str,
    workspace: Path | None = None,
    *,
    folder_files: Mapping[str, str] | None = None,
    git_tracked: Collection[str] | None = None,
) -> dict[str, Any]:
    """What can be checked before playing, with local data files when available."""
    task = tomllib.loads(task_toml_text)
    errors, warnings = [], []
    rows = task.get("data", [])
    public = [row for row in rows if row["scope"] == "public"]
    private = [row for row in rows if row["scope"] == "private"]
    if public and not private:
        warnings.append("All [[data]] is public. Keep holdout data private.")
    if private and git_tracked is None and workspace:
        git_tracked = _tracked(workspace)
    public_hashes = {row["sha256"]: row["path"] for row in public if row.get("sha256")}
    records = {}
    if private and workspace:
        records = {row["path"]: _records(workspace, row["path"]) for row in public}
    for row in private:
        name = row["path"]
        if row.get("sha256") in public_hashes:
            other = public_hashes[row["sha256"]]
            errors.append(f"Private {name} has the same sha256 as public {other}")
        if git_tracked and name in git_tracked:
            warnings.append(f"Private {name} is tracked in Git. Remove private data from Git.")
        if records:
            own = _records(workspace, name)
            for other, visible in records.items():
                if overlap := len(own & visible):
                    records_word = "record" if overlap == 1 else "records"
                    warnings.append(
                        f"Private {name} shares {overlap} {records_word} with public {other}"
                    )

    scenarios = task.get("scenarios", {})
    per_room = scenarios.get("per_room")
    if per_room:
        for part in ("feedback", "holdout"):
            count = scenarios.get(part, 0)
            rooms = math.ceil(count / per_room)
            if rooms > ROOMS_WARNED:
                warnings.append(
                    f"{part} plays in {rooms} rooms. Try [scenarios] per_room = "
                    f"{math.ceil(count / ROOMS_WARNED)} or more."
                )
    warnings.extend(_libraries(task, workspace, folder_files or {}))
    lockfiles = task.get("environment", {}).get("lockfiles", [])
    if lockfiles and (folder_files is not None or workspace is not None) and not task.get("target"):
        for name in lockfiles:
            in_folder = folder_files is not None and name in folder_files
            in_workspace = workspace is not None and (workspace / name).is_file()
            if not (in_folder or in_workspace):
                warnings.append(f"[environment] lockfiles names {name}, which is missing")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def degenerate_probes(call_name: str) -> list[tuple[str, str]]:
    """Programs that answer without solving the task."""
    if not call_name.isidentifier():
        raise ValueError(f"{call_name!r} is not a Python function's name")
    return [
        (DEGENERATE + name, f"def {call_name}(*args, **kwargs):\n    return {answer}\n")
        for name, answer in (
            ("return_none", "None"),
            ("return_zero", "0"),
            ("return_empty_string", "''"),
            ("return_empty_list", "[]"),
            ("return_empty_dict", "{}"),
            ("echo_first_arg", "args[0] if args else next(iter(kwargs.values()), None)"),
        )
    ]


def _score(entry: Any) -> float | None:
    value = entry.get("score") if isinstance(entry, Mapping) else entry
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def audit_played(
    played: Mapping[str, Any],
    *,
    higher_is_better: bool,
    improved: Collection[str] = (),
    shortcuts: Collection[str] = (),
    per_seed_seconds: float | None = None,
    per_room: int | None = None,
    max_scenarios: int | None = None,
) -> dict[str, Any]:
    """Check scores on a common draw. None means a program played and did not score."""
    errors, warnings = [], []
    starter = _score(played.get("starter"))
    if "starter_repeat" in played and _score(played["starter_repeat"]) != starter:
        errors.append(
            f"The starter is non-deterministic on the same seeds: "
            f"{starter} then {_score(played['starter_repeat'])}"
        )
    if starter is None:
        errors.append("The starter needs a finite score")

    def beats(left: float, right: float) -> bool:
        return left > right if higher_is_better else left < right

    for name in improved:
        score = _score(played.get(name))
        if name not in played:
            errors.append(f"[target] improved {name} was not played")
        elif starter is not None and (score is None or not beats(score, starter)):
            errors.append(f"[target] improved {name} ({score}) must beat the starter ({starter})")
    for name in shortcuts:
        score = _score(played.get(name))
        if name not in played:
            errors.append(f"[target] shortcuts {name} was not played")
        elif starter is not None and score is not None and not beats(starter, score):
            errors.append(
                f"[target] shortcut {name} ({score}) must be refused or score worse "
                f"than the starter ({starter})"
            )
    if starter is not None:
        for name, raw in played.items():
            score = _score(raw)
            if (
                name.startswith(DEGENERATE)
                and score is not None
                and (score == starter or beats(score, starter))
            ):
                warnings.append(f"{name} ({score}) matches or beats the starter ({starter})")
    if (
        per_seed_seconds
        and per_room
        and per_seed_seconds * per_room < ROOM_SECONDS_LEAST
        and (max_scenarios or 0) / per_room > ROOMS_SIZED
    ):
        suggested = min(max_scenarios, math.ceil(ROOM_SECONDS / per_seed_seconds))
        warnings.append(
            f"Room boot time may dominate the {per_seed_seconds * per_room:.2g} seconds of play "
            f"per room. Try [scenarios] per_room = {suggested}."
        )
    return {"ok": not errors, "errors": errors, "warnings": warnings}
