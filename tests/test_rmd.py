"""A session's verbs in Python (``durin.session.rmd``, ``import rmd``): where its shell's Python
finds it, how a call says it came, a verb it has no function of, and a work command's job from its
snapshot to its files, one alone and many at once."""

from __future__ import annotations

import ast
import inspect
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import venv
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import pytest

from durin import _json as json
from durin.session import lab_cli, rmd, session_program

WORK = {
    "name": "work",
    "staging": {"leave_out": [], "over": 1 << 20, "pointer": "{sha256} {size}"},
    "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}},
}
ASKS_WHY = {
    **WORK,
    "inputSchema": {"properties": {"why": {"type": "string"}}, "required": ["why"]},
}


@pytest.fixture
def clone(tmp_path, monkeypatch) -> Path:
    """A lab's clone, where its script runs, and the run's store it pushes to."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    folder, store = tmp_path / "lab", str(tmp_path / "store.git")
    for words in (
        ["init", "-q", str(folder)],
        ["init", "-q", "--bare", store],
        ["-C", str(folder), "remote", "add", "origin", store],
    ):
        subprocess.check_call(["git", *words])
    monkeypatch.chdir(folder)
    (folder / "code.py").write_text("code\n")
    return folder


def made(folder: Path, **files: str) -> dict:
    """What a session says a job ended with: ``files``, by their names with ``_`` for a dot."""
    folder.mkdir()
    for name, text in files.items():
        (folder / name.replace("_", ".")).write_text(text)
    digests = dict.fromkeys((path.name for path in folder.iterdir()), "unread")
    return {"state": "done", "returncode": 0, "output_path": str(folder), "output_digests": digests}


def until(path: Path) -> None:
    """Wait, as a job running on, for ``path`` to be laid."""
    deadline = time.monotonic() + 10
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} never came"
        time.sleep(0.01)


@contextmanager
def session(
    monkeypatch,
    answer: Callable[[dict], Iterable[dict | None]],
    tools: Iterable[dict] = (WORK,),
    look: Callable[[], Iterable] = tuple,
    **work: object,
) -> Iterator[list]:
    """A session's socket, which answers each call, at once with every other, with the lines
    ``answer`` gives of it, closing at None, and its client's configuration on PATH, whose lab's
    folder is this one.
    It hears each call to its end: the call as it is asked, then its verb, the word its client said
    back and what ``look`` sees then, in the order they came."""
    heard: list = []
    with tempfile.TemporaryDirectory(prefix="rmd-", dir="/tmp") as folder:
        address = str(Path(folder) / "socket")
        place = {"folder": os.getcwd(), "variables": [], "given": [], **work}
        settings = json.dumps({"socket": address, "work": place})
        (Path(folder) / rmd.SETTINGS).write_text(settings)
        (Path(folder) / rmd.LISTING).write_text(json.dumps(list(tools)))
        monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")

        def serve(connection: socket.socket) -> None:
            with connection, connection.makefile("rb") as stream:
                call = json.loads(stream.readline())
                heard.append(call)
                for line in answer(call):
                    if line is None:
                        return
                    connection.sendall(json.dumps({"call_id": call["call_id"], **line}).encode())
                    connection.sendall(b"\n")
                heard.append((call["operation"], stream.readline(), *look()))

        done = False
        served: list[threading.Thread] = []

        def accept() -> None:
            while not done:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                if done:
                    connection.close()
                    return
                thread = threading.Thread(target=serve, args=(connection,), daemon=True)
                served.append(thread)
                thread.start()

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(address)
            listener.listen()
            worker = threading.Thread(target=accept, daemon=True)
            worker.start()
            try:
                yield heard
            finally:
                done = True
                with suppress(OSError), socket.socket(socket.AF_UNIX) as wake:
                    wake.connect(address)
                worker.join(1)
                for thread in served:
                    thread.join(1)


def test_it_imports_the_standard_library_alone(tmp_path):
    """Its session lays it beside its settings, where any Python imports it with no package of
    ours."""
    imported = {
        name.split(".")[0]
        for node in ast.walk(ast.parse(Path(rmd.__file__).read_text()))
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in [getattr(node, "module", None) or node.names[0].name]
    }
    assert "json" in imported and imported <= {*sys.stdlib_module_names, "__future__"}
    alone = shutil.copy(rmd.__file__, tmp_path)
    subprocess.check_call([sys.executable, "-I", "-S", alone])


def test_its_shells_python_imports_it_whatever_its_pythonpath(tmp_path):
    """A lab runs its own code by ``PYTHONPATH=src``, which hides any folder our end puts there. Its
    shell's is the session's own interpreter, and its home, which shows its person's, is left as it
    is."""
    directory = tmp_path / "session"
    (directory / "lab" / "src").mkdir(parents=True)
    venv.EnvBuilder(symlinks=True).create(directory / "python")
    lab = session_program.Lab(
        network=session_program.Network.of("off"),
        readable=(),
        environment={"PYTHONPATH": "src"},
        cpu_percent=100,
        memory_bytes=2**30,
        python=(directory / "python/bin",),
    )
    client = lab_cli.configure(directory, lab)
    environment = session_program.shell(lab, directory)
    ran = subprocess.run(
        ["/bin/sh", "-c", "python3 - <<'PY'\nimport rmd\nprint(rmd.__file__)\nPY"],
        cwd=directory / "lab",
        env=environment,
        capture_output=True,
        text=True,
    )
    assert (ran.stdout, ran.stderr) == (f"{client / 'rmd.py'}\n", "")
    assert not (Path(environment["HOME"]) / ".local").exists()


def test_a_job_names_how_long_it_runs_only_where_it_asks_for_less(monkeypatch, clone):
    with session(monkeypatch, lambda call: [{"request_id": "w-1", "state": "pending"}]) as heard:
        rmd.work("make", wall_seconds=300, detach=True)
        folder = os.environ["PATH"].split(":")[0]
        words = ["work", "--wall-seconds", "300", "--detach", "--", "make"]
        assert lab_cli.main(["lab_cli.py", folder, *words]) == 0
        assert lab_cli.main(["lab_cli.py", folder, "work", "--detach", "--", "make"]) == 0
        with pytest.raises(rmd.Refused, match="wall_seconds"):
            rmd.work("make", wall_seconds=0)
    calls = [each for each in heard if isinstance(each, dict)]
    assert [call.get("wall_seconds") for call in calls] == [300, 300, None]


def test_a_work_commands_end_is_data_its_files_laid_before_it_is_said_read(
    monkeypatch, clone, tmp_path, capfd
):
    """What its job printed comes as its own and no word of ours beside it, from the start of the
    attempt that ended; a push's files are laid while it runs, and put back where its end does not
    hold them; and its session hears that the result is read once its files are in the folder."""
    (clone / "kept.txt").write_text("mine\n")
    push = made(tmp_path / "push", kept_txt="half\n", half_txt="half\n")["output_path"]
    end = made(tmp_path / "end", out_txt="whole\n")
    pushed = {"path": push, "files": ["kept.txt", "half.txt"], "stdout": "lost\n", "attempt": 1}
    seen = []

    def names():
        return sorted(path.name for path in clone.iterdir())

    def answer(call):
        yield {"request_id": "w-1", "cores": 1}
        yield {"pushed": pushed}
        yield {"pushed": {"path": push, "files": [], "stdout": "one\n", "attempt": 2}}
        until(clone / "half.txt")
        seen.append((clone / "kept.txt").read_text())
        usage = {"usage": {"cpu_seconds": 3.0}, "attempt": 2, "note": "It ends soon."}
        yield {**end, **usage, "stdout": "two\n", "stderr": "its own\n", "read": False}

    with session(monkeypatch, answer, look=names) as heard:
        done = rmd.work("make")
    assert done == {
        "request_id": "w-1",
        "exit_code": 0,
        "stdout": "one\ntwo\n",
        "stderr": "its own\n",
        "files": ["out.txt"],
        "state": "done",
        "attempt": 2,
        "usage": {"cpu_seconds": 3.0},
    }
    assert seen == ["half\n"]
    assert heard[1] == ("work", rmd.READ, ".git", "code.py", "kept.txt", "out.txt")
    assert (clone / "kept.txt").read_text() == "mine\n"
    said = capfd.readouterr()
    assert said.out == "" and lab_cli.requests(said.err) == {"work": ["w-1"]}
    assert "[work] w-1 ended: exit 0, " in said.err and "note: It ends soon.\n" in said.err


@pytest.mark.parametrize("into", [None, "apart"])
def test_a_detached_jobs_result_lays_its_files_before_it_is_said_read(
    monkeypatch, clone, tmp_path, into
):
    """A script that leaves its job to run has its files as one that waited does, though it asks
    from a folder below the lab's; and one that ends before they are laid leaves the result to its
    lab's wake."""
    end = made(tmp_path / "end", out_txt="whole\n")
    (clone / "sub").mkdir()
    monkeypatch.chdir(clone / "sub")
    laid = (clone if into is None else clone / "sub" / into) / "out.txt"

    def answer(call):
        if call["operation"] == "work":
            yield {"request_id": "w-1", "state": "pending", "cores": 1}
        else:
            yield {"request_id": "w-1", **end, "read": False}

    with session(monkeypatch, answer, look=lambda: [laid.exists()], folder=str(clone)) as heard:
        job = rmd.work("make", detach=True)["request_id"]
        reply = rmd.result(job, wait=True, into=into)
    assert reply == {"request_id": "w-1", **end} and laid.read_text() == "whole\n"
    assert [each for each in heard if isinstance(each, tuple)] == [
        ("work", b"", False),
        ("result", rmd.READ, True),
    ]


