"""A run's sessions' frames between our end and the host on the run's own machine (``durin host
--carriage``), in place of the relay: one Unix socket in a short private folder of its own, which
our end serves (``Ours``) and the host dials (``Theirs``). Each process of a run that runs sessions
on the machine holds one, and starts its host as its child, the program a person's computer runs
(``PROGRAM``) given the wall its caller names, as each such process dials the relay as
an end of its own for its people's computers: our end's process that runs the run's labs, and the
one that watches the run. Both ends are on the one machine, so it carries what the relay carries
of a session and none of its pacing, admission or persons.

Each line is one JSON frame of one session, by the name our end gives it: ``{"session": NAME,
"frame": FRAME}``. Our end numbers each line it sends (``"n"``), keeps it until the host says it
has acted on it (``{"acted": N}``), which it says once the session asks for its next frame or ends,
and sends what it keeps again, in order, each time a host connects: a host that starts again gets
what its last process had not acted on, as the relay gives a computer that starts again. What the
host sends is not kept, since our end goes as the run does: a host that starts again says ``hello``
of each session it held, and sends what changed from what our end holds
(``durin.computer.host.serve``). A frame of a session that has ended, or that our end never opened,
is acted on and dropped.

The machine is a computer as a person's is, and says what setups it offers as one does
(``durin.computer.setups.word``): our end is given the machine's rows and writes them in its folder
for its host (``--setups``), and the host says them as it connects, ``{"setups": [ROW, ...],
"unready": {NAME: WHY}, "room": true, "wire": [OLDEST, NEWEST]}``, which our end keeps in
``offered``, ``unready``, ``room`` and ``wire`` (``durin.computer.setups.word``).

Our end's sessions run on event loops of their own, as its labs do: it serves on a loop and
thread of its own (``start``), and each session's frames cross to it, as
``durin.rosadelmar.relay.Relay``'s do. The host's run on the loop it is given (``run``).
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import subprocess
import tempfile
import threading
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from durin import _json as json
from durin.computer import setups as setup_rows

# The program a run's machine runs as its host, found on its PATH as it was installed there, as a
# person's computer runs it.
PROGRAM = "durin"
# The end the host's sessions are of, whose folder of ``durin.computer.host``'s ``HELD`` keeps them:
# our end's process, whichever holds the carriage, each with a host and a root of its own.
END = "campaign"
# A line holds one frame, whatever a lab's call or a file's change carries.
LIMIT = 2**30
# How long our end waits before it starts its host again after it alone ended, and how long it
# gives the host to end once the carriage closes before it is killed.
AGAIN_SECONDS = 5.0
ENDING_SECONDS = 60.0


class Closed(Exception):
    """Our end closed the carriage: its run has ended."""


class _Ours:
    """One session's frames at our end (``durin.session.frames.Frames``)."""

    def __init__(self, carriage: Ours, name: str) -> None:
        self.carriage, self.name = carriage, name
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    @property
    def there(self) -> bool:
        return self.carriage.connected

    async def send(self, frame: Mapping[str, Any]) -> None:
        await self.carriage._here(self.carriage._send(self.name, frame))

    async def receive(self) -> dict[str, Any]:
        return await self.carriage._here(self.inbox.get())

    async def close(self) -> None:
        """No more frames: what comes for it from now on is dropped."""
        await self.carriage._here(self.carriage._close(self.name))


