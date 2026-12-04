"""A lab's verbs as commands of its shell (``durin.session.lab_cli``): what a command says back to
its session once it has shown its lab the result the session handed it."""

from __future__ import annotations

import io
import socket
import tempfile
import threading
from collections.abc import Callable, Iterator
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


@contextmanager
def session(reply: dict, after: Callable[[socket.socket], None]) -> Iterator[Path]:
    """A session's socket that answers one call with ``reply``, then hands its connection to
    ``after``; the configuration of its lab's commands."""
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
                    answer = {"call_id": call["call_id"], **reply}
                    connection.sendall(json.dumps(answer).encode() + b"\n")
                    after(connection)

            serving = threading.Thread(target=serve)
            serving.start()
            yield Path(folder)
            serving.join(10)


DONE = {"request_id": "r-1", "state": "done", "correct": True}


@pytest.mark.parametrize("asked", [True, False], ids=["asked", "not asked"])
def test_a_result_is_said_read_once_shown_where_its_session_asked(capsys, asked):
    """A reply that hands the lab a result its session asks about (``"read": false``) is said read
    on its connection once its lab has been shown it, and only then. One that asks nothing hears
    nothing: its session, an older one, has closed its side, and a line there would reach a
    computer's bridge for a connection that is gone."""
    said: list[tuple[bytes, str]] = []

    def heard(connection: socket.socket) -> None:
        line = connection.makefile("rb").readline()
        said.append((line, capsys.readouterr().out))

    reply = {**DONE, "read": False} if asked else DONE
    with session(reply, heard) as configuration:
        status = lab_cli.main(["lab_cli.py", str(configuration), "result", "r-1"])
    [(line, shown)] = said
    assert status == 0
    if asked:
        # The result was on the lab's screen, as the lab reads it, before it was said read.
        assert line == lab_cli.READ
        assert json.loads(shown) == DONE
    else:
        assert line == b""


def test_a_session_gone_before_its_result_was_shown_costs_the_command_nothing(capsys, monkeypatch):
    """A session whose connection has gone by the time its lab has been shown the result hears
    nothing, and the command ends as it would have: its result shown, its status, nothing more."""
    gone = threading.Event()

    def close(connection: socket.socket) -> None:
        connection.shutdown(socket.SHUT_RDWR)
        gone.set()

    class Slow(io.StringIO):
        """A lab's screen that shows nothing until the session has gone."""

        def write(self, text: str) -> int:
            assert gone.wait(10)
            return super().write(text)

    screen = Slow()
    monkeypatch.setattr("sys.stdout", screen)
    with session({**DONE, "read": False}, close) as configuration:
        status = lab_cli.main(["lab_cli.py", str(configuration), "result", "r-1"])
    assert status == 0
    assert json.loads(screen.getvalue()) == DONE
    assert capsys.readouterr().err == ""
