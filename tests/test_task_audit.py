"""What can be learned from a task's files and a common draw of programs."""

from __future__ import annotations

import subprocess

import pytest

from durin.task_audit import audit_played, audit_static


def test_only_absolute_third_party_imports_missing_from_the_rooms_libraries_are_named():
    task = """
[libraries]
graded = ["Pillow>=10", "PyYAML", "Scikit-Learn==1.2", "opencv-python", "beautifulsoup4",
          "attrs", "python-dateutil", "our-lib[extra]"]
candidate = ["numpy"]
"""
    files = {
        "grading.py": """
import os, yaml, research, scenario_process, our_lib, cv2, bs4, attr, dateutil
from PIL import Image
from .relative import values
from sklearn.model_selection import train_test_split
def score(rows):
    import local, helpers.stats, numpy as np
    from missing.submodule import value
""",
        "local.py": "",
        "helpers/__init__.py": "",
        "program_call.py": "import program, candidate_program, numpy, runtime, other",
        "data_builder.py": "from builder import make",
    }
    report = audit_static(task, folder_files=files)
    assert report["ok"]
    warnings = report["warnings"]
    assert len(warnings) == 4
    for script, module in (
        ("grading", "missing"),
        ("grading", "numpy"),
        ("program_call", "other"),
        ("data_builder", "builder"),
    ):
        assert any(
            f"{script}.py imports {module}" in w and "[libraries] graded" in w for w in warnings
        )


PUBLIC = """
[[data]]
scope = "public"
path = "examples.json"
sha256 = "abc"
"""
PRIVATE = """
[[data]]
scope = "private"
path = "answers.jsonl"
sha256 = "def"
"""


def test_identical_private_data_fails_and_tracking_or_shared_records_warn(tmp_path):
    report = audit_static(PUBLIC + PRIVATE.replace("def", "abc"), git_tracked={"answers.jsonl"})
    assert not report["ok"] and "sha256" in report["errors"][0]
    assert "Git" in report["warnings"][0]
    (tmp_path / "examples.json").write_text('[{"a": 1, "b": 2}, {"a": 3}]')
    (tmp_path / "answers.jsonl").write_text('{"b":2,"a":1}\n{"b":1}\n')
    (tmp_path / "grading.py").write_text("import unknown")
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    subprocess.run(["git", "-C", tmp_path, "add", "answers.jsonl"], check=True)
    report = audit_static(PUBLIC + PRIVATE, tmp_path)
    assert report["ok"]
    assert any("Git" in w and "answers.jsonl" in w for w in report["warnings"])
    assert any("1 record" in w and "examples.json" in w for w in report["warnings"])
    assert any("unknown" in w for w in report["warnings"])


def test_public_only_data_and_parts_with_too_many_rooms_warn():
    task = PUBLIC + "\n[scenarios]\nfeedback = 100\nholdout = 101\nper_room = 2\n"
    report = audit_static(task)
    assert report["ok"] and len(report["warnings"]) == 2
    assert "public" in report["warnings"][0]
    assert "holdout" in report["warnings"][1] and "per_room = 3" in report["warnings"][1]


@pytest.mark.parametrize("starter", [None, True, float("nan"), float("inf"), {"score": None}])
def test_the_starter_needs_a_finite_score(starter):
    assert not audit_played({"starter": starter}, higher_is_better=True)["ok"]
    assert audit_played({"starter": {"score": 1.5}}, higher_is_better=True)["ok"]


@pytest.mark.parametrize("higher", [True, False])
def test_improvements_must_win_and_shortcuts_must_lose_or_be_refused(higher):
    win, lose = (3, 1) if higher else (1, 3)
    scores = {
        "starter": 2,
        "starter_repeat": 2,
        "better": win,
        "worse": lose,
        "refused": None,
        "degenerate:tie": 2,
        "degenerate:win": win,
        "degenerate:lose": lose,
    }
    report = audit_played(
        scores, higher_is_better=higher, improved=["better"], shortcuts=["worse", "refused"]
    )
    assert report["ok"] and len(report["warnings"]) == 2
    assert all(any(name in w for w in report["warnings"]) for name in ("tie", "win"))
    report = audit_played(
        {**scores, "starter_repeat": lose, "tie": 2},
        higher_is_better=higher,
        improved=["tie", "refused", "absent"],
        shortcuts=["tie", "better", "missing"],
    )
    assert not report["ok"] and len(report["errors"]) == 7
    assert "non-deterministic" in report["errors"][0]
    assert any("missing" in e for e in report["errors"])


def test_short_rooms_warn_only_when_there_are_many():
    for count, seconds, warns in [(40, 1, False), (41, 1.5, False), (41, 1, True)]:
        report = audit_played(
            {"starter": 1},
            higher_is_better=True,
            per_seed_seconds=seconds,
            per_room=10,
            max_scenarios=count,
        )
        assert bool(report["warnings"]) == warns