class Ours:
    """Our end of a carriage, served from ``start`` to ``stop`` at ``path``, a socket in a short
    private folder of its own (a socket's path holds 108 characters at most). It starts its host as
    its child, ``durin host --carriage PATH --wall WALL ROOT`` (``PROGRAM``, found once on its
    PATH: where there is none, ``start`` fails at once, saying what lays it), its walled labs'
    turns in the ``wall`` it is given (``durin.computer.host``'s ``--wall``), its sessions under
    ``root``, a folder of its own in the temporary folder (the run job's disk on a run machine),
    and starts it again ``AGAIN_SECONDS`` after it alone ends, the same root holding what it held
    so that it goes on with every session. ``stop`` closes the carriage, which ends the host, and
    removes both folders, so that a process started again in its place has a host and a root of its
    own and inherits no session of the last one's. One that is not ``hosted`` starts none: its
    caller dials it (``Theirs(path)``), as the adapter kit does with a host in its own process. Its
    host offers the ``setups`` it is given, the machine's: ``offered`` is what it said of them,
    ``unready`` those it said it cannot run now with why, ``room`` whether it holds its labs in
    a room of ours, and ``wire`` the oldest and newest wire whose labs it serves, each None until it
    has said them (``said``; a host older than ``wire`` never says it)."""

    def __init__(
        self,
        hosted: bool = True,
        setups: Sequence[setup_rows.Setup] = (),
        wall: str | None = None,
    ) -> None:
        self.hosted = hosted
        self.setups = tuple(setups)
        self.wall = wall
        self.offered: list[dict[str, Any]] | None = None
        self.unready: dict[str, str] | None = None
        self.room: bool | None = None
        self.wire: list[int] | None = None
        self._folder: Path | None = None
        self.path: Path | None = None
        self.root: Path | None = None
        self._sessions: dict[str, _Ours] = {}
        # Each line sent, by its number, until the host has acted on it.
        self._kept: dict[int, bytes] = {}
        self._count = 0
        self._writer: asyncio.StreamWriter | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._host: subprocess.Popen[bytes] | None = None
        self._hosting: threading.Thread | None = None
        # Set once ``stop`` begins, under the lock that starts a host, so none starts after.
        self._stopping = threading.Event()
        self._starting = threading.Lock()

    def said(self) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """The setups the machine offers and those of them it cannot run now, with why, as its host
        said them; before it has, the rows our end wrote for it, each as its host says one, none
        it cannot run: a lab placed on them waits for its host, as every frame does."""
        if self.offered is None or self.unready is None:
            return [row.said for row in self.setups], {}
        return self.offered, self.unready

    def session(self, name: str, person: None = None) -> _Ours:
        """The frames of our end's session ``name``, which runs on the run's machine."""
        assert person is None, "the carriage holds the run's machine alone"
        made = self._sessions[name] = _Ours(self, name)
        return made

    @property
    def connected(self) -> bool:
        """Whether the host is connected."""
        return self._writer is not None

    def start(self) -> None:
        """Serve on a loop and thread of its own, until ``stop``."""
        program = shutil.which(PROGRAM) if self.hosted else None
        if self.hosted and program is None:
            raise FileNotFoundError(
                f"no {PROGRAM} is on this process's PATH to start as its machine's host: a run's "
                "machine is given it as its run's input, which the run job puts first on PATH, "
                "and a box of ours by its role"
            )
        loop = self._loop = asyncio.new_event_loop()
        self._folder = Path(tempfile.mkdtemp(prefix="durin-carriage-", dir="/tmp"))
        self.path = self._folder / "socket"
        listening = threading.Event()

        def serving() -> None:
            asyncio.set_event_loop(loop)
            server = loop.run_until_complete(
                asyncio.start_unix_server(self._serve, path=str(self.path), limit=LIMIT)
            )
            listening.set()
            loop.run_forever()
            server.close()
            if self._writer is not None:
                self._writer.close()
            loop.run_until_complete(server.wait_closed())
            loop.close()

        self._thread = threading.Thread(target=serving, name="durin-carriage", daemon=True)
        self._thread.start()
        listening.wait()
        if self.hosted:
            self.root = Path(tempfile.mkdtemp(prefix="durin-host-"))
            self._hosting = threading.Thread(
                target=self._serve_host, args=(program,), name="durin-host", daemon=True
            )
            self._hosting.start()

    def _serve_host(self, program: str) -> None:
        """The host, ``program``, started again whenever it alone ends, until ``stop``."""
        assert self._folder is not None
        offers = self._folder / setup_rows.FILE
        setup_rows.write(offers, self.setups, "Written by the run for its machine's host.")
        command = [
            program,
            "host",
            "--carriage",
            str(self.path),
            "--setups",
            str(offers),
            *(() if self.wall is None else ("--wall", self.wall)),
            str(self.root),
        ]
        while True:
            with self._starting:
                if self._stopping.is_set():
                    return
                host = self._host = subprocess.Popen(command, stdin=subprocess.DEVNULL)
            host.wait()
            self._stopping.wait(AGAIN_SECONDS)

    def stop(self) -> None:
        """The carriage ``start`` began, closed, its host ended with it, and its folders removed."""
        assert self._loop is not None and self._thread is not None
        with self._starting:
            self._stopping.set()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join()
        if self._host is not None:
            try:
                self._host.wait(ENDING_SECONDS)
            except subprocess.TimeoutExpired:
                self._host.kill()
        if self._hosting is not None:
            self._hosting.join()
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
        if self.root is not None:
            shutil.rmtree(self.root, ignore_errors=True)

    async def _here(self, coroutine):
        """``coroutine`` on the carriage's own loop, awaited from whichever loop the caller is
        on."""
        if self._loop is None or self._loop is asyncio.get_running_loop():
            return await coroutine
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coroutine, self._loop))

    async def _send(self, name: str, frame: Mapping[str, Any]) -> None:
        self._count += 1
        line = json.dumps({"n": self._count, "session": name, "frame": frame}).encode() + b"\n"
        self._kept[self._count] = line
        if self._writer is not None:
            self._writer.write(line)
            with contextlib.suppress(ConnectionError):
                await self._writer.drain()

    async def _close(self, name: str) -> None:
        self._sessions.pop(name, None)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """One host's connection: what is kept goes to it first, in order; then each line it
        sends, until it goes. A host that connects again in its place takes it over."""
        if self._writer is not None:
            self._writer.close()
        self._writer = writer
        writer.writelines(self._kept.values())
        try:
            await writer.drain()
            while line := await reader.readline():
                said = json.loads(line)
                if "acted" in said:
                    self._kept.pop(said["acted"], None)
                elif "setups" in said:
                    self.unready, self.room = dict(said["unready"]), said["room"]
                    self.offered, self.wire = list(said["setups"]), said.get("wire")
                elif (session := self._sessions.get(said["session"])) is not None:
                    session.inbox.put_nowait(said["frame"])
        except ConnectionError:
            pass
        finally:
            if self._writer is writer:
                self._writer = None
            writer.close()


