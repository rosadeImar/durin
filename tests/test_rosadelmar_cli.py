"""``rosadelmar``'s site client: a tool's arguments, ``connect`` adding it to an agent on a paired
computer, and ``mcp`` relaying an agent's messages to the site, each against a site at a local
address.

Moved from the website's ``cli/test_rosadelmar.py`` with ``cli/rosadelmar.py``
(``src/durin/cli.py``); its computer half went with the code it tested, whose verbs are
durin's now (``verification/tests/durin/test_durin_*``).
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from durin import cli as rosadelmar

COMMAND = Path(rosadelmar.__file__).resolve()


@pytest.fixture(autouse=True)
def tool_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


# The `computer` tool's schema as the site lists it.
COMPUTER_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["list", "pair", "revoke"]},
        "user_code": {"type": "string"},
        "id": {"type": "string"},
    },
    "required": ["action"],
}
# An older site advertised two required arguments. Their order comes from that site.
LEGACY_READ = {
    "name": "read",
    "description": "Read a view of a log.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "log": {"type": "string"},
            "view": {"type": "string", "enum": ["summary", "lines"]},
            "kind": {"type": "string"},
            "after": {"type": ["string", "integer"]},
            "fields": {"type": "array"},
        },
        "required": ["log", "view"],
    },
}
FEEDBACK = {
    "name": "feedback",
    "inputSchema": {"properties": {"text": {"type": "string"}}, "required": ["text"]},
}


class Arguments(unittest.TestCase):
    """An agent calls a tool as most commands are called, its required arguments bare and the
    rest as flags, and what it wrote as NAME=VALUE before still works."""

    def test_required_arguments_bare_in_order_and_the_rest_as_flags(self) -> None:
        self.assertEqual(
            rosadelmar.arguments(
                LEGACY_READ,
                ["runs", "lines", "--kind", "made", '--fields=["at"]', "--after", "r:12"],
            ),
            {"log": "runs", "view": "lines", "kind": "made", "fields": ["at"], "after": "r:12"},
        )
        self.assertEqual(
            rosadelmar.arguments(
                {"name": "computer", "inputSchema": COMPUTER_SCHEMA},
                ["pair", "--user-code", "AB-12"],
            ),
            {"action": "pair", "user_code": "AB-12"},
        )

    def test_name_value_pairs_still_work_and_a_bare_text_may_hold_one(self) -> None:
        self.assertEqual(
            rosadelmar.arguments(LEGACY_READ, ["log=runs", "view=summary"]),
            {"log": "runs", "view": "summary"},
        )
        self.assertEqual(
            rosadelmar.arguments(LEGACY_READ, ["view=summary", "runs"]),
            {"log": "runs", "view": "summary"},
        )
        self.assertEqual(rosadelmar.arguments(FEEDBACK, ["a=b is wrong"]), {"text": "a=b is wrong"})

    def test_one_bare_optional_argument_must_be_unambiguous(self) -> None:
        tool = {"name": "pick", "inputSchema": {"properties": {"count": {"type": "integer"}}}}
        self.assertEqual(rosadelmar.arguments(tool, ["2"]), {"count": 2})
        with self.assertRaises(rosadelmar.Refused):
            rosadelmar.arguments(tool, ["--count", "1", "2"])
        tool["inputSchema"]["properties"]["other"] = {}
        with self.assertRaises(rosadelmar.Refused):
            rosadelmar.arguments(tool, ["2"])

    def test_a_wait_is_a_yes_or_no_or_the_word_ended(self) -> None:
        tool = {
            "name": "read",
            "inputSchema": {"properties": {"wait": {"type": ["boolean", "string"]}}},
        }
        for word, given in (("ended", "ended"), ("true", True), ("false", False)):
            self.assertEqual(rosadelmar.arguments(tool, ["--wait", word]), {"wait": given})

    def test_what_a_tool_cannot_take_is_refused_saying_what_it_takes(self) -> None:
        with self.assertRaisesRegex(rosadelmar.Refused, "takes LOG VIEW bare"):
            rosadelmar.arguments(LEGACY_READ, ["runs", "summary", "extra"])
        with self.assertRaisesRegex(rosadelmar.Refused, "no argument 'kinds'"):
            rosadelmar.arguments(LEGACY_READ, ["runs", "lines", "--kinds", "made"])

    def test_a_tools_help_names_its_arguments(self) -> None:
        said = rosadelmar.usage(LEGACY_READ)
        self.assertTrue(
            said.startswith(
                "rosadelmar read LOG VIEW [--kind KIND] [--after AFTER] [--fields FIELDS] [--all]"
            ),
            said,
        )
        self.assertIn("view (required): summary|lines", said)


def test_tools_are_cached_per_site_until_expiry_or_a_new_or_explicit_listing(monkeypatch):
    guide = {
        "name": "guide",
        "description": "",
        "inputSchema": {"properties": {"name": {}, "section": {}}},
    }
    read = {
        "name": "read",
        "description": "",
        "inputSchema": {"properties": {"view": {}, "run": {}}, "required": ["view"]},
    }
    listed, calls = [], []
    now = 0
    monkeypatch.setattr(rosadelmar.time, "time", lambda: now)

    def mcp(method, params, name=None):
        if method == "tools/list":
            listed.append(now)
            return {"tools": [guide] if now < 10 else [guide, read]}
        calls.append((name, params["arguments"]))
        return {"content": []}

    monkeypatch.setattr(rosadelmar, "mcp", mcp)
    assert rosadelmar.main(["guide", "operate-run"]) == 0
    now = 10
    assert rosadelmar.main(["read", "summary"]) == 0
    now = 609
    assert rosadelmar.main(["read", "digest", "--run", "R"]) == 0
    assert calls == [
        ("guide", {"name": "operate-run"}),
        ("read", {"view": "summary"}),
        ("read", {"view": "digest", "run": "R"}),
    ]
    now = 610
    assert rosadelmar.main(["read", "summary"]) == 0
    now = 611
    assert rosadelmar.main(["tools"]) == 0
    now = 612
    monkeypatch.setattr(rosadelmar, "SITE", "https://other.example.org")
    assert rosadelmar.main(["read", "summary"]) == 0
    assert listed == [0, 10, 610, 611, 612]


RECORDER = r"""
import json, os, sys
from pathlib import Path
with Path(os.environ["RECORDED"]).open("a") as file:
    file.write(json.dumps([Path(sys.argv[0]).name, *sys.argv[1:]]) + "\n")