@pytest.mark.parametrize("client", ["command", "script"])
def test_a_job_its_caller_stays_for_no_longer_runs_on_and_is_read_later(
    monkeypatch, clone, tmp_path, capfd, client
):
    """One that ends in time is whole. One that does not is left as ``detach`` leaves it: what its
    pushes laid is put back, nothing cancels it, and its caller is told how to read it, or that it
    may end its turn, and not that it should."""
    push = made(tmp_path / "push", code_py="half\n", half_txt="half\n")["output_path"]
    end = {**made(tmp_path / "end", out_txt="whole\n"), "stdout": "all\n", "stderr": ""}
    left = threading.Event()

    def answer(call):
        name = call.get("request_id", "")
        if call["operation"] == "result":
            yield {"request_id": name, **end}
            return
        yield {"request_id": call["command"], "cores": 1}
        if call["command"] == "slow":
            yield {"pushed": {"path": push, "files": ["code.py", "half.txt"]}}
            until(clone / "half.txt")
            assert left.wait(10)
            yield None
        yield {**end, "output_digests": {}}

    def work(line: str, seconds: float) -> dict:
        if client == "script":
            return rmd.work(line, detach_after=seconds)
        # Its own process, with pipes, as a harness's shell runs it.
        folder = os.environ["PATH"].split(":")[0]
        words = ["work", "--detach-after", str(seconds), "--", line]
        ran = subprocess.run(
            [sys.executable, "-I", lab_cli.__file__, folder, *words], capture_output=True, text=True
        )
        assert ran.returncode == 0, ran.stderr
        sys.stderr.write(ran.stderr)
        return {"stdout": ran.stdout} if line == "fast" else json.loads(ran.stdout)

    with session(monkeypatch, answer) as heard:
        assert work("fast", 60)["stdout"] == "all\n"
        assert "background" not in capfd.readouterr().err
        assert work("slow", 1) == {"request_id": "slow", "status": "running", "detached": True}
        assert (clone / "code.py").read_text() == "code\n" and not (clone / "half.txt").exists()
        left.set()
        reads = {
            "command": "run `result slow --wait`",
            "script": "call rmd.result('slow', wait=True)",
        }
        assert capfd.readouterr().err.endswith(
            f"[work] slow is still running in the background: {reads[client]} when you want its "
            "output, or if you end your turn, you'll be woken when it finishes.\n"
        )
        assert rmd.result("slow", wait=True)["stdout"] == "all\n"
    assert (clone / "out.txt").read_text() == "whole\n"
    asked = [each["operation"] for each in heard if isinstance(each, dict)]
    assert asked == ["work", "work", "result"]


