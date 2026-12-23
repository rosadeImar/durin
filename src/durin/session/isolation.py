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

A process started ``fenced`` reaches of its person's home only what its ``Fence`` names, and reads
the rest of the computer as its person does and writes none of it but the system's devices and
temporary folders: on a Mac under ``sandbox-exec`` with the profile ``profile`` writes, and on
Linux under this file as a program (``python -I isolation.py fence HOME ... -- COMMAND``), which
restricts itself by Landlock's ``rules`` before it becomes its command, so that all it starts holds
them too. Which computers have a fence is ``durin.computer.sandbox``'s."""

from __future__ import annotations

import contextlib
import contextvars
import ctypes
import functools
import os
import re
import resource
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, NoReturn, Sequence, TypeVar

if TYPE_CHECKING:
    # Each function that needs it imports it as it runs, which a loop already has: this file is a
    # program too, a tether and a fence, and starts without it.
    import asyncio

T = TypeVar("T")

# How long a process stopped has between its SIGTERM and its SIGKILL.
GRACE_SECONDS = 5
# The process group of each turn, job and command room that runs here now, and its session's folder.
GROUPS: dict[int, Path] = {}
# Those of them that are one command, a job or a line of Claude Code's shell, whose group holds
# nothing else, and whether an agent asked for it: a grade is its run's.
JOBS: dict[int, bool] = {}
# Each column an option of its own: a Mac's `ps` takes all that follows a first `=` as a heading.
PS = ("ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "pgid=", "-o", "rss=")
# What Linux reads of a process to choose which it kills as memory runs out, and the score of one it
# kills first, which all that process starts has too.
SCORE, FIRST = "oom_score_adj", 1000
# A Mac's sandbox, and what a fenced process writes beside its fence's own: the system's devices and
# temporary folders, by the names the sandbox sees.
SANDBOX = "/usr/bin/sandbox-exec"
SECURITY = "/usr/bin/security"
NO_KEYCHAIN = Path(__file__).resolve().parent / "no_keychain"
SYSTEM_WRITES = ("/dev", "/private/var/folders", "/private/tmp")
MAC_PRIVATE_READS = (
    "/Users",
    "/Volumes",
    "/private/tmp",
    "/private/var/tmp",
    "/private/var/folders",
)
# Linux's fence: this file as a program, its word, and what a fenced process writes beside its
# fence's own there: the system's devices, its processes' files (a shell marks itself what Linux
# kills first, `FIRST`) and the temporary folders.
FENCER, FENCE = __file__, "fence"
LINUX_WRITES = ("/dev", "/proc", "/tmp", "/var/tmp")
# Landlock's system calls, whose numbers are fixed, and its rights, by their bits: to read (execute,
# read a file, list a folder) and to change (write a file; remove, make, and move a file between
# folders, the second version's; truncate one, the third's), of which a rule on a file that is no
# folder grants a file's alone; and the least version a fence takes, which moves files at all.
LANDLOCK_CREATE_RULESET, LANDLOCK_ADD_RULE, LANDLOCK_RESTRICT_SELF = 444, 445, 446
PR_SET_NO_NEW_PRIVS, LANDLOCK_RULE_PATH_BENEATH, LANDLOCK_CREATE_RULESET_VERSION = 38, 1, 1
READS, CHANGES, OF_A_FILE = 0x000D, 0x7FF2, 0x4007
KNOWN = {1: 0x1FFF, 2: 0x3FFF}
LANDLOCK_LEAST = 2
# Landlock 4 and later can refuse both binding and connecting TCP ports.
TCP = (1 << 0) | (1 << 1)
# A grading room reads its interpreter and its inputs, plus system programs and their loaders.
SYSTEM_READS = (
    "/bin",
    "/usr",
    "/lib",
    "/lib64",
    "/etc/ld.so.cache",
    "/etc/alternatives",
    "/System",
    "/Library/Apple",
    "/Library/Developer",
    "/Library/Frameworks",
    "/Applications/Xcode.app/Contents/Developer",
    "/private/var/db/dyld",
    "/private/var/select",
    "/dev/random",
    "/dev/urandom",
    "/proc/thread-self/children",
)


@dataclass(frozen=True, slots=True)
class Fence:
    """What a fenced process reaches of its person's ``home``: what it reads (``readable``) and
    what it reads and writes (``writable``), a name holding ``*`` standing for any name in its
    folder. A host's run and cache (``private``) have the same limits even outside the home.
    A room (``deny_network``) gets only the named paths, system programs and /dev/null."""

    home: Path
    readable: tuple[Path, ...]
    writable: tuple[Path, ...]
    deny_network: bool = False
    private: tuple[Path, ...] = ()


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


async def launch_async(
    command: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
    stdin: Any = subprocess.PIPE,
    stdout: Any = subprocess.PIPE,
    stderr: Any = subprocess.PIPE,
    cwd: Path | None = None,
    tied: bool = False,
) -> asyncio.subprocess.Process:
    """``launch_process`` on the running loop, which watches its end with no thread of its own on
    Linux (a pidfd), so that a turn waiting on its program holds no thread of the loop's pool."""
    import asyncio

    if tied:
        command = [sys.executable, "-I", __file__, str(_tie()), "--", *command]
    return await asyncio.create_subprocess_exec(
        *command,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        close_fds=True,
        pass_fds=(_tie(),) if tied else (),
        start_new_session=True,
        env=None if environment is None else dict(environment),
        cwd=cwd,
    )


def first(pid: int) -> None:
    """On Linux, process ``pid`` and all it will start are killed first as memory runs out."""
    if sys.platform == "linux":
        Path(f"/proc/{pid}/{SCORE}").write_text(str(FIRST))


def fenced(command: Sequence[str], fence: Fence | None) -> list[str]:
    """``command`` as it runs within ``fence``: under a Mac's sandbox, or elsewhere this file's
    fence; as it is with none. On a Mac without Keychain access, ``NO_KEYCHAIN`` is placed first
    on PATH so tools that invoke ``security`` by name see "item not found" (44) and fall back to
    file storage instead of aborting on EPERM."""
    if fence is None:
        return list(command)
    if sys.platform == "darwin":
        if not fence.deny_network and not _has_keychains(fence):
            return [
                SANDBOX,
                "-p",
                profile(fence),
                "/bin/sh",
                "-c",
                'dir=$1; shift; export PATH="$dir${PATH:+:$PATH}"; exec "$@"',
                "_",
                str(NO_KEYCHAIN),
                *command,
            ]
        return [SANDBOX, "-p", profile(fence), *command]
    named = [
        *(["--offline"] if fence.deny_network else []),
        *(word for path in fence.private for word in ("--private", str(path))),
        *(word for path in fence.readable for word in ("--read", str(path))),
        *(word for path in fence.writable for word in ("--write", str(path))),
    ]
    return [sys.executable, "-I", FENCER, FENCE, str(fence.home), *named, "--", *command]


def landlock() -> int:
    """The newest version of Landlock this computer's kernel takes, 0 where it takes none."""
    if sys.platform != "linux":
        return 0
    found = _libc().syscall(LANDLOCK_CREATE_RULESET, None, 0, LANDLOCK_CREATE_RULESET_VERSION)
    return max(found, 0)


def can_grade() -> bool:
    """A room needs Seatbelt or Landlock including its right to truncate (version 3)."""
    return (sys.platform == "darwin" and Path(SANDBOX).is_file()) or landlock() >= 3


def rules(fence: Fence, version: int) -> list[tuple[Path, int]]:
    """Landlock's rules of ``fence``, each a path and the rights it grants beneath it, on a kernel
    of Landlock's ``version``: everything of the computer but the home read, by the fewest rules,
    each entry beside each folder on the way down to it but a link that leads to the home, into it
    or above it, and its devices, processes and temporary folders changed, but one that holds the
    home; of the home, what it names readable read, and what it names writable read and
    changed."""
    known = KNOWN.get(version, READS | CHANGES)
    found: list[tuple[Path, int]] = []
    if fence.deny_network:
        found += [(Path(path), READS) for path in SYSTEM_READS]
        found.append((Path(os.devnull), READS | CHANGES))
    else:
        private = {path.resolve() for path in (fence.home, *fence.private)}
        # Split only ancestors of a private tree. No sibling or temporary-folder grant may
        # implicitly reopen a whole run, even when the host lives outside the home.
        for at in {parent for path in private for parent in path.parents}:
            if any(at.is_relative_to(path) for path in private):
                continue
            try:
                beside = sorted(at.iterdir())
            except OSError:
                continue
            found += [(entry, READS) for entry in beside if apart(entry, private)]
        system = (Path(path).resolve() for path in (*LINUX_WRITES, tempfile.gettempdir()))
        found += [(path, READS | CHANGES) for path in system if apart(path, private)]
    found += [(path, READS) for path in fence.readable]
    found += [(path, READS | CHANGES) for path in fence.writable]
    return [(path, rights & known) for path, rights in found]


def apart(entry: Path, private: set[Path]) -> bool:
    """Whether ``entry``, its links followed as a rule follows them, lies apart from every tree:
    neither in it nor holding it."""
    try:
        target = entry.resolve()
    except (OSError, RuntimeError):
        return False
    return all(not (path.is_relative_to(target) or target.is_relative_to(path)) for path in private)


def _restrict(granted: Sequence[tuple[Path, int]], version: int, offline: bool) -> None:
    """This process, and all it starts from here on, reaches only what ``granted`` grants of what
    Landlock's ``version`` knows; a path not there grants nothing. A kernel that refuses raises."""
    libc, handled = _libc(), KNOWN.get(version, READS | CHANGES)
    attribute = struct.pack("Q", handled)
    if offline and version >= 4:
        attribute += struct.pack("Q", TCP)
    ruleset = _checked(libc.syscall(LANDLOCK_CREATE_RULESET, attribute, len(attribute), 0))
    for path, rights in granted:
        try:
            descriptor = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            continue
        try:
            folder = stat.S_ISDIR(os.fstat(descriptor).st_mode)
            allowed = rights if folder else rights & OF_A_FILE
            if allowed:
                rule = struct.pack("=Qi", allowed, descriptor)
                _checked(
                    libc.syscall(LANDLOCK_ADD_RULE, ruleset, LANDLOCK_RULE_PATH_BENEATH, rule, 0)
                )
        finally:
            os.close(descriptor)
    _checked(libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0))
    _checked(libc.syscall(LANDLOCK_RESTRICT_SELF, ruleset, 0))


