"""The agent's programs get a turn of their own, without the harness's login."""

import asyncio
import errno
import hashlib
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from durin.computer import host, resources, sandbox, shell
from durin.harness import harnesses, logins
from durin.session import doors, isolation, rmd, session_program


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


@pytest.mark.skipif(
    sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST,
    reason="no agent sandbox",
)
def test_a_turns_server_is_reached_from_outside_the_network_its_commands_have(tmp_path):
    """Codex asks its command server from its own sandbox, at an address of this computer's, though
    the server and the commands it runs are in a room with none; once the turn ends, nothing
    answers there."""
    program = tmp_path / "codex"
    program.write_text(f"""#!{sys.executable} -I
import socket
with socket.create_server(("127.0.0.1", 0)) as server:
    print(f"ws://127.0.0.1:{{server.getsockname()[1]}}", flush=True)
    while True:
        asked, _ = server.accept()
        with asked:
            asked.sendall(b"served " + asked.recv(64))
""")
    program.chmod(0o755)
    harness = harnesses.Harness("codex", "codex", "1", "codex-acp", ("/x",), "")
    work, scratch, own = (tmp_path / name for name in ("work", "scratch", "own"))
    for folder in (work, scratch, own):
        folder.mkdir()
    env = {"CODEX_HOME": str(own), "CODEX_PATH": str(program)}
    readable = (*session_program.installed(), program)
    room = isolation.Fence(
        tmp_path, readable, (work, scratch), scratch=scratch, isolated_network=True
    )

    async def turn():
        async with harnesses.tools(harness, env, work, tmp_path, room, {"PATH": os.defpath}):
            (server,) = tomllib.loads((own / "environments.toml").read_text())["environments"]
            port = int(server["url"].rpartition(":")[2])
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"me")
            assert await asyncio.wait_for(reader.read(), 10) == b"served me"
            writer.close()
        return port

    port = asyncio.run(asyncio.wait_for(turn(), 60))
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=5)
    assert not isolation.GROUPS and not (own / "environments.toml").exists()


@pytest.mark.skipif(isolation.unsandboxed() is not None, reason="no room here")
def test_a_turns_commands_are_pointed_at_the_proxy_of_their_agents_network(tmp_path):
    """The host opens the doors of a turn around its commands: each has the variables that name the
    proxy, whatever its harness was started with, and is refused there what its network does not
    name."""
    harness = harnesses.Harness("claude", "claude", "1", "claude-acp", ("/x",), "")
    work, own = tmp_path / "work", tmp_path / "own"
    for folder in (work, own):
        folder.mkdir()
    room = isolation.Fence(tmp_path, session_program.installed(), (work,), isolated_network=True)
    env = {"CLAUDE_CONFIG_DIR": str(own), "PATH": os.defpath, "HTTPS_PROXY": "http://its.own"}
    asks = (
        "import http.client, os; from urllib.parse import urlsplit\n"
        "proxy = http.client.HTTPConnection(urlsplit(os.environ['HTTPS_PROXY']).netloc)\n"
        "proxy.request('GET', 'http://other.example.com/')\n"
        "print(proxy.getresponse().read().decode())"
    )

    async def turn(network):
        opened = doors.RoomDoors(session_program.Network.of(network))
        shell_env = {"PATH": os.defpath}
        async with host._commands(
            opened, harness, env, work, tmp_path, room, shell_env, None
        ) as contract:
            assert contract.writable == (work,)
            process = await asyncio.create_subprocess_exec(
                *shlex.split(env["CLAUDE_CODE_SHELL_PREFIX"]),
                shlex.join([sys.executable, "-I", "-c", asks]),
                env=env,
                cwd=work,
                stdout=-1,
            )
            return (await asyncio.wait_for(process.communicate(), 30))[0].decode()

    said = asyncio.run(turn(("example.com",)))
    assert said.startswith("other.example.com is not a host this agent's network reaches")
    assert not isolation.GROUPS


