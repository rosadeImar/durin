"""A turn's shell prefix. Only the three descriptors cross for I/O. The private file
authenticates the caller even where another room can connect to a named Unix socket."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import os
import secrets
import shlex
import socket
import sys
import tempfile
from pathlib import Path


def _call(path: Path, command: str) -> int:
    address, names, key = path.read_bytes().split(b"\n", 2)
    exclude = set(os.fsdecode(names).split("\0"))
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(address)
        # A temporary socket path can be replaced. Check its owner before sending descriptors.
        nonce = secrets.token_bytes(32)
        peer.sendall(nonce)
        proof = hmac.digest(key, nonce, "sha256")
        if not secrets.compare_digest(peer.recv(32, socket.MSG_WAITALL), proof):
            return 126
        socket.send_fds(peer, [b"!"], [0, 1, 2])
        words = [
            os.getcwd(),
            command,
            *(f"{k}={v}" for k, v in os.environ.items() if k not in exclude),
        ]
        body = os.fsencode("\0".join(words))
        peer.sendall(hmac.digest(key, b"caller" + nonce, "sha256") + len(body).to_bytes(8) + body)
        return int(peer.recv(16) or b"126")


@contextlib.asynccontextmanager
async def prefix(directory, own, room, shell, exclude):
    from durin.session import isolation

    loop = asyncio.get_running_loop()
    key = secrets.token_bytes(32)
    tasks = set()

    async def serve(peer):
        with (
            peer,
            contextlib.suppress(EOFError, ConnectionError),
            contextlib.ExitStack() as close,
            contextlib.ExitStack() as given,
        ):
            nonce = b""
            while len(nonce) < 32:
                if not (part := await loop.sock_recv(peer, 32 - len(nonce))):
                    return
                nonce += part
            await loop.sock_sendall(peer, hmac.digest(key, nonce, "sha256"))
            ready = asyncio.Event()
            loop.add_reader(peer, ready.set)
            try:
                await ready.wait()
            finally:
                loop.remove_reader(peer)
            _, files, _, _ = socket.recv_fds(peer, 1, 3)
            for fd in files:
                given.callback(os.close, fd)
            if len(files) != 3:
                return
            reader, writer = await asyncio.open_unix_connection(sock=peer)
            close.callback(writer.close)
            proof = hmac.digest(key, b"caller" + nonce, "sha256")
            if not secrets.compare_digest(await reader.readexactly(32), proof):
                return
            size = int.from_bytes(await reader.readexactly(8))
            cwd, command, *pairs = os.fsdecode(await reader.readexactly(size)).split("\0")
            env = dict(pair.split("=", 1) for pair in pairs)
            process = await isolation.launch_async(
                isolation.fenced(["/bin/bash", "-c", command], room),
                environment={**env, **shell},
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
        tempfile.TemporaryDirectory(dir="/tmp") as folder,
        socket.socket(socket.AF_UNIX) as listener,
    ):
        address = folder + "/shell"
        listener.bind(address)
        listener.listen()
        listener.setblocking(False)
        secret, program = own / "caller", own / "prefix"
        secret.write_bytes(os.fsencode(address + "\n" + "\0".join(exclude)) + b"\n" + key)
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
