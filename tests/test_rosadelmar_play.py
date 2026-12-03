"""``rosadelmar play``: an offered task's folder played on its team's computer, on the example task
a team's repository starts from (``config/task-repo``), as its own Git repository."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from durin import play

EXAMPLE = Path(__file__).resolve().parent / "support/task-repo"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """The example task's repository, its folder at `rosadelmar/`, as `repo.create` makes it."""
    made = tmp_path / "repository"
    shutil.copytree(EXAMPLE, made)
    subprocess.run(["git", "init", "-q", str(made)], check=True)
    return made


def played(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    status = play.main(list(argv))
    said = capsys.readouterr()
    return status, said.out, said.err


def score(line: str) -> float:
    return float(re.search(r": ([0-9.e-]+) over 20 seeds$", line)[1])


def test_the_example_tasks_starter_and_greedy_score_and_overfull_is_refused(repository, capsys):
    status, out, _ = played(capsys, str(repository / "rosadelmar"))
    lines = {line.split(":")[0].strip(): line for line in out.splitlines()}
    assert status == 0, out
    assert 0 < score(lines["starter.py"]) <= 1 and 0 < score(lines["examples/greedy.py"]) <= 1
    refused = lines["examples/overfull.py"]
    assert "refused on seed" in refused and "weigh more than the capacity" in refused
    assert "our security limits" in out.splitlines()[-1]


@pytest.mark.parametrize(
    ("table", "named"),
    [
        ('[model]\nprovider = "google"\nname = "gemini"\n', "[model]"),
        ('[reads]\nruns = "mine"\n', "[reads]"),
        ('[environment]\ntoolchains = ["rust@1.89"]\n', "[environment]"),
    ],
)
def test_what_only_our_machines_can_play_is_refused_by_name(repository, capsys, table, named):
    toml = repository / "rosadelmar/task.toml"
    toml.write_text(toml.read_text() + "\n" + table)
    status, out, err = played(capsys, str(repository / "rosadelmar"))
    assert (status, out) == (2, "")
    assert named in err and "task.check" in err


def test_a_program_that_breaks_or_runs_past_the_deadline_ends_its_own_play_alone(
    repository, capsys
):
    (repository / "examples/broken.py").write_text("def solve(request):\n    return 1 / 0\n")
    (repository / "examples/forever.py").write_text(
        "def solve(request):\n    while True:\n        pass\n"
    )
    toml = repository / "rosadelmar/task.toml"
    text = toml.read_text().replace(
        'try = ["examples/greedy.py", "examples/overfull.py"]',
        'try = ["examples/broken.py", "examples/forever.py", "examples/greedy.py"]',
    )
    # Twenty seeds' share of a deadline of 20 s for 200 scenarios: 2 s.
    toml.write_text(text.replace("inference_deadline = 600", "inference_deadline = 20"))
    status, out, _ = played(capsys, str(repository / "rosadelmar"))
    lines = {line.split(":")[0].strip(): line for line in out.splitlines()}
    assert status == 0, out
    assert "broke on seed" in lines["examples/broken.py"]
    assert "ZeroDivisionError" in lines["examples/broken.py"]
    assert "ran past the task's deadline" in lines["examples/forever.py"]
    assert 0 < score(lines["examples/greedy.py"]) <= 1


def test_a_tasks_data_rows_are_found_by_their_digests_and_the_private_ones_reach_its_grading(
    repository, capsys, tmp_path
):
    """Its rows' files are found in --data as `upload` finds them, wherever they lie there, and a
    private one is the grading's alone, under `data.private`."""
    secret = b"everything fits\n"
    toml = repository / "rosadelmar/task.toml"
    toml.write_text(
        toml.read_text()
        + f'\n[[data]]\npath = "holdout/rule.txt"\nsha256 = "{hashlib.sha256(secret).hexdigest()}"'
        f'\nbytes = {len(secret)}\nscope = "private"\n'
    )
    grading = repository / "rosadelmar/grading.py"
    grading.write_text(
        grading.read_text()
        .replace(
            "def run_scenario(seed, target, ask_program):",
            "def run_scenario(seed, target, ask_program, data):",
        )
        .replace(
            "    weights, values, capacity = make(seed)\n",
            "    weights, values, capacity = make(seed)\n"
            "    if (data.private / 'holdout/rule.txt').read_text() == 'everything fits\\n':\n"
            "        capacity = sum(weights)\n",
        )
    )
    status, _, err = played(capsys, str(repository / "rosadelmar"))
    assert status == 2 and "--data" in err
    kept = tmp_path / "files/anywhere.txt"
    kept.parent.mkdir()
    kept.write_bytes(secret)
    status, out, _ = played(capsys, str(repository / "rosadelmar"), "--data", str(kept.parent))
    lines = {line.split(":")[0].strip(): line for line in out.splitlines()}
    # With everything fitting, every program packs the best there is.
    assert score(lines["starter.py"]) == score(lines["examples/greedy.py"]) == 1, out
    assert status == 0
