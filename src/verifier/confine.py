"""What a process of a verification may do, taken by the process itself before it runs any code of
a task or a program.

`confine` is the last step: from there on a process opens no file for writing but `/dev/null`,
makes and removes none, starts no process, a thread included, and, on a kernel that can say so,
signals none but itself. A task that runs tools (`[program] tools`) gives it a scratch folder,
beneath which it may write, and lets it start processes; `sweep_local` then ends all it started
before the next unit begins. `restrict` is the fence around a whole room: what it may read and
write, no TCP, and no signal beyond itself. Linux enforces both with Landlock. A Mac's process is
started under `seatbelt_command`, which says the same in Seatbelt's words, but that a room's
processes may signal each other.

A thread counts as a process, so a library that starts one hangs or fails where none may start:
`ONE_THREAD` tells the common ones to run on the thread they are called from.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import resource
import shutil
import signal
import stat
import struct
import sys
import tempfile
import time
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path

from verifier.contract import CandidateInvalid, Data

__all__ = [
    "ONE_THREAD",
    "CandidateInvalid",
    "can_confine",
    "confine",
    "describe",
    "exit_reason",
    "harden",
    "has_model",
    "landlock",
    "restrict",
    "seatbelt_command",
    "settings",
    "subreaper",
    "sweep",
    "sweep_local",
    "task_data",
    "tools_enabled",
    "wipe",
]

ONE_THREAD = {
    name: "1"
    for name in (
        "BLIS_NUM_THREADS",
        "GOMAXPROCS",
        "MKL_NUM_THREADS",
        "NUMBA_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "OMP_NUM_THREADS",
        "OMP_THREAD_LIMIT",
        "OPENBLAS_NUM_THREADS",
        "POLARS_MAX_THREADS",
        "RAYON_NUM_THREADS",
        "TF_NUM_INTEROP_THREADS",
        "TF_NUM_INTRAOP_THREADS",
        "VECLIB_MAXIMUM_THREADS",
    )
}
LIBC = ctypes.CDLL(None, use_errno=True)
# The one file every process may write, since nothing written there stays: a program that starts a
# tool with its output thrown away opens it.
NULL = "/dev/null"
PR_SET_DUMPABLE, PR_SET_CHILD_SUBREAPER, PR_SET_NO_NEW_PRIVS = 4, 36, 38
PT_DENY_ATTACH = 31
# Landlock's system calls, whose numbers are the same on every machine, and its rights by their
# bits: to read (execute, read a file, list a folder) and to change (write; remove, make, move and
# truncate). A rule on a file that is no folder may grant only a file's own.
CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446
READS, WRITES, OF_A_FILE = 0x000D, 0x7FF2, 0x4007
# The first version that can refuse to truncate a file, the last of `WRITES`; the first that can
# refuse TCP; and the first that can keep signals and unnamed sockets within the fence.
LANDLOCK_LEAST, LANDLOCK_TCP, LANDLOCK_SCOPES = 3, 4, 6
# How long a sweep waits for the processes it killed to be gone.
SWEEP_SECONDS = 5
# The number the kernel gives the PID namespace every computer starts with.
FIRST_PID_NAMESPACE = 0xEFFFFFFC
SANDBOX = "/usr/bin/sandbox-exec"
# What every fence on a Mac allows: to run the system's installed programs, to read their files and
# the few settings and facts of the computer they ask for, and to signal its own processes.
MAC_ROOM = """\
(version 1)
(deny default)
(allow process-exec* process-fork system-sched ipc-posix-sem)
(deny process-info*)
(allow signal process-info* (target same-sandbox))
(allow process-info-listpids)
(allow file-read* file-map-executable
  (literal "/") (subpath "/bin") (subpath "/sbin") (subpath "/usr") (subpath "/nix")
  (require-all (subpath "/opt") (require-not (subpath "/opt/homebrew/var"))
    (require-not (subpath "/opt/homebrew/etc")))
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
  (literal "/dev/random") (literal "/dev/urandom") (literal "/dev/zero"))
(allow file-read-metadata (literal "/Library") (vnode-type SYMLINK))
(allow file-read* file-write-data file-ioctl
  (literal "/dev/null") (subpath "/dev/fd")
  (literal "/dev/stdin") (literal "/dev/stdout") (literal "/dev/stderr"))
(allow sysctl-read
  (sysctl-name-prefix "hw.") (sysctl-name "kern.hostname") (sysctl-name "kern.osrelease")
  (sysctl-name "kern.ostype") (sysctl-name "kern.sysv.semmns") (sysctl-name "kern.version")
  (sysctl-name "machdep.cpu.brand_string"))
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))
"""
MAC_NETWORK = """\
(allow network*)
(allow mach-lookup
  (global-name "com.apple.TrustEvaluationAgent") (global-name "com.apple.trustd.agent"))
