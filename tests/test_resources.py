"""What a person's computer says of its memory (``durin.computer.resources``), kept in
``.serving.json`` for ``durin status``: each system's own words read into the same four numbers,
and none raised for one it does not say; and what a session holds counted whole, its agent's
commands with it."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from durin.computer import cli, doctor, host, resources, service, setups
from durin.session import isolation

NOTHING = dict.fromkeys(("ram_total_gib", "ram_available_gib", "swap_used_gib", "pressure"))
MEMINFO = """MemTotal:       16777216 kB
MemFree:          524288 kB
MemAvailable:    {available} kB
SwapTotal:       2097152 kB
SwapFree:        1572864 kB
HugePages_Total:       0
"""
SYSCTL = """hw.memsize: 17179869184
vm.swapusage: total = 2048.00M  used = 1013.25M  free = 1034.75M  (encrypted)
kern.memorystatus_vm_pressure_level: {level}
"""
VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               65536.
Pages active:                            393216.
Pages inactive:                          196608.
Pages speculative:                        32768.
Pages wired down:                        131072.
"Translation faults":                1234567890.
"""


@pytest.mark.parametrize(
    ("available", "left", "pressure"),
    [(8388608, 8.0, "normal"), (1258291, 1.2, "warn"), (419430, 0.4, "critical")],
)
def test_a_linux_says_its_memory_and_how_little_is_left(available, left, pressure):
    assert resources.linux(MEMINFO.format(available=available)) == {
        "ram_total_gib": 16.0,
        "ram_available_gib": left,
        "swap_used_gib": 0.5,
        "pressure": pressure,
    }


@pytest.mark.parametrize(("level", "pressure"), [(1, "normal"), (2, "warn"), (4, "critical")])
def test_a_mac_says_its_memory_in_the_same_words(level, pressure):
    """Its pages are of the size it says, 16 KiB on Apple silicon, and its pressure its own."""
    assert resources.mac(SYSCTL.format(level=level), VM_STAT) == {
        "ram_total_gib": 16.0,
        "ram_available_gib": 4.5,
        "swap_used_gib": 0.99,
        "pressure": pressure,
    }


def test_what_a_system_does_not_say_is_none_and_the_rest_stands():
    """A host never ends for a reading: a kernel that says no `MemAvailable`, a level no one knows,
    a command that is not there."""
    assert resources.linux("") == resources.mac("", "") == NOTHING
    assert resources.linux("MemTotal: 16777216 kB\n") == {**NOTHING, "ram_total_gib": 16.0}
    said = resources.mac(SYSCTL.format(level=3), "vm_stat: no pages today")
    assert said == {**NOTHING, "ram_total_gib": 16.0, "swap_used_gib": 0.99}
    assert resources._said("no-such-program") == ""
    assert resources.sessions("", {10: ("run", "ada")}) is None