print("recorded")
"""


class AgentSite:
    """The site as `connect`, `mcp` and the clean-up of an old sign-in ask it: AuthKit's
    revocation endpoint, which answers 200 with no body as RFC 7009 has it, and /mcp, which takes
    the key `rdmc_good` alone, each recording what it was asked."""

    def __init__(self) -> None:
        self.calls = []
        self.read = {"name": "read", "inputSchema": {}}
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def answer(self, status: int, document=None) -> None:
                body = b"" if document is None else json.dumps(document).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.answer(404, {"error": "no such page"})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/mcp":
                    message = json.loads(body)
                    site.calls.append(
                        {
                            "headers": {key.lower(): value for key, value in self.headers.items()},
                            "message": message,
                        }
                    )
                    if self.headers.get("Authorization") != "Bearer rdmc_good":
                        return self.answer(401, {"error": "sign in"})
                    if "id" not in message:
                        return self.answer(202)
                    method = message["method"]
                    if method == "initialize":
                        result = {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "rosadelmar"},
                        }
                    elif method == "tools/list":
                        result = {"tools": [site.read]}
                    elif method == "tools/call" and message["params"]["name"] == "session":
                        who = {
                            "email": "ada@example.org",
                            "org": {"name": "Acme"},
                            "teams": [
                                {"id": "org_acme", "name": "Acme"},
                                {"id": "org_umbrella", "name": "Umbrella"},
                            ],
                        }
                        result = {"content": [{"type": "text", "text": json.dumps(who)}]}
                    elif method == "tools/call":
                        result = {"content": [{"type": "text", "text": "asked"}]}
                    else:
                        return self.answer(
                            200,
                            {
                                "jsonrpc": "2.0",
                                "id": message["id"],
                                "error": {"code": -32601, "message": f"no method {method}"},
                            },
                        )
                    return self.answer(
                        200, {"jsonrpc": "2.0", "id": message["id"], "result": result}
                    )
                self.answer(404, {"error": "no such route"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Connecting(unittest.TestCase):
    """`connect` as an agent runs it on a computer `login` paired: with a home of its own holding
    the computer's key, the site at a local address, and stand-ins of the agents' commands first on
    its PATH, or the real `codex` where it is installed."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        self.home, self.bin, self.recorded = (
            self.work / "home",
            self.work / "bin",
            self.work / "recorded.jsonl",
        )
        self.home.mkdir()
        self.bin.mkdir()
        self.site = AgentSite()
        self.addCleanup(self.site.close)
        self.key = self.home / ".config/durin/computer-key"
        self.key.parent.mkdir(parents=True)
        self.key.write_text("rdmc_good\n")
        # How an agent starts it from a checkout, which is no release: this interpreter on the
        # module, which follows the checkout as a release's launcher follows `current`.
        self.server = ["-I", "-m", "durin.cli", "mcp"]

    def stand_in(self, *names: str) -> None:
        for name in names:
            program = self.bin / name
            program.write_text(f"#!{sys.executable}\n{RECORDER}")
            program.chmod(0o755)

    def environment(self, more: dict | None = None, path: str = "") -> dict:
        return {
            "HOME": str(self.home),
            "PATH": os.pathsep.join(filter(None, [str(self.bin), path, "/usr/bin", "/bin"])),
            "ROSADELMAR_SITE": self.site.origin,
            "RECORDED": str(self.recorded),
            **(more or {}),
        }

    def connect(
        self, *argv: str, more: dict | None = None, path: str = ""
    ) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-I", str(COMMAND), "connect", *argv],
            env=self.environment(more, path),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def records(self) -> list[list[str]]:
        return (
            [json.loads(line) for line in self.recorded.read_text().splitlines()]
            if self.recorded.exists()
            else []
        )

    def test_it_adds_the_agent_and_says_what_it_changed_writing_no_sign_in(self) -> None:
        said = self.connect("--agent", "none")
        self.assertEqual(said.returncode, 0, said.stdout + said.stderr)
        out = said.stdout
        self.assertIn("Signed in as ada@example.org, in Acme.", out)
        self.assertIn("takes this computer's key, as ada@example.org in Acme.", out)
        # A person in several teams is told how a call reaches another.
        self.assertIn("Your teams: Acme, Umbrella. Each tool acts in Acme unless its `team`", out)
        self.assertNotIn("rdmc_good", out + said.stderr)
        self.assertIn("durin.cli mcp: this command, version", out)
        self.assertIn("No agent was changed", out)
        self.assertIn("-I -m durin.cli mcp", out)
        self.assertIn('"mcpServers"', out)
        self.assertIn(f"ROSADELMAR_SITE={self.site.origin}", out)
        self.assertEqual(self.records(), [])

    def test_a_computer_with_no_key_is_refused_saying_to_log_in(self) -> None:
        self.key.unlink()
        said = self.connect()
        self.assertEqual(said.returncode, 2, said.stdout + said.stderr)
        self.assertIn("not paired: run `rosadelmar login` first", said.stderr)
        self.assertEqual(self.site.calls, [])
        self.assertNotIn("Traceback", said.stderr)

    def test_the_shell_hint_follows_the_connected_sites_read_schema(self) -> None:
        self.site.read = {
            "name": "read",
            "description": "List your runs with `rosadelmar read summary`.",
            "inputSchema": {"properties": {"view": {}, "run": {}}, "required": ["view"]},
        }
        connected = self.connect("--agent", "none")
        self.assertEqual(connected.returncode, 0, connected.stderr)
        self.assertEqual([c["message"]["method"] for c in self.site.calls], ["tools/call"])
        launcher = [sys.executable, "-I", "-m", "durin.cli"]
        _, found, args = connected.stdout.splitlines()[-1].partition(shlex.join(launcher))
        self.assertTrue(found, connected.stdout)
        hint = shlex.split(args.strip(" `."))

        def run(args):
            return subprocess.run(
                [*launcher, *args],
                env=self.environment(),
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            ).stdout

        shown = run(hint)
        self.assertIn("rosadelmar read VIEW [--run RUN]", shown)
        self.assertIn(self.site.read["description"], shown)
        run(["read", "summary"])
        self.assertEqual(self.site.calls[-1]["message"]["params"]["arguments"], {"view": "summary"})
        self.site.read = LEGACY_READ
        run(["tools"])
        self.assertIn("rosadelmar read LOG VIEW", run(hint))

    def test_a_site_named_over_plain_http_off_this_computer_is_refused(self) -> None:
        """The key goes only over HTTPS, or HTTP on loopback, so no agent is given another site."""
        said = self.connect(more={"ROSADELMAR_SITE": "http://app.example.com"})
        self.assertEqual(said.returncode, 2, said.stdout + said.stderr)
        self.assertIn("ROSADELMAR_SITE is http://app.example.com", said.stderr)
        self.assertEqual(self.site.calls, [])
        self.assertEqual(self.records(), [])

    def test_in_codexs_sandbox_with_no_network_it_says_so(self) -> None:
        said = self.connect(more={"CODEX_SANDBOX_NETWORK_DISABLED": "1"})
        self.assertEqual(said.returncode, 2)
        self.assertIn("Codex's sandbox gives this command no network", said.stderr)

    def test_auto_adds_it_to_the_agent_this_runs_inside(self) -> None:
        self.stand_in("codex", "claude")
        said = self.connect(more={"CODEX_THREAD_ID": "019a-thread"})
        self.assertEqual(said.returncode, 0, said.stdout + said.stderr)
        python = self.records()[0][-5]
        self.assertEqual(
            self.records(),
            [
                [
                    "codex",
                    "mcp",
                    "add",
                    "rosadelmar",
                    "--env",
                    f"ROSADELMAR_SITE={self.site.origin}",
                    "--",
                    python,
                    *self.server,
                ]
            ],
        )
        self.assertIn("Codex: ran `codex mcp add rosadelmar", said.stdout)
        self.assertIn("(recorded), which wrote ~/.codex/config.toml.", said.stdout)
        self.assertIn("start a new session", said.stdout)
        self.assertTrue(Path(python).is_file())

    def test_claude_code_is_added_at_the_users_scope_with_what_was_there_removed_first(
        self,
    ) -> None:
        self.stand_in("claude")
        said = self.connect(more={"CLAUDECODE": "1"})
        self.assertEqual(said.returncode, 0, said.stdout + said.stderr)
        # It first asks Claude Code what it holds: here, no connector of the site's.
        self.assertEqual(self.records()[0], ["claude", "mcp", "list"])
        records = self.records()[1:]
        self.assertEqual(records[0], ["claude", "mcp", "remove", "--scope", "user", "rosadelmar"])
        self.assertEqual(
            records[1][:8],
            [
                "claude",
                "mcp",
                "add",
                "--scope",
                "user",
                "-e",
                f"ROSADELMAR_SITE={self.site.origin}",
                "rosadelmar",
            ],
        )
        self.assertEqual(records[1][8:], ["--", records[1][9], *self.server])
        self.assertIn("Claude Code: ran `claude mcp add --scope user", said.stdout)
        # --agent all is every one installed here: claude, and not codex, which is not.
        self.recorded.unlink()
        said = self.connect("--agent", "all")
        self.assertEqual(said.returncode, 0, said.stdout + said.stderr)
        self.assertEqual(
            [record[:3] for record in self.records()],
            [["claude", "mcp", "list"], ["claude", "mcp", "remove"], ["claude", "mcp", "add"]],
        )

    def test_a_claude_code_that_holds_the_sites_connector_is_left_as_it_is_unless_named(
        self,
    ) -> None:
        """Its person's claude.ai account gives Claude Code the site's connector, the same tools
        as the same person: adding this command beside it gave a session every tool twice."""
        holding = self.bin / "claude"
        listed = f"claude.ai rosadelmar: {self.site.origin}/mcp - \u2714 Connected"
        holding.write_text(
            f"#!{sys.executable}\n{RECORDER}\n"
            f"if sys.argv[1:] == ['mcp', 'list']:\n    print({listed!r})\n"
        )
        holding.chmod(0o755)
        for chosen in ([], ["--agent", "all"]):
            self.recorded.unlink(missing_ok=True)
            said = self.connect(*chosen, more={"CLAUDECODE": "1"})
            self.assertEqual(said.returncode, 0, said.stdout + said.stderr)
            self.assertEqual(self.records(), [["claude", "mcp", "list"]])
            self.assertIn(
                "Claude Code: holds this site's connector already (`claude.ai rosadelmar`)",
                said.stdout,
            )
            self.assertIn("connect --agent claude-code", said.stdout)
        # Named, it is added beside the connector, and nothing is asked first.
        self.recorded.unlink()
        said = self.connect("--agent", "claude-code")
        self.assertEqual(said.returncode, 0, said.stdout + said.stderr)
        self.assertEqual(
            [record[:3] for record in self.records()],
            [["claude", "mcp", "remove"], ["claude", "mcp", "add"]],
        )

    def test_an_agent_that_is_not_installed_or_refuses_is_given_the_command_to_run(self) -> None:
        said = self.connect("--agent", "codex")
        self.assertEqual(said.returncode, 0, said.stdout + said.stderr)
        self.assertIn(
            "Codex: `codex` is not installed here, so nothing was changed. Where it is, run:",
            said.stdout,
        )
        refusing = self.bin / "claude"
        refusing.write_text(
            f"#!{sys.executable}\nimport sys\nprint('cannot write ~/.claude.json: "
            "read-only file system', file=sys.stderr)\nsys.exit(1)\n"
        )
        refusing.chmod(0o755)
        said = self.connect("--agent", "claude-code")
        self.assertIn("Claude Code: `claude mcp add --scope user", said.stdout)
        self.assertIn(
            "failed (exit 1: cannot write ~/.claude.json: read-only file system), so "
            "nothing was changed. Run it yourself",
            said.stdout,
        )

    @unittest.skipUnless(Path("/usr/local/bin/codex").exists(), "codex is not installed here")
    def test_the_real_codex_writes_a_local_server_that_runs_the_copy(self) -> None:
        codex_home = self.work / "codex"
        codex_home.mkdir()
        # One added before by its address, as agents.md once said: connect's takes its place whole.
        (codex_home / "config.toml").write_text(
            "[mcp_servers.rosadelmar]\nurl = "
            '"https://app.rosadelmar.com/mcp"\n\n[other]\nkept = true\n'
        )
        said = self.connect(
            "--agent",
            "codex",
            more={"CODEX_HOME": str(codex_home)},
            path="/usr/local/bin",
        )
        self.assertEqual(said.returncode, 0, said.stdout + said.stderr)
        self.assertIn("Added global MCP server 'rosadelmar'.", said.stdout)
        got = subprocess.run(
            ["/usr/local/bin/codex", "mcp", "get", "rosadelmar", "--json"],
            env=self.environment({"CODEX_HOME": str(codex_home)}, "/usr/local/bin"),
            capture_output=True,
            text=True,
            timeout=60,
        )
        transport = json.loads(got.stdout)["transport"]
        self.assertEqual(transport["type"], "stdio")
        self.assertEqual(transport["args"], self.server)
        self.assertTrue(Path(transport["command"]).is_file())
        self.assertEqual(transport["env"], {"ROSADELMAR_SITE": self.site.origin})
        self.assertIn("[other]\nkept = true", (codex_home / "config.toml").read_text())
        self.assertNotIn("url =", (codex_home / "config.toml").read_text())