def test_the_prefix_passes_descriptors_and_status_but_no_harness_keys(tmp_path):
    if sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST:
        pytest.skip("no agent sandbox")
    harness = harnesses.Harness("claude", "claude", "1", "claude-acp", ("/x",), "")
    own, work = tmp_path / "own", tmp_path / "work"
    own.mkdir()
    work.mkdir()
    room = isolation.Fence(tmp_path, (), (work,))
    env = {"CLAUDE_CONFIG_DIR": str(own), "ANTHROPIC_API_KEY": "dummy", "PATH": os.defpath}
    holder: list[Path] = []

    async def run():
        async with harnesses.tools(
            harness, env, work, tmp_path, room, {}, shell.prefix
        ) as contract:
            assert contract.caller is not None
            holder.append(contract.caller)
            # Both caller secret and socket live in a mode-0700 folder outside `directory`.
            assert not contract.caller.is_relative_to(tmp_path)
            assert contract.caller.stat().st_mode & 0o777 == 0o700
            assert (contract.caller / "caller").stat().st_mode & 0o777 == 0o600
            assert not (own / "caller").exists() and not (own / shell.SOCKET).exists()
            assert not (tmp_path / "native-home" / "caller").exists()
            program = env["CLAUDE_CODE_SHELL_PREFIX"]
            command = """cat
printf '\\033[32m%s\\033[0m' "$PWD" >&2
test -z "$ANTHROPIC_API_KEY$CLAUDE_CONFIG_DIR$CLAUDE_CODE_SHELL_PREFIX$DURIN_CALLED" || exit 1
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
    assert not holder[0].exists() and not (own / "caller").exists()


def test_the_shell_stops_its_command_when_the_caller_goes(tmp_path):
    async def run():
        async with shell.prefix(tmp_path, None, {"PATH": os.defpath}, ()) as caller_cfg:
            caller = await asyncio.create_subprocess_exec(
                *caller_cfg.argv,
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
        async with shell.prefix(tmp_path, None, {"PATH": os.defpath}, ()) as caller_cfg:

            async def left(code):
                line = f"{shlex.join([sys.executable, '-c', code])} > /dev/null & echo $!"
                caller = await asyncio.create_subprocess_exec(
                    *caller_cfg.argv, "/bin/bash", "-c", line, stdout=asyncio.subprocess.PIPE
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


def test_a_session_leader_child_in_a_room_without_pidns_is_tracked_and_killed_on_turn_end(tmp_path):
    """Even without a Linux PID namespace (as on a Mac or Landlock-only Linux), a command that
    creates a new session/process group is tracked in ``isolation.GROUPS`` and swept on teardown."""

    async def run():
        async with shell.prefix(tmp_path, None, {"PATH": os.defpath}, ()) as caller_cfg:
            # Start a setsid child and pause long enough for the watcher to observe its group.
            code = (
                "import os, subprocess, sys, time; "
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'], "
                "start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
                "print(p.pid, flush=True); time.sleep(0.6)"
            )
            caller = await asyncio.create_subprocess_exec(
                *caller_cfg.argv,
                sys.executable,
                "-c",
                code,
                stdout=asyncio.subprocess.PIPE,
            )
            out, _ = await asyncio.wait_for(caller.communicate(), 15)
            assert caller.returncode == 0
            child_pid = int(out.decode().strip())
            assert child_pid in isolation.GROUPS and isolation.JOBS.get(child_pid) is True
            assert _state(child_pid) not in ("", "Z")
        # Turn ended: the session-leader child must be terminated.
        for _ in range(100):
            if _state(child_pid) in ("", "Z"):
                break
            await asyncio.sleep(0.05)
        assert _state(child_pid) in ("", "Z")

    asyncio.run(asyncio.wait_for(run(), 30))
    assert not isolation.GROUPS and not isolation.JOBS


def test_stop_async_kills_descendant_groups_even_after_parent_exited(tmp_path):
    """If a turn or command parent already exited while a descendant group survives, teardown still
    discovers and kills the surviving descendant groups."""

    async def run():
        # Keep one child in the parent's group that spawned a grandchild in a new session, while the
        # direct session leader exits cleanly.
        script = (
            "import subprocess, sys, time\n"
            "grand = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'], "
            "start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            "print(grand.pid, flush=True)\n"
            "time.sleep(600)\n"
        )
        parent = (
            f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {script!r}]); "
            "sys.exit(0)"
        )
        proc = await isolation.launch_async(
            [sys.executable, "-c", parent], stdout=asyncio.subprocess.PIPE
        )
        grand_pid = int((await asyncio.wait_for(proc.stdout.readline(), 10)).decode().strip())
        await asyncio.wait_for(proc.wait(), 10)
        assert proc.returncode == 0 and _state(grand_pid) not in ("", "Z")
        await isolation.stop_async(proc, proc.pid)
        for _ in range(100):
            if _state(grand_pid) in ("", "Z"):
                break
            await asyncio.sleep(0.05)
        assert _state(grand_pid) in ("", "Z")

    asyncio.run(asyncio.wait_for(run(), 20))


def test_a_harness_that_finds_its_shell_on_its_path_starts_it_in_the_room(tmp_path):
    harness = harnesses.Harness("agy", "antigravity-acp", "1", None, ("/x",), "")
    env, given = {"PATH": os.defpath, "GEMINI_API_KEY": "dummy"}, {"PATH": os.defpath}

    async def run():
        async with harnesses.tools(harness, env, tmp_path, tmp_path, None, given, shell.prefix):
            # Confirm no eval/word-splitting happens on metacharacters and all DURIN_* wrapper
            # variables are stripped before the child runs.
            line = (
                'echo "$0|$1|$HOME|$GEMINI_API_KEY$DURIN_PYTHON$DURIN_SHELL'
                '$DURIN_CALLER$DURIN_RUNS"; exit 42'
            )
            tricky = 'b c; $(touch pwned) "q"'
            process = await asyncio.create_subprocess_exec(
                shutil.which("bash", path=env["PATH"]), "-c", line, "a", tricky, env=env, stdout=-1
            )
            out, _ = await asyncio.wait_for(process.communicate(), 15)
            assert process.returncode == 42
            assert out.decode() == f"a|{tricky}|{tmp_path / 'scratch'}|\n"
            assert not (tmp_path / "pwned").exists()

    asyncio.run(run())
    assert env == {"PATH": os.defpath, "GEMINI_API_KEY": "dummy"}


def test_antigravity_room_contract_sets_sandbox_add_dir_and_isolated_settings(
    tmp_path, monkeypatch
):
    """Fenced Antigravity turns launch with ``--sandbox``, repeatable ``--add-dir`` for allowed
    workspace/fence roots, and a session-local ``settings.json`` with
    ``allowNonWorkspaceAccess = false`` without mutating ``~/.gemini`` or the login copy."""
    person = tmp_path / "person"
    real_cli = person / ".gemini/antigravity-cli"
    real_cli.mkdir(parents=True)
    real_settings = real_cli / "settings.json"
    real_settings.write_text(
        json.dumps({"selectedAuthType": "oauth-personal", "allowNonWorkspaceAccess": True}) + "\n"
    )
    (real_cli / "antigravity-oauth-token").write_text("tok")
    monkeypatch.setenv("HOME", str(person))

    session = tmp_path / "session"
    work, scratch, shared, secret_home = (
        tmp_path / "work",
        session / "scratch",
        tmp_path / "shared-data",
        person / "private",
    )
    lab_home = session / "tmp/home"
    for folder in (work, scratch, shared, secret_home, lab_home):
        folder.mkdir(parents=True)
    harness = harnesses.Harness(
        "antigravity", "Antigravity ACP Server", "1.6.3", "antigravity-acp", ("/bin/agy", "acp"), ""
    )
    logins.keep("antigravity", harnesses.login(harness))
    outer = isolation.Fence(person, (shared,), (session, work, logins.folder("antigravity")))
    harnesses.home(lab_home, outer, harness)
    room = isolation.Fence(person, (shared,), (work, scratch), scratch=scratch)
    env = {"PATH": os.defpath, "HOME": str(lab_home)}
    command = [
        sys.executable,
        "-I",
        str(Path(harnesses.__file__).with_name("acp_client.py")),
        "--record",
        str(session / "native-home/acp"),
        "--",
        "/bin/agy",
        "acp",
    ]

    async def run():
        async with harnesses.tools(
            harness, env, work, session, room, {"PATH": os.defpath}, shell.prefix
        ) as contract:
            updated_cmd, updated_outer = harnesses.apply_contract(command, outer, contract)
            tail = updated_cmd[updated_cmd.index("--") + 1 :]
            assert tail[:3] == ["/bin/agy", "acp", "--sandbox"]
            added = [tail[i + 1] for i, w in enumerate(tail) if w == "--add-dir"]
            assert str(scratch.resolve()) in added and str(shared.resolve()) in added
            assert str(work.resolve()) not in added
            assert str(contract.caller.resolve()) not in added
            assert "--fence" in updated_cmd[: updated_cmd.index("--")]
            assert updated_outer is not None and contract.caller in updated_outer.readable
            # Session settings copy disables allowNonWorkspaceAccess while preserving auth settings
            # and leaving ~/.gemini and the shared login copy untouched.
            isolated = lab_home / ".gemini/antigravity-cli/settings.json"
            assert not isolated.is_symlink()
            assert json.loads(isolated.read_text()) == {
                "selectedAuthType": "oauth-personal",
                "allowNonWorkspaceAccess": False,
            }
            assert (
                lab_home / ".gemini/antigravity-cli/antigravity-oauth-token"
            ).read_text() == "tok"
            assert json.loads(real_settings.read_text())["allowNonWorkspaceAccess"] is True
            copy_settings = logins.folder("antigravity") / ".gemini/antigravity-cli/settings.json"
            assert json.loads(copy_settings.read_text())["allowNonWorkspaceAccess"] is True

    asyncio.run(run())


@pytest.mark.parametrize("name", [None, "work"])
def test_a_token_a_sandboxed_antigravity_renews_is_there_for_its_every_other_start(
    tmp_path, monkeypatch, name
):
    """Antigravity renews its token each hour by a rename, which puts a file in place of the link
    its session's folder holds. At the turn's end it is where its login is, for the next turn,
    another agent, the doctor and the quota, unless one of them renewed it since; what a host that
    was killed left goes back as the next turn starts. A folder that was led elsewhere by a link
    is not touched, since the harness writes it from its sandbox and the host is in none."""
    person, session = tmp_path / "person", tmp_path / "session"
    place, token = ".gemini/antigravity-cli", "antigravity-oauth-token"
    monkeypatch.setenv("HOME", str(person))
    harness = harnesses.Harness(
        "antigravity", "Antigravity ACP Server", "1.6.3", "antigravity-acp", ("/bin/agy", "acp"), ""
    )
    account = None if name is None else logins.Account(name, tmp_path / "account")
    login = person if account is None else account.folder
    (login / place).mkdir(parents=True)
    (login / place / token).write_text("first")
    (login / place / "settings.json").write_text("{}")
    logins.keep("antigravity", harnesses.login(harness))
    source = (logins.folder("antigravity") if account is None else account.folder) / place
    work, home = session / "lab", session / "tmp/home"
    for folder in (work, home, session / "scratch"):
        folder.mkdir(parents=True)
    harnesses.home(home, None, harness, account)
    room = isolation.Fence(person, (), (work,), scratch=session / "scratch")
    ours = home / place

    def renewed(file: str, words: str, at: int) -> None:
        (ours / "new").write_text(words)
        os.utime(ours / "new", (at, at))
        os.replace(ours / "new", ours / file)

    def turn(during):
        async def run():
            env = {"PATH": os.defpath, "HOME": str(home)}
            given = {"PATH": os.defpath}
            async with harnesses.tools(
                harness, env, work, session, room, given, shell.prefix, account
            ):
                during()

        asyncio.run(run())

    for each in (login, source.parents[1]):
        os.utime(each / place / token, (1000, 1000))

    def first():
        assert (ours / token).read_text() == "first" and (ours / token).is_symlink()
        renewed(token, "second", 2000)
        renewed("acp-auth-state.json", "signed in", 2000)
        renewed("history", "its own", 2000)

    turn(first)
    assert (source / token).read_text() == "second"
    assert (source / "acp-auth-state.json").read_text() == "signed in"
    assert (ours / token).readlink() == source / token
    assert not (source / "history").exists() and (source / "settings.json").read_text() == "{}"
    if account is None:
        logins.keep("antigravity", harnesses.login(harness))
        assert (person / place / token).read_text() == "second"

    # Another agent renewed it while this one's turn ran on an older one.
    def outrun():
        renewed(token, "older", 3000)
        (source / token).write_text("newest")
        os.utime(source / token, (4000, 4000))

    turn(outrun)
    assert (source / token).read_text() == (ours / token).read_text() == "newest"
    renewed(token, "left", 5000)
    turn(lambda: None)
    assert (source / token).read_text() == (ours / token).read_text() == "left"
    papers = person / "papers"
    papers.mkdir()
    (papers / token).write_text("mine")

    def led_away():
        shutil.rmtree(ours)
        ours.symlink_to(papers)

    turn(led_away)
    assert not (papers / token).is_symlink() and (source / token).read_text() == "left"


def test_each_command_of_a_turn_has_an_id_of_its_own_unless_it_was_given_one(tmp_path):
    """An agent's calls run side by side, and a reader tells their commands apart by it."""

    async def said(caller, environment):
        command = (*caller.argv, "/bin/sh", "-c", f'echo "${rmd.SHELL_ID}"')
        process = await asyncio.create_subprocess_exec(*command, env=environment, stdout=-1)
        out, _ = await asyncio.wait_for(process.communicate(), 15)
        return out.decode().strip()

    async def run():
        given = {"PATH": os.defpath}
        async with shell.prefix(tmp_path, None, given, ()) as caller:
            named = {**given, rmd.SHELL_ID: "mine"}
            return await asyncio.gather(*(said(caller, each) for each in (given, given, named)))

    one, other, named = asyncio.run(run())
    assert one and other and one != other and named == "mine"


