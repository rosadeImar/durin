"""The agent's programs get a turn of their own, without the harness's login."""

import asyncio
import errno
import hashlib
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
import tomllib

import pytest

from durin.computer import resources, sandbox, shell
from durin.harness import harnesses
from durin.session import isolation, session_program


def test_each_turn_names_only_its_server_and_retires_its_token(tmp_path):
    program = tmp_path / "codex"
    program.write_text("""#!/bin/sh
test -z "$LLM_API_KEY" || exit 1
echo "$@" > args
echo ws://127.0.0.1:1234
exec sleep 30
""")
    program.chmod(0o755)
    harness = harnesses.Harness("codex", "codex", "1", "codex-acp", ("/x",), "")
    env = {"CODEX_HOME": str(tmp_path), "CODEX_PATH": str(program)}
    path = tmp_path / "environments.toml"

    async def turn():
        shell = {"PATH": os.defpath, "LLM_API_KEY": "dummy"}
        async with harnesses.tools(harness, env, tmp_path, tmp_path, None, shell):
            document = tomllib.loads(path.read_text())
            (server,) = document["environments"]
            assert document["include_local"] is False and document["default"] == server["id"]
            assert server["url"] == "ws://127.0.0.1:1234"
            token = server["auth_bearer_token"]
            assert hashlib.sha256(token.encode()).hexdigest() in (tmp_path / "args").read_text()
        assert not path.exists()
        return token

    assert asyncio.run(turn()) != asyncio.run(turn())


def test_the_prefix_passes_descriptors_and_status_but_no_harness_keys(tmp_path):
    if sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST:
        pytest.skip("no agent sandbox")
    harness = harnesses.Harness("claude", "claude", "1", "claude-acp", ("/x",), "")
    own, work = tmp_path / "own", tmp_path / "work"
    own.mkdir()
    work.mkdir()
    room = isolation.Fence(tmp_path, (), (work,))
    env = {"CLAUDE_CONFIG_DIR": str(own), "ANTHROPIC_API_KEY": "dummy", "PATH": os.defpath}

    async def run():
        async with harnesses.tools(harness, env, work, tmp_path, room, {}, shell.prefix):
            program = env["CLAUDE_CODE_SHELL_PREFIX"]
            command = """cat
printf '\\033[32m%s\\033[0m' "$PWD" >&2
test -z "$ANTHROPIC_API_KEY$CLAUDE_CONFIG_DIR$CLAUDE_CODE_SHELL_PREFIX" || exit 1
if test -f /proc/self/environ; then
    grep -zaq '^ANTHROPIC_API_KEY=' /proc/self/environ && exit 2
fi
exit 42"""
            proc = await asyncio.create_subprocess_exec(
                *shlex.split(program), command, env=env, cwd=work, stdin=-1, stdout=-1, stderr=-1
            )
            data = b"test" * 100000
            out, err = await asyncio.wait_for(proc.communicate(data), 15)
            assert proc.returncode == 42, err
            assert out == data and err == f"\033[32m{work.resolve()}\033[0m".encode()
            # It is told when its call began, by which a verb knows whether it is waited for.
            before = time.time()
            proc = await asyncio.create_subprocess_exec(
                *shlex.split(program), "echo $DURIN_CALLED", env=env, cwd=work, stdout=-1
            )
            called, _ = await asyncio.wait_for(proc.communicate(), 15)
            assert before <= float(called) <= time.time()

    asyncio.run(run())
    assert not (own / "caller").exists()


def test_the_shell_stops_its_command_when_the_caller_goes(tmp_path):
    async def run():
        async with shell.prefix(tmp_path, tmp_path, None, {"PATH": os.defpath}, ()) as prefix:
            caller = await asyncio.create_subprocess_exec(
                *shlex.split(prefix),
                "/bin/bash",
                "-c",
                "echo $$; exec sleep 600",
                stdout=asyncio.subprocess.PIPE,
            )
            pid = int(await asyncio.wait_for(caller.stdout.readline(), 10))
            caller.kill()
            await asyncio.wait_for(caller.wait(), 10)
            assert await asyncio.wait_for(caller.stdout.read(), 10) == b""
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)

    asyncio.run(run())