@pytest.mark.parametrize("linked", [False, True], ids=["clone", "worktree"])
@pytest.mark.parametrize("how", ["pushed", "ended", "filed", "read later"])
def test_a_long_output_is_given_by_its_end_and_kept_whole_where_no_commit_takes_it(
    monkeypatch, clone, tmp_path, how, linked
):
    """Its end is cut at a character, and the line after it names the file. The next work command
    sends its job none of the folder they are in, where the newest stay."""
    if linked:
        named = ["-c", "user.name=lab", "-c", "user.email=lab@lab"]
        subprocess.check_call(["git", *named, "commit", "-q", "--allow-empty", "-m", "Original"])
        clone = tmp_path / "linked"
        subprocess.check_call(["git", "worktree", "add", "-q", str(clone)])
        monkeypatch.chdir(clone)
        (clone / "code.py").write_text("code\n")
    whole = {"stdout": "é" * 50_000 + "\n", "stderr": "short\n"}
    size = len(whole["stdout"].encode())
    filed = tmp_path / "stdout.log"
    filed.write_text(whole["stdout"])
    end = {**made(tmp_path / "end"), **whole}
    if how in ("filed", "read later"):
        place = os.path.relpath(filed, clone)
        end |= {"stdout": whole["stdout"][-9:], "stdout_file": place, "stdout_bytes": size}
    kept = clone / ".rmd" / "output"

    def answer(call):
        if call["operation"] == "result":
            yield {"request_id": "w-1", **end}
            return
        yield {"request_id": "w-1", "cores": 1}
        if how == "pushed":
            yield {"pushed": {"stdout": whole["stdout"][:40_000], "files": [], "path": None}}
            yield {**end, "stdout": whole["stdout"][40_000:]}
        else:
            yield end

    with session(monkeypatch, answer) as heard:
        done = rmd.result("w-1") if how == "read later" else rmd.work("make")
        footer = f"\n[full stdout ({size} bytes) saved to .rmd/output/w-1.stdout.log]\n"
        text = done["stdout"].removesuffix(footer)
        assert done["stdout"] == text + footer and done["stderr"] == "short\n"
        assert whole["stdout"].endswith(text)
        assert rmd.STREAM_TAIL_BYTES - 1 == len(text.encode())
        assert [path.name for path in kept.iterdir()] == ["w-1.stdout.log"]
        assert (kept / "w-1.stdout.log").read_text() == whole["stdout"]

        for age in range(rmd.OUTPUTS_KEPT + 5):
            (kept / f"old-{age}.stderr.log").touch()
            os.utime(kept / f"old-{age}.stderr.log", (1000 - age, 1000 - age))
        rmd.work("make")
    commit = [each for each in heard if isinstance(each, dict)][-1]["commit"]
    listed = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", commit], text=True)
    assert listed == "code.py\n"
    stay = {f"old-{age}.stderr.log" for age in range(rmd.OUTPUTS_KEPT - 1)}
    assert {path.name for path in kept.iterdir()} == {"w-1.stdout.log", *stay}
    exclude = subprocess.check_output(["git", "rev-parse", "--git-path", "info/exclude"], text=True)
    assert Path(exclude.strip()).read_text().count("/.rmd/") == 1