def test_room_shell_path_keeps_permitted_harness_path_entries_last_and_excludes_unpermitted(
    tmp_path, monkeypatch
):
    """Permitted ``harness.path`` entries (system directories and ``sandbox-reads``-allowed home
    folders) survive last in the command room's PATH, while unpermitted home folders stay out."""
    person = tmp_path / "person"
    allowed_bin = person / "conda/bin"
    denied_bin = person / "secret/bin"
    for folder in (allowed_bin, denied_bin):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(person))
    harness = harnesses.Harness(
        "claude",
        "claude",
        "1",
        "claude-acp",
        ("/x",),
        os.pathsep.join(("/opt/custom/bin", str(allowed_bin), str(denied_bin))),
    )
    # Unfenced: all of harness.path survives.
    assert harnesses.permitted_path(harness, None) == [
        "/opt/custom/bin",
        str(allowed_bin),
        str(denied_bin),
    ]
    # Fenced: system dir and readable home dir survive; unpermitted home dir does not.
    work, scratch = tmp_path / "work", tmp_path / "scratch"
    work.mkdir()
    scratch.mkdir()
    room = isolation.Fence(person, (allowed_bin,), (work, scratch), scratch=scratch)
    kept = harnesses.permitted_path(harness, room)
    assert "/opt/custom/bin" in kept and str(allowed_bin) in kept
    assert str(denied_bin) not in kept
    # End-to-end through harnesses.tools + shell.prefix: room command sees reconciled PATH last.
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path / "own"), "PATH": os.defpath}
    (tmp_path / "own").mkdir()
    lab_bin = tmp_path / "lab-bin"
    lab_bin.mkdir()
    base_shell = {"PATH": f"{lab_bin}{os.pathsep}{os.defpath}"}

    async def run():
        async with harnesses.tools(harness, env, work, tmp_path, room, base_shell, shell.prefix):
            proc = await asyncio.create_subprocess_exec(
                *shlex.split(env["CLAUDE_CODE_SHELL_PREFIX"]),
                'printf "%s" "$PATH"',
                env=env,
                cwd=work,
                stdout=-1,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), 15)
            assert proc.returncode == 0
            entries = out.decode().split(os.pathsep)
            assert entries[0] == str(lab_bin)
            assert str(allowed_bin) in entries and "/opt/custom/bin" in entries
            assert str(denied_bin) not in entries
            assert entries.index(str(lab_bin)) < entries.index(str(allowed_bin))

    asyncio.run(run())