HOG = """import time
held = b"x" * (150 * 2**20)
time.sleep(600)
"""


@pytest.mark.parametrize("word", ["codex", "claude"])
def test_the_memory_limit_ends_a_command_in_the_room_and_leaves_what_runs_it(tmp_path, word):
    """The host starts Codex's server and Claude Code's shells itself, beside the turn that the
    limit knows: a script there would fill the computer unseen."""
    (tmp_path / "hog.py").write_text(HOG)
    hog = [sys.executable, str(tmp_path / "hog.py")]
    server = tmp_path / "server"
    server.write_text(f"""#!{sys.executable}
import subprocess, sys, time
print("ws://127.0.0.1:1234", flush=True)
code = subprocess.Popen({hog}, start_new_session=True).wait()
open("ended", "w").write(str(code))
time.sleep(600)
""")
    server.chmod(0o755)
    harness = harnesses.Harness(word, word, "1", f"{word}-acp", ("/x",), "")
    env = {
        "CODEX_HOME": str(tmp_path),
        "CLAUDE_CONFIG_DIR": str(tmp_path),
        "CODEX_PATH": str(server),
        "PATH": os.defpath,
    }

    async def ended():
        while resources.keep(200 * 2**20) is None:
            await asyncio.sleep(0.05)

    async def run():
        shell_env = {"PATH": os.defpath}
        async with harnesses.tools(harness, env, tmp_path, tmp_path, None, shell_env, shell.prefix):
            if word == "claude":
                program = shlex.split(env["CLAUDE_CODE_SHELL_PREFIX"])
                caller = await asyncio.create_subprocess_exec(*program, shlex.join(hog), env=env)
                await asyncio.wait_for(ended(), 30)
                assert await asyncio.wait_for(caller.wait(), 10) == 128 + signal.SIGKILL
                return
            await asyncio.wait_for(ended(), 30)
            while not (tmp_path / "ended").exists():
                await asyncio.sleep(0.01)
            (group,) = isolation.GROUPS
            os.killpg(group, 0)
        assert (tmp_path / "ended").read_text() == str(-signal.SIGKILL)

    asyncio.run(run())
    assert not isolation.GROUPS and not isolation.JOBS


def test_what_a_command_leaves_running_goes_on_until_the_turn_ends(tmp_path):
    """An agent starts a script with `&`, reads its log in its next command and may start one that
    takes too much memory: each goes on once its shell has returned, is counted, and ends with the
    turn at the latest."""

    async def run():
        async with shell.prefix(tmp_path, tmp_path, None, {"PATH": os.defpath}, ()) as prefix:

            async def left(code):
                line = f"{shlex.join([sys.executable, '-c', code])} > /dev/null & echo $!"
                caller = await asyncio.create_subprocess_exec(
                    *shlex.split(prefix), "/bin/bash", "-c", line, stdout=asyncio.subprocess.PIPE
                )
                said, _ = await asyncio.wait_for(caller.communicate(), 10)
                assert caller.returncode == 0
                return int(said)

            async def ends(pid):
                while _state(pid) not in ("", "Z"):
                    await asyncio.sleep(0.05)

            waits, hog = await left("import time; time.sleep(600)"), await left(HOG)
            while resources.keep(200 * 2**20) is None:
                await asyncio.sleep(0.05)
            await asyncio.wait_for(ends(hog), 10)
            assert _state(waits) not in ("", "Z")
        await asyncio.wait_for(ends(waits), 10)

    asyncio.run(asyncio.wait_for(run(), 60))
    assert not isolation.GROUPS and not isolation.JOBS