@functools.cache
def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def _checked(result: int) -> int:
    if result < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return result


def _unshare_net(uid: int, gid: int) -> bool:
    if _libc().unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET) != 0:
        return False
    Path("/proc/self/setgroups").write_text("deny\n")
    Path("/proc/self/uid_map").write_text(f"{uid} {uid} 1\n")
    Path("/proc/self/gid_map").write_text(f"{gid} {gid} 1\n")
    return os.getuid() == uid and os.getgid() == gid


def _can_unshare(uid: int, gid: int) -> bool:
    """Try the user and network namespace in a child first: Ubuntu's AppArmor restriction lets
    unshare succeed and then refuses uid_map, leaving the process in an unmapped namespace."""
    apparmor = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
    if apparmor.is_file() and apparmor.read_text().strip() != "0":
        return False
    pid = os.fork()
    if pid == 0:
        ok = False
        try:
            ok = _unshare_net(uid, gid)
        except BaseException:  # noqa: BLE001
            ok = False
        os._exit(0 if ok else 1)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0


def _offline() -> None:
    """An empty network namespace as this same user. Where user namespaces are disabled
    Landlock still applies, including its TCP restrictions where available."""
    uid, gid = os.getuid(), os.getgid()
    if _can_unshare(uid, gid):
        _unshare_net(uid, gid)


