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

A process started ``fenced`` runs in a room, which holds the system's programs, what its ``Fence``
names and, unless that says otherwise, the computer's network, and nothing else of the computer: on
a Mac under ``sandbox-exec`` with the profile ``profile`` writes, and on Linux under this file as a
program (``python -I isolation.py fence HOME ... -- COMMAND``), which makes the room by bubblewrap
(``held``), or enters one that is held already, and holds its command to Landlock's ``rules`` before
it starts, so that all it starts holds them too. A Linux that makes no room (``unsandboxed``) has
the rules alone: its commands see its processes and reach its services. Which computers have a fence
is ``durin.computer.sandbox``'s."""

from __future__ import annotations

import contextlib
import contextvars
import ctypes
import functools
import os
import re
import resource
import select
import shutil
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
from collections.abc import Collection, Iterator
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
# The variable that names the shell command a call came from, one a command of an agent's shell
# (`durin.computer.shell`). The session's client reads it (`durin.session.rmd.SHELL_ID`).
SHELL_ID = "RMD_SHELL_ID"
# Each column an option of its own: a Mac's `ps` takes all that follows a first `=` as a heading.
PS = ("ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "pgid=", "-o", "rss=")
# What Linux reads of a process to choose which it kills as memory runs out, and the score of one it
# kills first, which all that process starts has too.
SCORE, FIRST = "oom_score_adj", 1000
# A Mac's sandbox, and all it allows in any fence: the system's installed programs, but not where
# Homebrew keeps its person's databases and their servers' settings, only the certificates and the
# Git settings its programs do not start without; the files of /etc they read, its random and empty
# devices, a terminal of its own, where a link leads, signals to what it started, the GPU through
# PyTorch, and the few facts of the computer ordinary work asks for. ``profile`` says before it
# whether the fence has a ``network`` and its login's ``keychains``.
SANDBOX = "/usr/bin/sandbox-exec"
MAC_ROOM = """\
(deny default)
(allow process-exec* process-fork system-sched ipc-posix-sem pseudo-tty)
(deny process-info*)  ; which the default leaves open, each process's arguments and variables too
(allow signal process-info* (target same-sandbox))
(allow file-read* file-map-executable
  (literal "/") (subpath "/bin") (subpath "/sbin") (subpath "/usr") (subpath "/nix")
  (require-all (subpath "/opt") (require-not (subpath "/opt/homebrew/var"))
    (require-not (subpath "/opt/homebrew/etc")))
  (subpath "/opt/homebrew/etc/ca-certificates") (literal "/opt/homebrew/etc/gitconfig")
  (regex #"^/opt/homebrew/etc/openssl(@[0-9]+)?(/|$)")
  (require-all (subpath "/System") (require-not (subpath "/System/Volumes")))
  (subpath "/System/Volumes/Preboot/Cryptexes")
  (subpath "/Library/Apple") (subpath "/Library/Developer") (subpath "/Library/Frameworks")
  (subpath "/Applications/Xcode.app/Contents/Developer")
  (subpath "/private/var/db/dyld") (subpath "/private/var/db/timezone")
  (subpath "/private/var/select"))
(allow file-read*
  (regex #"^/private/etc/(bashrc|group|hosts|localtime|passwd|paths|profile|protocols)$")
  (regex #"^/private/etc/(resolv[.]conf|services|zprofile|zshrc)$")
  (subpath "/private/etc/paths.d") (subpath "/private/etc/ssl")
  (literal "/private/var/run/resolv.conf")
  (literal "/dev/random") (literal "/dev/urandom") (literal "/dev/zero"))
(allow file-read-metadata (literal "/Library") (vnode-type SYMLINK))
(allow file-read* file-write-data file-ioctl
  (literal "/dev/null") (literal "/dev/tty") (literal "/dev/ptmx") (subpath "/dev/fd")
  (literal "/dev/stdin") (literal "/dev/stdout") (literal "/dev/stderr")
  (require-all (regex #"^/dev/ttys[0-9]+$") (extension "com.apple.sandbox.pty")))
(allow sysctl-read
  (sysctl-name-prefix "hw.") (sysctl-name "kern.hostname") (sysctl-name "kern.osrelease")
  (sysctl-name "kern.ostype") (sysctl-name "kern.sysv.semmns") (sysctl-name "kern.version")
  (sysctl-name "machdep.cpu.brand_string"))
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))  ; who its user is
(allow iokit-open-user-client (iokit-user-client-class "AGXDeviceUserClient"))
(allow mach-lookup (xpc-service-name "com.apple.MTLCompilerService"))
(if keychains (begin
  (allow mach-lookup
    (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd.xpc"))
  (allow sysctl-read (sysctl-name "security.mac.sandbox.sentinel"))))  ; a save is refused without
(if network (begin
  (allow network-outbound (remote ip) (literal "/private/var/run/mDNSResponder"))
  (allow network-bind network-inbound (local ip))
  (allow mach-lookup
    (global-name "com.apple.TrustEvaluationAgent") (global-name "com.apple.trustd.agent"))))
(allow process-info-listpids)  ; a grade's driver lists its children, to end them
"""
# Linux's fence: this file as a program, its word, and what a fenced process writes beside its
# fence's own there: the system's devices, its processes' files (a shell marks itself what Linux
# kills first, `FIRST`) and the temporary folders.
FENCER, FENCE = __file__, "fence"
LINUX_WRITES = ("/dev", "/proc", "/tmp", "/var/tmp")
# What every room on Linux holds, where it is there, read-only: the system's programs; of its
# settings in /etc, those any program reads, who its users are, where its names resolve, its
# libraries, its time and its certificates, and none of its services'; and its graphics cards.
SYSTEM = (
    *("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/opt", "/nix", "/sys"),
    "/home/linuxbrew/.linuxbrew",
)
ETC = (
    *("passwd", "group", "nsswitch.conf", "hosts", "ld.so.cache", "ld.so.conf", "ld.so.conf.d"),
    *("localtime", "timezone", "os-release", "alternatives", "inputrc", "gitconfig", "protocols"),
    *("services", "ssl", "ca-certificates", "pki", "resolv.conf", "OpenCL", "vulkan", "glvnd"),
    *("fonts", "R"),
)
CARDS = ("dri", "dxg", "kfd", "nvidia*")
# The system's own bubblewrap, never one on an agent's PATH.
BWRAP_PATH = "/usr/bin:/bin"
# A room's first program, which every other enters beside: it lasts as long as its holder keeps its
# stdin open, and the kernel ends all that is in the room with it. It leaves no ended child behind.
HOLDS = ("/bin/bash", "-c", "trap '' CHLD; echo; exec cat")
# Landlock's system calls, whose numbers are fixed, and its rights, by their bits: to read (execute,
# read a file, list a folder) and to change (write a file; remove, make, and move a file between
# folders, the second version's; truncate one, the third's), of which a rule on a file that is no
# folder grants a file's alone; and the least version a fence takes, which moves files at all.
LANDLOCK_CREATE_RULESET, LANDLOCK_ADD_RULE, LANDLOCK_RESTRICT_SELF = 444, 445, 446
PR_SET_NO_NEW_PRIVS, LANDLOCK_CREATE_RULESET_VERSION = 38, 1
LANDLOCK_RULE_PATH_BENEATH, LANDLOCK_RULE_NET_PORT = 1, 2
READS, CHANGES, OF_A_FILE = 0x000D, 0x7FF2, 0x4007
KNOWN = {1: 0x1FFF, 2: 0x3FFF}
LANDLOCK_LEAST = 2
# Landlock 4 and later can refuse both binding and connecting TCP ports, but one a rule names (0 any
# the kernel picks), and 6 connecting to a socket that has a name and no file, unless a process of
# the same fence listens there.
BIND, CONNECT, ABSTRACT = 1 << 0, 1 << 1, 1 << 0
# The kernel's calls that add, find and read keys (`add_key`, `request_key`, `keyctl`), which it
# keeps for each user, whatever room they are in: by a computer's machine, its word for each kind of
# program it runs and the first of the three there.
KEYS = {
    "x86_64": ((0xC000003E, 248), (0x40000003, 286)),
    "aarch64": ((0xC00000B7, 217), (0x40000028, 309)),
}
PR_SET_SECCOMP, SECCOMP_MODE_FILTER = 22, 2
# A grading room reads its interpreter and its inputs, plus system programs and their loaders.
SYSTEM_READS = (
    "/bin",
    "/usr",
    "/lib",
    "/lib64",
    "/etc/ld.so.cache",
    "/etc/alternatives",
    "/dev/random",
    "/dev/urandom",
    "/proc/thread-self/children",
)


@dataclass(frozen=True, slots=True)
class Fence:
    """What a fenced process reaches of its person's ``home``: what it reads (``readable``) and
    what it reads and writes (``writable``), a name holding ``*`` standing for any name in its
    folder. A host's run and cache (``private``) have the same limits even outside the home.
    A grading room (``deny_network``) gets only the named paths, system programs and /dev/null.
    A room of its own network (``isolated_network``) keeps all it reads and writes, and the sockets
    of files there, and has none of the computer's addresses: on Linux a loopback of its own; on a
    Mac, and on a Linux that makes no room, the one port of the computer's loopback where its proxy
    listens (``proxy_port``) and, for a program that serves its starter, one to be asked at there
    (``allow_local_bind``). On Linux ``scratch`` is its /tmp, one of its own where none is named;
    and ``room`` is the room it runs in where one is held for it (``held``). It writes nothing at a
    path of ``kept`` nor of ``empty``: it finds the first as it is, and nothing where there is none,
    and the second empty, whatever lies there, or, where a file does, one it cannot open; a Mac
    refuses it the second."""

    home: Path
    readable: tuple[Path, ...]
    writable: tuple[Path, ...]
    deny_network: bool = False
    private: tuple[Path, ...] = ()
    scratch: Path | None = None
    room: int | None = None
    empty: tuple[Path, ...] = ()
    kept: tuple[Path, ...] = ()
    isolated_network: bool = False
    proxy_port: int | None = None
    allow_local_bind: bool = False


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


# What a fence says by a word alone, as Linux's program is told it.
_FLAGS = {
    "--offline": "deny_network",
    "--isolated-network": "isolated_network",
    "--local-bind": "allow_local_bind",
}


def fenced(command: Sequence[str], fence: Fence | None) -> list[str]:
    """``command`` as it runs within ``fence``: under a Mac's sandbox, or elsewhere this file's
    fence; as it is with none."""
    if fence is None:
        return list(command)
    if sys.platform == "darwin":
        return [SANDBOX, "-p", profile(fence), *command]
    named = [
        *(flag for flag, says in _FLAGS.items() if getattr(fence, says)),
        *(["--proxy-port", str(fence.proxy_port)] if fence.proxy_port else []),
        *(["--scratch", str(fence.scratch)] if fence.scratch else []),
        *(["--room", str(fence.room)] if fence.room else []),
        *(word for path in fence.private for word in ("--private", str(path))),
        *(word for path in fence.readable for word in ("--read", str(path))),
        *(word for path in fence.writable for word in ("--write", str(path))),
        *(word for path in fence.empty for word in ("--empty", str(path))),
        *(word for path in fence.kept for word in ("--keep", str(path))),
    ]
    return [sys.executable, "-I", FENCER, FENCE, str(fence.home), *named, "--", *command]


def landlock() -> int:
    """The newest version of Landlock this computer's kernel takes, 0 where it takes none."""
    if sys.platform != "linux":
        return 0
    found = _libc().syscall(LANDLOCK_CREATE_RULESET, None, 0, LANDLOCK_CREATE_RULESET_VERSION)
    return max(found, 0)


def can_grade() -> bool:
    """A grade's rooms need Seatbelt, or Landlock with its right to truncate (version 3) in a room,
    which has no network, or alone where it refuses TCP (version 4)."""
    if sys.platform == "darwin":
        return Path(SANDBOX).is_file()
    return landlock() >= 4 or (landlock() == 3 and unsandboxed() is None)


def unsandboxed() -> str | None:
    """Why this computer makes no room now, found by making one as an agent's commands have, with a
    network of its own, or None where it does."""
    if sys.platform == "darwin":
        return None
    try:
        process, _ = _room(Fence(Path("/"), (), (), isolated_network=True))
    except OSError as error:
        return str(error)
    with process:
        return None


@contextlib.contextmanager
def held(fence: Fence, directory: Path | None = None) -> Iterator[int | None]:
    """A room of ``fence`` for as long as this lasts, by its first process, which ends with this
    one too; the one ``fence`` names, where another holds it; None where this computer makes none,
    and on a Mac, which makes one for each command. One it makes for others and not for this fence
    raises. What leaves the group of its command in it is the room's still, counted as what the
    session in ``directory`` runs (``GROUPS``)."""
    if fence.room is not None or sys.platform == "darwin":
        yield fence.room
        return
    try:
        process, first = _room(fence)
    except OSError:
        if unsandboxed() is None:
            raise
        yield None
        return
    with process:
        if directory is not None:
            GROUPS[first] = directory
        try:
            yield first
        finally:
            GROUPS.pop(first, None)


def _room(fence: Fence) -> tuple[subprocess.Popen[bytes], int]:
    """A room of ``fence``, open until its bubblewrap's stdin closes, and its first process."""
    program = shutil.which("bwrap", path=BWRAP_PATH)
    if program is None:
        raise FileNotFoundError("this computer has no bubblewrap")
    told, tell = os.pipe()
    try:
        process = subprocess.Popen(
            [
                *(program, "--unshare-user", "--unshare-pid", "--unshare-ipc", "--new-session"),
                *(("--unshare-net",) if fence.deny_network or fence.isolated_network else ()),
                *("--as-pid-1", "--info-fd", str(tell), *_laid(fence), "--", *HOLDS),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=(tell,),
        )
    finally:
        os.close(tell)
    with open(told, "rb") as said:
        assert process.stdout is not None and process.stderr is not None
        # It says so once all is laid.
        if process.stdout.readline():
            return process, int(re.search(rb'"child-pid": *(\d+)', said.read())[1])
    with process:
        raise OSError(process.stderr.read().decode(errors="replace").strip())


def _laid(fence: Fence) -> list[str]:
    """What ``fence``'s room holds, as bubblewrap is told it: each path at its own place, each link
    on the way to it as it is, and a folder before what lies in it."""
    links: dict[Path, str] = {}
    laid = {Path("/tmp"): ["--tmpfs"] if fence.scratch is None else ["--bind", str(fence.scratch)]}

    def lay(option: str, path: Path) -> None:
        at, left = Path("/"), list(path.absolute().parts[1:])
        while left:
            at /= left.pop(0)
            if at.is_symlink():
                links[at] = os.readlink(at)
                there = Path(os.path.normpath(at.parent / links[at]))
                at, left = Path("/"), [*there.parts[1:], *left]
        laid[at] = [option, str(at)]

    for option, paths in (
        ("--ro-bind", (*map(Path, SYSTEM), *(Path("/etc", each) for each in ETC), *fence.readable)),
        ("--dev-bind", (card for name in CARDS for card in Path("/dev").glob(name))),
        ("--bind", fence.writable),
    ):
        for path in paths:
            if path.exists():
                lay(option, path)

    def holds(path: Path) -> list[str]:
        """How the nearest folder above ``path`` is laid, but /tmp, which is not the computer's."""
        return next((laid[up] for up in path.parents if up in laid and up != Path("/tmp")), [""])

    words = ["--proc", "/proc", "--dev", "/dev"]
    for at in sorted(laid, key=lambda path: len(path.parts)):
        if holds(at)[0] not in ("--bind", laid[at][0]):
            words += [*laid[at], str(at)]
    for at, target in links.items():
        if holds(at) == [""]:
            words += ["--symlink", target, str(at)]
    for path in (*fence.empty, *fence.kept):
        kept = path in fence.kept
        if path.is_file() or (kept and path.is_dir()):
            words += ["--ro-bind", str(path) if kept else os.devnull, str(path)]
        else:
            words += ["--tmpfs", str(path), "--remount-ro", str(path)]
    return words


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


def _restrict(
    granted: Sequence[tuple[Path, int]], version: int, ports: Sequence[tuple[int, int]] | None
) -> None:
    """This process, and all it starts from here on, reaches only what ``granted`` grants of what
    Landlock's ``version`` knows, a path not there granting nothing, and, unless ``ports`` is None,
    no TCP port but those it names, each with its right. A kernel that refuses raises."""
    libc, handled = _libc(), KNOWN.get(version, READS | CHANGES)
    attribute = struct.pack("Q", handled)
    if version >= 4:
        attribute += struct.pack("Q", 0 if ports is None else BIND | CONNECT)
    if version >= 6:
        attribute += struct.pack("Q", ABSTRACT)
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
    for allowed, port in (ports or ()) if version >= 4 else ():
        rule = struct.pack("QQ", allowed, port)
        _checked(libc.syscall(LANDLOCK_ADD_RULE, ruleset, LANDLOCK_RULE_NET_PORT, rule, 0))
    _checked(libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0))
    _checked(libc.syscall(LANDLOCK_RESTRICT_SELF, ruleset, 0))
    filtered = ctypes.create_string_buffer(_keyless(KEYS.get(os.uname().machine, ())))
    given = struct.pack("HP", len(filtered) // 8, ctypes.addressof(filtered))
    _checked(libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, given, 0, 0))


def _keyless(kinds: Sequence[tuple[int, int]]) -> bytes:
    """A seccomp filter that refuses (EPERM) the calls of ``KEYS`` and allows every other: for each
    kind of program, whether a call is of it, then whether its number is one of the three."""
    steps = [
        step
        for kind, first in kinds
        for step in (
            (0x20, 0, 0, 4),  # the kind of program that calls
            (0x15, 0, 5, kind),
            (0x20, 0, 0, 0),  # the call's number, without x32's mark
            (0x54, 0, 0, 0xBFFFFFFF),
            (0x35, 2, 0, first + 3),
            (0x35, 0, 1, first),
            (0x06, 0, 0, 0x00050001),
        )
    ]
    return b"".join(struct.pack("HBBI", *step) for step in (*steps, (0x06, 0, 0, 0x7FFF0000)))


@functools.cache
def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def _checked(result: int) -> int:
    if result < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return result


def _fence(words: Sequence[str]) -> NoReturn:
    """Run the command after ``--`` in the room of ``HOME`` and each option before it (``fenced``)
    and end as it ends; refusing to start it, with 126, where the fence does not hold."""
    split = words.index("--")
    home, said, command = words[0], words[1:split], words[split + 1 :]
    named = [word for word in said if word not in _FLAGS]

    def each(option: str) -> list[str]:
        return [value for flag, value in zip(named[::2], named[1::2]) if flag == option]

    def paths(option: str) -> tuple[Path, ...]:
        return tuple(map(Path, each(option)))

    fence = Fence(
        home=Path(home),
        readable=paths("--read"),
        writable=paths("--write"),
        private=paths("--private"),
        scratch=next(iter(paths("--scratch")), None),
        room=next(map(int, each("--room")), None),
        empty=paths("--empty"),
        kept=paths("--keep"),
        proxy_port=next(map(int, each("--proxy-port")), None),
        **{says: flag in said for flag, says in _FLAGS.items()},
    )
    version, folder = landlock(), os.getcwd()
    try:
        if version < LANDLOCK_LEAST:
            raise OSError(f"this kernel takes Landlock {version}, not {LANDLOCK_LEAST} or later")
        if fence.deny_network:
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            if soft > 4096:
                resource.setrlimit(resource.RLIMIT_NOFILE, (4096, hard))
        with held(fence) as room:
            # Where a room has a network of its own, its loopback is its commands' to use.
            ports = () if fence.deny_network else None
            if room is not None:
                spaces = os.CLONE_NEWUSER | os.CLONE_NEWNS | os.CLONE_NEWPID | os.CLONE_NEWIPC
                if fence.deny_network or fence.isolated_network:
                    spaces |= os.CLONE_NEWNET
                os.setns(os.pidfd_open(room), spaces)
                with contextlib.suppress(OSError):  # it is no folder of the room
                    os.chdir(folder)
            elif fence.isolated_network:
                ports = (
                    *(((CONNECT, fence.proxy_port),) if fence.proxy_port else ()),
                    *(((BIND, 0),) if fence.allow_local_bind else ()),
                )
            # In the command's own process, since what a rule grants of /proc (its children, which
            # a grade's driver reads) is that process's alone.
            held_to = functools.partial(_restrict, rules(fence, version), version, ports)
            code = _relayed(subprocess.Popen(command, preexec_fn=held_to))
    except (OSError, subprocess.SubprocessError) as error:
        print(f"durin: it did not start in its sandbox: {error}", file=sys.stderr)
        sys.exit(126)
    _end(code)


def _has_keychains(fence: Fence) -> bool:
    """Whether ``fence`` lets its process write its person's Mac Keychains."""
    keychains = fence.home.resolve() / "Library" / "Keychains"
    return any(keychains.is_relative_to(path.resolve()) for path in fence.writable)


def profile(fence: Fence) -> str:
    """The Mac sandbox's profile of ``fence``, closed but for ``MAC_ROOM`` and what the fence names:
    it reads and runs what is readable, writes what is writable, sees that the folders above them
    are there, and binds and reaches a socket of this computer only under them. The Keychain's
    services are a harness's whose login is there. A grading room has no socket, and a room of its
    own network no address but its proxy's and, where it serves, one of its own. Its paths
    are as the sandbox sees them, links resolved."""
    keychains = _has_keychains(fence)
    network = not (fence.deny_network or fence.isolated_network)
    lines = [
        "(version 1)",
        f"(define keychains {'#t' if keychains else '#f'})",
        f"(define network {'#t' if network else '#f'})",
        MAC_ROOM,
    ]
    for path in dict.fromkeys((*fence.readable, *fence.writable)):
        held = _filter(path)
        lines.append(f"(allow file-read* file-map-executable {held})")
        lines.append(f"(allow file-read-metadata (path-ancestors {_quoted(str(path.resolve()))}))")
        if not fence.deny_network:
            # A path's filter is of the sockets of files alone, never of an address.
            lines.append(f"(allow network-bind network-outbound {held})")
    lines += [f"(allow file-write* {_filter(path)})" for path in fence.writable]
    if fence.proxy_port is not None:
        lines.append(f'(allow network-outbound (remote tcp "localhost:{fence.proxy_port}"))')
    if fence.allow_local_bind:
        lines.append('(allow network-bind network-inbound (local tcp "localhost:*"))')
    for path in (*fence.empty, *fence.kept):
        # Its disk may hold a name in letters of either case as one.
        name = "".join(f"[{each.lower()}{each.upper()}]" for each in path.name)
        within = _quoted(f"^{re.escape(str(path.parent.resolve()))}/{name}(/|$)")
        refused = "file-write*" if path in fence.kept else "file-read* file-write*"
        lines.append(f"(deny {refused} (regex {within}))")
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
    kill this session and any descendant groups: what is left of it then has no one to stop it."""
    program = subprocess.Popen(command)

    def untied() -> bool:
        # The starter never writes: the tie is readable only once it has ended.
        return bool(select.select([tie], [], [], 0)[0])

    def sweep(held: set[int]) -> None:
        own = os.getpgid(0)
        _kill(held - {own})
        os.killpg(0, signal.SIGKILL)

    def watch() -> None:
        select.select([tie], [], [])
        held = groups(os.getpgid(0))
        program.terminate()
        time.sleep(GRACE_SECONDS)
        sweep(held | groups(os.getpgid(0)))

    threading.Thread(target=watch, daemon=True).start()
    code = _relayed(program)
    if untied():
        sweep(groups(os.getpgid(0)))
    _end(code)


def _relayed(program: subprocess.Popen[bytes]) -> int:
    """How ``program`` ends, each signal that asks this process to end given it meanwhile."""
    for each in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(each, lambda number, _: program.send_signal(number))
    return program.wait()


def _end(code: int) -> NoReturn:
    """End as a program that ended with ``code``."""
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


def _descendant_groups(roots: Collection[int]) -> set[int]:
    """``roots`` and every process group started by a process in them. Where ``ps`` fails, returns
    ``roots`` so the caller can still stop the groups it already knows."""
    base = set(roots)
    if not base:
        return base
    try:
        ps = subprocess.check_output(
            PS, stderr=subprocess.DEVNULL, text=True, timeout=GRACE_SECONDS
        )
    except (OSError, subprocess.SubprocessError):
        return base
    return base | {own for _, own, _, _ in processes(ps, base) or ()}


def groups(group: int) -> set[int]:
    """The session's group and those its commands started, before the first signal can orphan
    them. Where ps fails we can still end the group we started."""
    return _descendant_groups({group})


def _group_alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except _GONE:
        return False
    return True


def _kill(held: set[int]) -> None:
    for group in held:
        with contextlib.suppress(*_GONE):
            os.killpg(group, signal.SIGKILL)


def stop_process(running: RunningIsolation, grace: float = GRACE_SECONDS) -> None:
    """Stop a process: SIGTERM, ``grace`` seconds to end by itself, then SIGKILL of its groups."""
    group = running.process_group
    held = set() if group is None else groups(group)
    try:
        if running.process.poll() is None:
            running.process.terminate()
            try:
                running.process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                running.process.kill()
                running.process.wait(timeout=GRACE_SECONDS)
            if group is not None:
                held |= groups(group)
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

    held = set() if process_group is None else await run_unpooled(groups, process_group)
    try:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), grace)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), GRACE_SECONDS)
            if process_group is not None:
                held |= await run_unpooled(groups, process_group)
    finally:
        _kill(held)


async def emptied(
    group: int,
    *,
    tracked: set[int] | None = None,
    on_found: Callable[[int], None] | None = None,
) -> None:
    """Returns once nothing of ``group`` or any descendant group it started runs. Until then their
    numbers are no others'."""
    import asyncio

    seen = tracked if tracked is not None else {group}
    seen.add(group)
    while True:
        alive = {each for each in list(seen) if _group_alive(each)}
        if not alive:
            return
        found = await run_unpooled(_descendant_groups, alive)
        for extra in found - seen:
            seen.add(extra)
            if on_found is not None:
                on_found(extra)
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
    """Every process of ``group``, a session its starter began, and any descendant groups it
    started, gone once this returns: told to stop, killed after ``grace`` seconds, and waited for,
    so that none writes after it. What a process starts outlives it in its session: Claude Code's
    own program, its ACP adapter's child, wrote for seconds in the folder of a doctor's check whose
    adapter had ended (8 December 2026)."""
    held = groups(group)
    for number, within in ((signal.SIGTERM, grace), (signal.SIGKILL, GRACE_SECONDS)):
        held |= groups(group)
        alive = False
        for each in held:
            try:
                os.killpg(each, number)
            except _GONE:
                continue
            alive = True
        if not alive:
            return
        deadline = time.monotonic() + within
        while time.monotonic() < deadline:
            if not any(_group_alive(each) for each in held):
                return
            time.sleep(0.05)


if __name__ == "__main__":
    if sys.argv[1] == FENCE:
        _fence(sys.argv[2:])
    tie, separator, *command = sys.argv[1:]
    assert separator == "--"
    _tethered(int(tie), command)