class Relaying(unittest.TestCase):
    """`rosadelmar mcp`, as an agent starts it: JSON-RPC lines on stdin, each sent on to the
    site's /mcp with this computer's key, and the site's answers, alone, on stdout."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        self.home = self.work / "home"
        self.site = AgentSite()
        self.addCleanup(self.site.close)
        self.key = self.home / ".config/durin/computer-key"

    def sign_in(self, key: str = "rdmc_good") -> None:
        self.key.parent.mkdir(parents=True, exist_ok=True)
        self.key.write_text(f"{key}\n")

    def relay(self, *messages) -> tuple[list, subprocess.CompletedProcess]:
        stdin = "".join(json.dumps(one) + "\n" for one in messages)
        environment = {
            "HOME": str(self.home),
            "PATH": "/usr/bin:/bin",
            "ROSADELMAR_SITE": self.site.origin,
        }
        done = subprocess.run(
            [sys.executable, "-I", str(COMMAND), "mcp"],
            input=stdin,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return [json.loads(line) for line in done.stdout.splitlines()], done

    OPEN = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "codex-mcp-client", "version": "1"},
        },
    }

    def test_each_message_goes_to_the_site_and_only_its_answers_come_back(self) -> None:
        self.sign_in()
        process = subprocess.Popen(
            [sys.executable, "-I", str(COMMAND), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={
                "HOME": str(self.home),
                "PATH": "/usr/bin:/bin",
                "ROSADELMAR_SITE": self.site.origin,
            },
        )
        self.addCleanup(process.kill)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.stderr.close)
        # An answer comes as its message is answered, before the next is sent, as a client waits for
        # `initialize`'s.
        process.stdin.write(json.dumps(self.OPEN) + "\n")
        process.stdin.flush()
        opened = json.loads(process.stdout.readline())
        self.assertEqual(opened["result"]["protocolVersion"], "2025-06-18")
        for message in (
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ):
            process.stdin.write(json.dumps(message) + "\n")
        process.stdin.close()
        rest = [json.loads(line) for line in process.stdout.read().splitlines()]
        self.assertEqual(process.wait(timeout=30), 0)
        self.assertEqual(
            rest,
            [
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "result": {"tools": [{"name": "read", "inputSchema": {}}]},
                }
            ],
        )
        listed = next(
            call for call in self.site.calls if call["message"].get("method") == "tools/list"
        )["headers"]
        self.assertEqual(listed["mcp-protocol-version"], "2025-06-18")
        self.assertEqual(listed["x-agent"], "codex-mcp-client")
        self.assertEqual(listed["authorization"], "Bearer rdmc_good")
        self.assertEqual(process.stderr.read(), "")

    def test_what_comes_after_initialize_waits_for_it_and_says_the_version_it_agreed(self) -> None:
        self.sign_in()
        answers, done = self.relay(
            self.OPEN,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        self.assertEqual([one["id"] for one in answers], [1, 2], done.stderr)
        self.assertEqual(self.site.calls[0]["message"]["method"], "initialize")
        self.assertEqual(
            {call["headers"].get("mcp-protocol-version") for call in self.site.calls[1:]},
            {"2025-06-18"},
        )

    def test_no_key_or_a_refused_one_is_told_to_the_agent_and_not_crashed_on(self) -> None:
        answers, _ = self.relay(
            self.OPEN, {"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]["error"]["code"], -32001)
        self.assertIn("run `rosadelmar login` first", answers[0]["error"]["message"])
        self.sign_in("rdmc_revoked")
        answers, done = self.relay({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        self.assertEqual([answers[0]["id"], answers[0]["error"]["code"]], [3, -32001])
        self.assertIn("refused this computer's key", answers[0]["error"]["message"])
        self.assertEqual(
            [call["headers"]["authorization"] for call in self.site.calls], ["Bearer rdmc_revoked"]
        )
        self.assertEqual(done.returncode, 0)

    def test_a_message_of_2026_says_itself_in_its_headers_and_a_batch_is_answered_as_one(
        self,
    ) -> None:
        self.sign_in()
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
        call = {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "read", "arguments": {}, "_meta": meta},
        }
        answers, _ = self.relay(
            call,
            [
                {"jsonrpc": "2.0", "id": 5, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 6, "method": "nothing"},
            ],
        )
        headers = next(
            call for call in self.site.calls if call["message"].get("method") == "tools/call"
        )["headers"]
        self.assertEqual(
            [headers["mcp-protocol-version"], headers["mcp-method"], headers["mcp-name"]],
            ["2026-07-28", "tools/call", "read"],
        )
        batch = next(one for one in answers if isinstance(one, list))
        self.assertEqual(sorted(one["id"] for one in batch), [5, 6])
        self.assertEqual(next(one for one in batch if one["id"] == 6)["error"]["code"], -32601)
        self.assertIn(
            {"jsonrpc": "2.0", "id": 4, "result": {"content": [{"type": "text", "text": "asked"}]}},
            answers,
        )


def test_a_computer_verb_of_durins_is_durins_and_any_other_is_the_sites_tool(
    monkeypatch,
) -> None:
    """``rosadelmar computer setup|status|doctor|service`` and ``rosadelmar update`` run
    durin's own command in this process, under this command's name; ``computer list`` and any
    other call is the site's ``computer`` tool, as before."""
    from durin.computer import cli as durin

    ran, asked = [], []
    monkeypatch.setattr(durin, "main", lambda argv, prog: ran.append((argv, prog)))
    monkeypatch.setattr(
        rosadelmar,
        "mcp",
        lambda method, params, name=None: (
            asked.append((method, params))
            or {"tools": [{"name": "computer", "inputSchema": COMPUTER_SCHEMA}], "content": []}
        ),
    )
    for argv in (["computer", "setup", "--code", "C"], ["computer", "status"], ["update", "--now"]):
        assert rosadelmar.main(argv) == 0
    assert ran == [
        (["setup", "--code", "C"], "rosadelmar computer"),
        (["status"], "rosadelmar computer"),
        (["update", "--now"], "rosadelmar"),
    ]
    assert rosadelmar.main(["computer", "list"]) == 0
    assert asked[-1] == ("tools/call", {"name": "computer", "arguments": {"action": "list"}})