def _fence(words: Sequence[str]) -> NoReturn:
    """Become the command after ``--`` within the fence of ``HOME`` and each ``--read`` and
    ``--write`` path before it; refusing to start it, with 126, where the fence does not hold."""
    split = words.index("--")
    home, named, command = words[0], words[1:split], words[split + 1 :]
    offline = named[:1] == ["--offline"]
    if offline:
        named = named[1:]

    def paths(option: str) -> tuple[Path, ...]:
        return tuple(Path(path) for flag, path in zip(named[::2], named[1::2]) if flag == option)

    fence = Fence(Path(home), paths("--read"), paths("--write"), offline, paths("--private"))
    version = landlock()
    try:
        if version < LANDLOCK_LEAST:
            raise OSError(f"this kernel takes Landlock {version}, not {LANDLOCK_LEAST} or later")
        if offline:
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            if soft > 4096:
                resource.setrlimit(resource.RLIMIT_NOFILE, (4096, hard))
            _offline()
        _restrict(rules(fence, version), version, offline)
    except OSError as error:
        print(f"durin: its sandbox did not hold: {error}", file=sys.stderr)
        sys.exit(126)
    os.execvp(command[0], command)


def _has_keychains(fence: Fence) -> bool:
    """Whether ``fence`` lets its process write its person's Mac Keychains."""
    keychains = fence.home.resolve() / "Library" / "Keychains"
    return any(keychains.is_relative_to(path.resolve()) for path in fence.writable)