def test_a_command_prints_a_long_output_as_it_comes_only_so_far_and_then_its_end(
    monkeypatch, clone, tmp_path, capfd
):
    """A harness keeps what its shell prints, so a noisy job is cut there as it runs too."""
    end, pieces = made(tmp_path / "end"), [letter * 50_000 for letter in "abcd"]

    def answer(call):
        yield {"request_id": "w-1", "cores": 1}
        for piece in pieces[:3]:
            yield {"pushed": {"stdout": piece, "files": [], "path": None}}
        yield {**end, "stdout": pieces[3]}

    with session(monkeypatch, answer):
        folder = os.environ["PATH"].split(":")[0]
        assert lab_cli.main(["lab_cli.py", folder, "work", "--", "make"]) == 0
    tail = "".join(pieces)[-rmd.STREAM_TAIL_BYTES :]
    assert capfd.readouterr().out == (
        f"{pieces[0]}\n[{150_000 - len(tail)} bytes left out]\n{tail}"
        "\n[full stdout (200000 bytes) saved to .rmd/output/w-1.stdout.log]\n"
    )
    assert (clone / ".rmd/output/w-1.stdout.log").read_text() == "".join(pieces)


def test_an_output_that_cannot_be_kept_is_said_so_and_costs_the_job_nothing(
    monkeypatch, clone, tmp_path
):
    (clone / ".rmd").symlink_to(tmp_path)
    end = {**made(tmp_path / "end"), "stdout": "x" * 70_000}
    with session(monkeypatch, lambda call: [{"request_id": "w-1", "cores": 1}, end]):
        done = rmd.work("make")
    assert done["exit_code"] == 0 and "(70000 bytes) not saved: " in done["stdout"]
    assert not (tmp_path / "output").exists()