def test_setup_adds_every_agent_installed_here_on_a_computer_it_paired(
    monkeypatch, tmp_path, capsys
) -> None:
    """``rosadelmar computer setup`` runs under ``curl | sh`` in a terminal, inside no agent, so on
    a computer it paired it adds this command to every agent installed here, however its doctor
    ended, says each in a line and, where it served, where to choose this computer. With no
    installed editor it leaves the doctor's next step in place. Its exit is durin's setup's."""
    from durin.computer import cli as durin

    key = tmp_path / "computer-key"
    monkeypatch.setattr(rosadelmar, "computer_key", lambda: key)
    ending = []
    monkeypatch.setattr(durin, "main", lambda argv, prog: sys.exit(ending[-1]))
    added = []
    monkeypatch.setattr(rosadelmar, "installed", lambda: ["codex", "claude-code"])
    monkeypatch.setattr(
        rosadelmar,
        "configured",
        lambda agent, command, env: added.append((agent, command[-1])) or f"{agent}: added",
    )

    def setup(code: int, *argv: str) -> list[str]:
        ending.append(code)
        try:
            rosadelmar.computer(["setup", *argv])
        except SystemExit as ended:
            assert ended.code == code
        return capsys.readouterr().out.splitlines()

    assert setup(0) == [] and added == []
    key.write_text("rdmc_k\n")
    assert setup(0) == [
        "rosadelmar: codex: added",
        "rosadelmar: claude-code: added",
        f"rosadelmar: Choose this computer on {rosadelmar.SITE}.",
    ]
    assert added == [("codex", "mcp"), ("claude-code", "mcp")]
    assert setup(13) == [
        "rosadelmar: codex: added",
        "rosadelmar: claude-code: added",
    ]
    monkeypatch.setattr(rosadelmar, "installed", lambda: [])
    assert setup(13, "--json") == []
    added.clear()
    assert setup(0, "--help") == [] and added == []