def profile(fence: Fence) -> str:
    """The Mac sandbox's profile of ``fence``: everything allowed but reading in its home and
    writing anywhere; then reading what it names, and writing what it names writable and the
    system's devices and temporary folders. Where its person's Keychains are not writable,
    ``/usr/bin/security`` is refused too, so that a harness falls back to a file at once instead of
    popping a Keychain dialog. Its paths are as the sandbox sees them, links resolved."""
    writable = [_filter(path) for path in fence.writable]
    readable = [_filter(path) for path in fence.readable]
    denied = (
        dict.fromkeys(
            (
                *(_filter(Path(path)) for path in MAC_PRIVATE_READS),
                _filter(fence.home),
                *(_filter(path) for path in fence.private),
            )
        )
        if fence.deny_network
        else (_filter(fence.home),)
    )
    lines = [
        "(version 1)",
        "(allow default)",
        f"(deny file-read-data {' '.join(denied)})",
        '(deny file-write* (subpath "/"))',
    ]
    if fence.deny_network:
        lines.append("(deny network*)")
        writable.append(_filter(Path(os.devnull)))
    else:
        lines.append(f"(allow file-write* {' '.join(_filter(Path(p)) for p in SYSTEM_WRITES)})")
        for path in fence.private:
            lines.append(f"(deny file-read-data file-write* {_filter(path)})")
    if not _has_keychains(fence):
        lines.append(f"(deny process-exec (literal {_quoted(SECURITY)}))")
        if not fence.deny_network:
            readable.append(_filter(NO_KEYCHAIN))
    readable += writable
    lines += [f"(allow file-read-data {' '.join(readable)})"] if readable else []
    lines += [f"(allow file-write* {' '.join(writable)})"] if writable else []
    return "\n".join(lines) + "\n"


def _filter(path: Path) -> str:
    """The sandbox's filter of ``path``: what lies at it and under it."""
    return f"(subpath {_quoted(str(path.resolve()))})"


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


# What signalling a group says once none of it runs: none is left, or, on a Mac, each that is left
# has ended and waits to be reaped, which writes nothing.
_GONE = (ProcessLookupError, PermissionError)


def processes(ps: str, groups: Collection[int]) -> list[tuple[int, int, int, int]] | None:
    """Each process in ``groups`` or started by one: its starting group, its own group, itself and
    its resident KiB. None where ``ps`` said nothing."""
    rows = [
        tuple(map(int, row))
        for row in re.findall(r"^ *(\d+) +(\d+) +(\d+) +(\d+) *$", ps, re.MULTILINE)
    ]
    if not rows:
        return None
    started = defaultdict(list)
    for pid, parent, _, _ in rows:
        started[parent].append(pid)
    holder = {pid: group for pid, _, group, _ in rows if group in groups}
    found = list(holder)
    for pid in found:  # which grows as it is walked
        for child in started[pid]:
            if child not in holder:
                holder[child] = holder[pid]
                found.append(child)
    return [(holder[pid], group, pid, kib) for pid, _, group, kib in rows if pid in holder]


def groups(group: int) -> set[int]:
    """The session's group and those its commands started, before the first signal can orphan
    them. Where ps fails we can still end the group we started."""
    try:
        ps = subprocess.check_output(
            PS, stderr=subprocess.DEVNULL, text=True, timeout=GRACE_SECONDS
        )
    except (OSError, subprocess.SubprocessError):
        return {group}
    return {group} | {own for _, own, _, _ in processes(ps, {group}) or ()}


