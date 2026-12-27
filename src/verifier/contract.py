"""What a task's `grading.py` and the runner say to each other, and nothing else.

A grading raises `Invalid` for a program that breaks the task's rules. It is handed a `Context`,
with the task's `Data` in it, and evaluates `Unit`s, each of which gives one row of numbers.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple


class Invalid(Exception):
    """The program broke the task's rules or gave what cannot be used. `kind` says how it failed,
    and `public` holds the numbers its author may see of the failure."""

    def __init__(
        self,
        message: str,
        *,
        kind: str = "CANDIDATE_EXCEPTION",
        public: Mapping[str, float] | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.public = {name: float(value) for name, value in (public or {}).items()}


CandidateInvalid = Invalid


class Data(NamedTuple):
    """The folders of the task's public and private rows, None where there are none or where they
    cannot be seen, and the part being graded, `feedback` or `holdout`."""

    public: Path | None
    private: Path | None
    part: str = "feedback"


@dataclass(frozen=True, slots=True)
class Unit:
    """One paired evaluation: every program meets the same units. Units that share a `group` are
    not independent, and statistics resample the group whole."""

    id: str | int
    seed: int
    group: str | int | None = None
    payload: Any = None


@dataclass(frozen=True, slots=True)
class Context:
    """What a grading's call may use: the `part`, the `target` archive, the folder a build
    `built`, the `data`, a `scratch` folder for a task that runs tools, how many cores are the
    call's own (`workers`), and `ask_model` for a task that calls a model."""

    part: str
    target: Path
    built: Path | None
    data: Data | None
    scratch: Path | None
    workers: int
    ask_model: Callable[[Any], Any] | None = None


def install_harness_alias() -> None:
    """Let a task's code import `verifier` wherever this package lies, and let one written before
    it find `Invalid` as `research.harness.candidate.CandidateInvalid` and the rooms' helpers as
    `scenario_process`. A process that has the real modules keeps them."""
    import verifier
    from verifier import confine

    sys.modules.setdefault("verifier", verifier)
    sys.modules.setdefault("scenario_process", confine)
    if "research" in sys.modules:
        return
    candidate = types.ModuleType("research.harness.candidate")
    candidate.CandidateInvalid = Invalid
    harness = types.ModuleType("research.harness")
    harness.candidate = candidate
    research = types.ModuleType("research")
    research.harness = harness
    sys.modules.update(
        {
            "research": research,
            "research.harness": harness,
            "research.harness.candidate": candidate,
        }
    )