def test_git_credential_gives_the_key_to_its_host_alone_and_says_no_notice(
    monkeypatch, tmp_path, capsys
) -> None:
    """Git runs `rosadelmar git-credential ADDRESS` on every request to our Git host and shows
    what it says on stderr: its `get` gives this computer's key, with a user name, for that host
    alone, says nothing for any other host or with no key, its `store` and `erase` keep nothing,
    and it says no daily notice."""
    from durin.computer import cli as durin
    from durin.rosadelmar import pair

    key = tmp_path / "computer-key"
    monkeypatch.setattr(pair, "KEY", key)
    monkeypatch.setattr(durin, "notice", lambda: pytest.fail("git-credential says no notice"))

    def helped(verb: str, *asked: str) -> str:
        monkeypatch.setattr(sys, "stdin", io.StringIO("".join(f"{line}\n" for line in asked)))
        assert rosadelmar.main(["git-credential", "https://git.example.com", verb]) == 0
        said = capsys.readouterr()
        assert said.err == ""
        return said.out

    ours = ("protocol=https", "host=git.example.com", "path=org_A/task.git", "")
    assert helped("get", *ours) == ""
    key.write_text("rdmc_k\n")
    assert helped("get", *ours) == "username=rosadelmar\npassword=rdmc_k\n"
    assert helped("get", "protocol=https", "host=github.com", "") == ""
    assert helped("get", "protocol=http", "host=git.example.com", "") == ""
    assert helped("store", *ours[:2], "username=rosadelmar", "password=rdmc_k", "") == ""
    assert helped("erase", *ours) == ""


