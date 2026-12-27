"""Write a verifier once, and run it confined, on every core, with its statistics.

A task's `grading.py` imports what it is written with from here: `Invalid`, `Unit`, `Data` and
`Context`. A host builds and verifies a program with `build_candidate` and `verify_candidate`, and
compares two with `paired_comparison`.
"""

from verifier.contract import (
    CandidateInvalid,
    Context,
    Data,
    Invalid,
    Unit,
    install_harness_alias,
)
from verifier.engine import (
    BuildOutcome,
    Failure,
    VerifyOutcome,
    build_candidate,
    verify_candidate,
)
from verifier.stats import marginal_summary, mde_80, paired_comparison, paired_values

__version__ = "0.1.0"

__all__ = [
    "BuildOutcome",
    "CandidateInvalid",
    "Context",
    "Data",
    "Failure",
    "Invalid",
    "Unit",
    "VerifyOutcome",
    "__version__",
    "build_candidate",
    "install_harness_alias",
    "marginal_summary",
    "mde_80",
    "paired_comparison",
    "paired_values",
    "verify_candidate",
]