def test_a_harness_that_finds_its_shell_on_its_path_starts_it_in_the_room(tmp_path):
    harness = harnesses.Harness("agy", "antigravity-acp", "1", None, ("/x",), "")
    env, given = {"PATH": os.defpath, "GEMINI_API_KEY": "dummy"}, {"PATH": os.defpath}

    async def run():
        async with harnesses.tools(harness, env, tmp_path, tmp_path, None, given, shell.prefix):
            line = 'echo "$0 $1 $HOME $GEMINI_API_KEY$DURIN_RUNS"; exit 42'
            process = await asyncio.create_subprocess_exec(
                shutil.which("bash", path=env["PATH"]), "-c", line, "a", "b c", env=env, stdout=-1
            )
            out, _ = await asyncio.wait_for(process.communicate(), 15)
            assert process.returncode == 42
            assert out.decode() == f"a b c {tmp_path / 'scratch'} \n"

    asyncio.run(run())
    assert env == {"PATH": os.defpath, "GEMINI_API_KEY": "dummy"}


@pytest.mark.skipif(isolation.unsandboxed() is not None, reason="no room here")
def test_a_folder_whose_files_a_harness_would_run_is_empty_for_it_and_no_commands_to_write(
    tmp_path, monkeypatch
):
    """Its commands find what the checkout tracks there, so that Git misses nothing of it, and can
    lay nothing there, where there is such a folder and where there is none."""
    monkeypatch.setenv("HOME", str(tmp_path))
    harness = harnesses.Harness("agy", "antigravity-acp", "1", None, ("/x",), "")
    work, session = tmp_path / "work", tmp_path / "session"
    for folder in (work / ".agents", session / "scratch"):
        folder.mkdir(parents=True)
    (work / ".agents/x").touch()
    git = ["git", "-c", "user.name=a", "-c", "user.email=a@b"]
    for words in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
        subprocess.run([*git, *words], cwd=work, check=True)
    (work / "_agents").symlink_to(".agents")
    given = {"writable": (session, work), "scratch": session / "scratch"}
    (link,) = sandbox.filled(sandbox.fence(harness, **given))
    assert link == work / "_agents"
    link.unlink()  # as the host does before a turn: it would lead past the folder laid there

    def said(line, agent):
        command = ["/bin/sh", "-c", f"cd {work}; {line}"]
        fence = sandbox.fence(harness, agent=agent, **given)
        return subprocess.run(isolation.fenced(command, fence), capture_output=True, text=True)

    home = session / "tmp/home/.gemini/config"
    laid = (
        "for at in .agents .agent _agents _agent {}; do mkdir -p $at/y || mv $at z; done; ls -A {}"
    )
    said(laid.format(home, home), agent=False)
    said(laid.format("", ""), agent=True)
    assert not any((work / name / "y").exists() for name in (".agents", ".agent", "_agent", "z"))
    assert "x" not in said("ls .agents", agent=False).stdout
    assert said("ls .agents; git status --porcelain", agent=True).stdout == "x\n"


KEYCTL = """import ctypes, os
system, calls = ctypes.CDLL(None, use_errno=True), {"x86_64": 250, "aarch64": 219}
system.syscall(calls[os.uname().machine], 0, -3, 0)
print(ctypes.get_errno())
"""