def test_uninstall_revokes_the_key_and_leaves_nothing_of_ours(
    monkeypatch, tmp_path, capsys
) -> None:
    """`rosadelmar uninstall` turns the service off, has the site revoke this computer's key before
    removing it, removes rosadelmar from each agent installed here by the agent's own command
    (Claude Code's saying there is none is nothing to remove), removes Git's lines for our Git host
    from the global Git configuration (and none of the person's), and removes the releases, the
    links of ours to them (and no file of the person's) and the line the install put on their
    PATH (and no other line of their shell's); `--all` also the runs' folders and durin's."""
    from durin.computer import service
    from durin.rosadelmar import git, pair, release, site

    home = tmp_path / "home"
    root, bin, key = (
        home / ".local/share/durin",
        home / ".local/bin",
        home / ".config/durin/key",
    )
    for folder in (root / "1.4.0/bin", bin, key.parent, home / "durin/runs"):
        folder.mkdir(parents=True)
    (root / "1.4.0/bin/rosadelmar").write_text("")
    (bin / "rosadelmar").symlink_to(root / "current/bin/rosadelmar")
    (bin / "theirs").write_text("mine")
    key.write_text("k")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("ZDOTDIR", raising=False)
    (home / ".zshenv").write_text(f"{release.PATH_LINE}\n")
    (home / ".zshrc").write_text(f"alias ll='ls -l'\n{release.PATH_LINE}\n")
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    gitconfig = home / ".gitconfig"
    gitconfig.write_text("[user]\n\tname = person\n")
    site.keep(
        site.Document(site.ORIGIN, site.RELAY, git="https://git.example.com"),
        key.parent / "site.json",
    )
    assert git.lay("https://git.example.com", bin / "rosadelmar")
    monkeypatch.setattr(release, "ROOT", root)
    monkeypatch.setattr(release, "BIN", bin)
    monkeypatch.setattr(pair, "KEY", key)
    done = []
    monkeypatch.setattr(service, "launched", lambda: True)
    monkeypatch.setattr(service, "status", lambda: {"on": True, "active": True})
    monkeypatch.setattr(service, "off", lambda: done.append("off"))

    def called(tool, given):
        done.append(("revoked", key.exists(), given))
        return "{}", False

    monkeypatch.setattr(rosadelmar, "call", called)
    monkeypatch.setattr(rosadelmar, "installed", lambda: ["codex", "claude-code"])
    said = {
        "codex": (0, "Removed global MCP server 'rosadelmar'.\n", ""),
        "claude": (1, "", 'No MCP server named "rosadelmar" in user scope\n'),
    }

    run = subprocess.run

    def ran(step, **given):
        # Git itself, and on a Mac the question whether Git is there.
        if step[0] in ("git", "xcode-select"):
            return run(step, **given)
        done.append(step)
        code, out, err = said[step[0]]
        return subprocess.CompletedProcess(step, code, out, err)

    monkeypatch.setattr(rosadelmar.subprocess, "run", ran)
    assert rosadelmar.uninstall(["--all"]) == 0
    assert gitconfig.read_text() == "[user]\n\tname = person\n"
    assert (home / ".zshenv").read_text() == ""
    assert (home / ".zshrc").read_text() == "alias ll='ls -l'\n"
    assert done == [
        "off",
        ("revoked", True, {"action": "revoke"}),
        ["codex", "mcp", "remove", "rosadelmar"],
        ["claude", "mcp", "remove", "--scope", "user", "rosadelmar"],
    ]
    shown = capsys.readouterr().out
    assert "rosadelmar, removed from Codex: done" in shown
    assert "rosadelmar, removed from Claude Code: done" in shown
    # One that refuses is said, with its command to run by hand, and the rest goes on.
    said["codex"] = (1, "", "Error: permission denied\n")
    (root / "1.4.0").mkdir(parents=True)
    assert rosadelmar.uninstall([]) == 1
    shown = capsys.readouterr().out
    assert "rosadelmar, removed from Codex: not done (`codex mcp remove rosadelmar` failed" in shown
    assert not root.exists()
    assert not root.exists() and not os.path.lexists(bin / "rosadelmar")
    assert (bin / "theirs").read_text() == "mine"
    assert not (home / "durin").exists() and not key.parent.exists()


def test_login_pairs_this_computer_by_the_pages_code_or_none(monkeypatch) -> None:
    """`rosadelmar login` pairs this computer, by the page's setup code where given, its service
    left as it is."""
    from durin.computer import cli as durin

    done = []
    monkeypatch.setattr(durin, "paired", lambda name, code, as_json: done.append((name, code)))
    assert rosadelmar.login(["--code", "rdms_x", "--name", "ada"]) == 0
    assert rosadelmar.login(["--name", "ada"]) == 0
    assert done == [("ada", "rdms_x"), ("ada", None)]


def test_version_names_the_release_the_service_serves_and_the_kept_one_where_they_differ(
    monkeypatch, tmp_path, capsys
) -> None:
    """After `rosadelmar update --now` the service serves the release it laid on trial while this
    command still runs the kept one (1.6.2 printed after 1.6.5 was laid, 1 December 2026):
    `--version` prints the served release alone on stdout, which a person's `$(rosadelmar
    --version)` checks a tree against, and says the kept one beside it on stderr; with none on
    trial, or from a checkout, its own."""
    from durin.rosadelmar import release

    root = tmp_path / "share/durin"
    root.mkdir(parents=True)
    monkeypatch.setattr(release, "ROOT", root)
    monkeypatch.setattr(release, "laid", lambda: True)
    assert rosadelmar.main(["--version"]) == 0
    assert capsys.readouterr() == (f"{rosadelmar.__version__}\n", "")
    release.begin("99.0.0", 5, root)
    assert rosadelmar.main(["--version"]) == 0
    said = capsys.readouterr()
    assert said.out == "99.0.0\n"
    assert f"{rosadelmar.__version__} is kept" in said.err and "99.0.0 is on trial" in said.err
    monkeypatch.setattr(release, "laid", lambda: False)
    assert rosadelmar.main(["--version"]) == 0
    assert capsys.readouterr() == (f"{rosadelmar.__version__}\n", "")


WAITING = {
    "name": "read",
    "inputSchema": {
        "properties": {
            "run": {"type": "string"},
            "view": {"type": "string"},
            "wait": {"type": ["boolean", "string"]},
        },
        "required": ["view"],
    },
}


@pytest.fixture
def wait(monkeypatch, tmp_path):
    """`rosadelmar read summary --run RUN --wait ended` of a site that answers the calls in order: a
    tool's text, an HTTP status and its body, or a connection that drops. Its exit, the calls made
    and how long it slept between them, on a clock that moves only as it sleeps."""
    key = tmp_path / "computer-key"
    key.write_text("rdmc_good\n")
    monkeypatch.setattr(rosadelmar, "computer_key", lambda: key)
    clock = [0.0]
    slept = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(rosadelmar.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(rosadelmar.time, "sleep", sleep)

    def run(*answers):
        left, calls = iter(answers), []

        def fetch(address, *, data, headers):
            message = json.loads(data)
            if message["method"] == "tools/list":
                return 200, {"result": {"tools": [WAITING]}}
            calls.append(message["params"]["arguments"])
            answer = next(left)
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, tuple):
                return answer
            return 200, {"result": {"content": [{"type": "text", "text": answer}]}}

        monkeypatch.setattr(rosadelmar, "fetch", fetch)
        return rosadelmar.main(["read", "summary", "--run", "RUN", "--wait", "ended"]), calls, slept

    return run


