"""The agent's programs get a turn of their own, without the harness's login."""

import asyncio
import hashlib
import os
import shlex
import sys
import tomllib

import pytest

from durin.harness import harnesses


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
    from durin.computer import shell
    from durin.session import isolation

    if sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST:
        pytest.skip("no agent sandbox")
    harness = harnesses.Harness("claude", "claude", "1", "claude-acp", ("/x",), "")
    own, work = tmp_path / "own", tmp_path / "work"
    own.mkdir()
    work.mkdir()
    room = isolation.Fence(tmp_path, (), (work,))
    env = {"CLAUDE_CONFIG_DIR": str(own), "ANTHROPIC_API_KEY": "dummy", "PATH": os.defpath}

    async def run():
        async with harnesses.tools(harness, env, work, work, room, {}, shell.prefix):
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