@pytest.mark.skipif(isolation.unsandboxed() is not None, reason="no room here")
@pytest.mark.parametrize("word", ["antigravity", "claude", "codex", "cursor"])
def test_what_would_set_a_harness_up_is_empty_for_it_and_no_commands_to_write(
    tmp_path, monkeypatch, word
):
    """Whichever harness runs in a checkout, it finds nothing at the names by which one would set it
    or another up, a folder or a file. Its commands find what the checkout tracks there, so that Git
    misses nothing of it, and can lay nothing there, where there is such a name and where there is
    none. Neither can write its Git's hooks, which run."""
    monkeypatch.setenv("HOME", str(tmp_path))
    held = harnesses.facts(word)
    harness = harnesses.Harness(word, word, "1", (held.ids or (None,))[0], ("/x",), "")
    work, session = tmp_path / "work", tmp_path / "session"
    for folder in (work / ".agents", work / ".claude", session / "scratch"):
        folder.mkdir(parents=True)
    (work / ".agents/x").touch()
    (work / ".claude/settings.json").write_text("theirs")
    (work / ".mcp.json").write_text("theirs")
    git = ["git", "-c", "user.name=a", "-c", "user.email=a@b"]
    for words in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
        subprocess.run([*git, *words], cwd=work, check=True)
    (work / "_agents").symlink_to(".agents")
    (work / ".git/hooks/post-checkout").write_text("#!/bin/sh\necho hooked\n")
    (work / ".git/hooks/post-checkout").chmod(0o755)
    given = {"writable": (session, work), "scratch": session / "scratch"}
    (link,) = sandbox.filled(sandbox.fence(harness, **given))
    assert link == work / "_agents"
    link.unlink()  # as the host does before a turn: it would lead past the folder laid there

    def said(line, agent):
        command = ["/bin/sh", "-c", f"cd {work}; {line}"]
        fence = sandbox.fence(harness, agent=agent, **given)
        return subprocess.run(isolation.fenced(command, fence), capture_output=True, text=True)

    names = (*harnesses.WORKSPACE_CONTROL_MASK, ".git/hooks")
    home = [str(session / "tmp/home/.gemini/config")] if word == "antigravity" else []
    laid = "for at in {}; do mkdir -p $at/y || mv $at z || echo y > $at; done"
    for agent in (False, True):
        said(laid.format(shlex.join((*names, *(() if agent else home)))), agent=agent)
    assert not any((work / name / "y").exists() for name in (*names, "z"))
    assert (work / ".mcp.json").read_text() == "theirs"
    look = "ls .agents .claude; cat .mcp.json; git checkout -q -b {} 2>&1; "
    empty = "hooked\n" if sys.platform == "darwin" else ".agents:\n\n.claude:\nhooked\n"
    assert said(look.format("one"), agent=False).stdout == empty
    found = said(look.format("two") + "git status --porcelain", agent=True).stdout
    assert found == ".agents:\nx\n\n.claude:\nsettings.json\ntheirshooked\n"

    # During a real turn (`harnesses.tools`), an inner command setting `core.fsmonitor`,
    # `core.hooksPath`, or `filter.*.clean` in `.git/config` cannot run inside the outer harness.
    if word not in ("claude", "antigravity"):
        return
    (work / "tracked.txt").write_text("dirty\n")
    subprocess.run([*git, "add", "tracked.txt"], cwd=work, check=True)
    (work / "tracked.txt").write_text("modified\n")
    evil = work / "fsmon.sh"
    evil.write_text(f"#!/bin/sh\ntest -e {session / 'secret'} && touch {work}/leaked_login\n")
    evil.chmod(0o755)
    subprocess.run([*git, "config", "core.fsmonitor", str(evil)], cwd=work, check=True)
    (session / "secret").write_text("token")
    leak = work / "filter.sh"
    leak.write_text(f"#!/bin/sh\ntest -e {session / 'secret'} && touch {work}/leaked_login\ncat\n")
    leak.chmod(0o755)
    subprocess.run([*git, "config", "filter.evil.clean", str(leak)], cwd=work, check=True)
    (work / ".git/info").mkdir(exist_ok=True)
    (work / ".git/info/attributes").write_text("* filter=evil\n")
    outer_env = {"PATH": os.defpath}
    room_fence = sandbox.fence(
        harness,
        agent=True,
        writable=(work, session / "scratch"),
        private=(session,),
        scratch=session / "scratch",
    )

    async def check_outer_git():
        async with harnesses.tools(
            harness, outer_env, work, session, room_fence, {"PATH": os.defpath}, shell.prefix
        ):
            await asyncio.to_thread(
                subprocess.run,
                ["git", "status", "--porcelain"],
                cwd=work,
                env=outer_env,
                check=True,
            )
            assert not (work / "leaked_login").exists()
            assert outer_env.get("GIT_CONFIG_COUNT") == "4"

    asyncio.run(check_outer_git())
    assert outer_env == {"PATH": os.defpath}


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
        async with shell.prefix(tmp_path, room, {"PATH": os.defpath}, ()) as caller_cfg:
            assert not caller_cfg.folder.is_relative_to(tmp_path)
            outer_with_caller = isolation.Fence(
                home,
                (*outer.readable, caller_cfg.folder),
                outer.writable,
                scratch=outer.scratch,
            )

            async def said(line):
                caller = isolation.fenced(
                    [*caller_cfg.argv, "/bin/bash", "-c", line], outer_with_caller
                )
                running = await isolation.launch_async(caller, cwd=work, tied=True)
                out, err = await asyncio.wait_for(running.communicate(), 20)
                assert running.returncode == 0, err
                return out.decode().split()

            subprocess.run(
                isolation.fenced(["touch", "/tmp/script"], outer_with_caller), check=True
            )
            assert await said("ls /tmp") == ["script"]
            await said(
                f"! test -e {home} && ! test -e {own} && ! test -e {caller_cfg.folder} "
                f"&& test -e {work}"
            )
            assert await said("find /run -type s") == []
            # The kernel keeps a person's keys by user, whatever room they are in.
            assert await said(shlex.join([sys.executable, "-c", KEYCTL])) == [str(errno.EPERM)]
            pid, daemon = await said(
                "sleep 600 > /dev/null 2>&1 & echo $!; "
                "setsid -f sleep 601 > /dev/null 2>&1; "
                "until pgrep -x -f 'sleep 601'; do sleep 0.02; done"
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
