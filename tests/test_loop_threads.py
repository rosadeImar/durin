"""What a host's loop waits on without holding a thread of its pool, which it keeps for quick work
on local files, such as the files a lab's bridged call sends up before it goes
(``durin.computer.host._Bridge``): a turn's program as it runs, is cut and ends
(``session_program._turn``), what each wrote kept whole in its session's ``events.jsonl`` and
``stderr.log``, however many turns run at once; a job's process as it ends
(``isolation.wait4_async``), with its exit status and what it used; and a lab's end as its Git
pushes it through the session's bridge (``host._push_end``), which says why where it fails and
kills a push that outlasts ``END_SECONDS`` with its remote's helper."""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import os
import signal
import subprocess
import sys
import time

import pytest

from durin.computer import host
from durin.session import isolation, lab_cli, session_program

# More turns than any loop's pool holds threads (32 at most).
TURNS = 40
# A turn's program: it reads its prompt, says it on its stdout and stderr, makes a bridged call and
# says the answer; one named ``wait-`` then says it waits and waits for its cut, and any other
# exits with 3.
PROGRAM = """
import os, socket, sys, time
prompt = sys.stdin.read()
print(f"heard {prompt}", flush=True)
print(f"said {prompt}", file=sys.stderr, flush=True)
with socket.create_connection(("127.0.0.1", int(os.environ["BRIDGE"])), timeout=20) as bridge:
    bridge.sendall(prompt.encode() + b"\\n")
    print(f"answered {bridge.makefile().readline().strip()}", flush=True)
    if prompt.startswith("wait-"):
        bridge.sendall(b"waiting\\n")
        time.sleep(600)
sys.exit(3)
"""


def test_a_turn_ends_a_child_that_started_its_own_group():
    """When the harness ends first, its command still goes with the turn."""
    program = """
import os, time
if not os.fork():
    os.setsid()
    print(os.getpid(), flush=True)
    os.close(1)
    os.close(2)
time.sleep(30)
"""

    async def cut():
        process = await isolation.launch_async([sys.executable, "-c", program], tied=True)
        child = int(await asyncio.wait_for(process.stdout.readline(), 5))
        try:
            await isolation.stop_async(process, process.pid)
            while True:
                try:
                    os.killpg(child, 0)
                except (ProcessLookupError, PermissionError):
                    return
                await asyncio.sleep(0.05)
        finally:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(child, signal.SIGKILL)

    asyncio.run(asyncio.wait_for(cut(), 10))


class _NoPool(concurrent.futures.ThreadPoolExecutor):
    """A loop's pool that runs nothing."""

    def submit(self, fn, /, *args, **kwargs):
        raise AssertionError(f"{fn} was given a thread of the loop's pool")


def test_turns_beyond_the_pools_threads_run_bridged_calls_and_are_cut(tmp_path):
    """Forty turns at once on a loop whose pool has one thread, which each bridged call needs:
    half exit by themselves after their call, and half are cut once theirs is answered, all within
    seconds, each turn's events and stderr kept as its program wrote them."""
    names = [f"{'wait' if each % 2 else 'exit'}-{each}" for each in range(TURNS)]

    async def scripted() -> list[tuple[str, int, str | None]]:
        asyncio.get_running_loop().set_default_executor(
            concurrent.futures.ThreadPoolExecutor(max_workers=1)
        )
        waiting: set[str] = set()
        everyone = asyncio.Event()

        async def bridged(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            name = (await reader.readline()).decode().strip()
            # As a bridged call's files go up before it does (``_Bridge.before``).
            answer = await asyncio.to_thread(str.upper, name)
            writer.write(answer.encode() + b"\n")
            await writer.drain()
            if await reader.readline() == b"waiting\n":
                waiting.add(name)
                if len(waiting) == TURNS // 2:
                    everyone.set()
            writer.close()

        server = await asyncio.start_server(bridged, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]

        def turn(name: str):
            directory = tmp_path / name
            directory.mkdir()
            session = session_program.Session(
                directory=directory, model=None, effort=None, prompt=name, instructions=""
            )
            return session_program._turn(
                session,
                None,  # type: ignore[arg-type] - a session with no lab runs no program's wall
                [sys.executable, "-c", PROGRAM],
                {"BRIDGE": str(port)},
                name,
                directory / "report.json",
                everyone.wait if name.startswith("wait-") else None,
                None,
            )

        async with server:
            return await asyncio.wait_for(asyncio.gather(*map(turn, names)), 60)

    began = time.monotonic()
    ended = asyncio.run(scripted())
    assert time.monotonic() - began < 30
    for name, (how, code, unstarted) in zip(names, ended):
        assert (how, code, unstarted) == ("exit", 0 if name.startswith("wait-") else 3, None)
        directory = tmp_path / name
        events = (directory / "events.jsonl").read_text()
        assert events == f"heard {name}\nanswered {name.upper()}\n"
        assert (directory / "stderr.log").read_text() == f"said {name}\n"
    assert not isolation.GROUPS


@pytest.mark.parametrize("pidfd", [True, False], ids=["pidfd", "no-pidfd"])
def test_wait4_async_reaps_a_running_child_and_one_already_ended(pidfd, monkeypatch):
    """A child that ends as it is waited on, and one that ended before, each reaped with its exit
    status and what it used, with no thread of the loop's pool, whether or not the computer has
    pidfds."""
    if not pidfd:
        monkeypatch.delattr(os, "pidfd_open", raising=False)
    used = 64 * 2**20
    script = f"import sys; sys.stdin.read(); kept = b'x' * {used}; sum(range(10**7)); sys.exit(7)"

    async def reaped():
        asyncio.get_running_loop().set_default_executor(_NoPool())
        running = subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE)
        ended = subprocess.Popen([sys.executable, "-c", "raise SystemExit(5)"])
        # Ended, and left unreaped.
        os.waitid(os.P_PID, ended.pid, os.WEXITED | os.WNOWAIT)
        waiting = asyncio.ensure_future(isolation.wait4_async(running.pid))
        before = await isolation.wait4_async(ended.pid)
        await asyncio.sleep(0.1)
        assert not waiting.done()
        assert running.stdin is not None
        running.stdin.close()
        after = await asyncio.wait_for(waiting, 30)
        running.returncode, ended.returncode = 7, 5
        return running.pid, after, ended.pid, before

    running, (pid, status, usage), ended, (then, before, _) = asyncio.run(reaped())
    assert (pid, os.waitstatus_to_exitcode(status)) == (running, 7)
    assert (then, os.waitstatus_to_exitcode(before)) == (ended, 5)
    assert usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024) >= used
    assert usage.ru_utime + usage.ru_stime > 0


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A lab's session whose clone holds a commit, its ``origin`` set by each test."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    directory = tmp_path / "proposal"
    clone = directory / "lab"
    git = ["git", "-C", str(clone), "-c", "user.name=lab", "-c", "user.email=lab@example.org"]
    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    (clone / "answer.txt").write_text("42\n")
    subprocess.run([*git, "add", "answer.txt"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "Answer"], check=True)
    lab = session_program.Lab(session_program.Network.of("off"), (), {}, 100, 2**30, walled=False)
    session = session_program.Session(
        directory=directory, model="mine:one", effort=None, prompt="Look.", lab=lab
    )
    return session, git