def test_work_commands_at_once_run_over_one_snapshot_and_lay_their_files_in_their_order(
    monkeypatch, clone, tmp_path
):
    """Jobs beside each other never see what another made: the folder is staged once, before the
    first is asked, and nothing is laid in it until the last has ended, when a file two of them made
    is the later call's, whichever ended first. A job's cores are its session's again as it ends,
    though its files wait."""
    ends = {line: made(tmp_path / line, out_txt=f"{line}\n") for line in ("one", "two", "three")}
    staged, others, early = [], threading.Barrier(3, timeout=10), []
    committed = rmd._committed
    monkeypatch.setattr(rmd, "_committed", lambda *a: staged.append(a) or committed(*a))

    def answer(call):
        if call["operation"] == "result":
            yield {"request_id": call["request_id"], **ends[call["request_id"]]}
            return
        line = call["command"]
        yield {"request_id": line, "cores": 1}
        yield {"pushed": {"path": str(tmp_path / line), "files": ["out.txt"], "stdout": "tick\n"}}
        if line == "one":
            others.wait()  # it ends after the others
        early.append((clone / "out.txt").exists())
        yield {**ends[line], "read": False}
        if line in ("two", "three"):
            others.wait()

    calls = [
        ("work", {"command": "one"}),
        ("work", {"command": "two"}),
        ("work", {"command": "three", "into": tmp_path / "apart"}),
        ("work", {"command": "four", "with_paths": ["nowhere"]}),
    ]
    with session(monkeypatch, answer) as heard:
        replies = rmd.parallel(calls)
    asked = [call for call in heard if isinstance(call, dict)]
    works = [call for call in asked if call["operation"] == "work"]
    assert len(staged) == 1 and len({call["commit"] for call in works}) == 1 and len(works) == 3
    assert early == [False] * 3
    assert [each["stdout"] for each in replies[:3]] == ["tick\n"] * 3
    assert isinstance(replies[3], rmd.Refused) and "there is no nowhere" in str(replies[3])
    assert (clone / "out.txt").read_text() == "two\n"
    assert (tmp_path / "apart" / "out.txt").read_text() == "three\n"
    # Its connection closed with nothing said, and the result was read once its files were laid.
    assert sorted(word for each in heard if isinstance(each, tuple) for word in each[1:]) == [
        *[b""] * 4,
        rmd.READ,
    ]
    assert [call["request_id"] for call in asked[3:]] == ["one", "two"]


def test_a_job_beside_others_gives_its_cores_back_before_the_next_is_asked(monkeypatch, clone):
    """A sweep as wide as its work's cores: its session holds a job's until the job's connection
    closes, and would refuse the next."""

    def answer(call):
        yield {"request_id": call["command"], "cores": 1}
        yield {"returncode": 0}

    with session(monkeypatch, answer) as heard:
        rmd.parallel([("work", {"command": line}) for line in ("one", "two")], workers=1)
        order = [each if isinstance(each, tuple) else each["command"] for each in heard]
    assert order[:3] == ["one", ("work", b""), "two"]


def test_a_batch_cut_short_lays_nothing_and_asks_for_no_job_more(monkeypatch, clone, tmp_path):
    """As its session closes, or who runs it goes: a sweep goes on for nobody, and the job that
    ended before is left to its lab's wake."""
    end = made(tmp_path / "end", out_txt="whole\n")

    def answer(call):
        yield {"request_id": call["command"], "cores": 1}
        yield {**end, "read": False} if call["command"] == "one" else None

    with session(monkeypatch, answer) as heard:
        with pytest.raises(ConnectionError, match="before two ended"):
            works = [("work", {"command": line}) for line in ("one", "two", "three", "four")]
            rmd.parallel(works, workers=1)
    assert [each["command"] for each in heard if isinstance(each, dict)] == ["one", "two"]
    assert not (clone / "out.txt").exists()