def test_a_computers_word_counts_its_graphics_cards_and_nothing_else_of_their_driver(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(resources, "DEVICES", tmp_path)
    monkeypatch.setattr(setups, "gpus", resources.gpus.__wrapped__)
    assert setups.word([], False)["size"]["gpus"] == 0
    for name in ("nvidia0", "nvidia1", "nvidia10", "nvidiactl", "nvidia-uvm", "null"):
        (tmp_path / name).touch()
    size = setups.word([], False)["size"]
    assert size["gpus"] == 3 and size["cores"] > 0 and size["memory_bytes"] > 0


def test_a_session_holds_what_its_turn_and_its_jobs_started_in_any_group():
    """Claude Code runs each command in a group of its own, so a build its agent starts, which is
    what fills a computer, is found by who started it and not by its group. Ada has a turn (10) and
    a job (40); Bo, of another run, a turn (50); the rest is the person's."""
    ps = """
        1     0     1   8192
       10     1    10  10240
       11    10    10 262144
       12    11    12   4096
       13    12    12 786432
       40     1    40 524288
       50     1    50 131072
       60     1    60 999999
       61    60    60 999999
    """
    groups = {10: ("one", "ada"), 40: ("one", "ada"), 50: ("two", "bo"), 70: ("two", "gone")}
    assert resources.sessions(ps, groups) == {"one": {"ada": 1.51}, "two": {"bo": 0.12}}


MIB = 2**20


@pytest.fixture
def agent(monkeypatch):
    """A turn whose harness holds 150 MiB and started two commands, of 100 and 120 MiB, each in a
    group of its own: it says how each of them ends."""
    holds = "import time; held = b'x' * ({} * 2**20); print('full', flush=True); time.sleep(60)"
    turn = f"""if True:
        import subprocess, sys
        held = b"x" * (150 * 2**20)
        start = lambda code: subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
        small, large = start({holds.format(100)!r}), start({holds.format(120)!r})
        print(large.wait(), small.poll(), flush=True)
        sys.stdin.read()
    """
    with subprocess.Popen(
        [sys.executable, "-c", turn],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as process:
        assert process.stdin is not None and process.stdout is not None
        monkeypatch.setattr(isolation, "GROUPS", {process.pid: None})
        assert [process.stdout.readline() for _ in range(2)] == ["full\n"] * 2
        held = isolation.groups(process.pid)
        yield process
        for group in held:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(group, signal.SIGKILL)


def test_the_largest_command_ends_once_the_agents_hold_over_half_the_memory(agent):
    """A script that filled a computer's memory stalled it, and every agent there, for as long as
    it ran. It is ended, and its agent, though it holds more, goes on and sees it killed."""
    assert resources.keep(2**40) is None
    assert "over half" in str(resources.keep(600 * MIB))
    assert agent.stdout.readline() == f"-{signal.SIGKILL:d} None\n"
    assert resources.keep(600 * MIB) is None and agent.poll() is None


def test_a_job_over_half_the_memory_ends_whole(agent, monkeypatch):
    """What `work` runs is one command, with all it started in groups of their own: a worker left
    behind would hold its memory where no one looks any more."""
    monkeypatch.setattr(isolation, "JOBS", {agent.pid: False})
    assert resources.keep(600 * MIB) is None, "a grade is no agent's"
    monkeypatch.setattr(isolation, "JOBS", {agent.pid: True})
    started = isolation.groups(agent.pid) - {agent.pid}
    assert f"process {agent.pid}," in str(resources.keep(600 * MIB))
    assert agent.wait(10) == -signal.SIGKILL
    until = time.monotonic() + 10
    while (left := [group for group in started if _runs(group)]) and time.monotonic() < until:
        time.sleep(0.05)
    assert len(started) == 2 and left == []


def test_a_command_of_too_many_processes_ends_whole_and_its_agent_goes_on(monkeypatch):
    """A script that starts itself again without end leaves its computer's person no process to
    start, long before it fills the memory. It is ended with all it started, the turn that ran it
    and what else runs there going on; a grade is no agent's."""
    monkeypatch.setattr(resources, "MOST_PROCESSES", 5)
    sleeps = "import subprocess, sys, time; "
    sleeps += "[subprocess.Popen(['sleep', '60']) for _ in range({})]; "
    sleeps += "print('all', flush=True); time.sleep(60)"

    def started(count):
        words = [sys.executable, "-c", sleeps.format(count)]
        process = subprocess.Popen(words, stdout=subprocess.PIPE, text=True, start_new_session=True)
        assert process.stdout.readline() == "all\n"
        return process

    turn, small, bomb = started(8), started(4), started(5)
    try:
        groups = {each.pid: None for each in (turn, small, bomb)}
        monkeypatch.setattr(isolation, "GROUPS", groups)
        monkeypatch.setattr(isolation, "JOBS", {small.pid: True, bomb.pid: False})
        assert resources.keep(2**60) is None
        isolation.JOBS[bomb.pid] = True
        said = str(resources.keep(2**60))
        assert f"process {bomb.pid}, which was 6 processes" in said
        assert bomb.wait(10) == -signal.SIGKILL
        until = time.monotonic() + 10
        while _runs(bomb.pid) and time.monotonic() < until:
            time.sleep(0.05)
        assert not _runs(bomb.pid) and small.poll() is turn.poll() is None
        assert resources.keep(2**60) is None
    finally:
        for each in (turn, small, bomb):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(each.pid, signal.SIGKILL)
            each.communicate()


def _runs(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    return True


POOL = """if True:
    import os, time
    held = b"x" * (100 * 2**20)
    for _ in range(8):
        if os.fork() == 0:
            break
    else:
        print("full", flush=True)
    time.sleep(60)
"""
FREED = """if True:
    import mmap, time
    held = mmap.mmap(-1, 400 * 2**20, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
    held.write(b"x" * len(held))
    held.madvise(8)  # MADV_FREE, which not every Python names
    print("full", flush=True)
    time.sleep(60)
"""


@pytest.mark.skipif(sys.platform == "darwin", reason="these are Linux's counts")
@pytest.mark.parametrize("program", [POOL, FREED], ids=["shared", "freed"])
def test_only_what_a_program_really_holds_is_counted(monkeypatch, program):
    """Eight workers forked from a program that holds a large table hold it once, and memory a
    program gave back is Linux's to take: counted otherwise, a job would end for nothing."""
    with subprocess.Popen(
        [sys.executable, "-c", program], stdout=subprocess.PIPE, text=True, start_new_session=True
    ) as process:
        monkeypatch.setattr(isolation, "GROUPS", {process.pid: None})
        monkeypatch.setattr(isolation, "JOBS", {process.pid: True})
        assert process.stdout is not None and process.stdout.readline() == "full\n"
        kept = resources.keep(600 * MIB)
        os.killpg(process.pid, signal.SIGKILL)
    assert kept is None


def test_the_watch_goes_on_after_a_look_that_failed(monkeypatch, capsys):
    """A computer short of threads or memory is the one that needs it."""
    looks = []

    def keep(total):
        looks.append(total)
        if len(looks) < 3:
            raise RuntimeError("can't start new thread")
        return "ends what an agent ran"

    async def watch():
        watching = asyncio.ensure_future(host._sharing())
        while len(looks) < 4:
            await asyncio.sleep(0.01)
        watching.cancel()

    monkeypatch.setattr(resources, "keep", keep)
    monkeypatch.setattr(resources, "KEEP_SECONDS", 0.0)
    asyncio.run(asyncio.wait_for(watch(), 30))
    said = capsys.readouterr().err
    assert said.count("can't start new thread") == 1 and "ends what an agent ran" in said


def test_a_host_keeps_session_memory_local_and_sends_only_totals(tmp_path, monkeypatch):
    """The complete reading lands in `.serving.json`, only totals in the relay’s word."""
    read = {**NOTHING, "ram_total_gib": 16.0, "sessions": {}}
    monkeypatch.setattr(resources, "sample", lambda root: read)
    monkeypatch.setattr(host, "LIST_SECONDS", 0.0)
    monkeypatch.setattr(host, "STANDING_SECONDS", 0.01)
    kept = tmp_path / "runs" / host.SERVING

    def listed(url, token):
        if kept.exists() and json.loads(kept.read_text())["resources"] == read:
            raise host.Unpaired("seen")
        return {"computer": {"name": "c"}, "login": "l", "runs": [], "ended": []}

    monkeypatch.setattr(host, "runs", listed)
    (tmp_path / "key").write_text("key\n")
    arguments = SimpleNamespace(
        relay="wss://relay.test", wire=1, root=kept.parent, token_file=tmp_path / "key"
    )
    with pytest.raises(host.Unpaired, match="seen"):
        asyncio.run(asyncio.wait_for(host._serving(arguments), 30))
    assert arguments.word["resources"] == {**NOTHING, "ram_total_gib": 16.0, "agents": 0}
    assert host.memory(kept) == read


def test_status_prints_memory_when_serving_has_written_it(tmp_path, monkeypatch, capsys):
    """`durin status` reads `.serving.json`'s `resources` in text and JSON, and omits it when
    absent."""
    read = {**NOTHING, "ram_total_gib": 16.0, "ram_available_gib": 5.2, "sessions": {}}
    monkeypatch.setattr(doctor, "check", lambda key, svc: doctor.Report())
    monkeypatch.setattr(service, "status", lambda: {"on": True, "active": True, "launched": True})
    monkeypatch.setattr(service, "served", lambda: tmp_path)

    assert cli.status(SimpleNamespace(json=True)) == 0
    assert "resources" not in json.loads(capsys.readouterr().out)

    (tmp_path / host.SERVING).write_text(json.dumps({"resources": read}))
    assert cli.status(SimpleNamespace(json=True)) == 0
    assert json.loads(capsys.readouterr().out)["resources"] == read

    assert cli.status(SimpleNamespace(json=False)) == 0
    assert f"resources: {json.dumps(read)}" in capsys.readouterr().out


def test_published_totals_move_by_two_gib_or_on_a_change_of_pressure_agents_or_wake():
    sample = {**resources.linux(MEMINFO.format(available=8388608)), "sessions": {"private": {}}}
    first = resources.published(sample, 1, None, None)
    assert "sessions" not in first and "woke" not in first
    for key in ("ram_available_gib", "swap_used_gib"):
        moved = {**sample, key: sample[key] + 1.9}
        assert resources.published(moved, 1, None, first) is first
        moved[key] += 0.1
        assert resources.published(moved, 1, None, first)[key] == moved[key]
    assert resources.published({**sample, "pressure": "warn"}, 1, None, first)["pressure"] == "warn"
    assert resources.published(sample, 2, None, first)["agents"] == 2
    assert host._wake((1, 1), (100, 71)) is None
    woke = host._wake((1, 1), (100, 70))
    assert resources.published(sample, 1, woke, first)["woke"] == {"at": 100, "slept_s": 30}
