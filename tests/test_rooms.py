"""The agent's programs get a turn of their own, without the harness's login."""

import asyncio
import hashlib
import os
import tomllib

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