class _Theirs:
    """One session's frames at the host (``durin.session.frames.Frames``), with the ``name`` our end
    gave it and the ``end`` it is of (``END``)."""

    there = True

    def __init__(self, carriage: Theirs, name: str, end: str) -> None:
        self.carriage, self.name, self.end = carriage, name, end
        self.inbox: asyncio.Queue[tuple[int, dict[str, Any]]] = asyncio.Queue()
        # The number of the frame it last handed out, which it has acted on once it asks for the
        # next.
        self.held: int | None = None

    async def send(self, frame: Mapping[str, Any]) -> None:
        await self.carriage._write({"session": self.name, "frame": frame})

    async def receive(self) -> dict[str, Any]:
        if self.held is not None:
            await self.carriage._write({"acted": self.held})
        self.held, frame = await self.inbox.get()
        return frame

    async def flushed(self) -> None:
        """At once: each frame is written to the run's machine's own socket as it is sent."""
        return

    async def close(self) -> None:
        """No more frames: what it holds and what waits for it are acted on, and what comes for it
        from now on is dropped."""
        self.carriage._sessions.pop(self.name, None)
        self.carriage._ended.add(self.name)
        held = [] if self.held is None else [self.held]
        while not self.inbox.empty():
            held.append(self.inbox.get_nowait()[0])
        for number in held:
            await self.carriage._write({"acted": number})


class Theirs:
    """The host's end of the carriage at ``path``, which it dials (``run``), saying as it does what
    it ``word`` says of its setups (``durin.computer.setups.word``), where given."""

    def __init__(self, path: Path, word: Mapping[str, Any] | None = None) -> None:
        self.path, self.word = path, word
        self._sessions: dict[str, _Theirs] = {}
        self._ended: set[str] = set()
        self._opened: asyncio.Queue[_Theirs] = asyncio.Queue()
        self._writer: asyncio.StreamWriter | None = None
        self._writing = asyncio.Lock()
        # Set once it has dialled: what a session held from before sends, its `hello`, waits for it.
        self._dialled = asyncio.Event()

    def session(self, name: str, end: str = END) -> _Theirs:
        """The frames of a session the host held before it started again, made before it
        connects so that what our end kept for it comes to it."""
        made = self._sessions[name] = _Theirs(self, name, end)
        return made

    async def sessions(self) -> AsyncIterator[_Theirs]:
        """Each session our end opens, as its ``open`` comes."""
        while True:
            yield await self._opened.get()

    async def run(self) -> None:
        """The connection, until our end closes it (``Closed``). Our end listens before it starts
        its host, so a dial it refuses is of an end that has gone, which closes it too."""
        try:
            reader, self._writer = await asyncio.open_unix_connection(str(self.path), limit=LIMIT)
        except (FileNotFoundError, ConnectionRefusedError):
            raise Closed(str(self.path)) from None
        self._dialled.set()
        if self.word is not None:
            await self._write(self.word)
        try:
            while line := await reader.readline():
                said = json.loads(line)
                name, frame = said["session"], said["frame"]
                session = self._sessions.get(name)
                if session is None and frame.get("kind") == "open" and name not in self._ended:
                    session = self.session(name)
                    self._opened.put_nowait(session)
                if session is None:
                    await self._write({"acted": said["n"]})
                else:
                    session.inbox.put_nowait((said["n"], frame))
        except ConnectionError:
            pass
        finally:
            self._writer.close()
        raise Closed(str(self.path))

    async def _write(self, said: Mapping[str, Any]) -> None:
        await self._dialled.wait()
        assert self._writer is not None
        async with self._writing:
            self._writer.write(json.dumps(said).encode() + b"\n")
            with contextlib.suppress(ConnectionError):
                await self._writer.drain()


__all__ = ["END", "Closed", "Ours", "Theirs"]
