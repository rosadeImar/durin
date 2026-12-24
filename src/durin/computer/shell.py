"""The words a turn's harness puts before a command, by which the host starts it in the turn's one
room, so that what one leaves running the next finds. Only the three descriptors cross for I/O. A
mode-0700 temporary folder outside the session holds the socket and the key that says a caller read
it, so nothing inside the session can reach either by relative path or symlink."""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import socket
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

SOCKET = "shell"
# Wrapper variables stripped before any child command runs in the room.
ENV = ("DURIN_PYTHON", "DURIN_SHELL", "DURIN_CALLER", "DURIN_RUNS")
# How often a room without a PID namespace looks for descendant groups a command started.
_WATCH_SECONDS = 0.25


@dataclass(frozen=True, slots=True)
class Caller:
    """One turn's host-side command runner: its Python, this script, and its per-turn secret file
    inside a mode-0700 folder outside the session."""

    python: str
    script: str
    secret: Path

    @property
    def folder(self) -> Path:
        return self.secret.parent

    @property
    def argv(self) -> tuple[str, ...]:
        return (self.python, "-I", self.script, str(self.secret))


def _call(path: Path, command: list[str]) -> int:
    names, key = path.read_bytes().split(b"\n", 1)
    exclude = set(os.fsdecode(names).split("\0"))
    words = [
        os.getcwd(),
        str(len(command)),
        *command,
        *(f"{k}={v}" for k, v in os.environ.items() if k not in exclude),
    ]
    body = os.fsencode("\0".join(words))
    # By its name alone: a socket's whole path holds 108 characters at most, 104 on a Mac.
    os.chdir(path.parent)
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(SOCKET)
        socket.send_fds(peer, [key], [0, 1, 2])
        peer.sendall(len(body).to_bytes(8) + body)
        return int(peer.recv(16) or b"126")


def _write_secret(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


@contextlib.asynccontextmanager
async def prefix(directory, room, shell, exclude):
    """Host-side command runner for ``room``: yields a ``Caller`` whose secret and Unix socket sit
    in a mode-0700 temporary folder outside ``directory``."""
    from durin.session import isolation

    loop = asyncio.get_running_loop()
    key = secrets.token_bytes(32)
    excluded = sorted({*exclude, *ENV})
    tasks: set[asyncio.Task[None]] = set()
    inside = None
    has_pidns = False

    async def serve(peer):
        with (
            peer,
            contextlib.suppress(EOFError, ConnectionError),
            contextlib.ExitStack() as close,
            contextlib.ExitStack() as given,
        ):
            ready = asyncio.Event()
            loop.add_reader(peer, ready.set)
            try:
                await ready.wait()
            finally:
                loop.remove_reader(peer)
            said, files, _, _ = socket.recv_fds(peer, len(key), 3)
            for fd in files:
                given.callback(os.close, fd)
            if len(files) != 3 or not secrets.compare_digest(said, key):
                return
            reader, writer = await asyncio.open_unix_connection(sock=peer)
            close.callback(writer.close)
            size = int.from_bytes(await reader.readexactly(8))
            cwd, count, *words = os.fsdecode(await reader.readexactly(size)).split("\0")
            command, pairs = words[: int(count)], words[int(count) :]
            env = {**dict(pair.split("=", 1) for pair in pairs), **shell}
            env.setdefault(isolation.SHELL_ID, secrets.token_hex(8))
            process = await isolation.launch_async(
                isolation.fenced(command, inside),
                environment=env,
                cwd=Path(cwd),
                tied=True,
                stdin=files[0],
                stdout=files[1],
                stderr=files[2],
            )
            given.close()  # whoever reads the command's output waits until all who write it end
            isolation.first(process.pid)
            tracked: set[int] = set()

            def track(group: int) -> None:
                tracked.add(group)
                isolation.JOBS[group] = True
                isolation.GROUPS[group] = directory

            track(process.pid)
            gone = asyncio.create_task(reader.read(1))
            done = asyncio.create_task(process.wait())

            async def watch() -> None:
                while True:
                    await asyncio.sleep(_WATCH_SECONDS)
                    found = await isolation.run_unpooled(isolation._descendant_groups, tracked)
                    for extra in found - tracked:
                        track(extra)

            watcher = None if has_pidns else asyncio.create_task(watch())
            try:
                await asyncio.wait((done, gone), return_when=asyncio.FIRST_COMPLETED)
                if done.done():
                    code = done.result()
                    writer.write(str(code if code >= 0 else 128 - code).encode())
                    await writer.drain()
                    if watcher is not None:
                        watcher.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await watcher
                        watcher = None
                    # What it left running goes on, counted still, until the turn ends.
                    await isolation.emptied(process.pid, tracked=tracked, on_found=track)
            finally:
                gone.cancel()
                if watcher is not None:
                    watcher.cancel()
                extra: set[int] = set()
                try:
                    if process.returncode is None or any(
                        isolation._group_alive(group) for group in tracked
                    ):
                        extra = await isolation.run_unpooled(isolation._descendant_groups, tracked)
                        await isolation.stop_async(process, process.pid)
                finally:
                    if process.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            process.kill()
                    isolation._kill(tracked | extra)
                    for group in tracked | extra:
                        isolation.GROUPS.pop(group, None)
                        isolation.JOBS.pop(group, None)

    async def accept():
        while True:
            peer, _ = await loop.sock_accept(listener)
            task = asyncio.create_task(serve(peer))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    with (
        tempfile.TemporaryDirectory(prefix="durin-sh-", dir="/var/tmp") as holder,
        socket.socket(socket.AF_UNIX) as listener,
    ):
        os.chmod(holder, 0o700)
        folder = Path(holder)
        bounded = None if room is None else replace(room, private=(*room.private, folder))
        with contextlib.nullcontext() if bounded is None else isolation.held(bounded) as first:
            inside = bounded
            if first is not None:
                has_pidns = True
                inside = replace(bounded, room=first)
                # What leaves the group of its command is the room's still.
                isolation.GROUPS[first] = directory
            secret, address = folder / "caller", folder / SOCKET
            listener.bind(str(address))
            listener.listen()
            listener.setblocking(False)
            _write_secret(secret, os.fsencode("\0".join(excluded)) + b"\n" + key)
            accepting = asyncio.create_task(accept())
            try:
                yield Caller(sys.executable, __file__, secret)
            finally:
                accepting.cancel()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(accepting, *tasks, return_exceptions=True)
                isolation.GROUPS.pop(first, None)


if __name__ == "__main__":
    sys.exit(_call(Path(sys.argv[1]), sys.argv[2:]))
