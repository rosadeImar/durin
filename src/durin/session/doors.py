"""A room's doors on a person's computer: the only ways its commands reach the network, and the only
way what serves in it is reached from outside.

An agent's commands and jobs run in a room with no network of the computer's
(``isolation.Fence.isolated_network``): not the internet, nor the local network, nor what listens on
the computer's own address. Where the agent's network names hosts, or its clone's ``origin`` is one,
a proxy (``durin.session.proxy``) runs in this process, outside the room, for as long as the room
does, and carries its commands to those hosts alone (``RoomDoors``). It is at the room's own
loopback, by a door of ``durin.session.door`` that stands in the room's network, or, where this
computer makes no room to hold, as a Mac, at one port of the computer's, the one address the
commands' sandbox leaves them. ``served`` is the other way: a program that serves in a held room,
as a harness's command server, reached at an address of the computer's.

``Doors`` are the outer ends of a container's doors, for a wall (``session_program.walled``) that
runs a walled agent's turn in one: its container's first process (``durin.session.door``) is their
inner end.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

from durin.session import door, isolation, proxy
from durin.session.clone import ENVIRONMENT
from durin.session.session_program import PROXY, Network, proxy_environment

LOOPBACK = "127.0.0.1"
# Where a held room's commands find their proxy, on a loopback that is the room's alone.
PORT = 4128
# The longest a door may take to stand in its room.
SECONDS = 30
# Where a container finds the folder of its doors (``Doors.folder``), which its wall binds there.
INSIDE = Path("/run/doors")
_HOSTS = "127.0.0.1\tlocalhost\n::1\tlocalhost ip6-localhost ip6-loopback\n"


def origin(git: Path) -> tuple[str, int] | None:
    """The host and port of the ``origin`` of the clone whose Git folder is ``git``, where it is one
    over HTTPS. Read it before the clone's agent runs, which writes that folder: what it names is
    reached whatever the agent's network."""
    asked = ["git", "config", "--file", str(git / "config"), "--get", "remote.origin.url"]
    try:
        said = subprocess.run(asked, env=ENVIRONMENT, capture_output=True, text=True).stdout
        address = urlsplit(said.strip())
        host, port = address.hostname, address.port or 443
    except (OSError, ValueError):  # no Git here, or no address
        return None
    return (host.rstrip("."), port) if address.scheme == "https" and host else None


@dataclass(frozen=True, slots=True)
class RoomDoors:
    """What the rooms of one session reach: the hosts its ``network`` grants, each only at a public
    address, and its clone's ``origin``, a host and its port."""

    network: Network
    origin: tuple[str, int] | None = None

    @contextlib.asynccontextmanager
    async def opened(
        self, fence: isolation.Fence | None, directory: Path
    ) -> AsyncIterator[tuple[isolation.Fence | None, dict[str, str]]]:
        """``fence`` as the session's commands run in it for as long as this lasts, in a room held
        for them where this computer makes one, and the variables that point them at their proxy;
        as it is, and none, where they reach nothing, or the computer's network as it is. The room
        is counted as what the session in ``directory`` runs."""
        reaches = self.network.reach or self.origin
        if fence is None or not fence.isolated_network or not reaches:
            yield fence, {}
            return
        endpoints = frozenset(() if self.origin is None else (self.origin,))
        serve = partial(proxy.serve, network=self.network, model=endpoints)
        with isolation.held(fence, directory) as room:
            if room is None:
                listener = socket.create_server((LOOPBACK, 0))
                port = listener.getsockname()[1]
                with _standing(listener, serve):
                    yield replace(fence, proxy_port=port), proxy_environment(_url(port))
                return
            with _folder() as folder:
                outer = str(folder / "proxy")
                with _standing(door.listening(outer), serve):
                    async with _inside(room, "--listen", LOOPBACK, str(PORT), outer):
                        yield replace(fence, room=room), proxy_environment(_url(PORT))


