"""A turn's shell prefix. Only the three descriptors cross for I/O. The private file
authenticates the caller even where another room can connect to a named Unix socket."""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import shlex
import socket
import sys
import tempfile
from pathlib import Path


def _call(path: Path, command: str) -> int:
    address, key = path.read_bytes().split(b"\n", 1)
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(address)
        socket.send_fds(peer, [b"!"], [0, 1, 2])
        words = [os.getcwd(), command, *(f"{k}={v}" for k, v in os.environ.items())]
        body = key + os.fsencode("\0".join(words))
        peer.sendall(len(body).to_bytes(8) + body)
        return int(peer.recv(16))


@contextlib.asynccontextmanager
async def prefix(own, room, shell, exclude):
    from durin.session import isolation

    loop = asyncio.get_running_loop()
    key = secrets.token_bytes(32)
    tasks = set()

    async def serve(peer):
        with peer, contextlib.ExitStack() as close, contextlib.suppress(EOFError, ConnectionError):
            ready = asyncio.Event()
            loop.add_reader(peer, ready.set)
            try:
                await ready.wait()
            finally:
                loop.remove_reader(peer)
            _, files, _, _ = socket.recv_fds(peer, 1, 3)
            for fd in files:
                close.callback(os.close, fd)
            if len(files) != 3:
                return
            reader, writer = await asyncio.open_unix_connection(sock=peer)
            close.callback(writer.close)
            size = int.from_bytes(await reader.readexactly(8))
            if size < 32 or not secrets.compare_digest(await reader.readexactly(32), key):
                return
            cwd, command, *pairs = os.fsdecode(await reader.readexactly(size - 32)).split("\0")
            env = dict(pair.split("=", 1) for pair in pairs)
            for name in exclude:
                env.pop(name, None)
            process = await isolation.launch_async(
                isolation.fenced(["/bin/bash", "-c", command], room),
                environment={**env, **shell},
                cwd=Path(cwd),
                tied=True,
                stdin=files[0],
                stdout=files[1],
                stderr=files[2],
            )
            gone = asyncio.create_task(reader.read(1))
            done = asyncio.create_task(process.wait())
            try:
                await asyncio.wait((done, gone), return_when=asyncio.FIRST_COMPLETED)
                if done.done():
                    code = done.result()
                    writer.write(str(code if code >= 0 else 128 - code).encode())
                    await writer.drain()
            finally:
                gone.cancel()
                await isolation.stop_async(process, process.pid)

    async def accept():
        while True:
            peer, _ = await loop.sock_accept(listener)
            task = asyncio.create_task(serve(peer))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    with (
        tempfile.TemporaryDirectory(dir="/tmp") as folder,
        socket.socket(socket.AF_UNIX) as listener,
    ):
        address = folder + "/shell"
        listener.bind(address)
        listener.listen()
        listener.setblocking(False)
        secret, program = own / "caller", own / "prefix"
        secret.write_bytes(os.fsencode(address) + b"\n" + key)
        run = shlex.join([sys.executable, "-I", __file__, str(secret)])
        program.write_text(f'#!/bin/sh\nexec {run} "$1"\n')
        program.chmod(0o700)
        accepting = asyncio.create_task(accept())
        try:
            yield shlex.quote(str(program))
        finally:
            accepting.cancel()
            for task in tasks:
                task.cancel()
            await asyncio.gather(accepting, *tasks, return_exceptions=True)
            secret.unlink(missing_ok=True)
            program.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(_call(Path(sys.argv[1]), sys.argv[2]))