def _kill(held: set[int]) -> None:
    for group in held:
        with contextlib.suppress(*_GONE):
            os.killpg(group, signal.SIGKILL)


def stop_process(running: RunningIsolation, grace: float = GRACE_SECONDS) -> None:
    """Stop a process: SIGTERM, ``grace`` seconds to end by itself, then SIGKILL of its groups."""
    held = set() if running.process_group is None else {running.process_group}
    try:
        if running.process.poll() is None:
            if running.process_group is not None:
                held = groups(running.process_group)
            running.process.terminate()
            try:
                running.process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                running.process.kill()
                running.process.wait(timeout=GRACE_SECONDS)
    finally:
        try:
            running.process_group = None
            _kill(held)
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


async def stop_async(
    process: asyncio.subprocess.Process,
    process_group: int | None = None,
    grace: float = GRACE_SECONDS,
) -> None:
    """``stop_process`` of a process ``launch_async`` started, on the loop: SIGTERM, ``grace``
    seconds to end by itself, then SIGKILL, and SIGKILL of its groups."""
    import asyncio

    held = set() if process_group is None else {process_group}
    try:
        if process.returncode is None:
            if process_group is not None:
                held = await run_unpooled(groups, process_group)
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), grace)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), GRACE_SECONDS)
    finally:
        _kill(held)


async def emptied(group: int) -> None:
    """Returns once nothing of ``group`` runs. Until then its number is no other's."""
    import asyncio

    with contextlib.suppress(*_GONE):
        while True:
            os.killpg(group, 0)
            await asyncio.sleep(1)


async def wait4_async(pid: int) -> tuple[int, int, resource.struct_rusage]:
    """``os.wait4(pid, 0)`` on the running loop: a child that has ended is reaped at once, and one
    that runs is waited on by its pidfd, which the loop watches, or, where there is none (a Mac),
    by a thread of its own, never one of the loop's pool."""
    import asyncio

    waited = os.wait4(pid, os.WNOHANG)
    if waited[0] == pid:
        return waited
    try:
        pidfd = os.pidfd_open(pid, 0)  # Linux's alone
    except (AttributeError, OSError):
        return await run_unpooled(os.wait4, pid, 0)
    loop = asyncio.get_running_loop()
    ended: asyncio.Future[tuple[int, int, resource.struct_rusage]] = loop.create_future()

    def readable() -> None:
        # A pidfd is readable once its process has ended, one that ended before it was watched
        # too, so that the wait below returns at once.
        if not ended.done():
            try:
                ended.set_result(os.wait4(pid, 0))
            except OSError as error:
                ended.set_exception(error)

    loop.add_reader(pidfd, readable)
    try:
        return await ended
    finally:
        loop.remove_reader(pidfd)
        os.close(pidfd)


async def run_unpooled(fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """``fn(*args, **kwargs)``, in this context, on a thread of its own, never one of the loop's
    pool, which is kept for quick work on local files: a call that waits on a program or the
    network for as long as it takes holds none of them, so that a call that comes back to this
    loop (a lab's Git through its bridge) finds one free."""
    import asyncio

    loop = asyncio.get_running_loop()
    future: asyncio.Future[T] = loop.create_future()
    context = contextvars.copy_context()

    def settle(outcome: Callable[[Any], None], value: Any) -> None:
        if not future.done():
            outcome(value)

    def run() -> None:
        try:
            value, outcome = context.run(fn, *args, **kwargs), future.set_result
        except BaseException as error:  # noqa: BLE001 - it is its caller's to raise
            value, outcome = error, future.set_exception
        with contextlib.suppress(RuntimeError):  # its loop has closed: no one waits for it
            loop.call_soon_threadsafe(settle, outcome, value)

    threading.Thread(target=run, daemon=True).start()
    return await future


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


if __name__ == "__main__":
    if sys.argv[1] == FENCE:
        _fence(sys.argv[2:])
    tie, separator, *command = sys.argv[1:]
    assert separator == "--"
    _tethered(int(tie), command)
