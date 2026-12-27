"""A task's folder, read as data, and the calls by which its programs are built, loaded and asked.

`read_task` says what a folder is without running any of its code: a task whose grading reads the
program as an artifact (`direct`), one whose grading asks the program for answers (`oracle`), or
one with nothing to grade (`ungraded`). `program_calls` imports the task's code, so only a confined
process calls it.
"""

from __future__ import annotations

import ast
import contextlib
import importlib
import importlib.util
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from verifier.audit import canonical, distribution, imports
from verifier.confine import settings
from verifier.contract import install_harness_alias

TASK_TOML, GRADING, PROGRAM_CALL = "task.toml", "grading.py", "program_call.py"
TARGET = "target.zip"
ENTRY = "program.py"
UNGRADED, DIRECT, ORACLE = "ungraded", "direct", "oracle"
# A grading's evaluators, the first it defines being the one that runs, and the mode each means.
EVALUATORS = {"evaluate_batch": DIRECT, "evaluate_unit": DIRECT, "run_scenario": ORACLE}
PER_UNIT, WORKER = "per_unit", "worker"
STATEMENTS = (ast.stmt, ast.excepthandler, ast.match_case)


class BadTask(ValueError):
    """A task's folder that cannot be run, and why."""


@dataclass(frozen=True, slots=True)
class Task:
    """What a task's folder says of itself."""

    folder: Path
    mode: str
    # The one of `EVALUATORS` that runs, "" for an ungraded task.
    evaluator: str
    entry: str
    compare: str | None
    higher_is_better: bool
    tools: bool
    model: bool
    isolation: str
    # The file that defines `build_program`, None for a task that builds nothing.
    builder: str | None
    checks: bool


def _defined(path: Path) -> dict[str, ast.AST]:
    """What a file defines or imports outside its functions and classes, by name."""
    if not path.is_file():
        return {}
    try:
        tree = ast.parse(path.read_bytes())
    except (SyntaxError, ValueError) as exc:
        raise BadTask(f"{path.name} does not parse: {exc}") from None
    found: dict[str, ast.AST] = {}
    nodes = list(tree.body)
    for node in nodes:  # which grows as it is walked
        match node:
            case (
                ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
            ):
                found[name] = node
                continue
            case ast.AnnAssign(target=ast.Name(id=name)):
                found[name] = node
            case ast.Import(names=names) | ast.ImportFrom(names=names):
                found.update({alias.asname or alias.name: node for alias in names})
            case ast.Assign(targets=targets):
                found.update({each.id: node for each in targets if isinstance(each, ast.Name)})
        nodes += [each for each in ast.iter_child_nodes(node) if isinstance(each, STATEMENTS)]
    return found


def _grades_nothing(defined: dict[str, ast.AST]) -> bool:
    """Whether a grading is the placeholder tasks without a grader once had, whose every scenario
    answers `{"no_grader": 0}`."""
    match defined.get("run_scenario"):
        case ast.FunctionDef(
            body=[*_, ast.Return(value=ast.Dict(keys=[ast.Constant(value="no_grader")]))]
        ):
            return True
    return False


def read_task(folder: Path) -> Task:
    """The task in `folder`, from its `task.toml` and the names its code defines."""
    try:
        document = settings(folder)
    except ValueError as exc:
        raise BadTask(f"{TASK_TOML} does not parse: {exc}") from None
    score, program = document.get("score", {}), document.get("program", {})
    if not isinstance(score, dict) or not isinstance(program, dict):
        raise BadTask("[score] and [program] are tables")
    grading, calls = _defined(folder / GRADING), _defined(folder / PROGRAM_CALL)
    evaluator = next((name for name in EVALUATORS if name in grading), "")
    if not score.get("title") and (not (folder / GRADING).is_file() or _grades_nothing(grading)):
        mode, evaluator = UNGRADED, ""
    elif not (folder / GRADING).is_file():
        raise BadTask(f"a task with a [score] needs {GRADING}")
    elif not evaluator:
        raise BadTask(f"{GRADING} defines none of {', '.join(EVALUATORS)}")
    elif "score" not in grading:
        raise BadTask(f"{GRADING} defines no score(rows)")
    else:
        mode = EVALUATORS[evaluator]
    if mode == ORACLE and not calls and "call" not in program:
        raise BadTask(
            f"{GRADING} asks the program, so the task needs {PROGRAM_CALL} or a [program] call"
        )
    isolation = program.get("isolation", PER_UNIT)
    if isolation not in (PER_UNIT, WORKER):
        raise BadTask(f'[program] isolation is "{PER_UNIT}" or "{WORKER}", not {isolation!r}')
    sources = {PROGRAM_CALL: calls, GRADING: grading}
    builder = next((name for name, held in sources.items() if "build_program" in held), None)
    return Task(
        folder=folder,
        mode=mode,
        evaluator=evaluator,
        entry=program.get("file", ENTRY),
        compare=score.get("compare"),
        higher_is_better=score.get("higher_is_better", True),
        tools=bool(program.get("tools", False)),
        model="model" in document,
        isolation=isolation,
        builder=builder,
        checks=builder is not None and "check_program" in sources[builder],
    )


class ProgramCalls(NamedTuple):
    """How a task loads its program, and asks what it loaded for an answer."""

    load: Callable[[Path], Any]
    answer: Callable[[Any, Any], Any]


def load_module(name: str, path: Path, **options: Any) -> types.ModuleType:
    """The file at `path`, run as the module `name`."""
    spec = importlib.util.spec_from_file_location(name, path, **options)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path.name} is no Python file")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def program_calls(task_dir: Path, built_dir: Path | None) -> ProgramCalls:
    """The calls of the task in `task_dir`: its `program_call.py`'s, imported here, once, so that
    what it imports comes ahead of every unit, or without one the function `[program] call` names,
    of the program run as the package `program`, whose files import each other relatively."""
    if (task_dir / PROGRAM_CALL).is_file():
        install_harness_alias()
        module = load_module("program_call", task_dir / PROGRAM_CALL)
        if hasattr(module, "build_program"):
            return ProgramCalls(
                lambda program: module.load_program(program, built_dir), module.answer_request
            )
        return ProgramCalls(module.load_program, module.answer_request)
    name = settings(task_dir)["program"]["call"]

    def load(program: Path) -> types.ModuleType:
        module = load_module("program", program, submodule_search_locations=[str(program.parent)])
        if not callable(getattr(module, name, None)):
            raise TypeError(f"the program defines no function {name}(request)")
        return module

    return ProgramCalls(load, lambda module, request: getattr(module, name)(request))


def import_ahead(task_dir: Path, entry: Path) -> None:
    """Import the libraries of the task that the program's own file imports, before the processes
    that load it are forked: each then has them at once. One that does not import here says so
    where the program loads."""
    libraries = settings(task_dir).get("libraries", {})
    declared = canonical((*libraries.get("graded", ()), *libraries.get("candidate", ())))
    try:
        wanted = imports(entry.read_text())
    except (OSError, SyntaxError, ValueError):
        return
    for module in sorted(wanted):
        if distribution(module) in declared:
            with contextlib.suppress(Exception):
                importlib.import_module(module)