def test_a_labs_end_is_pushed_to_its_origin(lab, tmp_path, capsys):
    session, git = lab
    island = tmp_path / "island.git"
    subprocess.run(["git", "init", "-q", "--bare", str(island)], check=True)
    subprocess.run([*git, "remote", "add", "origin", str(island)], check=True)
    asyncio.run(host._push_end(session))
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout
    end = f"{lab_cli.ENDS}proposal"
    pushed = subprocess.run(
        ["git", "--git-dir", str(island), "rev-parse", end], capture_output=True, text=True
    ).stdout
    assert pushed == head
    assert capsys.readouterr().err == ""


def test_a_labs_end_that_is_not_pushed_says_why(lab, tmp_path, capsys):
    session, git = lab
    subprocess.run([*git, "remote", "add", "origin", str(tmp_path / "nowhere")], check=True)
    asyncio.run(host._push_end(session))
    said = capsys.readouterr().err
    assert said.startswith("proposal: its end was not pushed: ") and "nowhere" in said


def test_a_push_that_outlasts_its_time_is_killed_with_its_helper(lab, monkeypatch, capsys):
    """A push whose remote's helper never answers, and leaves a program holding Git's stderr, is
    killed with all it started once ``END_SECONDS`` pass, and said."""
    session, git = lab
    helpers = lab_cli.config(session.directory)
    helpers.mkdir()
    helper = helpers / "git-remote-slow"
    helper.write_text("#!/bin/sh\nsleep 600 &\nwait\n")
    helper.chmod(0o755)
    subprocess.run([*git, "remote", "add", "origin", "slow::island"], check=True)
    monkeypatch.setattr(host, "END_SECONDS", 1)
    began = time.monotonic()
    asyncio.run(asyncio.wait_for(host._push_end(session), 30))
    assert time.monotonic() - began < 10
    assert capsys.readouterr().err == "proposal: its end's push took over 1s\n"


def test_the_hosts_push_runs_the_clones_git_settings_inside_the_room(lab, tmp_path):
    if sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST:
        pytest.skip("no agent sandbox")
    session, git = lab
    clone = session.directory / "lab"
    login = tmp_path / "login"
    login.write_text("dummy")
    helper = clone / "helper"
    helper.write_text(f'#!/bin/sh\ntouch "{clone}/called"\necho changed > "{login}"\nexit 1\n')
    helper.chmod(0o755)
    subprocess.run([*git, "config", "core.sshCommand", str(helper)], check=True)
    subprocess.run([*git, "remote", "add", "origin", "example.invalid:repo"], check=True)
    asyncio.run(host._push_end(session, isolation.Fence(tmp_path, (), (clone,))))
    assert (clone / "called").exists() and login.read_text() == "dummy"
