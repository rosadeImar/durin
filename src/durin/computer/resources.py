"""How much memory a person's computer has left and what each session here holds of it now
(``sample``), which its host keeps in ``.serving.json`` (``durin.computer.host``) and
``durin status`` prints (``durin.computer.cli``): only the computer totals go to the relay
(``published``). And its person's half of it, which the agents here never hold for long, and the
most processes one command of theirs is (``keep``). And how many graphics cards it has (``gpus``).

The computer's is what its system says of itself, ``/proc/meminfo`` on Linux (``linux``), ``sysctl``
and ``vm_stat`` on a Mac (``mac``), and a session's what ``ps`` says its processes hold
(``sessions``). What a system does not say, or says in other words, is None: no reading raises.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import functools
import os
import re
import signal
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from durin.session import isolation

MEMINFO = Path("/proc/meminfo")
DEVICES = Path("/dev")
SYSCTL = ("sysctl", "hw.memsize", "vm.swapusage", "kern.memorystatus_vm_pressure_level")
# The longest a command may take to answer.
SECONDS = 5
# The most of the computer's memory that all agents here and what they run hold together, the rest
# its person's, and how often that is looked at while one works: a script can take a GiB a second.
SHARE = 0.5
KEEP_SECONDS = 1.0
# The most processes one command of an agent's is, with all it started: one that starts itself again
# without end would leave its person none to start.
MOST_PROCESSES = 2048
# How a Mac says its memory's pressure; and, since Linux names no such levels, the share of its
# memory left below which a Linux is said to be at each, where earlyoom stops a program and then
# kills one.
LEVELS = {1: "normal", 2: "warn", 4: "critical"}
WARN, CRITICAL = 0.10, 0.05


def sample(root: Path) -> dict[str, Any]:
    """This computer's memory now, in GiB (``linux``, ``mac``), and what each session under ``root``
    with a turn or a job running holds of it, by its run and its name (``sessions``)."""
    memory = (
        mac(_said(*SYSCTL), _said("vm_stat")) if sys.platform == "darwin" else linux(_meminfo())
    )
    groups = {
        group: (folder.relative_to(root).parts[0], folder.name)
        for group, folder in isolation.GROUPS.copy().items()
        if root in folder.parents
    }
    return {**memory, "sessions": sessions(_said(*isolation.PS), groups) if groups else {}}


def keep(total: int) -> str | None:
    """Where a command of the agents here is over ``MOST_PROCESSES`` processes, or they and what
    they run hold more than ``SHARE`` of this computer's ``total`` bytes, end that command, or the
    largest they run, and say so; else None. A command is a job and
    all it started, or a process group a turn started, and ends whole. Of a turn's own group, which
    holds its harness, a program counts as one only where it holds more than the share by itself:
    so an agent goes on and sees its command killed. Several smaller ones there are left, and a
    program that left the command that started it, as a daemon does, is not seen here. A grade is
    no agent's, and is left. No system does this for us: a Mac has no such limit, and a Linux at
    its limit can stall for good without ending anything."""
    groups, jobs = isolation.GROUPS.copy(), isolation.JOBS.copy()
    groups = {group for group in groups if jobs.get(group, True)}
    rows = (isolation.processes(_said(*isolation.PS), groups) if groups else None) or ()
    # Each command's processes, and what ends it, as `os.kill` names it: a group below zero.
    started, ends, programs = defaultdict(list), defaultdict(set), set()
    for start, group, pid, kib in rows:
        command, end = (start if start in jobs else group), -group
        if group in groups and group not in jobs:
            command = end = pid
            programs.add(pid)
        started[command].append((pid, kib))
        ends[command].add(end)
    if not started:
        return None
    most = max(started, key=lambda command: len(started[command]))
    if (count := len(started[most])) > MOST_PROCESSES:
        _killed(ends[most])
        return (
            f"ends what an agent ran, process {most}, which was {count} processes: a command is "
            f"{MOST_PROCESSES} at most"
        )
    held = {command: sum(_held(*each) for each in there) for command, there in started.items()}
    if (size := sum(held.values())) <= SHARE * total:
        return None
    commands = [one for one in held if one not in programs or held[one] > SHARE * total]
    if not commands:
        return None
    largest = max(commands, key=held.__getitem__)
    _killed(ends[largest])
    return (
        f"ends what an agent ran, process {largest}, which held {_gib(held[largest])} GiB: the "
        f"agents here held {_gib(size)} of this computer's {_gib(total)} GiB, over half"
    )


def _killed(ends: Iterable[int]) -> None:
    """Each of ``ends`` killed, a process or, below zero, a group."""
    for end in ends:
        with contextlib.suppress(OSError):  # it ended by itself, or `sudo` made it another's
            os.kill(end, signal.SIGKILL)


def _held(pid: int, kib: int) -> int:
    """The bytes a process holds that its system cannot take back: what it wrote, in memory,
    compressed or on disk, and no file it only reads; on Linux its share of what several hold. 0 for
    one that has ended. Where a Mac does not say, its resident ``kib``."""
    if sys.platform == "darwin":
        # `struct rusage_info_v0`: 16 bytes of an id, then numbers of 8 bytes, the eighth its
        # `ri_phys_footprint`, which Activity Monitor calls its memory.
        said = (ctypes.c_uint64 * 12)()
        system = ctypes.CDLL(None, use_errno=True)
        if system.proc_pid_rusage(pid, 0, ctypes.byref(said)) == 0:
            return said[9]
        return 0 if ctypes.get_errno() == errno.ESRCH else kib * 2**10
    # Its share, less what it gave back and Linux has yet to take (`LazyFree`, which counts whole in
    # each process that shares it, so what is dirty may say more); else, where that cannot be read,
    # the whole of what it holds with others.
    with contextlib.suppress(OSError, KeyError):
        said = _proc(pid, "smaps_rollup")
        kept = said["Pss_Anon"] + said["Pss_Shmem"] - said.get("LazyFree", 0)
        dirty = said.get("Pss_Dirty", 0) - said.get("Pss_File", 0)
        return int(max(0, kept, dirty) + said["SwapPss"]) * 2**10
    with contextlib.suppress(OSError, KeyError):
        said = _proc(pid, "status")
        return int(said["RssAnon"] + said["RssShmem"] + said["VmSwap"]) * 2**10
    return 0


def _proc(pid: int, name: str) -> dict[str, float]:
    return _numbers(Path(f"/proc/{pid}/{name}").read_text(encoding="utf-8", errors="replace"))


def published(
    sample: Mapping[str, Any],
    agents: int,
    woke: Mapping[str, int] | None,
    previous: dict[str, Any] | None,
) -> dict[str, Any]:
    """Keep session details local. Between changes in pressure, wake or count, report only
    movements of at least two GiB since the last report."""
    current = {"pressure": sample["pressure"], "agents": agents}
    if woke:
        current["woke"] = dict(woke)
    for key in ("ram_available_gib", "ram_total_gib", "swap_used_gib"):
        value = sample[key]
        current[key] = None if value is None else round(value, 1)
    if previous is None or any(
        current.get(key) != previous.get(key) for key in ("pressure", "agents", "woke")
    ):
        return current
    for key in ("ram_available_gib", "swap_used_gib"):
        old, new = previous[key], current[key]
        if old is not None and new is not None and round(abs(new - old), 1) >= 2:
            return current
    return previous


@functools.cache
def gpus() -> int:
    """How many graphics cards of NVIDIA's this computer has for its jobs, each a device of its own
    on Linux (``/dev/nvidia0`` on), read once; 0 where there is none, as on a Mac."""
    return len(list(DEVICES.glob("nvidia[0-9]*")))


def linux(meminfo: str) -> dict[str, Any]:
    """A Linux computer's memory, from its ``/proc/meminfo``."""
    kib = _numbers(meminfo)
    return _read(
        ram_total_gib=lambda: _gib(kib["MemTotal"] * 2**10),
        ram_available_gib=lambda: _gib(kib["MemAvailable"] * 2**10),
        swap_used_gib=lambda: _gib((kib["SwapTotal"] - kib["SwapFree"]) * 2**10),
        pressure=lambda: _level(kib["MemAvailable"] / kib["MemTotal"]),
    )


