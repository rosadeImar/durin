"""The words a turn's harness puts before a command, by which the host starts it in the turn's one
room, so that what one leaves running the next finds. Only the three descriptors cross for I/O. The
harness's own folder, which no command sees, holds the socket and the key that says a caller read
it, since a Linux that makes no room lets any program find a socket."""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import shlex
import socket
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

SOCKET = "shell"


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


@contextlib.asynccontextmanager
async def prefix(directory, own, room, shell, exclude):
    """The words that run in ``room`` the command that follows them."""
    from durin.session import isolation, lab_cli

    loop = asyncio.get_running_loop()
    key = secrets.token_bytes(32)
    tasks = set()
    inside = None

    async def serve(peer):
        called = {lab_cli.CALLED: str(time.time())}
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
            env = dict(pair.split("=", 1) for pair in pairs)
            process = await isolation.launch_async(
                isolation.fenced(command, inside),
                environment={**env, **shell, **called},
                cwd=Path(cwd),
                tied=True,
                stdin=files[0],
                stdout=files[1],
                stderr=files[2],
            )
            given.close()  # whoever reads the command's output waits until all who write it end
            isolation.first(process.pid)
            isolation.JOBS[process.pid] = True
            isolation.GROUPS[process.pid] = directory
            gone = asyncio.create_task(reader.read(1))
            done = asyncio.create_task(process.wait())
            try:
                await asyncio.wait((done, gone), return_when=asyncio.FIRST_COMPLETED)
                if done.done():
                    code = done.result()
                    writer.write(str(code if code >= 0 else 128 - code).encode())
                    await writer.drain()
                    # What it left running goes on, counted still, until the turn ends.
                    await isolation.emptied(process.pid)
            finally:
                isolation.GROUPS.pop(process.pid, None)
                isolation.JOBS.pop(process.pid, None)
                gone.cancel()
                await isolation.stop_async(process, process.pid)

    async def accept():
        while True:
            peer, _ = await loop.sock_accept(listener)
            task = asyncio.create_task(serve(peer))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    with (
        socket.socket(socket.AF_UNIX) as listener,
        contextlib.nullcontext() if room is None else isolation.held(room) as first,
    ):
        inside = room
        if first is not None:
            inside = replace(room, room=first)
            # What leaves the group of its command is the room's still.
            isolation.GROUPS[first] = directory
        secret, address = own / "caller", own / SOCKET
        address.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            (Path(folder) / "own").symlink_to(own)
            listener.bind(f"{folder}/own/{SOCKET}")
        listener.listen()
        listener.setblocking(False)
        secret.write_bytes(os.fsencode("\0".join(exclude)) + b"\n" + key)
        accepting = asyncio.create_task(accept())
        try:
            yield shlex.join([sys.executable, "-I", __file__, str(secret)])
        finally:
            accepting.cancel()
            for task in tasks:
                task.cancel()
            await asyncio.gather(accepting, *tasks, return_exceptions=True)
            isolation.GROUPS.pop(first, None)
            for path in (secret, address):
                path.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(_call(Path(sys.argv[1]), sys.argv[2:]))
