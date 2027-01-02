"""A lab's verbs as commands of its shell (``durin.session.lab_cli``): what work sends to Git and
to its session, and what a command says back once it has shown its lab a result."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from durin import _json as json
from durin.session import lab_cli, rmd

RESULT = {
    "name": "result",
    "description": "Read accepted work.",
    "inputSchema": {
        "type": "object",
        "properties": {"request_id": {"type": "string"}, "wait": {"type": "boolean"}},
    },
}
GRADE = {
    "name": "grade",
    "description": "Grade a commit.",
    "inputSchema": {
        "type": "object",
        "properties": {"commit": {"type": "string"}, "request_id": {"type": "string"}},
        "required": ["commit", "request_id"],
    },
}
DONE = {"request_id": "r-1", "state": "done", "correct": True}
WORK = {
    "name": "work",
    "staging": {"leave_out": [], "over": 1024},
    "inputSchema": {"properties": {"command": {"type": "string"}}, "additionalProperties": False},
}
WHY = "What do you expect to learn?"
OPTIONAL_WHY = {
    **WORK,
    "inputSchema": {
        **WORK["inputSchema"],
        "properties": {
            **WORK["inputSchema"]["properties"],
            "why": {"type": "string", "description": WHY},
        },
    },
}
WITH_WHY = {**WORK, "inputSchema": {**OPTIONAL_WHY["inputSchema"], "required": ["why"]}}


class Screen(io.StringIO):
    """A lab's screen that takes a moment to show what is written to it, so that a word said
    before a result was shown is heard while the screen does not hold it yet."""

    def write(self, text: str) -> int:
        time.sleep(0.2)
        return super().write(text)


@contextmanager
def session(
    *replies: dict, screen: io.StringIO | None = None, result: dict | None = None
) -> Iterator[tuple[Path, list]]:
    """A session's socket that answers each call it is sent, one connection each, with the next of
    ``replies`` and an attached job's ``result``, if given. It hears that connection to its end:
    the configuration of its lab's commands, and for each call what it asked, what its client
    said after its reply, and what the lab's ``screen`` showed as the session heard it."""
    heard: list[tuple[dict, bytes, str]] = []
    with tempfile.TemporaryDirectory(prefix="lab-cli-", dir="/tmp") as folder:
        path = Path(folder) / "socket"
        (Path(folder) / lab_cli.SETTINGS).write_text(json.dumps({"socket": str(path)}))
        (Path(folder) / lab_cli.LISTING).write_text(json.dumps([RESULT, GRADE]))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.settimeout(10)
            listener.bind(str(path))
            listener.listen()

            def serve() -> None:
                for reply in replies:
                    connection, _ = listener.accept()
                    with connection, connection.makefile("rb") as stream:
                        call = json.loads(stream.readline())
                        answer = {"request_id": call.get("request_id"), **reply}
                        answer["call_id"] = call["call_id"]
                        connection.sendall(json.dumps(answer).encode() + b"\n")
                        if result is not None:
                            connection.sendall(json.dumps(result).encode() + b"\n")
                        said = stream.readline()
                        heard.append((call, said, "" if screen is None else screen.getvalue()))

            serving = threading.Thread(target=serve)
            serving.start()
            yield Path(folder), heard
            serving.join(10)