def test_a_work_command_alone_among_other_calls_lays_its_pushes_as_they_come(
    monkeypatch, clone, tmp_path
):
    push = made(tmp_path / "push", half_txt="half\n")["output_path"]

    def answer(call):
        if call["operation"] != "work":
            yield {"answered": call["operation"]}
            return
        yield {"request_id": "w-1", "cores": 1}
        yield {"pushed": {"path": push, "files": ["half.txt"]}}
        until(clone / "half.txt")
        yield {"returncode": 3}

    with session(monkeypatch, answer):
        status, job = rmd.parallel([("status", {}), ("work", {"command": "make"})])
    assert status == {"answered": "status"} and job["exit_code"] == 3
    assert not (clone / "half.txt").exists()


@pytest.mark.parametrize(
    ("tool", "asked", "why"),
    [
        (ASKS_WHY, {}, "--why"),
        (ASKS_WHY, {"why": " \t"}, "--why"),
        (WORK, {"cores": 0}, "whole number above 0"),
        (WORK, {"cores": 9}, "up to 8 cores, not 9"),
        (WORK, {"gpus": -1}, "whole number, 0 or above, not -1"),
        (WORK, {"gpus": 0.5}, "whole number, 0 or above, not 0.5"),
        (WORK, {"memory": "8Q"}, "'8Q'"),
        (WORK, {"detach_after": -1}, "0 or above, not -1"),
        (WORK, {"detach_after": float("nan")}, "0 or above, not nan"),
        (WORK, {"detach_after": float("inf")}, "0 or above, not inf"),
        (WORK, {"with_paths": [""]}, "names no path"),
        (None, {}, "work is not enabled for this session"),
    ],
)
def test_a_work_command_its_session_would_refuse_is_refused_before_it_is_staged(
    monkeypatch, clone, tool, asked, why
):
    with session(monkeypatch, lambda call: (), [tool] if tool else [], cores=8) as heard:
        with pytest.raises(rmd.Refused, match=why) as refused:
            rmd.work("make", **asked)
    assert refused.value.reply == {"error": str(refused.value)}
    assert heard == [] and not (clone / ".git" / rmd.STAGED).exists()


def test_a_sessions_refusal_is_its_reply_in_the_commands_words(monkeypatch, clone):
    refusal = {"error_kind": "busy", "error": "no cores"}
    with session(monkeypatch, lambda call: [refusal]), pytest.raises(rmd.Refused) as refused:
        rmd.work("make")
    assert refused.value.reply == {"error_kind": "busy", "error": "work: no cores"}


def test_a_verb_its_session_lists_is_a_function_of_its_schema(monkeypatch, tmp_path):
    """A session that lists a verb this client has no function of answers it all the same, by its
    name, with its description and its arguments, those it requires first."""
    monkeypatch.chdir(tmp_path)
    schema = {
        "properties": {"depth": {"type": "integer"}, "topic": {"type": "string"}},
        "required": ["topic"],
    }
    survey = {"name": "survey", "description": "What is known of a topic.", "inputSchema": schema}
    with session(monkeypatch, lambda call: [{"found": 2}], [survey]) as heard:
        assert "survey" in dir(rmd) and "board" in dir(rmd)
        assert inspect.getdoc(rmd.survey) == "What is known of a topic."
        assert str(inspect.signature(rmd.survey)) == "(topic, depth=None)"
        assert rmd.survey("trees", depth=3) == rmd.survey("trees", None) == {"found": 2}
        with pytest.raises(TypeError, match="topic"):
            rmd.survey(depth=3)
        with pytest.raises(AttributeError, match="nothing"):
            rmd.nothing
    asked = [each for each in heard if isinstance(each, dict)]
    assert [(each["operation"], each["topic"], each.get("depth")) for each in asked] == [
        ("survey", "trees", 3),
        ("survey", "trees", None),
    ]
