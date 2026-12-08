"""A process in its own session, and its stop: what a session's turn runs, and any other process
its starter may stop early.

A process started ``tied`` ends with the process that started it, however that one ends: it runs
under this file as a program, its tether (``python -I isolation.py TIE -- COMMAND``), which holds
the read end of a pipe whose write end only its starter holds (``_tie``), and once the pipe ends,
its starter gone, stops its command as ``stop_process`` would and kills what is left of its
session. A session's program on a person's computer, in no container of ours, runs so, since a
``durin.computer.host`` killed alone would otherwise leave it calling its model on its person's
plan: its tether ends it within ``GRACE_SECONDS``, sooner than a service starts the host again, so a
host that starts again finds none from before beside it.

A process started ``fenced`` reaches of its person's home only what its ``Fence`` names: it runs
under a Mac's ``sandbox-exec`` with the profile ``profile`` writes, which reads the rest of the
computer as its person does and writes none of it but the system's devices and temporary folders.
Which computers have a fence is ``durin.computer.sandbox``'s."""

from __future__ import annotations

import functools
import os
import re
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, NoReturn, Sequence

# How long a process stopped has between its SIGTERM and its SIGKILL.
GRACE_SECONDS = 5
# What Linux reads of a process to choose which it kills as memory runs out, and the score of one it
# kills first, which all that process starts has too.
SCORE, FIRST = "oom_score_adj", 1000
# A Mac's sandbox, and what a fenced process writes beside its fence's own: the system's devices and
# temporary folders, by the names the sandbox sees.
SANDBOX = "/usr/bin/sandbox-exec"
SYSTEM_WRITES = ("/dev", "/private/var/folders", "/private/tmp")
# What a regular expression of the profile reads as other than itself.
_LITERAL = re.compile(r"([.^$*+?()\[\]{}|\\])")


@dataclass(frozen=True, slots=True)
class Fence:
    """What a fenced process reaches of its person's ``home``: what it reads (``readable``) and
    what it reads and writes (``writable``), a name holding ``*`` standing for any name in its
    folder. The rest of the home it neither reads nor lists, though it may see what is there."""

    home: Path
    readable: tuple[Path, ...]
    writable: tuple[Path, ...]


@dataclass(slots=True)
class RunningIsolation:
    process: subprocess.Popen[bytes]
    protocol: socket.socket | None = None
    completed_work_units: Callable[[], int] | None = None
    on_stop: Callable[[], None] | None = None
    process_group: int | None = None
    # Asks a running process to claim no further work; set by one that can stop early.
    request_stop: Callable[[], None] | None = None
    # Hands it what its run asks each time that changes: a pause, a drain or a stop, what it may
    # claim, and what a person asked of one lab.
    apply_asks: Callable[[Any], None] | None = None


def launch_process(
    command: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    cwd: Path | None = None,
    tied: bool = False,
) -> RunningIsolation:
    """Start a command in its own session, in ``cwd`` where given; it inherits this process's
    environment unless given. A ``tied`` one ends with this process, under its tether."""
    if tied:
        command = [sys.executable, "-I", __file__, str(_tie()), "--", *command]
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=stdout,
        stderr=stderr,
        close_fds=True,
        pass_fds=(_tie(),) if tied else (),
        start_new_session=True,
        env=None if environment is None else dict(environment),
        cwd=cwd,
    )
    return RunningIsolation(process=process, process_group=process.pid)


def fenced(command: Sequence[str], fence: Fence | None) -> list[str]:
    """``command`` as it runs within ``fence``, under a Mac's sandbox; as it is with none."""
    if fence is None:
        return list(command)
    return [SANDBOX, "-p", profile(fence), *command]


def profile(fence: Fence) -> str:
    """The Mac sandbox's profile of ``fence``: everything allowed but reading in its home and
    writing anywhere; then reading what it names, and writing what it names writable and the
    system's devices and temporary folders. Its paths are as the sandbox sees them, links
    resolved."""
    writable = [_filter(path) for path in fence.writable]
    readable = [_filter(path) for path in fence.readable] + writable
    lines = [
        "(version 1)",
        "(allow default)",
        f"(deny file-read-data (subpath {_quoted(str(fence.home.resolve()))}))",
        '(deny file-write* (subpath "/"))',
        f"(allow file-write* {' '.join(f'(subpath {_quoted(each)})' for each in SYSTEM_WRITES)})",
    ]
    lines += [f"(allow file-read-data {' '.join(readable)})"] if readable else []
    lines += [f"(allow file-write* {' '.join(writable)})"] if writable else []
    return "\n".join(lines) + "\n"


