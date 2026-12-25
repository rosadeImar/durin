"""A door in a room's wall: what one side of it listens at, carried to an address on the other.

A room's commands have no network of the computer's, so what they may reach is carried to them
(``carry``): each connection a door accepts goes to a new one it makes on the other side, both held
(``Carried``) until they end or the door does. A connection no thread can be started for, or past
the most a door holds, is refused, and the next one is taken (``accept``).

Run as a program, ``python -I door.py --control FD [--room PID] [--listen HOST PORT SOCKET]...
[--connect SOCKET HOST PORT]... [-- COMMAND...]``, it is a room's end of its doors. It listens at
each address the room's commands call and carries each connection to the Unix socket whose other end
is outside (``--listen``), and at each Unix socket, whose connections it carries to an address of
the room (``--connect``). It is a container's first process, and runs the container's command and
ends with it; or, given a room's first process (``--room``), it enters that room's network alone, so
that the room's commands neither see it nor can end it, and stands until its control ends. It says
on the control descriptor, a socket, that its doors are open and its command started
(``STARTED``), so that a container that ends without saying so is one that never started its
program. Its starter stops it by closing the control, and its command is then sent SIGTERM, as a
turn's program is. It uses the standard library alone.
"""

from __future__ import annotations

import argparse
import errno
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from functools import partial

# What a door says on its control once it listens and has started its command.
STARTED = b"started\n"
# The most sockets one door holds, two for each connection, each with a thread of its process's,
# which carries other rooms' too.
MOST = 512


def pump(source: socket.socket, target: socket.socket) -> None:
    """Copy what ``source`` sends to ``target`` until it ends, then end ``target``'s side."""
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    finally:
        with suppress(OSError):
            target.shutdown(socket.SHUT_WR)


def both(
    client: socket.socket,
    upstream: socket.socket,
    answer: Callable[[socket.socket, socket.socket], None] = pump,
) -> None:
    """Carry ``client`` and ``upstream`` to each other until each has ended its side, what
    ``upstream`` answers by ``answer``."""
    back = threading.Thread(target=answer, args=(upstream, client), daemon=True)
    try:
        back.start()
    except RuntimeError:
        # No thread for its answer: the connection is refused.
        return
    pump(client, upstream)
    back.join()


class Carried:
    """The connections a door carries, both ends of each, which all end when it does."""

    def __init__(self) -> None:
        self.ended = False
        self._open: set[socket.socket] = set()
        self._lock = threading.Lock()

    @property
    def full(self) -> bool:
        """Whether it holds ``MOST``."""
        return len(self._open) >= MOST

    @contextmanager
    def holding(self, connection: socket.socket) -> Iterator[socket.socket]:
        """``connection`` held while its block runs, and closed after it."""
        with self._lock:
            self._open.add(connection)
            ended = self.ended
        if ended:
            _end(connection)
        try:
            with connection:
                yield connection
        finally:
            with self._lock:
                self._open.discard(connection)

    def end(self) -> None:
        """End every connection held, and each one held from now on."""
        with self._lock:
            self.ended = True
            held = list(self._open)
        for connection in held:
            _end(connection)


def _end(connection: socket.socket) -> None:
    with suppress(OSError):
        connection.shutdown(socket.SHUT_RDWR)


def accept(
    listener: socket.socket, carried: Carried, handle: Callable[..., None], *arguments
) -> None:
    """Hand each connection ``listener`` accepts to ``handle`` with ``arguments``, in a thread of
    its own, held by ``carried``, until the listener is shut. One that no thread can be started
    for, or that comes while ``carried`` is full, is refused, and the next is taken."""
    while not carried.ended:
        try:
            client, _ = listener.accept()
        except OSError as error:
            if carried.ended or error.errno in (errno.EBADF, errno.EINVAL) or listener.fileno() < 0:
                return
            time.sleep(0.05)
            continue
        if carried.ended or carried.full:
            client.close()
            if carried.ended:
                return
            continue

        def held(client: socket.socket = client) -> None:
            with carried.holding(client):
                handle(client, *arguments)

        try:
            threading.Thread(target=held, daemon=True).start()
        except RuntimeError:
            client.close()


def shut(listener: socket.socket, carried: Carried) -> None:
    """End a door: every connection it carries, and the ``accept`` that waits on its listener."""
    carried.end()
    try:
        listener.shutdown(socket.SHUT_RDWR)
    except OSError:
        # A Mac shuts no listener: a last connection wakes what waits on it.
        with suppress(OSError), socket.socket(listener.family) as last:
            last.connect(listener.getsockname())
    listener.close()


def _join(client: socket.socket, carried: Carried, connect: Callable[[], socket.socket]) -> None:
    try:
        upstream = connect()
    except OSError:
        return
    with carried.holding(upstream):
        both(client, upstream)


def carry(listener: socket.socket, carried: Carried, connect: Callable[[], socket.socket]) -> None:
    """Carry each connection ``listener`` accepts to a new one ``connect`` makes, both ways, until
    the listener is shut."""
    accept(listener, carried, _join, carried, connect)


def unix(path: str) -> socket.socket:
    """A connection to the Unix socket at ``path``."""
    connection = socket.socket(socket.AF_UNIX)
    try:
        connection.connect(path)
    except OSError:
        connection.close()
        raise
    return connection


def listening(path: str) -> socket.socket:
    """A Unix socket that listens at ``path``."""
    listener = socket.socket(socket.AF_UNIX)
    try:
        listener.bind(path)
        listener.listen()
    except OSError:
        listener.close()
        raise
    return listener


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--control", type=int, required=True)
    parser.add_argument("--room", type=int)
    parser.add_argument("--listen", nargs=3, action="append", default=[])
    parser.add_argument("--connect", nargs=3, action="append", default=[])
    parser.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args(argv)
    if options.room is not None:
        # Before any thread starts, which would keep this process out.
        os.setns(os.pidfd_open(options.room), os.CLONE_NEWUSER | os.CLONE_NEWNET)
    doors = [
        (socket.create_server((host, int(port))), partial(unix, path))
        for host, port, path in options.listen
    ] + [
        (listening(path), partial(socket.create_connection, (host, int(port))))
        for path, host, port in options.connect
    ]
    for listener, connect in doors:
        threading.Thread(target=carry, args=(listener, Carried(), connect), daemon=True).start()
    command = options.command[1:] if options.command[:1] == ["--"] else options.command
    try:
        process = subprocess.Popen(command) if command else None
    except OSError as error:
        print(f"the container cannot run its program: {error}", file=sys.stderr)
        return 127
    # A turn stopped before it is said has closed its control, which stops the command below.
    with suppress(OSError):
        os.write(options.control, STARTED)
    # What the command prints is its own: this process keeps no end of its output.
    os.dup2(2, 1)

    def stopped() -> None:
        # A control closed with that word unread is reset, and stops the command as a close does.
        with socket.socket(fileno=options.control) as control, suppress(ConnectionResetError):
            while control.recv(1024):
                pass
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGTERM)

    if process is None:
        stopped()
        return 0
    threading.Thread(target=stopped, daemon=True).start()
    code = process.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main())