"""


def _checked(result: int, step: str) -> int:
    if result < 0:
        number = ctypes.get_errno()
        raise OSError(number, f"{step}: {os.strerror(number)}")
    return result


def landlock() -> int:
    """The version of Landlock this kernel takes, 0 where it takes none."""
    if sys.platform != "linux":
        return 0
    return max(0, LIBC.syscall(CREATE_RULESET, None, 0, 1))


def can_confine() -> bool:
    """Whether this computer can hold a process to the files it is granted."""
    if sys.platform == "darwin":
        return Path(SANDBOX).is_file()
    return landlock() >= LANDLOCK_LEAST


def harden() -> None:
    """No other process may trace this one or read its memory, it leaves no core, and nothing it
    starts gains a privilege."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform == "linux":
        _checked(LIBC.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0), "PR_SET_DUMPABLE")
        _checked(LIBC.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0), "PR_SET_NO_NEW_PRIVS")
    elif sys.platform == "darwin":
        LIBC.ptrace(PT_DENY_ATTACH, 0, 0, 0)


def restrict(readable: Iterable[Path] | None, writable: Iterable[Path] | None = ()) -> None:
    """From here on this process, and all it starts, signals nothing outside, whoever started it
    among them; writes only `NULL` and beneath `writable`, unless that is None; and, unless
    `readable` is None, reads only beneath the two and opens no TCP connection: the signals and
    the TCP as far as the kernel's Landlock can say so. A path that is not there grants nothing.
    What a descriptor it already holds may do stays. A kernel that refuses raises. On a Mac the
    process was started under all of it (`seatbelt_command`)."""
    harden()
    if sys.platform != "linux":
        return
    version, reads, writes = landlock(), readable is not None, writable is not None
    files = (READS if reads else 0) | (WRITES if writes else 0)
    tcp = 0b11 if reads and version >= LANDLOCK_TCP else 0  # to bind and to connect
    scopes = 0b11 if version >= LANDLOCK_SCOPES else 0  # unnamed sockets and signals
    if not (files or tcp or scopes):
        return
    # A kernel takes the words it does not know yet, while they are zero.
    packed = struct.pack("3Q", files, tcp, scopes)
    ruleset = _checked(LIBC.syscall(CREATE_RULESET, packed, len(packed), 0), "Landlock's ruleset")
    try:
        granted = [(path, READS) for path in readable or ()]
        granted += [(path, READS | WRITES) for path in ((NULL, *writable) if writes else ())]
        for path, rights in granted:
            try:
                held = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except (FileNotFoundError, PermissionError):
                continue
            try:
                own = rights if stat.S_ISDIR(os.fstat(held).st_mode) else rights & OF_A_FILE
                rule = struct.pack("=Qi", own & files, held)
                _checked(LIBC.syscall(ADD_RULE, ruleset, 1, rule, 0), "Landlock's rule")
            finally:
                os.close(held)
        _checked(LIBC.syscall(RESTRICT_SELF, ruleset, 0), "Landlock's restriction")
    finally:
        os.close(ruleset)


def use_scratch(scratch: Path) -> None:
    """Make `scratch` this process's temporary folder, for its own `tempfile`, which keeps the one
    it first found, and for all it starts."""
    os.environ["TMPDIR"] = tempfile.tempdir = str(scratch)


def confine(scratch: Path | None = None, *, files: bool = True) -> None:
    """From here on this process writes no file but `NULL` and starts no process or thread; or,
    given a `scratch` folder, writes beneath it alone, has it as its `$TMPDIR` and may start
    processes, which are held to the same and which a sweep finds however they hid. It signals no
    process outside (`restrict`). What it could read it still reads. Without `files`, for a caller
    whose container holds the files, only the limits on processes are taken."""
    if scratch is not None:
        use_scratch(scratch)
        subreaper()
    beneath = () if scratch is None else (scratch,)
    restrict(None, beneath if files else None)
    if scratch is None:
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def seatbelt_command(
    argv: Sequence[str],
    *,
    readable: Iterable[Path],
    writable: Iterable[Path],
    deny_network: bool = True,
    **_: object,
) -> list[str]:
    """`argv` under a Mac's sandbox: it reads the system's programs, `readable` and `writable`,
    writes beneath `writable`, and reaches no network unless `deny_network` is False. What else a
    `wrap_command` is told of the process changes nothing."""

    def quoted(path: str) -> str:
        return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'

    # The sandbox sees paths with their links followed.
    reads = dict.fromkeys(str(Path(path).resolve()) for path in (*readable, *writable))
    writes = dict.fromkeys(str(Path(path).resolve()) for path in writable)
    lines = [MAC_ROOM, "" if deny_network else MAC_NETWORK]
    for path in map(quoted, reads):
        lines.append(f"(allow file-read* file-map-executable (subpath {path}))")
        lines.append(f"(allow file-read-metadata (path-ancestors {path}))")
    lines += [f"(allow file-write* (subpath {path}))" for path in map(quoted, writes)]
    return [SANDBOX, "-p", "\n".join(lines) + "\n", *map(str, argv)]


def subreaper() -> None:
    """On Linux, adopt every descendant whose parent ends, so that a sweep finds it."""
    if sys.platform == "linux":
        _checked(LIBC.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0), "PR_SET_CHILD_SUBREAPER")