def _filter(path: Path) -> str:
    """The sandbox's filter of ``path``: what lies at it and under it, or, where its name holds
    ``*``, each name of its folder that its name matches."""
    if "*" not in path.name:
        return f"(subpath {_quoted(str(path.resolve()))})"
    folder = _LITERAL.sub(r"\\\1", str(path.parent.resolve()))
    name = "[^/]*".join(_LITERAL.sub(r"\\\1", part) for part in path.name.split("*"))
    return f"(regex {_quoted(f'^{folder}/{name}$')})"


def _quoted(text: str) -> str:
    """``text`` as a string of the sandbox's profile."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


@functools.cache
def _tie() -> int:
    """The read end of this process's tie, a pipe its tethers hold; its write end, which no child
    inherits, is open until this process ends, however it ends."""
    read, _ = os.pipe()
    return read


def _tethered(tie: int, command: Sequence[str]) -> NoReturn:
    """Run ``command`` and end as it ends; but once ``tie`` ends, its starter gone, stop it and
    kill this session: what is left of it then has no one to stop it."""
    program = subprocess.Popen(command)
    for each in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(each, lambda number, _: program.send_signal(number))

    def untied() -> bool:
        # The starter never writes: the tie is readable only once it has ended.
        return bool(select.select([tie], [], [], 0)[0])

    def watch() -> None:
        select.select([tie], [], [])
        program.terminate()
        time.sleep(GRACE_SECONDS)
        os.killpg(0, signal.SIGKILL)

    threading.Thread(target=watch, daemon=True).start()
    code = program.wait()
    if untied():
        os.killpg(0, signal.SIGKILL)
    if code < 0:
        # Ended by a signal, as its program was, for its starter to read the same: SIGKILL, which
        # no process may catch, has no handler to set back.
        if code != -signal.SIGKILL:
            signal.signal(-code, signal.SIG_DFL)
        os.kill(os.getpid(), -code)
    sys.exit(code)


def stop_process(running: RunningIsolation, grace: float = GRACE_SECONDS) -> None:
    """Stop a process: SIGTERM, ``grace`` seconds to end by itself, then SIGKILL of its group."""
    try:
        if running.process.poll() is None:
            running.process.terminate()
            try:
                running.process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                running.process.kill()
                running.process.wait(timeout=GRACE_SECONDS)
    finally:
        try:
            group, running.process_group = running.process_group, None
            if group is not None:
                try:
                    os.killpg(group, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        finally:
            try:
                if running.protocol is not None:
                    running.protocol.close()
                    running.protocol = None
            finally:
                cleanup, running.on_stop = running.on_stop, None
                if cleanup is not None:
                    try:
                        if running.request_stop is not None:
                            running.request_stop()
                    finally:
                        cleanup()


def end_group(group: int, grace: float = GRACE_SECONDS) -> None:
    """Every process of ``group``, a session its starter began, gone once this returns: told to
    stop, killed after ``grace`` seconds, and waited for, so that none writes after it. What a
    process starts outlives it in its session: Claude Code's own program, its ACP adapter's child,
    wrote for seconds in the folder of a doctor's check whose adapter had ended (8 December
    2026)."""
    for number, within in ((signal.SIGTERM, grace), (signal.SIGKILL, GRACE_SECONDS)):
        try:
            os.killpg(group, number)
        except _GONE:
            return
        deadline = time.monotonic() + within
        while time.monotonic() < deadline:
            try:
                os.killpg(group, 0)
            except _GONE:
                return
            time.sleep(0.05)


# What signalling a group says once none of it runs: none is left, or, on a Mac, each that is left
# has ended and waits to be reaped, which writes nothing.
_GONE = (ProcessLookupError, PermissionError)


if __name__ == "__main__":
    tie, separator, *command = sys.argv[1:]
    assert separator == "--"
    _tethered(int(tie), command)
