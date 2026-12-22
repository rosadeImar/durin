"""A lab's verbs as commands of its shell (``durin.session.lab_cli``): what a command says back to
its session once it has shown its lab the result the session handed it."""

from __future__ import annotations

import io
import os
import socket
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


class Screen(io.StringIO):
    """A lab's screen that takes a moment to show what is written to it, so that a word said
    before a result was shown is heard while the screen does not hold it yet."""

    def write(self, text: str) -> int:
        time.sleep(0.2)
        return super().write(text)


@contextmanager
def session(*replies: dict, screen: io.StringIO | None = None) -> Iterator[tuple[Path, list]]:
    """A session's socket that answers each call it is sent, one connection each, with the next of
    ``replies``, and hears that connection to its end: the configuration of its lab's commands, and
    for each call what it asked, what its client said after its reply, and what the lab's
    ``screen`` showed as the session heard it."""
    heard: list[tuple[dict, bytes, str]] = []
    with tempfile.TemporaryDirectory(prefix="lab-cli-", dir="/tmp") as folder:
        path = Path(folder) / "socket"
        (Path(folder) / lab_cli.SETTINGS).write_text(json.dumps({"socket": str(path)}))
        (Path(folder) / lab_cli.LISTING).write_text(json.dumps([RESULT, GRADE]))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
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
                        said = stream.readline()
                        heard.append((call, said, "" if screen is None else screen.getvalue()))

            serving = threading.Thread(target=serve)
            serving.start()
            yield Path(folder), heard
            serving.join(10)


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


def test_a_grade_is_named_by_its_line_whatever_ends_it():
    """A harness that runs its shell in a terminal keeps the terminal's line ends."""
    for end in ("\n", "\r\n"):
        output = f"[grade] scope:one accepted{end}[work] scope:two runs on 2 cores{end}"
        assert lab_cli.requests(output) == {"grade": ["one"], "work": ["two"]}