def _children() -> list[int]:
    if sys.platform == "linux":
        # Each thread has the children it started; an outer fence may grant this thread's alone.
        try:
            lists = [
                Path(f"/proc/self/task/{tid}/children") for tid in os.listdir("/proc/self/task")
            ]
        except PermissionError:
            lists = [Path("/proc/thread-self/children")]
        found: list[int] = []
        for each in lists:
            with contextlib.suppress(FileNotFoundError, ProcessLookupError, PermissionError):
                found.extend(int(pid) for pid in each.read_text().split())
        return found
    count = max(0, LIBC.proc_listchildpids(os.getpid(), None, 0))
    children = (ctypes.c_int * (count + 1))()
    found = max(0, LIBC.proc_listchildpids(os.getpid(), children, ctypes.sizeof(children)))
    return [child for child in children[:found] if child > 0]


def sweep_local() -> None:
    """End every process this one started. On Linux a `subreaper` adopts those whose parent ended,
    whatever session they moved to, so the children are read again until there are none."""
    deadline = time.monotonic() + SWEEP_SECONDS
    while children := _children():
        for child in children:
            try:
                if os.getpgid(child) == child:
                    os.killpg(child, signal.SIGKILL)
                else:
                    os.kill(child, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass  # It ended; a Mac refuses a signal to a group that has.
            try:
                os.waitpid(child, os.WNOHANG)
            except ChildProcessError:
                pass
        if time.monotonic() > deadline:
            raise RuntimeError(f"processes {children} outlived {SWEEP_SECONDS} s of SIGKILL")
        time.sleep(0.001)


def sweep() -> None:
    """End what a unit or a build started. In a container of its own, a PID namespace whose first
    program is this one's parent, that is every process but this one and its parent; anywhere else
    it is what this process started (`sweep_local`)."""
    if sys.platform != "linux" or os.getppid() != 1:
        return sweep_local()
    if os.stat("/proc/self/ns/pid").st_ino == FIRST_PID_NAMESPACE:
        return sweep_local()
    deadline = time.monotonic() + SWEEP_SECONDS
    while alive := [pid for pid in _namespace() if pid not in (1, os.getpid())]:
        for pid in alive:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        sweep_local()
        if time.monotonic() > deadline:
            raise RuntimeError(f"processes {alive} outlived {SWEEP_SECONDS} s of SIGKILL")
        time.sleep(0.001)


def _namespace() -> list[int]:
    """The processes this one can see that still run."""
    running = []
    for name in filter(str.isdigit, os.listdir("/proc")):
        try:
            text = Path(f"/proc/{name}/stat").read_text()
        except (FileNotFoundError, ProcessLookupError):
            continue
        # The name is in parentheses and may hold anything; the state follows its last one.
        if text[text.rindex(")") + 2] != "Z":
            running.append(int(name))
    return running


def wipe(folder: Path) -> None:
    """Empty `folder`, which stays itself: a fence grants the folder and not its name."""
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_dir():
            path.unlink()
            continue
        path.chmod(0o700)
        for top, folders, _ in os.walk(path):
            for each in folders:
                if not os.path.islink(inner := os.path.join(top, each)):
                    os.chmod(inner, 0o700)
        shutil.rmtree(path)


def settings(task_dir: Path) -> dict:
    """The task's `task.toml`, empty where it has none."""
    path = Path(task_dir) / "task.toml"
    return tomllib.loads(path.read_text()) if path.is_file() else {}


def tools_enabled(task_dir: Path) -> bool:
    """Whether the task runs tools: its processes may start others and write a scratch folder."""
    return bool(settings(task_dir).get("program", {}).get("tools", False))


def has_model(task_dir: Path) -> bool:
    """Whether the task's grading calls a model, by the `ask_model` it is handed."""
    return "model" in settings(task_dir)


def task_data(
    task_dir: Path,
    *,
    public_dir: Path | None = None,
    private_dir: Path | None = None,
    part: str = "feedback",
) -> Data | None:
    """The task's data, None for a task that declares none: the folders named, else `data/` and
    `private/` beside its files, each None where it is not there."""
    if not {"data", "reads"} & settings(task_dir).keys():
        return None
    public = Path(public_dir) if public_dir is not None else Path(task_dir) / "data"
    private = Path(private_dir) if private_dir is not None else Path(task_dir) / "private"
    return Data(public if public.is_dir() else None, private if private.is_dir() else None, part)


def exit_reason(code: int) -> str | None:
    """How a process ended, by its exit code, negative for a signal. None when it ended well."""
    if code == 0:
        return None
    return f"was killed by signal {-code}" if code < 0 else f"exited with status {code}"


def describe(exc: BaseException, file: Path) -> str:
    """The exception as a line, and where it left `file` last."""
    found = None
    trace = exc.__traceback__
    while trace is not None:
        if trace.tb_frame.f_code.co_filename == str(file):
            found = trace
        trace = trace.tb_next
    where = ""
    if found is not None:
        name = Path(file).name
        where = f" ({name} line {found.tb_lineno}, in {found.tb_frame.f_code.co_name})"
    return f"{type(exc).__name__}: {exc}{where}"