@pytest.mark.parametrize(
    ("tool", "flags", "why"),
    [
        (WORK, [], None),
        (WORK, ["--with", "extra", "--detach"], "Compare the two sizes"),
        (OPTIONAL_WHY, ["--at", "HEAD"], "Repeat the first measurement"),
        (OPTIONAL_WHY, [], None),
        (WITH_WHY, ["--at", "HEAD", "--with", "extra", "--detach"], "Measure the larger input"),
    ],
)
def test_work_sends_the_command_and_reason_only_to_its_session(
    tmp_path, monkeypatch, tool, flags, why
):
    """Read the commit at the pushed ref. Only --at alone keeps an existing message."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    clone = tmp_path / "lab"
    clone.mkdir()
    monkeypatch.chdir(clone)

    def git(*words):
        command = ["git", "-c", "user.name=lab", "-c", "user.email=lab@lab", *words]
        return subprocess.check_output(command, text=True).strip()

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "Original")
    origin = str(tmp_path / "origin.git")
    git("init", "-q", "--bare", origin)
    git("remote", "add", "origin", origin)
    (clone / "extra").write_text("input")
    place = {"folder": os.getcwd(), "variables": [], "given": []}
    line = "./distinctive-probe --sample violet-938"
    reason = [] if why is None else ["--why", why]
    result = None if "--detach" in flags else {"returncode": 0}
    words = line.split() if "--detach" in flags else [line]
    with session({"cores": 1}, result=result) as (configuration, heard):
        settings = {"socket": str(configuration / "socket"), "work": place}
        assert lab_cli.work(settings, tool, [*flags, *reason, "--", *words]) == 0
    [(request, _, _)] = heard
    assert request["command"] == line
    if tool is WORK or why is None:
        assert "why" not in request
    else:
        assert request["why"] == why
    ref = f"refs/work/{request['commit']}"
    message = git("--git-dir", origin, "log", "-1", "--format=%B", ref)
    if "--at" in flags and "--with" not in flags:
        assert request["commit"] == git("rev-parse", "HEAD")
        assert message == "Original"
    else:
        assert message == "Work snapshot"


BULK = [":(exclude,glob)**/data/**", ":(exclude,glob)**/datasets/**"]
LEFT_OUT = [*BULK, ":(exclude,glob)**/.env*", ":(exclude,glob,icase)**/.git/**"]


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """A lab's clone that holds what a snapshot leaves out: an ignored file, the bulk of a ``data``
    folder, a key, and a repository of its own with some of each."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    folder = tmp_path / "lab"
    for name, words in {
        ".gitignore": "built/\n",
        "code.py": "code",
        "data/held.csv": "held",
        "smaug/data/pools.jsonl": "pools",
        "smaug/data/large.bin": "x" * 2000,
        "smaug/.env": "key",
        "built/a": "a",
        "built/b,c": "b,c",
        "lib/.gitignore": "out\n",
        "lib/lib.py": "lib",
        "lib/data/x": "x",
        "lib/out": "out",
        "lib/gone.py": "gone",
    }.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(words)
    monkeypatch.chdir(folder)
    subprocess.check_call(["git", "init", "-q", "lib"])
    subprocess.check_call(["git", "-C", "lib", "add", "gone.py"])
    (folder / "lib/gone.py").unlink()
    for words in (
        ["init", "-q"],
        ["add", ".gitignore", "code.py", "data/held.csv"],
        ["-c", "user.name=lab", "-c", "user.email=lab@lab", "commit", "-q", "-m", "Original"],
    ):
        subprocess.check_call(["git", *words])
    return folder


def _sent(folder: Path, *given: str, at: str | None = None) -> dict[str, str]:
    """What a work command's job has of ``folder`` beside what Git holds of it already."""
    staging = {"leave_out": LEFT_OUT, "over": 1024, "pointer": "{sha256} {size}"}
    commit = rmd._committed(str(folder), given, staging, at)
    listed = subprocess.check_output(["git", "ls-tree", "-rz", "--name-only", commit], text=True)
    return {
        name: subprocess.check_output(["git", "show", f"{commit}:{name}"], text=True)
        for name in listed.split("\0")
        if name and name not in (".gitignore", "code.py", "lib/.gitignore")
    }


def test_with_sends_what_it_names_and_the_next_command_sends_none_of_it(clone):
    """What a snapshot leaves out as bulk crosses where --with names it, as an ignored file does, a
    large one as its pointer, and a key never does. The next command sends the folder again as it
    would have, a file of the bulk that Git tracks as Git has it."""
    plain = {"data/held.csv": "held", "lib/lib.py": "lib"}
    assert _sent(clone) == plain
    (clone / "data/held.csv").write_text("changed")
    pools = {"smaug/data/pools.jsonl": "pools"}
    assert _sent(clone, "smaug/data/pools.jsonl") == {**plain, **pools}
    (clone / "smaug/data/pools.jsonl").write_text("more")
    assert _sent(clone) == plain
    pools = {"smaug/data/pools.jsonl": "more"}
    large = {"smaug/data/large.bin": f"{hashlib.sha256(b'x' * 2000).hexdigest()} 2000"}
    changed = {**plain, "data/held.csv": "changed"}
    assert _sent(clone, "data", "smaug") == {**changed, **pools, **large}
    lib = {"lib/data/x": "x", "lib/out": "out"}
    assert _sent(clone, *lib) == {**plain, **lib}
    ignored = {"built/a": "a", "built/b,c": "b,c"}
    whole = {**changed, **pools, **large, **lib, **ignored}
    # The whole folder, named twice: the second finds each file staged already.
    assert _sent(clone, ".") == _sent(clone, ".") == whole
    assert _sent(clone) == plain
    at = _sent(clone, "smaug/data/pools.jsonl", *lib, at="HEAD")
    assert at == {"data/held.csv": "held", **pools, **lib}


