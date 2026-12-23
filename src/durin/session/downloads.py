"""What the agents' commands fetch from outside, held to ``DAY_BYTES`` a day on this computer, so
that its person's home keeps its line: an HTTP proxy the host serves on loopback (``serve``) for as
long as it runs, which counts the bytes that come back and reads none of them. An ``https`` request
is a tunnel, and nothing is kept of where one went. Commands find it at ``address`` by the standard
variables (``session_program.proxy_environment``), as ordinary programs do; their harness is not
given it. Where its person has a proxy of their own, it goes through theirs."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import functools
import re
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import getproxies, proxy_bypass

DAY_BYTES = 10 * 10**9
FULL = (
    "10 GB downloaded today on this computer; more tomorrow. Files the group shares do not count."
)
# How often the count is written: what a host that is killed forgets, at most.
STEP_BYTES = 10**8
_CHUNK = 2**18
# What keeps a plain request's connection open, on which the next may ask for another host.
_KEPT = re.compile(r"(?im)^(?:proxy-)?connection:.*\n")

# Where the proxy listens, None while there is none.
address: tuple[str, int] | None = None


class _Count:
    """The bytes fetched on the computer's day, kept in the file at ``path``."""

    def __init__(self, path: Path) -> None:
        self.path, self.day, self.size = path, "", 0
        with contextlib.suppress(OSError, ValueError):
            day, size = path.read_text().split()
            self.day, self.size = day, int(size)

    def add(self, size: int) -> bool:
        """Whether today has room, ``size`` bytes later."""
        today = date.today().isoformat()
        before = self.size if self.day == today else 0
        self.day, self.size = today, before + size
        if before // STEP_BYTES < self.size // STEP_BYTES:
            with contextlib.suppress(OSError):
                self.path.write_text(f"{self.day} {self.size}\n")
        return self.size < DAY_BYTES


async def serve(path: Path) -> None:
    """Serve the proxy, its count kept at ``path``, until cancelled."""
    global address
    carry = functools.partial(_carry, _Count(path))
    server = await asyncio.start_server(carry, "127.0.0.1", 0, limit=_CHUNK)
    address = server.sockets[0].getsockname()
    try:
        await server.serve_forever()
    finally:
        address = None


async def _carry(count: _Count, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """One request, alone on its connection, and its answer."""
    with contextlib.closing(writer), contextlib.suppress(OSError, asyncio.IncompleteReadError):
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        if not count.add(0):
            return _refuse(writer, 429, FULL)
        try:
            back, there = await _open(*head.split(" ", 2), writer)
        except (OSError, ValueError) as error:
            return _refuse(writer, 502, f"No connection: {error}")
        with contextlib.closing(there):
            async with asyncio.TaskGroup() as both:
                both.create_task(_copy(reader, there))
                both.create_task(_copy(back, writer, count))


def _refuse(writer: asyncio.StreamWriter, status: int, why: str) -> None:
    """The refusal says why twice, since a program shows its first line of a tunnel's alone."""
    body = f"{why}\n".encode()
    head = f"HTTP/1.1 {status} {why}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    writer.write(head.encode() + body)


async def _open(
    method: str, target: str, rest: str, writer: asyncio.StreamWriter
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """The connection that a request's first line asks for, the request sent on it, or its tunnel's
    ``writer`` told that it is open."""
    tunnel = method == "CONNECT"
    url = urlsplit(f"//{target}" if tunnel else target)
    if not url.hostname or url.scheme != ("" if tunnel else "http"):
        raise ValueError(f"{target} is no address of a proxy's")
    if not tunnel:
        rest = _KEPT.sub("", rest).replace("\r\n", "\r\nConnection: close\r\n", 1)
    theirs = urlsplit(getproxies().get("https" if tunnel else "http", ""))
    through = theirs.scheme == "http" and not proxy_bypass(url.hostname)
    if through and theirs.username:
        login = unquote(f"{theirs.username}:{theirs.password or ''}").encode()
        said = f"\r\nProxy-Authorization: Basic {base64.b64encode(login).decode()}\r\n"
        rest = rest.replace("\r\n", said, 1)
    to = theirs if through else url
    # Both kinds of address are tried at once, as ordinary programs do.
    back, there = await asyncio.open_connection(
        to.hostname, to.port or 80, limit=_CHUNK, happy_eyeballs_delay=0.25
    )
    if tunnel and not through:
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        return back, there
    if not through:
        path = re.sub("^[^/]*//[^/?]*", "", target)
        target = path if path.startswith("/") else f"/{path}"
    there.write(f"{method} {target} {rest}".encode("latin-1"))
    return back, there


async def _copy(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, count: _Count | None = None
) -> None:
    """Each byte of ``reader`` to ``writer`` and its end, or the end of today's room."""
    while data := await reader.read(_CHUNK):
        if count is not None and not count.add(len(data)):
            raise ConnectionError(FULL)
        writer.write(data)
        await writer.drain()
    writer.write_eof()
