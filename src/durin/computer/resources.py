"""How much memory a person's computer has left and what each session here holds of it now
(``sample``), which its host keeps in ``.serving.json`` (``durin.computer.host``) and
``durin status`` prints (``durin.computer.cli``): only the computer totals go to the relay
(``published``). And its person's half of it, which the agents here never hold for long (``keep``).

The computer's is what its system says of itself, ``/proc/meminfo`` on Linux (``linux``), ``sysctl``
and ``vm_stat`` on a Mac (``mac``), and a session's what ``ps`` says its processes hold
(``sessions``). What a system does not say, or says in other words, is None: no reading raises.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from durin.session import isolation

MEMINFO = Path("/proc/meminfo")
SYSCTL = ("sysctl", "hw.memsize", "vm.swapusage", "kern.memorystatus_vm_pressure_level")
# The longest a command may take to answer.
SECONDS = 5
# The most of the computer's memory that all agents here and what they run hold together, the rest
# its person's, and how often that is looked at while one works: a script can take a GiB a second.
SHARE = 0.5
KEEP_SECONDS = 1.0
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
    """Where the agents here and all they run hold more than ``SHARE`` of this computer's ``total``
    bytes, end the largest thing they run and say so; else None. A command in a process group of
    its own ends whole; of a turn's or a job's own group, one program ends and never the group's
    first, so its agent goes on and sees what it ran killed. No system does this for us: a Mac has
    no such limit, and a Linux at its limit can stall for good without ending anything."""
    groups = isolation.GROUPS.copy()
    rows = (isolation.processes(_said(*isolation.PS), groups) if groups else None) or ()
    size = sum(kib for *_, kib in rows) * 2**10
    # What a signal can end, by the name `os.kill` gives it: a group by its number below zero.
    held = Counter()
    for _, group, pid, kib in rows:
        if group not in groups:
            held[-group] += kib
        elif pid != group:
            held[pid] += kib
    if size <= SHARE * total or not held:
        return None
    ((largest, kib),) = held.most_common(1)
    with contextlib.suppress(ProcessLookupError):  # it ended by itself
        os.kill(largest, signal.SIGKILL)
    return (
        f"ended what an agent ran, process {abs(largest)}, which held {_gib(kib * 2**10)} GiB: "
        f"the agents here held {_gib(size)} of this computer's {_gib(total)} GiB, over half"
    )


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


__all__ = ["linux", "mac", "published", "sample", "sessions"]