def test_with_takes_paths_as_every_list_flag_does_and_says_what_it_cannot_send(clone, capsys):
    """A path that is not there is refused before anything is sent: its job would lack it and not
    say so. One that is there and adds nothing is said."""
    origin = str(clone.parent / "origin.git")
    subprocess.check_call(["git", "init", "-q", "--bare", origin])
    subprocess.check_call(["git", "remote", "add", "origin", origin])
    tool = {**WORK, "staging": {"leave_out": LEFT_OUT, "over": 1 << 20, "pointer": ""}}
    place = {"folder": os.getcwd(), "variables": [], "given": []}
    for wrong, why in (
        ("built/a,bulit/b", "--with bulit/b: there is no bulit/b in your folder"),
        ("../elsewhere", "--with ../elsewhere is outside your folder"),
        (",", "--with names no path"),
    ):
        assert lab_cli.work({"work": place}, tool, ["--with", wrong, "--", "true"]) == 1
        assert why in capsys.readouterr().err
    assert not subprocess.check_output(["git", "--git-dir", origin, "for-each-ref"])
    (clone / "empty").mkdir()
    words = ["--with", "built/a, smaug/data/pools.jsonl", "--with", "built/b,c"]
    with session({"cores": 1}) as (configuration, heard):
        settings = {"socket": str(configuration / "socket"), "work": place}
        more = ["--with", "smaug/.env,empty", "--detach", "--", "true"]
        assert lab_cli.work(settings, tool, [*words, *more]) == 0
    said = capsys.readouterr().err
    assert "--with smaug/.env adds no file" in said and "--with empty adds no file" in said
    assert "built" not in said and "pools" not in said
    commit = heard[0][0]["commit"]
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", commit], text=True)
    assert {"built/a", "built/b,c", "smaug/data/pools.jsonl"} < set(names.split("\n"))


