"""A lab's verbs as commands of its shell (``durin.session.lab_cli``): what work sends to Git and
to its session, and what a command says back once it has shown its lab a result."""

from __future__ import annotations

import io
import os
import shlex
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
from durin.session import lab_cli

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


@pytest.fixture(autouse=True)
def no_harness(monkeypatch):
    """Whatever program's shell runs these tests, no harness waits for the tool's command."""
    monkeypatch.delenv("CLAUDECODE", raising=False)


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
    final = {"request_id": accepted["request_id"], **graded}
    assert shown == screen.getvalue() and shown.endswith(json.dumps(final, indent=2) + "\n")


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


@pytest.mark.parametrize(
    ("harness", "called", "said"),
    [
        ("CLAUDECODE", 5, True),
        ("CLAUDECODE", 115, False),
        ("CLAUDECODE", None, False),
        ("X", 500, True),
    ],
    ids=["waited for", "late", "of no known age", "of another harness"],
)
def test_a_result_is_said_read_only_while_claude_code_waits_for_its_command(
    monkeypatch, harness, called, said
):
    """Claude Code leaves a command in the background two minutes into it, and what it then prints
    goes to a file. A result printed there is not said read, so that its lab's wake brings it: a
    grade that ended during a turn's last words was told to nobody. One whose call's age nothing
    tells is taken for such a command."""
    monkeypatch.setenv(harness, "1")
    monkeypatch.setattr(lab_cli.os, "getsid", lambda _: 0)
    monkeypatch.delenv(lab_cli.CALLED, raising=False)
    if called is not None:
        monkeypatch.setenv(lab_cli.CALLED, str(time.time() - called))
    with session({**DONE, "read": False}) as (configuration, heard):
        status = lab_cli.main(["lab_cli.py", str(configuration), "result", "r-1"])
    [(_call, word, _)] = heard
    assert (status, word) == (0, lab_cli.READ if said else b"")


@pytest.mark.skipif(sys.platform != "linux", reason="a call's shell is read in /proc")
def test_a_calls_age_is_its_shells_and_not_the_tools():
    """`sleep 100; grade ...` is as old as its shell, which is what Claude Code waits for."""
    ask = "from durin.session import lab_cli; lab_cli.WAITED = 1; print(lab_cli._left())"
    environment = {**os.environ, "CLAUDECODE": "1", "PYTHONPATH": os.pathsep.join(sys.path)}
    environment.pop(lab_cli.CALLED, None)
    for wait, left in (("true", "False"), ("sleep 1.5", "True")):
        line = shlex.join([sys.executable, "-c", ask])
        ran = subprocess.run(
            ["/bin/sh", "-c", f"{wait}; {line}; true"],
            capture_output=True,
            text=True,
            input="",
            env=environment,
            start_new_session=True,
        )
        assert ran.stdout.strip() == left, ran.stderr


def test_a_grade_is_named_by_its_line_whatever_ends_it():
    """A harness that runs its shell in a terminal keeps the terminal's line ends."""
    for end in ("\n", "\r\n"):
        output = f"[grade] scope:one accepted{end}[work] scope:two runs on 2 cores{end}"
        assert lab_cli.requests(output) == {"grade": ["one"], "work": ["two"]}
