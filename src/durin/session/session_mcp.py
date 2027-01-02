"""Calls on a session's socket: one of its verbs (``_call``), by which its client's configuration is
made (``lab_cli.configure``), and its lab's Git (``git``), which Git runs as the remote helper of
its clone's ``origin`` (``lab_cli.GIT``). It uses the standard library alone and is run as
``python -I session_mcp.py --bridge SOCKET --git REMOTE URL``.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import uuid

_CHUNK = 64 * 1024


def _call(bridge: str, operation: str, arguments: dict) -> dict:
    call_id = uuid.uuid4().hex
    request = {"operation": operation, "call_id": call_id, **arguments}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect(bridge)
        connection.sendall(json.dumps(request).encode() + b"\n")
        with connection.makefile("rb") as stream:
            response = json.loads(stream.readline())
    if response.pop("call_id", None) != call_id:
        raise ValueError(f"{operation} returned a different invocation identity")
    return response


def git(bridge: str) -> int:
    """Git's remote helper, of Git's ``connect`` capability: asked to connect to a service, it calls
    ``git`` with it on the session's socket, and once the session accepts, carries Git's own
    protocol both ways between Git and the service the session runs on the island repository,
    until the session's end closes. Git asks for nothing else."""
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    if stdin.readline() == b"capabilities\n":
        stdout.write(b"connect\n\n")
        stdout.flush()
    line = stdin.readline()
    if not line.startswith(b"connect "):
        return 0
    call_id = uuid.uuid4().hex
    request = {"operation": "git", "call_id": call_id, "service": line.split()[1].decode()}
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(bridge)
        connection.sendall(json.dumps(request).encode() + b"\n")
        # Buffered: Git's protocol may follow the session's answer in the same read.
        session = connection.makefile("rb")
        answer = json.loads(session.readline())
    except (OSError, ValueError) as error:
        answer = {"error": f"the session's socket: {type(error).__name__}: {error}"}
    if "error" in answer or answer.get("call_id") != call_id:
        sys.stderr.write(f"fatal: {answer.get('error', 'the session answered another call')}\n")
        return 128
    stdout.write(b"\n")
    stdout.flush()

    def up() -> None:
        try:
            while data := stdin.read1(_CHUNK):
                connection.sendall(data)
            connection.shutdown(socket.SHUT_WR)
        except OSError:
            pass  # the session's end has closed, and what it said is read below

    threading.Thread(target=up, daemon=True).start()
    while data := session.read1(_CHUNK):
        stdout.write(data)
        stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bridge", required=True)
    # Run by Git as a remote helper, with the remote's name and its URL.
    parser.add_argument("--git", nargs="+", required=True)
    return git(parser.parse_args(argv).bridge)


if __name__ == "__main__":
    sys.exit(main())