def test_a_verb_runs_where_its_sandbox_grants_durins_folder_and_not_the_one_that_holds_it(
    tmp_path,
):
    """Python lists a folder to find a package in it, and a sandbox lists only what it grants: the
    verb loads the client it lies beside, and never another version its Python holds."""
    holds = tmp_path / "holds"
    shutil.copytree(
        Path(lab_cli.__file__).parents[1],
        holds / "durin",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    with (holds / "durin/session/rmd.py").open("a") as client:
        client.write("print('its own')\n")
    with session() as (configuration, _):
        holds.chmod(0o311)
        try:
            ran = subprocess.run(
                [sys.executable, "-I", str(holds / "durin/session/lab_cli.py")]
                + [str(configuration), "result", "--help"],
                capture_output=True,
                text=True,
            )
        finally:
            holds.chmod(0o755)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.startswith("its own\nusage: result")


@pytest.mark.parametrize(
    ("tool", "usage"),
    [(WORK, None), (OPTIONAL_WHY, "work [--why WHY]"), (WITH_WHY, "work --why WHY")],
)
def test_work_advertises_a_reason_only_where_the_listing_names_it(tool, usage, capsys):
    with pytest.raises(SystemExit) as stopped:
        lab_cli.work({}, tool, ["--help"])
    assert stopped.value.code == 0
    help_text = capsys.readouterr().out
    if usage is None:
        assert "--why" not in help_text
    else:
        assert usage in help_text and WHY in help_text


@pytest.mark.parametrize("flags", [[], ["--why"], ["--why", ""], ["--why", " \t "]])
def test_work_refuses_a_missing_or_blank_required_reason_before_staging(flags, capsys):
    with pytest.raises(SystemExit) as stopped:
        lab_cli.work({}, WITH_WHY, [*flags, "--", "./bench"])
    assert stopped.value.code == 2
    error = capsys.readouterr().err
    assert f"--why: {WHY}" in error
    assert 'work --why "' in error and " -- ./bench" in error


@pytest.mark.parametrize("asked", [True, False], ids=["asked", "not asked"])
def test_a_result_is_said_read_once_shown_where_its_session_asked(monkeypatch, asked):
    """A reply that hands the lab a result its session asks about (``"read": false``) is said read
    on its connection once its lab has been shown it, and only then. One that asks nothing hears
    nothing: its session, an older one, has closed its side, and a line there would reach a
    computer's bridge for a connection that is gone."""
    screen = Screen()
    monkeypatch.setattr(sys, "stdout", screen)
    reply = {**DONE, "read": False} if asked else DONE
    with session(reply, screen=screen) as (configuration, heard):
        status = lab_cli.main(["lab_cli.py", str(configuration), "result", "r-1"])
    [(_call, said, shown)] = heard
    assert status == 0
    assert json.loads(screen.getvalue()) == DONE
    if asked:
        # The result was on the lab's screen, as the lab reads it, when it was said read.
        assert said == lab_cli.READ
        assert json.loads(shown) == DONE
    else:
        assert said == b""


def test_a_grade_that_waits_says_its_result_read_on_the_call_that_handed_it_over(monkeypatch):
    """A grade waits for its result by a held read of its own, on a second connection: its
    acceptance, which hands over no result, hears nothing, and the word goes where the result
    came, once the lab has been shown it. A grade whose lab's turn ended while it waited says
    nothing, and its session leaves the result to the lab's wake."""
    screen = Screen()
    monkeypatch.setattr(sys, "stdout", screen)
    graded = {"state": "done", "correct": True}
    with session({"state": "pending"}, {**graded, "read": False}, screen=screen) as (
        configuration,
        heard,
    ):
        status = lab_cli.main(["lab_cli.py", str(configuration), "grade", "a" * 40])
    [(accepted, nothing, _), (held, said, shown)] = heard
    assert status == 0
    assert accepted["operation"] == "grade" and nothing == b""
    assert (held["operation"], held["request_id"], held["wait"]) == (
        "result",
        accepted["request_id"],
        True,
    )
    assert said == lab_cli.READ
    # Both replies were on the lab's screen by then, the result last and without the ask.
    waited = {"request_id": accepted["request_id"], "state": "pending"}
    final = {"request_id": accepted["request_id"], **graded}
    assert shown == screen.getvalue()
    assert [json.loads(line) for line in shown.splitlines()] == [waited, final]


def test_a_session_gone_before_its_result_was_shown_costs_the_command_nothing(capsys, monkeypatch):
    """A session whose connection has gone by the time its lab has been shown the result hears
    nothing, and the command ends as it would have: its result shown, its status, nothing more."""
    gone = threading.Event()

    class Slow(io.StringIO):
        """A lab's screen that shows nothing until the session has gone."""

        def write(self, text: str) -> int:
            assert gone.wait(10)
            return super().write(text)

    screen = Slow()
    monkeypatch.setattr(sys, "stdout", screen)
    with tempfile.TemporaryDirectory(prefix="lab-cli-", dir="/tmp") as folder:
        path = Path(folder) / "socket"
        (Path(folder) / lab_cli.SETTINGS).write_text(json.dumps({"socket": str(path)}))
        (Path(folder) / lab_cli.LISTING).write_text(json.dumps([RESULT]))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            listener.listen()

            def serve() -> None:
                connection, _ = listener.accept()
                with connection, connection.makefile("rb") as stream:
                    call = json.loads(stream.readline())
                    answer = {"call_id": call["call_id"], **DONE, "read": False}
                    connection.sendall(json.dumps(answer).encode() + b"\n")
                    connection.shutdown(socket.SHUT_RDWR)
                gone.set()

            serving = threading.Thread(target=serve)
            serving.start()
            status = lab_cli.main(["lab_cli.py", folder, "result", "r-1"])
            serving.join(10)
    assert status == 0
    assert json.loads(screen.getvalue()) == DONE
    assert capsys.readouterr().err == ""


def test_a_command_whose_reader_has_gone_does_not_say_it_showed_its_result(monkeypatch):
    """A command whose stdout has no reader left showed its lab nothing, so it says of no result
    that it showed it: one that outlives its lab's turn, whose program has gone, prints into a
    closed pipe, and its session leaves the result to the lab's wake. It still ends with its own
    status, as a command read through ``| head`` does."""
    monkeypatch.setattr(lab_cli, "_reader_gone", False)
    reader, writer = os.pipe()
    os.close(reader)
    with os.fdopen(writer, "w") as closed:
        monkeypatch.setattr(sys, "stdout", closed)
        with session({**DONE, "read": False}) as (configuration, heard):
            status = lab_cli.main(["lab_cli.py", str(configuration), "result", "r-1"])
        [(_call, said, _)] = heard
        assert (status, said) == (0, b"")


def test_reactive_claude_age_heuristics_are_deleted():
    """Claude Code backgrounding is disabled at the harness boundary, so the old 110s age
    heuristics (``_left``, ``WAITED``, ``CALLED``) no longer exist in the client."""
    for name in ("_left", "WAITED", "CALLED"):
        assert not hasattr(lab_cli, name) and not hasattr(rmd, name)


@pytest.mark.parametrize("client", ["command", "script"])
@pytest.mark.parametrize("how", ["sigterm", "stderr_closed", "session_closed"])
def test_interrupting_or_detaching_followed_work_never_clobbers_workspace(clone, how, client):
    """Interrupting or detaching a followed ``work`` job after submission, a command's or a
    script's, restores any intermediate pushed files, never lays final outputs asynchronously, and
    never sends ``READ``."""
    origin = str(clone.parent / "origin.git")
    subprocess.check_call(["git", "init", "-q", "--bare", origin])
    subprocess.check_call(["git", "remote", "add", "origin", origin])
    (clone / "keep.txt").write_text("original\n")
    pushed_dir = clone.parent / "pushed"
    pushed_dir.mkdir()
    (pushed_dir / "keep.txt").write_text("intermediate\n")
    (pushed_dir / "temp.txt").write_text("temp\n")
    final_dir = clone.parent / "final"
    final_dir.mkdir()
    (final_dir / "keep.txt").write_text("clobbered\n")
    (final_dir / "final.txt").write_text("late\n")

    release_final = threading.Event()
    heard: list[bytes] = []

    with tempfile.TemporaryDirectory(prefix="lab-cli-", dir="/tmp") as folder:
        sock_path = Path(folder) / "socket"
        settings = {
            "socket": str(sock_path),
            "work": {"folder": str(clone), "variables": [], "given": []},
        }
        (Path(folder) / lab_cli.SETTINGS).write_text(json.dumps(settings))
        tool = {**WORK, "staging": {"leave_out": LEFT_OUT, "over": 1 << 20, "pointer": ""}}
        (Path(folder) / lab_cli.LISTING).write_text(json.dumps([tool]))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.settimeout(10)
            listener.bind(str(sock_path))
            listener.listen()

            def serve() -> None:
                conn, _ = listener.accept()
                with conn, conn.makefile("rb") as stream:
                    call = json.loads(stream.readline())
                    accept = {"call_id": call["call_id"], "request_id": "r1", "cores": 1}
                    conn.sendall(json.dumps(accept).encode() + b"\n")
                    push = {
                        "pushed": {
                            "path": str(pushed_dir),
                            "files": ["keep.txt", "temp.txt"],
                            "stdout": "tick\n",
                        }
                    }
                    conn.sendall(json.dumps(push).encode() + b"\n")
                    release_final.wait(10)
                    if how == "session_closed":
                        return
                    final = {
                        "returncode": 0,
                        "output_path": str(final_dir),
                        "output_digests": {"keep.txt": "a", "final.txt": "b"},
                        "read": False,
                    }
                    try:
                        conn.sendall(json.dumps(final).encode() + b"\n")
                        heard.append(stream.readline())
                    except OSError:
                        pass

            server = threading.Thread(target=serve)
            server.start()
            # A child process with real pipes, so signals & pipe hangup are real.
            command = [sys.executable, "-I", lab_cli.__file__, folder, "work", "--", "make"]
            script = [sys.executable, "-c", "import rmd; print(rmd.work('make'))"]
            proc = subprocess.Popen(
                command if client == "command" else script,
                env={
                    **os.environ,
                    "PATH": f"{folder}:{os.environ['PATH']}",
                    "PYTHONPATH": str(Path(rmd.__file__).parent),
                },
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            assert proc.stdout is not None and proc.stderr is not None
            if client == "command":
                assert proc.stdout.readline() == b"tick\n"
            deadline = time.monotonic() + 10
            while not (clone / "temp.txt").exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert (clone / "keep.txt").read_text() == "intermediate\n"
            assert (clone / "temp.txt").exists()
            if how == "sigterm":
                proc.send_signal(signal.SIGTERM)
                assert proc.wait(timeout=10) == 128 + signal.SIGTERM
                again = {
                    "command": "run `result r1 --wait`",
                    "script": "call rmd.result('r1', wait=True)",
                }
                assert (
                    f"[work] r1 is still running in the background: {again[client]} when you want "
                    "its output, or if you end your turn, you'll be woken when it finishes.\n"
                ) in proc.stderr.read().decode()
            elif how == "stderr_closed":
                proc.stderr.close()
                assert proc.wait(timeout=4) == 1
            else:
                release_final.set()
                assert proc.wait(timeout=10) == 1
                assert "the session closed before r1 ended" in proc.stderr.read().decode()
            release_final.set()
            server.join(10)
            proc.stdout.close()
            proc.stderr.close()

    assert (clone / "keep.txt").read_text() == "original\n"
    assert not (clone / "temp.txt").exists()
    assert not (clone / "final.txt").exists()
    assert heard == [] or heard == [b""]


def test_a_reply_prints_on_one_line_where_no_terminal_reads_it(monkeypatch):
    """A lab's program reads its shell's commands, whose indentation would fill its transcript; a
    person at a terminal reads the same reply indented."""

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    printed = []
    for screen in (io.StringIO(), Terminal()):
        monkeypatch.setattr(sys, "stdout", screen)
        with session({**DONE, "waiting": "1 note (Añ)"}) as (configuration, _):
            assert lab_cli.main(["lab_cli.py", str(configuration), "result", "r-1"]) == 0
        printed.append(screen.getvalue())
    compact, indented = printed
    assert compact.startswith('{"waiting":"1 note (Añ)",') and compact.count("\n") == 1
    assert indented.count("\n") > 1 and json.loads(compact) == json.loads(indented)


def test_a_grade_is_named_by_its_line_whatever_ends_it():
    """A harness that runs its shell in a terminal keeps the terminal's line ends."""
    for end in ("\n", "\r\n"):
        output = f"[grade] scope:one accepted{end}[work] scope:two runs on 2 cores{end}"
        assert lab_cli.requests(output) == {"grade": ["one"], "work": ["two"]}


@pytest.mark.parametrize("silent", [False, True])
def test_wait_readable_closes_kqueue_without_context_manager(monkeypatch, silent):
    """CPython's ``select.kqueue`` exposes ``.close()`` without ``__enter__``/``__exit__``. A wait
    that is given a time ends at it, where nothing comes."""
    import select as select_mod
    from types import SimpleNamespace

    closed = []

    class FakeKqueue:
        def __init__(self) -> None:
            self.calls = 0

        def control(self, changelist, max_events, timeout=None):
            self.calls += 1
            if changelist is not None:
                assert max_events == 0 and timeout == 0
                return []
            if silent:
                time.sleep(timeout)
                return []
            if self.calls == 2:
                # Initial writable edge on stderr pipe without EOF.
                return [SimpleNamespace(ident=22, flags=0)]
            return [SimpleNamespace(ident=11, flags=0)]

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(select_mod, "kqueue", FakeKqueue, raising=False)
    monkeypatch.setattr(
        select_mod,
        "kevent",
        lambda ident, filter, flags=0: SimpleNamespace(ident=ident, filter=filter, flags=flags),
        raising=False,
    )
    for name, val in (
        ("KQ_FILTER_READ", -1),
        ("KQ_FILTER_WRITE", -2),
        ("KQ_EV_ADD", 1),
        ("KQ_EV_CLEAR", 32),
        ("KQ_EV_EOF", 32768),
        ("KQ_EV_ERROR", 16384),
    ):
        monkeypatch.setattr(select_mod, name, val, raising=False)

    reader = rmd._Reader(SimpleNamespace(fileno=lambda: 11))
    monkeypatch.setattr(reader, "detached", lambda: False)
    if silent:
        with pytest.raises(TimeoutError):
            reader._wait_readable(22, time.monotonic() + 0.05)
    else:
        reader._wait_readable(22)
    assert closed == [True]
