"""``rosadelmar play``: an offered task's folder played on its team's computer, on the example task
a team's repository starts from (``config/task-repo``), as its own Git repository."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from durin import play
from durin.session import isolation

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
    assert out.splitlines()[-1].startswith("Not tested here: ")


@pytest.mark.parametrize(
    ("table", "named"),
    [
        ('[model]\nprovider = "google"\nname = "gemini"\n', "[model]"),
        ('[reads]\nruns = "mine"\n', "[reads]"),
    ],
)
def test_what_only_our_machines_can_play_is_refused_by_name(repository, capsys, table, named):
    toml = repository / "rosadelmar/task.toml"
    toml.write_text(toml.read_text() + "\n" + table)
    status, out, err = played(capsys, str(repository / "rosadelmar"))
    assert (status, out) == (2, "")
    assert named in err and "task.check" in err


def test_a_task_with_an_environment_plays_on_this_computers_own_tools(repository, capsys):
    toml = repository / "rosadelmar/task.toml"
    toml.write_text(toml.read_text() + '\n[environment]\ntoolchains = ["rust@1.89"]\n')
    status, out, _ = played(capsys, str(repository / "rosadelmar"))
    assert status == 0, out
    assert "its [environment] (rust@1.89) is not built here" in out
    assert "the task's [environment]" in out.splitlines()[-1]


# A program that writes a file beside itself, and one that writes beneath $TMPDIR and starts a
# process with its output thrown away, as a tool is started.
WRITES = """import os

def solve(request):
    open(os.path.join(os.path.dirname(__file__), "kept.txt"), "w").close()
    return []
"""
SCRATCH = """import subprocess, tempfile

def solve(request):
    with tempfile.NamedTemporaryFile():
        subprocess.run(["true"], check=True, stdout=subprocess.DEVNULL)
    return []
"""


@pytest.mark.skipif(not isolation.can_grade(), reason="this computer takes no room's rights")
@pytest.mark.parametrize("tools", [False, True])
def test_a_program_has_a_rooms_rights_and_no_more(repository, capsys, tools):
    """It may write no file but beneath its scratch folder, and that and start processes only
    when the task's rooms run tools, as in a room."""
    (repository / "examples/writes.py").write_text(WRITES)
    (repository / "examples/scratch.py").write_text(SCRATCH)
    toml = repository / "rosadelmar/task.toml"
    text = toml.read_text().replace(
        'try = ["examples/greedy.py", "examples/overfull.py"]',
        'try = ["examples/writes.py", "examples/scratch.py"]',
    )
    toml.write_text(
        text.replace('call = "solve"', 'call = "solve"\ntools = true') if tools else text
    )
    status, out, _ = played(capsys, str(repository / "rosadelmar"))
    lines = {line.split(":")[0].strip(): line for line in out.splitlines()}
    assert status == 0, out
    assert "broke on seed" in lines["examples/writes.py"]
    assert "PermissionError" in lines["examples/writes.py"]
    if tools:
        assert score(lines["examples/scratch.py"]) == 0, out
    else:
        assert "broke on seed" in lines["examples/scratch.py"], out


# A program that starts a process in a session of its own, which its play's process group does not
# hold, at each request, then answers, or never does.
LEAVES = """import subprocess, sys

def solve(request):
    subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)", "MARKER"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    while FOREVER:
        pass
    return []
"""


def running(marker: str) -> list[int]:
    """The processes whose arguments hold ``marker``."""
    found = []
    for name in filter(str.isdigit, os.listdir("/proc")):
        try:
            if marker.encode() in Path(f"/proc/{name}/cmdline").read_bytes().split(b"\0"):
                found.append(int(name))
        except OSError:
            continue
    return found


@pytest.mark.skipif(sys.platform != "linux", reason="a play's sweep is Linux's")
def test_every_process_a_play_started_ends_with_it(repository, capsys):
    """However its play ends, scored or past the deadline, nothing it started runs on, a process
    that left its session included, as a room's sweep ends what a scenario started."""
    marker = uuid.uuid4().hex
    for name, forever in (("answers", False), ("forever", True)):
        program = LEAVES.replace("MARKER", marker).replace("FOREVER", str(forever))
        (repository / f"examples/{name}.py").write_text(program)
    toml = repository / "rosadelmar/task.toml"
    text = toml.read_text().replace(
        'try = ["examples/greedy.py", "examples/overfull.py"]',
        'try = ["examples/answers.py", "examples/forever.py"]',
    )
    # Twenty seeds' share of a deadline of 20 s for 200 scenarios: 2 s.
    text = text.replace("inference_deadline = 600", "inference_deadline = 20")
    toml.write_text(text.replace('call = "solve"', 'call = "solve"\ntools = true'))
    try:
        status, out, _ = played(capsys, str(repository / "rosadelmar"))
        lines = {line.split(":")[0].strip(): line for line in out.splitlines()}
        assert status == 0, out
        assert score(lines["examples/answers.py"]) == 0, out
        assert "ran past the task's deadline" in lines["examples/forever.py"], out
        assert running(marker) == []
    finally:
        for pid in running(marker):
            os.kill(pid, 9)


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


def test_audit_repeats_the_draw_and_plays_probes_and_declared_programs(repository, capsys):
    folder = repository / "rosadelmar"
    toml = folder / "task.toml"
    toml.write_text(
        toml.read_text().replace(
            'try = ["examples/greedy.py", "examples/overfull.py"]',
            'improved = ["examples/tie.py"]\nshortcuts = ["examples/overfull.py"]',
        )
    )
    shutil.copyfile(folder / "starter.py", repository / "examples/tie.py")
    status, out, _ = played(capsys, str(folder))
    assert status == 0 and "degenerate:" not in out
    assert "starter_repeat:" in out and "examples/overfull.py: refused" in out
    assert "audit error" in out and "examples/tie.py" in out.split("audit error")[-1]
    status, out, _ = played(capsys, str(folder), "--audit")
    assert status == 1, out
    assert "non-deterministic" not in out
    assert "audit error" in out and "must beat" in out
    assert "degenerate:return_empty_list: 0 over" in out
    assert "degenerate:echo_first_arg: refused" in out
    assert out.count("  degenerate:") == 6


def test_audit_reports_static_and_played_warnings_without_failing(repository, capsys):
    folder = repository / "rosadelmar"
    (folder / "starter.py").write_text("def solve(request): return []\n")
    grading = folder / "grading.py"
    grading.write_text(grading.read_text() + "\ndef unused(): import missing_library\n")
    status, out, _ = played(capsys, str(folder), "--audit")
    assert status == 0, out
    assert "audit warning: grading.py imports missing_library" in out
    assert "audit warning: degenerate:return_empty_list" in out


@pytest.mark.skipif(not isolation.can_grade(), reason="no room sandbox")
def test_only_the_build_can_write_its_output(repository, capsys):
    folder = repository / "rosadelmar"
    (folder / "program_call.py").write_text("""
def build_program(path, built):
    (built / 'made').write_text('ready')

def check_program(path, built):
    assert (built / 'made').read_text() == 'ready'
    try:
        (built / 'made').write_text('changed')
    except PermissionError:
        return
    raise AssertionError("play can change a finished build")

def load_program(path, built):
    return (built / 'made').read_text()

def answer_request(program, request):
    assert program == 'ready'
    return []
""")
    status, out, _ = played(capsys, str(folder))
    assert status == 0 and "starter.py: 0 over 20 seeds" in out, out