def test_a_wait_for_a_runs_end_asks_again_through_failures_and_prints_the_last_answer(
    wait, capsys
) -> None:
    """The site holds one call at most 50 seconds, so a whole run's wait is many calls, and one
    that fails on the way (a 502's page, a dropped connection) is made again."""
    fault = {"isError": True, "content": [{"type": "text", "text": "this server failed at it"}]}
    code, calls, slept = wait(
        'first\n{"ended": false}',
        (502, {"error": "<html>Bad gateway</html>"}),
        ConnectionResetError("reset by peer"),
        http.client.IncompleteRead(b""),
        (429, {"error": "too many requests"}),
        (200, {"result": {**fault, "_meta": {"rosadelmar/again": True}}}),
        'later\n{"ended": false}',
        'over\n{"ended": true}',
    )
    said = capsys.readouterr()
    assert code == 0 and said.out == 'over\n{"ended": true}\n'
    assert calls == [{"run": "RUN", "view": "summary", "wait": "ended"}] * 8
    assert slept == [rosadelmar.AGAIN_SECONDS] * 7
    assert [line.endswith("; trying again") for line in said.err.splitlines()] == [True] * 5
    assert "HTTP 502" in said.err and "reset by peer" in said.err


def test_a_wait_for_a_runs_end_is_ended_by_a_refusal_at_once(wait, capsys) -> None:
    refusal = {"isError": True, "content": [{"type": "text", "text": "no log RUN"}]}
    code, calls, _ = wait('first\n{"ended": false}', (200, {"result": refusal}))
    said = capsys.readouterr()
    assert (code, len(calls), said.out, said.err) == (1, 2, "", "no log RUN\n")
    with pytest.raises(rosadelmar.SignedOut):
        wait((401, {"error": "sign in"}))
    with pytest.raises(rosadelmar.Refused, match="a tool's arguments"):
        wait((200, {"error": {"code": -32602, "message": "a tool's arguments are an object"}}))


def test_a_wait_for_a_runs_end_gives_up_on_a_site_that_never_answers(wait, capsys) -> None:
    with pytest.raises(rosadelmar.Unreached, match="HTTP 503"):
        wait(*[(503, {})] * 1000)
    tries = rosadelmar.SILENT_SECONDS / rosadelmar.AGAIN_SECONDS
    assert len(capsys.readouterr().err.splitlines()) == tries + 1


def test_an_answer_that_does_not_say_where_the_run_stands_is_printed_as_any(wait, capsys) -> None:
    code, calls, _ = wait("summary")
    assert (code, len(calls), capsys.readouterr().out) == (0, 1, "summary\n")


ASK = {
    "name": "ask",
    "inputSchema": {
        "properties": {"verb": {"type": "string"}, "id": {"type": "string"}},
        "required": ["verb"],
    },
}


def test_an_ask_whose_connection_drops_is_asked_again_as_the_same_request(
    monkeypatch, tmp_path, capsys
) -> None:
    """A connection that drops after the site took an ask fails nothing: the command asks again
    under the id it chose, which the site takes as the same request, so a `run.start` starts once
    and its answer is printed (a Sluice run, 4 December 2026, asked again by hand)."""
    key = tmp_path / "computer-key"
    key.write_text("rdmc_good\n")
    monkeypatch.setattr(rosadelmar, "computer_key", lambda: key)
    monkeypatch.setattr(rosadelmar.time, "sleep", lambda _seconds: None)
    left, calls = iter([ConnectionResetError("reset by peer"), (502, {}), '{"state": "done"}']), []

    def fetch(address, *, data, headers):
        message = json.loads(data)
        if message["method"] == "tools/list":
            return 200, {"result": {"tools": [ASK]}}
        calls.append(message["params"]["arguments"])
        answer = next(left)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            return answer
        return 200, {"result": {"content": [{"type": "text", "text": answer}]}}

    monkeypatch.setattr(rosadelmar, "fetch", fetch)
    assert rosadelmar.main(["ask", "run.start"]) == 0
    assert capsys.readouterr().out == '{"state": "done"}\n'
    assert len(calls) == 3 and all(call == calls[0] for call in calls)
    assert re.fullmatch("[0-9a-f]{32}", calls[0]["id"])


@pytest.mark.parametrize("named", [False, True])
def test_an_ask_refused_mid_release_is_made_again_as_a_new_request(
    monkeypatch, tmp_path, capsys, named
) -> None:
    """An ask that came as what acts on it was being replaced started nothing, and its `id` is
    answered with that refusal from then on: the command asks again under another, but where its
    caller named it. Any other refusal is its answer."""
    monkeypatch.setattr(rosadelmar.time, "sleep", lambda _seconds: None)
    refused = f"The box is being updated; {rosadelmar.NOT_STARTED}."
    left = [(refused, True), (refused, True), ("no such task", True), ("never asked", False)]
    asks = []

    def call(_tool, given):
        asks.append(given["id"])
        return left[len(asks) - 1]

    monkeypatch.setattr(rosadelmar, "call", call)
    given = {"verb": "run.start", **({"id": "mine"} if named else {})}
    assert rosadelmar.asked(ASK, given) == ("no such task", True)
    assert len(asks) == 3 and len(set(asks)) == (1 if named else 3)
    assert capsys.readouterr().err.count("nothing was started; asking again as ") == 2
    # As often as a site that does not answer is asked, and its last refusal is the answer.
    left[2:], asks[:] = [(refused, True)] * 3, []
    assert rosadelmar.asked(ASK, given) == (refused, True) and len(asks) == rosadelmar.ASK_TRIES


# --- `rosadelmar upload`: a task's files with no URL sent to their links, then `task.fetch`


class Store(BaseHTTPRequestHandler):
    """S3's part of an upload link: it takes a PUT whose bytes are those its checksum header names,
    once, and refuses a link that has ended."""

    stored: dict[str, bytes] = {}
    seen: list[dict] = []

    def do_PUT(self) -> None:  # noqa: N802 - the handler's name is http.server's
        body = self.rfile.read(int(self.headers["Content-Length"]))
        # A header's name is no matter of case, as S3 reads it.
        headers = {name.lower(): value for name, value in self.headers.items()}
        self.seen.append({"path": self.path, "headers": headers, "body": body})
        digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
        if "ended" in self.path:
            code = 403
        elif self.headers["x-amz-checksum-sha256"] != digest:
            code = 400
        elif self.path in self.stored:
            code = 412
        else:
            self.stored[self.path], code = body, 200
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_) -> None:
        pass


@pytest.fixture
def store():
    Store.stored, Store.seen = {}, []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Store)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def link(store: str, path: str, data: bytes, ended: bool = False) -> dict:
    """An entry of `task.upload`'s answer, as the box mints it, for a file at the row `path`."""
    sha = hashlib.sha256(data).hexdigest()
    return {
        "paths": [path],
        "sha256": sha,
        "bytes": len(data),
        "url": f"{store}/files/{sha}" + ("?ended" if ended else ""),
        "headers": {
            "x-amz-checksum-sha256": base64.b64encode(bytes.fromhex(sha)).decode(),
            "x-amz-tagging": "keep=kept",
            "If-None-Match": "*",
        },
    }