class Doors:
    """The outer ends of a walled turn's doors, which its wall holds while it runs, each a Unix
    socket of a ``folder`` of their own, bound into the container at ``INSIDE``, and each the other
    end of an address of the container's loopback (``listening``: the address and the socket's
    name). The model's door is at the address of a ``model`` at this machine's loopback, to which it
    carries every connection. The proxy is there for a network that reaches any host, for a model
    that is elsewhere, whose endpoint it lets through, and for ``hosts``, each a ``host:port`` it
    lets through whatever the network, as those a login refreshes at. ``environment`` points the
    container's program at the proxy, where there is one. The folder also holds the names of the
    container's loopback (``hosts``), for a world that has none. It is made in ``directory``, whose
    path is short: a socket's holds 108 characters at most."""

    def __init__(
        self,
        model: str,
        network: Network,
        hosts: tuple[str, ...] = (),
        *,
        directory: str | Path = "/tmp",
    ) -> None:
        address = urlsplit(model)
        host = address.hostname or ""
        port = address.port or (443 if address.scheme == "https" else 80)
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        self.folder = Path(tempfile.mkdtemp(prefix="doors-", dir=directory))
        (self.folder / "hosts").write_text(_HOSTS)
        self.listening: list[tuple[str, int, str]] = []
        self.environment: dict[str, str] = {}
        self._listeners: list[socket.socket] = []
        self._carried = door.Carried()
        if loopback:
            connect = partial(socket.create_connection, (host, port))
            self._open(host, port, "model", partial(door.carry, connect=connect))
        if network.reach or hosts or not loopback:
            endpoints = frozenset(
                (*(() if loopback else ((host, port),)), *(_endpoint(each) for each in hosts))
            )
            self._open(*PROXY, "proxy", partial(proxy.serve, network=network, model=endpoints))
            self.environment = proxy_environment()

    def _open(
        self, host: str, port: int, name: str, serve: Callable[[socket.socket, door.Carried], None]
    ) -> None:
        listener = door.listening(str(self.folder / name))
        self._listeners.append(listener)
        self.listening.append((host, port, name))
        threading.Thread(target=serve, args=(listener, self._carried), daemon=True).start()

    def close(self) -> None:
        """End the doors and every connection they carry, and remove their folder."""
        for listener in self._listeners:
            door.shut(listener, self._carried)
        self._carried.end()
        shutil.rmtree(self.folder, ignore_errors=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _endpoint(host: str) -> tuple[str, int]:
    """A ``host:port`` as the proxy matches an endpoint."""
    name, _, port = host.rpartition(":")
    return name.lower(), int(port)


@contextlib.asynccontextmanager
async def served(room: int, port: int) -> AsyncIterator[int]:
    """The port of this computer's loopback at which what listens at ``port`` of a held ``room``'s
    is reached, for as long as this lasts."""
    with _folder() as folder:
        inner = str(folder / "served")
        async with _inside(room, "--connect", inner, LOOPBACK, str(port)):
            listener = socket.create_server((LOOPBACK, 0))
            with _standing(listener, partial(door.carry, connect=partial(door.unix, inner))):
                yield listener.getsockname()[1]


def _url(port: int) -> str:
    return f"http://{LOOPBACK}:{port}"


@contextlib.contextmanager
def _folder() -> Iterator[Path]:
    """A folder of its person's alone, in no room, whose sockets' paths are short enough: one holds
    108 characters at most, 104 on a Mac."""
    with tempfile.TemporaryDirectory(prefix="durin-doors-", dir="/var/tmp") as folder:
        yield Path(folder)


@contextlib.contextmanager
def _standing(
    listener: socket.socket, serve: Callable[[socket.socket, door.Carried], None]
) -> Iterator[None]:
    """``serve`` on ``listener`` in a thread of its own, which ends, and each connection it carries,
    as this does."""
    carried = door.Carried()
    serving = threading.Thread(target=serve, args=(listener, carried), daemon=True)
    try:
        serving.start()
        yield
    finally:
        door.shut(listener, carried)
        if serving.ident is not None:
            serving.join(1)


@contextlib.asynccontextmanager
async def _inside(room: int, *doors: str) -> AsyncIterator[None]:
    """``doors``, as ``door.py`` is told them, in the network of the held ``room``, once they are
    open, and gone as this ends, or as this process does, which holds their control."""
    ours, theirs = socket.socketpair()
    with ours:
        with theirs:
            process = await isolation.launch_async(
                [sys.executable, "-I", door.__file__, "--control=0", f"--room={room}", *doors],
                stdin=theirs,
                stdout=subprocess.DEVNULL,
                stderr=None,
            )
        try:
            ours.setblocking(False)
            opened = asyncio.get_running_loop().sock_recv(ours, len(door.STARTED))
            if await asyncio.wait_for(opened, SECONDS) != door.STARTED:
                raise OSError("the agent's room has no door to its network")
            yield
        finally:
            ours.close()
            await isolation.stop_async(process)


__all__ = ["INSIDE", "Doors", "RoomDoors", "origin", "served"]