def mac(sysctl: str, vm_stat: str) -> dict[str, Any]:
    """A Mac's memory, from what ``sysctl`` says of ``SYSCTL``'s names and ``vm_stat`` of its pages,
    of which those free, read ahead and long unused are available."""
    said, pages = _numbers(sysctl), _numbers(vm_stat)
    return _read(
        ram_total_gib=lambda: _gib(said["hw.memsize"]),
        ram_available_gib=lambda: _gib(
            sum(pages[f"Pages {kind}"] for kind in ("free", "speculative", "inactive"))
            * pages["Mach Virtual Memory Statistics"]
        ),
        swap_used_gib=lambda: _gib(float(re.search(r"used = ([\d.]+)M", sysctl)[1]) * 2**20),
        pressure=lambda: LEVELS[said["kern.memorystatus_vm_pressure_level"]],
    )


def sessions(ps: str, groups: Mapping[int, tuple[str, str]]) -> dict[str, dict[str, float]] | None:
    """What each session's processes hold in memory, in GiB, by its run and its name, from ``ps``'s
    lines and the session of each process group that runs a turn or a job of one: the processes of
    those groups and all they started, in whatever group, since a harness runs each command of its
    agent's in a group of its own (Claude Code's does). A page two processes share counts twice.
    None where ``ps`` said nothing."""
    processes = isolation.processes(ps, groups)
    if processes is None:
        return None
    held = Counter()
    for owner, _, _, kib in processes:
        held[groups[owner]] += kib
    said: dict[str, dict[str, float]] = {}
    for (run, name), kib in sorted(held.items()):
        said.setdefault(run, {})[name] = _gib(kib * 2**10)
    return said


def _numbers(text: str) -> dict[str, float]:
    """The first number of each line ``NAME: ...``, by its name, as ``/proc/meminfo``, ``sysctl``
    and ``vm_stat`` all write theirs."""
    lines = re.findall(r"^([^:\n]+):[^\d\n]*(\d+(?:\.\d+)?)", text, re.MULTILINE)
    return {name: float(number) for name, number in lines}


def _read(**readings: Callable[[], Any]) -> dict[str, Any]:
    """Each reading by its name, None for one whose system did not say what it reads."""
    read = {}
    for name, reading in readings.items():
        try:
            read[name] = reading()
        except (LookupError, TypeError, ValueError, ZeroDivisionError):
            read[name] = None
    return read


def _level(left: float) -> str:
    return "critical" if left < CRITICAL else "warn" if left < WARN else "normal"


def _gib(size: float) -> float:
    return round(size / 2**30, 2)


def _meminfo() -> str:
    try:
        return MEMINFO.read_text(encoding="utf-8")
    except OSError:
        return ""


def _said(*command: str) -> str:
    """What ``command`` prints, its numbers in no country's own form; nothing where it does not
    start or answer."""
    try:
        return subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C"},
            encoding="utf-8",
            errors="replace",
            timeout=SECONDS,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


__all__ = ["gpus", "linux", "mac", "published", "sample", "sessions"]