def site(monkeypatch, *uploads: dict, kept=(), most: int | None = None, fetched=None) -> list:
    """The site's `ask`, `session` and `text` tools: each `task.upload` answers the next of
    `uploads`, beside its line, or with `most`, from the log a part at a time; `task.fetch`, done,
    or what `fetched` answers. What was asked, in order."""
    asked, answers = [], list(uploads)
    tools = [{"name": name, "inputSchema": {}} for name in ("ask", "session", "text")]
    monkeypatch.setattr(rosadelmar, "mcp", lambda method, params, name=None: {"tools": tools})
    if most is not None:
        monkeypatch.setattr(rosadelmar, "TEXT_MOST", most)
    texts = []

    def call(tool: dict, given: dict) -> tuple[str, bool]:
        asked.append((tool["name"], given))
        if tool["name"] == "session":
            return json.dumps({"staff": False, "org": {"id": "org_a"}}), False
        if tool["name"] == "text":
            return texts[-1][given["at"] : given["at"] + given["size"]], False
        if given["verb"] == "task.fetch":
            if fetched is not None:
                return fetched()
            return json.dumps({"state": "done", "detail": '{"job": "fetch-job"}'}), False
        text = json.dumps({"task": "offered-t-0", "kept": list(kept), "upload": answers.pop(0)})
        texts.append(text)
        line = json.dumps({"state": "done", "text": [0, len(text)]})
        return (line if most is not None else f"{line}\n{text}"), False

    monkeypatch.setattr(rosadelmar, "call", call)
    return asked


def test_upload_sends_each_file_found_by_its_digest_with_its_links_headers_then_fetches(
    monkeypatch, tmp_path, store, capsys
) -> None:
    """A file is found by its SHA-256 at its row's path or anywhere beneath the folder, so a file of
    other bytes at the row's path is never sent; only the link's headers go with it, never the
    computer's key; then the task is fetched."""
    (tmp_path / "feedback.npz").write_bytes(b"feedback rows")
    (tmp_path / "holdout.npz").write_bytes(b"not the rows!")
    (tmp_path / "exports").mkdir()
    (tmp_path / "exports/holdout-final.npz").write_bytes(b"holdout rows!")
    asked = site(
        monkeypatch,
        [
            link(store, "feedback.npz", b"feedback rows"),
            link(store, "holdout.npz", b"holdout rows!"),
        ],
        kept=["world.tar"],
    )
    assert rosadelmar.upload(["offered-t-0", str(tmp_path)]) == 0
    assert sorted(Store.stored.values()) == [b"feedback rows", b"holdout rows!"]
    assert all("authorization" not in sent["headers"] for sent in Store.seen)
    assert all(sent["headers"]["x-amz-tagging"] == "keep=kept" for sent in Store.seen)
    assert [given.get("verb") for name, given in asked] == ["task.upload", "task.fetch"]
    assert json.loads(capsys.readouterr().out) == {
        "state": "done",
        "detail": '{"job": "fetch-job"}',
    }


def _unreached() -> tuple[str, bool]:
    raise rosadelmar.Unreached("the site did not answer: HTTP 502")


@pytest.mark.parametrize(
    "fetched",
    [
        lambda: (json.dumps({"state": "refused", "detail": "being fetched already"}), False),
        lambda: ("the verb failed", True),
        _unreached,
    ],
    ids=["refused", "failed", "unreached"],
)
def test_upload_is_done_once_every_file_is_held_whatever_its_fetch_answers(
    monkeypatch, tmp_path, store, capsys, fetched
) -> None:
    """A run's start prepares the task, so the fetch an upload asks only starts that early."""
    (tmp_path / "holdout.npz").write_bytes(b"holdout rows!")
    site(monkeypatch, [link(store, "holdout.npz", b"holdout rows!")], fetched=fetched)
    assert rosadelmar.upload(["offered-t-0", str(tmp_path)]) == 0
    said = capsys.readouterr()
    assert said.out == "" and "run.start prepares it" in said.err


def test_upload_names_a_file_it_cannot_find_and_fetches_nothing(
    monkeypatch, tmp_path, store, capsys
) -> None:
    (tmp_path / "feedback.npz").write_bytes(b"feedback rows")
    missing = link(store, "holdout.npz", b"holdout rows!")
    asked = site(monkeypatch, [link(store, "feedback.npz", b"feedback rows"), missing])
    assert rosadelmar.upload(["offered-t-0", str(tmp_path)]) == 1
    said = json.loads(capsys.readouterr().out)
    assert said["sent"] == ["feedback.npz"]
    assert said["missing"] == [{k: missing[k] for k in ("paths", "sha256", "bytes")}]
    assert [given.get("verb") for name, given in asked] == ["task.upload"]


def test_upload_asks_again_for_a_link_that_ended_before_its_file_went(
    monkeypatch, tmp_path, store
) -> None:
    (tmp_path / "holdout.npz").write_bytes(b"holdout rows!")
    ended = link(store, "holdout.npz", b"holdout rows!", ended=True)
    asked = site(monkeypatch, [ended], [link(store, "holdout.npz", b"holdout rows!")])
    assert rosadelmar.upload(["offered-t-0", str(tmp_path)]) == 0
    assert list(Store.stored.values()) == [b"holdout rows!"]
    assert [given.get("verb") for _, given in asked] == ["task.upload", "task.upload", "task.fetch"]


def test_upload_reads_an_answer_too_long_for_one_call_from_its_log(
    monkeypatch, tmp_path, store
) -> None:
    (tmp_path / "holdout.npz").write_bytes(b"holdout rows!")
    asked = site(monkeypatch, [link(store, "holdout.npz", b"holdout rows!")], most=64)
    assert rosadelmar.upload(["offered-t-0", str(tmp_path)]) == 0
    assert list(Store.stored.values()) == [b"holdout rows!"]
    reads = [given for name, given in asked if name == "text"]
    assert len(reads) > 1 and {given["log"] for given in reads} == {"yours-org_a"}