@pytest.mark.skipif(
    sys.platform != "linux" or isolation.unsandboxed() is not None, reason="no room here"
)
def test_a_turns_commands_share_a_room_that_holds_what_it_is_handed(tmp_path):
    """Of the computer there is only what the fence names: none of its person's home, processes or
    services. What a command leaves running, a daemon too, the next one finds, and it ends with the
    turn; a file its harness leaves in /tmp is in theirs."""
    home, work, scratch, own = (tmp_path / name for name in ("home", "work", "scratch", "own"))
    for folder in (home, work, scratch, own):
        folder.mkdir()
    (home / "mine").write_text("their person's")
    room = isolation.Fence(home, session_program.installed(), (work, scratch), scratch=scratch)
    outer = isolation.Fence(home, session_program.installed(), (own, work), scratch=scratch)

    async def run():
        async with shell.prefix(tmp_path, own, room, {"PATH": os.defpath}, ()) as prefix:

            async def said(line):
                caller = isolation.fenced([*shlex.split(prefix), "/bin/bash", "-c", line], outer)
                running = await isolation.launch_async(caller, cwd=work, tied=True)
                out, err = await asyncio.wait_for(running.communicate(), 20)
                assert running.returncode == 0, err
                return out.decode().split()

            subprocess.run(isolation.fenced(["touch", "/tmp/script"], outer), check=True)
            assert await said("ls /tmp") == ["script"]
            await said(f"! test -e {home} && ! test -e {own} && test -e {work}")
            assert await said("find /run -type s") == []
            # The kernel keeps a person's keys by user, whatever room they are in.
            assert await said(shlex.join([sys.executable, "-c", KEYCTL])) == [str(errno.EPERM)]
            pid, daemon = await said(
                "sleep 600 > /dev/null 2>&1 & echo $!; "
                "setsid -f sleep 601 > /dev/null 2>&1; pgrep -x -f 'sleep 601'"
            )
            assert await said("pgrep -x sleep") == [pid, daemon]
            assert set(await said("ps -A -o comm=")) == {"cat", "sleep", "ps"}
            await said(f"kill {pid}; sleep 0.2; ! kill -0 {pid} 2> /dev/null")
            # What is left is the room's first program and the daemon, counted still.
            ps = subprocess.check_output(isolation.PS, text=True)
            return [held for *_, held, _ in isolation.processes(ps, isolation.GROUPS)]

    held = asyncio.run(run())
    assert len(held) == 2 and all(_state(pid) in ("", "Z") for pid in held)
    assert not isolation.GROUPS


@pytest.mark.skipif(
    isolation.landlock() < isolation.LANDLOCK_LEAST, reason="this kernel takes no Landlock 2"
)
def test_a_linux_that_makes_no_room_still_keeps_a_command_to_its_fence(tmp_path):
    home = tmp_path / "home"
    (home / "work").mkdir(parents=True)
    (home / "mine").write_text("their person's")
    fence = isolation.Fence(home, (), (home / "work",))
    words = isolation.fenced(["/bin/sh", "-c", f"touch {home}/work/made; cat {home}/mine"], fence)
    program = (
        "import sys; from durin.session import isolation; isolation.BWRAP_PATH = '/none'; "
        "isolation._fence(sys.argv[1:])"
    )
    done = subprocess.run([sys.executable, "-c", program, *words[4:]], capture_output=True)
    assert done.returncode == 1 and b"Permission denied" in done.stderr, done
    assert (home / "work/made").exists()


def _state(pid):
    """A process's state, as `ps` says it, in one letter: nothing where it has gone."""
    said = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return said.stdout.strip()[:1]


def test_the_harness_can_renew_its_login_while_the_agent_cannot_truncate_it(tmp_path, monkeypatch):
    from durin.harness import logins

    if not isolation.can_grade():
        pytest.skip("the Mac sandbox or Landlock 3 protects truncation")
    monkeypatch.setenv("HOME", str(tmp_path))
    harness = harnesses.Harness("codex", "codex", "1", "codex-acp", ("/x",), "")
    login = logins.folder("codex") / "auth.json"
    login.parent.mkdir(parents=True)
    login.write_text("old")
    room = sandbox.fence(harness, agent=True)
    outer = sandbox.fence(harness)
    check = """import os, sys
print("started", flush=True)
input()
try:
    os.truncate(sys.argv[1], 0)
except OSError:
    sys.exit(0)
sys.exit(1)
"""
    cmd = [sys.executable, "-I", "-c", check, str(login)]
    with subprocess.Popen(isolation.fenced(cmd, room), stdin=-1, stdout=-1) as process:
        assert process.stdout.readline() == b"started\n"
        renew = ["/bin/sh", "-c", 'echo renewed > "$1.new" && mv "$1.new" "$1"', "sh", str(login)]
        subprocess.run(isolation.fenced(renew, outer), check=True)
        process.communicate(b"check\n", timeout=10)
        assert process.returncode == 0 and login.read_text() == "renewed\n"
