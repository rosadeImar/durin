"""The agent's programs get a turn of their own, without the harness's login."""

import asyncio
import hashlib
import os
import shlex
import signal
import subprocess
import sys
import tomllib

import pytest

from durin.computer import resources, shell
from durin.harness import harnesses
from durin.session import isolation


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

    asyncio.run(run())
    assert not (own / "caller").exists()


def test_the_shell_stops_its_command_when_the_caller_goes(tmp_path):
    async def run():
        async with shell.prefix(tmp_path, tmp_path, None, {"PATH": os.defpath}, ()) as prefix:
            caller = await asyncio.create_subprocess_exec(
                *shlex.split(prefix),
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
                    *shlex.split(prefix), line, stdout=asyncio.subprocess.PIPE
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


def _state(pid):
    """A process's state, as `ps` says it, in one letter: nothing where it has gone."""
    said = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return said.stdout.strip()[:1]


def test_the_harness_can_renew_its_login_while_the_agent_cannot_truncate_it(tmp_path, monkeypatch):
    from durin.computer import sandbox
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
except PermissionError:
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
