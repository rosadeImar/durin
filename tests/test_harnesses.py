"""The harnesses of a person's computer (``durin.harness.harnesses``), whose promises its person
relies on: a word means one harness or is refused with the choices; what is fetched is what the
registry lists, whole; one is added only once it answered, and one we hold no facts of only once its
person said so; a renewal that fails leaves what worked; and a lab on one runs its command with its
facts, which keep its person's own accounts out, in a home that shows its person's login, and goes
on with its thread. The scripted agent stands for every harness."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from support import scripted_harness, scripted_mcp_server
from support import scripted_messages_server as messages
from support.scripted_mcp_server import ScriptedMcpServer

from durin import cli
from durin.computer import resources, setups
from durin.harness import acp, acp_client, adapter, claude_code, harnesses, logins
from durin.session import isolation, rmd, session_program

AGENTS = [
    {"id": "claude-acp", "name": "Claude Agent", "version": "1", "distribution": {}},
    {"id": "kimi-code", "name": "Kimi Code", "version": "1", "distribution": {}},
    {"id": "qwen-code", "name": "Qwen Code", "version": "1", "distribution": {}},
    {"id": "goose", "name": "goose", "version": "2", "distribution": {}},
    {"id": "antigravity-acp", "name": "Google Antigravity", "version": "1", "distribution": {}},
    {"id": "gemini", "name": "Gemini CLI", "version": "1", "distribution": {}},
]


@pytest.fixture
def scripted(tmp_path, monkeypatch) -> Path:
    """The scripted agent, on this shell's PATH, with a folder of its own."""
    program = scripted_harness.install(tmp_path / "scripted")
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv(scripted_harness.VARIABLE, str(tmp_path / "agent"))
    return program


@pytest.mark.parametrize(
    ("word", "found"),
    [
        ("claude", "claude-acp"),
        ("goose", "goose"),
        ("kimi", "kimi-code"),
        ("Qwen Code", "qwen-code"),
        ("antigravity", "antigravity-acp"),
    ],
)
def test_a_word_means_one_harness_of_the_registry(word, found):
    assert harnesses.find(word, AGENTS)["id"] == found


def test_a_word_that_means_several_or_none_is_refused_with_what_to_do():
    with pytest.raises(harnesses.Refused, match="kimi-code .Kimi Code., qwen-code"):
        harnesses.find("code", AGENTS)
    # A harness the registry does not list is added by its own command (Hermes, 3 December).
    with pytest.raises(harnesses.Refused, match="add hermes -- COMMAND"):
        harnesses.find("hermes", AGENTS)


def _bare(harness: harnesses.Harness, **given) -> None:
    """No fence: what a harness is added as, not where its agents run."""


def _archive(program: Path) -> bytes:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        archive.add(program, "agent")
    return data.getvalue()


def _listed(data: bytes, version: str = "1", sha256: str | None = None) -> list[dict]:
    """The registry's entry of an agent that is the archive ``data``."""
    digest = sha256 or hashlib.sha256(data).hexdigest()
    binary = {"archive": "https://x/a.tar.gz", "cmd": "./agent", "args": ["acp"], "sha256": digest}
    system = harnesses._platform()[0]
    return [
        {
            "id": "new-agent",
            "name": "New Agent",
            "version": version,
            "distribution": {"binary": {system: binary}},
        }
    ]


def _choose(monkeypatch, answers: str, *, terminal: bool = True) -> None:
    stdin = io.StringIO(answers)
    monkeypatch.setattr(stdin, "isatty", lambda: terminal)
    monkeypatch.setattr(sys, "stdin", stdin)
    with pytest.raises(SystemExit) as end:
        cli.computer(["harness", "add"])
    assert end.value.code == (0 if terminal else 2)
    if not terminal:
        assert stdin.tell() == 0


def test_add_offers_installed_programs_without_a_download_and_names_from_the_registry(
    scripted, monkeypatch, capsys
):
    local = harnesses.Facts("mine", ("scripted",), command=scripted.name, serve=("acp",))
    other = harnesses.Facts("other", ids=("new-agent",))
    monkeypatch.setattr(harnesses, "known", lambda: (other, local))
    monkeypatch.setattr(harnesses, "registry", lambda: pytest.fail("unexpected download"))
    _choose(monkeypatch, "1\n")
    menu = capsys.readouterr().out
    assert "1. mine (installed)" in menu and "2. other (ACP registry)" in menu
    assert harnesses.named_by("mine").start == (str(scripted), "acp")
    data = _archive(scripted)
    monkeypatch.setattr(harnesses, "registry", lambda: _listed(data))
    monkeypatch.setattr(harnesses, "_fetched", lambda url: data)
    _choose(monkeypatch, "2\n")
    assert harnesses.named_by("other").id == "new-agent"


def test_only_an_interactive_add_with_consent_can_start_an_unfamiliar_agent(
    scripted, monkeypatch, capsys
):
    monkeypatch.setattr(harnesses, "known", lambda: ())
    answers = f'1\nmine\n"{scripted}" acp "two words"\n'
    _choose(monkeypatch, answers + "y\n", terminal=False)
    _choose(monkeypatch, answers + "\n")
    assert "is new to rosadelmar" in capsys.readouterr().out
    assert not harnesses.added()
    _choose(monkeypatch, answers + "yes\n")
    assert harnesses.named_by("mine").start == (str(scripted), "acp", "two words")
    data = _archive(scripted)
    monkeypatch.setattr(harnesses, "registry", lambda: _listed(data))
    monkeypatch.setattr(harnesses, "_fetched", lambda url: data)
    _choose(monkeypatch, "3\n1\ny\n")
    assert "New Agent (new-agent)" in capsys.readouterr().out
    assert harnesses.named_by("new-agent").id == "new-agent"


def test_what_the_registry_lists_is_fetched_whole_and_started_and_a_failed_renewal_changes_nothing(
    scripted, monkeypatch
):
    """Added at the version the registry lists, checked by its SHA-256, and started once before it
    is written. A renewal whose file is another, or that does not start, leaves the one that works
    as it was; one that works is used, and what it replaces stays for the labs open on it."""
    data = _archive(scripted)
    monkeypatch.setattr(harnesses, "_fetched", lambda url: data)
    with pytest.raises(harnesses.Refused, match="--yes"):
        harnesses.add("new-agent", agents=_listed(data), fence=_bare)
    assert harnesses.added() == () and not (harnesses.ROOT / "new-agent" / "1").exists()
    one, said = harnesses.add("new-agent", yes=True, agents=_listed(data), fence=_bare)
    assert said.why is None and said.models == ("one",)
    assert one.start == (str(harnesses.ROOT / "new-agent" / "1" / "agent"), "acp")
    assert harnesses.added() == (one,) and one.name == "scripted" and one.version == "1"
    with pytest.raises(harnesses.Refused, match="is another file"):
        harnesses.add("new-agent", yes=True, agents=_listed(data, "2", "0" * 64), fence=_bare)
    # A program that starts and speaks no ACP: `true`, wherever this system keeps it.
    broken = _archive(Path(shutil.which("true")))
    monkeypatch.setattr(harnesses, "_fetched", lambda url: broken)
    with pytest.raises(harnesses.Refused, match="cannot run an agent here"):
        harnesses.add("new-agent", yes=True, agents=_listed(broken, "2"), fence=_bare)
    assert harnesses.added() == (one,) and Path(one.start[0]).is_file()
    assert not (harnesses.ROOT / "new-agent" / "2").exists()
    monkeypatch.setattr(harnesses, "_fetched", lambda url: data)
    three, _ = harnesses.add("new-agent", yes=True, agents=_listed(data, "3"), fence=_bare)
    assert harnesses.added() == (three,) and Path(one.start[0]).is_file()
    harnesses.add("new-agent", yes=True, agents=_listed(data, "4"), fence=_bare)
    assert not Path(one.start[0]).exists() and Path(three.start[0]).is_file()
    harnesses.remove("new-agent")
    assert harnesses.added() == () and not (harnesses.ROOT / "new-agent").exists()


def test_a_harness_installed_here_is_added_by_its_own_command_where_it_is(scripted):
    """The customer's case: `add hermes -- hermes acp`. Its command is kept by its whole path, with
    the PATH of the shell that added it, so that the service finds what that shell found. One we
    hold no facts of is added only with `--yes`, which holds when it is added again, as `--sign-in`
    adds it; added again by its word alone, as `--login` and `--sign-in` add it, it stays on its own
    command, which the registry's copy had replaced, without the sign-in it held."""
    with pytest.raises(harnesses.Refused, match="is not on this shell's PATH"):
        harnesses.add("mine", ("no-such-program", "acp"), yes=True, fence=_bare)
    with pytest.raises(harnesses.Refused, match="is new to rosadelmar"):
        harnesses.add("mine", (scripted_harness.COMMAND, "acp"), fence=_bare)
    mine, said = harnesses.add("mine", (scripted_harness.COMMAND, "acp"), yes=True, fence=_bare)
    assert mine.start == (str(scripted), "acp") and mine.path == os.environ["PATH"]
    assert mine.program.command == "mine" and said.models == ("one",)
    assert harnesses.add("mine", (scripted_harness.COMMAND, "acp"), fence=_bare)[0] == mine
    assert harnesses.add("mine", agents=[], fence=_bare)[0] == mine


def test_the_doctor_starts_a_harness_in_a_home_like_its_labs(
    scripted, tmp_path, monkeypatch, sandbox
):
    """The doctor starts a harness in a home of its own that shows of its person's only what its
    fence lets it reach, as a lab's turn has, so that it meets what a lab meets: started in its
    person's own home, Claude Code in a Mac's sandbox was refused a cache there that no lab's turn
    asks for (7 December 2026)."""
    person = tmp_path / "person"
    for name in ("login", "papers"):
        (person / name).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(person))
    seen = tmp_path / "seen"
    start = ("/bin/sh", "-c", f'ls -A "$HOME" > {seen}; exec {scripted}')
    harness = harnesses.Harness("mine", "mine", "1", None, start, os.environ["PATH"])
    fence = isolation.Fence(home=person, readable=(), writable=(person / "login",))
    said = harnesses.check(harness, fence)
    assert said.why is None, said
    assert seen.read_text().split() == ["login"]


def test_only_checks_of_the_same_login_reuse_what_a_harness_prepares(
    scripted, tmp_path, monkeypatch, sandbox
):
    """The check may prepare dependencies in its own folder once. A second check finds them
    there, in a fresh working folder, and another login and a lab each prepare their own."""
    monkeypatch.setenv("HOME", str(tmp_path))
    seen = tmp_path / "seen"
    start = (
        "/bin/sh",
        "-c",
        'if test -e "$CLAUDE_CONFIG_DIR/ready"; then echo ready; else echo new; fi '
        f'>> "{seen}"; touch "$CLAUDE_CONFIG_DIR/ready"; exec "{scripted}"',
    )
    harness = harnesses.Harness("claude", "claude", "1", "claude-acp", start, os.environ["PATH"])
    fence = isolation.Fence(home=tmp_path, readable=(), writable=())
    for account in (None, None, logins.Account("work", tmp_path / "work")):
        assert harnesses.check(harness, fence, account).why is None
    assert seen.read_text().splitlines() == ["new", "ready", "new"]
    _, environment, _ = harnesses.start(harness, None, None, tmp_path / "lab")
    assert not (Path(environment["CLAUDE_CONFIG_DIR"]) / "ready").exists()


def test_the_doctor_leaves_nothing_of_a_harness_behind(scripted):
    """What a harness starts may outlive it, and the doctor ends that too before its folder goes:
    Claude Code's own program, its adapter's child, wrote in the doctor's folder for seconds after
    the adapter had ended, so that the folder would not go, failing the doctor, or came back
    (8 December 2026)."""
    folders = harnesses.TEMPORARY
    # A child of the harness that writes in its temporary folder once the harness has ended.
    late = (
        '(while kill -0 $$ 2>/dev/null; do sleep 0.05; done; sleep 0.2; mkdir -p "$TMPDIR/late") '
        f"& exec {scripted}"
    )
    harness = harnesses.Harness(
        "mine", "mine", "1", None, ("/bin/sh", "-c", late), os.environ["PATH"]
    )
    assert harnesses.check(harness).why is None
    time.sleep(1)
    assert list(folders.iterdir()) == []


def test_the_doctor_opens_a_harness_as_its_labs_are_opened(scripted, tmp_path, monkeypatch):
    """Claude Code is checked with none of its person's settings and no server of their claude.ai
    account, as its labs are: checked with them, it connected that account's servers (8 December
    2026)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    opened = []
    call = acp_client._Connection.call

    def spied(self, method, params):
        if method == "session/new":
            opened.append(params)
        return call(self, method, params)

    monkeypatch.setattr(acp_client._Connection, "call", spied)
    claude = harnesses.Harness(
        "claude",
        "@agentclientprotocol/claude-agent-acp",
        "1",
        "claude-acp",
        (str(scripted),),
        os.environ["PATH"],
    )
    assert harnesses.check(claude).why is None
    (options,) = (each["_meta"]["claudeCode"]["options"] for each in opened)
    assert options.items() >= harnesses.facts("claude").meta["claudeCode"]["options"].items()
    assert options["settings"]["permissions"]["deny"]  # a turn's rules, which it may refuse


class _Spoken:
    """A session's agent as a client speaks to it, each call kept."""

    def __init__(self, answer=None) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.answer = answer or {}

    def call(self, method, params):
        self.calls.append((method, dict(params)))
        return self.answer


MODES = {
    "id": "mode",
    "category": "mode",
    "type": "select",
    "currentValue": "default",
    "options": [{"value": "default", "name": "Default"}, {"value": "auto", "name": "Auto"}],
}


def test_a_labs_mode_is_set_where_its_agent_offers_it():
    """A lab's mode, the one whose approvals are off, is set where its agent offers it, among its
    options or in its older list of modes, and otherwise left as its agent's own, every permission
    it asks being granted all the same."""
    for opened, method, given in (
        ({"configOptions": [MODES]}, "session/set_config_option", {"configId": "mode"}),
        (
            {"modes": {"currentModeId": "default", "availableModes": [{"id": "auto"}]}},
            "session/set_mode",
            {},
        ),
    ):
        spoken = _Spoken({"configOptions": [{**MODES, "currentValue": "auto"}]} if given else {})
        acp_client.settle(spoken, "s", opened, {"mode": "auto"})
        value = {"value": "auto"} if "configId" in given else {"modeId": "auto"}
        assert spoken.calls == [(method, {"sessionId": "s", **given, **value})]
        spoken = _Spoken()
        acp_client.settle(spoken, "s", opened, {"mode": "yolo"})
        assert spoken.calls == []
    acp_client.settle(_Spoken(), "s", {}, {"mode": "yolo"})


def test_an_older_list_cannot_confirm_a_model_it_does_not_offer():
    spoken = _Spoken()
    opened = {"models": {"currentModelId": "one", "availableModels": [{"modelId": "one"}]}}
    with pytest.raises(acp_client._Refused, match="does not list the model two"):
        acp_client.settle(spoken, "s", opened, {"model": "two"})
    assert spoken.calls == []


@pytest.mark.parametrize(
    ("info", "status"),
    [
        ({"responseTooManyFailedAttempts": {"httpStatusCode": 429}}, 429),
        ({"httpConnectionFailed": {"httpStatusCode": 503}}, 503),
        ({"httpConnectionFailed": {"httpStatusCode": 403}}, 403),
    ],
)
def test_the_client_keeps_the_status_of_a_turn_codex_refused(info, status):
    """codex-acp 2.16 and 2.17 nest the HTTP status under the kind of failure."""
    error = {
        "code": -32603,
        "message": "Internal error",
        "data": {"message": "Codex turn failed.", "codexErrorInfo": info},
    }
    assert acp_client._status(error) == status


@pytest.mark.parametrize(
    ("info", "reason", "retry"),
    [
        (
            "other",
            "stream disconnected before completion: stream closed before response.completed",
            False,
        ),
        (
            "internalServerError",
            "We’re currently experiencing high demand, which may cause temporary errors.",
            True,
        ),
        ("serverOverloaded", "Selected model is at capacity. Please try a different model.", True),
        ("rateLimitExceeded", "rate limit exceeded: Please try again later.", True),
        (None, "rate limit exceeded:", True),
        (None, "Policy-restricted capacity is unavailable. Please try again later.", True),
    ],
)
def test_a_failed_turn_keeps_codexs_reason_and_retries_only_a_temporary_failure(
    turn, tmp_path, info, reason, retry
):
    """The same errors have no HTTP number in either adapter. Only the newer one fails the RPC."""
    failed = harnesses.facts("codex").failing
    words = {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": reason + "\n\n"},
    }
    data = {"message": "Codex turn failed.", **({"codexErrorInfo": info} if info else {})}
    error = {"code": -32603, "message": "Internal error", "data": data}
    thread = None
    for reply in (error, None):
        events, _ = turn("one", thread=thread, failing=failed, updates=[failed, words], error=reply)
        thread = events[0]["id"]
        assert events[-1]["status"] is None
        (tmp_path / "events.jsonl").write_text(json.dumps(events[-1]) + "\n")
        assert adapter.failure(tmp_path) == reason
        assert adapter.refusal(tmp_path) == (reason if retry else None)


@pytest.mark.parametrize("reason", ["rate limit exceeded: try again later", "Quota of 500 reached"])
def test_a_quota_error_is_never_a_momentary_refusal_by_its_words(turn, tmp_path, reason):
    failed = harnesses.facts("codex").failing
    error = {"code": -32003, "message": reason}
    events, _ = turn("one", failing=failed, updates=[failed], error=error)
    (tmp_path / "events.jsonl").write_text(json.dumps(events[-1]) + "\n")
    assert adapter.failure(tmp_path) == reason
    assert adapter.refusal(tmp_path) is None


@pytest.mark.parametrize(
    ("typed", "ran"),
    [
        ("grade HEAD --why 'Measure it.'", "/bin/bash -lc \"grade HEAD --why 'Measure it.'\""),
        ("grade HEAD", "/bin/zsh -lc 'grade HEAD'"),
        ("grade HEAD", "/usr/bin/sh -c 'grade HEAD'"),
        ("/bin/bash -lc 'echo hi'", "/bin/bash -lc \"/bin/bash -lc 'echo hi'\""),
        (
            'printf \'%s\\n\' "one \' two"\necho "line two"',
            '/bin/bash -lc "printf \'%s\\\\n\' \\"one \' two\\"\necho \\"line two\\""',
        ),
    ],
)
def test_a_codex_command_is_what_the_agent_typed_before_and_after_the_shell_was_added(typed, ran):
    for version, command in (("2.16.0", typed), ("2.16.1", ran), ("2.17.0", ran)):
        agent = {"name": "@agentclientprotocol/codex-acp", "version": version}
        update = {
            "sessionUpdate": "tool_call",
            "toolCallId": "exec",
            "name": "exec_command",
            "kind": "execute",
            "rawInput": {"command": command, "cwd": "."},
            "status": "completed",
        }
        message = {"method": "session/update", "params": {"update": update}}
        rows = [
            {"from": "durin", "agent": agent, "cwd": "."},
            {"from": "agent", "message": message},
        ]
        records = [{"document": row, "start": 0, "end": 1} for row in rows]
        events = list(acp.decode(records, source="session"))
        assert [e["command"] for e in events if e["kind"] == "command"] == [typed]
        if typed.startswith("grade"):
            assert any(e["kind"] == "operation" for e in events)


@pytest.fixture
def turn(scripted, tmp_path, monkeypatch):
    """One real client process per turn, with its events and the session's record."""
    with messages.ScriptedMessagesServer(lambda *_: [messages.text("Rested.")]) as server:
        monkeypatch.setenv("SCRIPTED_URL", server.base_url)
        monkeypatch.setenv(scripted_harness.RESUME, "1")

        def run(model, effort=None, thread=None, failing=None, **settings):
            monkeypatch.setenv(scripted_harness.SETTINGS, json.dumps(settings))
            record = tmp_path / "record"
            ran = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    acp_client.__file__,
                    "--record",
                    str(record),
                    "--word",
                    "mine:",
                    "--model",
                    f"mine:{model}",
                    *(("--effort", effort) if effort else ()),
                    *(("--thread", thread) if thread else ()),
                    *(("--failing", json.dumps(failing)) if failing else ()),
                    "--",
                    str(scripted),
                ],
                input="Go.",
                text=True,
                capture_output=True,
            )
            events = [json.loads(line) for line in ran.stdout.splitlines()]
            assert events, ran.stderr
            (path,) = record.glob("*.jsonl")
            return events, [json.loads(line) for line in path.read_text().splitlines()]

        yield run


@pytest.mark.parametrize(
    ("model", "settings", "why"),
    [
        ("one", {"opening": True}, "low"),
        ("two", {"models": {"one": ["low"], "two": ["high"]}, "ignore": "model"}, "one"),
        ("missing", {}, "one"),
        ("one", {"ignore": "effort"}, "low"),
        ("two", {"models": {"one": ["low"], "two": []}}, "no choice of effort for two"),
        ("one", {"models": {"one": ["low", "high"], "two": ["high"]}, "on_effort": "two"}, "two"),
    ],
)
def test_a_refused_first_turn_sends_no_prompt_and_leaves_no_thread(turn, model, settings, why):
    events, rows = turn(model, "high" if not settings.get("opening") else "absent", **settings)
    assert [event["type"] for event in events] == ["error"]
    assert why in events[0]["message"]
    assert all(row.get("message", {}).get("method") != "session/prompt" for row in rows)


def test_the_asked_model_offers_effort_and_forgets_it_on_resume(turn):
    settings = {"models": {"one": [], "two": ["low", "high"]}, "names": {"two": "Second"}}
    events, _ = turn("Second", "high", **settings)
    assert events[-1]["type"] == "end"
    events, rows = turn("Second", "high", events[0]["id"], forget=True, **settings)
    assert events[-1]["type"] == "end"
    notes = [row for row in rows if "held" in row]
    assert [row["held"]["effort"][0] for row in notes] == ["high", "high"]
    assert all(
        row["model"] == "mine:Second" and row["held"]["model"] == ["two", "Second"] for row in notes
    )
    assert [
        row["message"]["params"]["value"]
        for row in rows
        if row.get("message", {}).get("method") == "session/set_config_option"
    ] == ["two", "high", "high"]


@pytest.mark.parametrize("closes", [True, False])
def test_an_agent_that_closes_sessions_is_asked_to_as_its_turn_ends(turn, closes):
    """codex-acp, ended while it still asked Codex what commands a session has, said on every short
    turn that Codex had gone."""
    events, rows = turn("one", closes=closes)
    assert events[-1]["type"] == "end"
    said = [row["message"].get("method") for row in rows if row["from"] == "client"]
    assert said[-1] == ("session/close" if closes else "session/prompt")
    assert (rows[-1]["from"], rows[-1].get("message", {}).get("result")) == (
        ("agent", {}) if closes else ("durin", None)
    )


def test_a_name_the_agent_takes_is_known_until_its_displayed_name_moves(turn):
    settings = {"models": {"one": [], "two": []}, "aliases": {"another": "two"}}
    events, _ = turn("another", **settings)
    thread = events[0]["id"]
    events, rows = turn("another", thread=thread, **settings)
    assert events[-1]["type"] == "end"
    assert [row["model"] for row in rows if "asked" in row] == ["mine:another"] * 2
    events, rows = turn("another", thread=thread, names={"two": "Changed"}, **settings)
    assert events[-1]["type"] == "error" and "Changed" in events[-1]["message"]
    assert sum(row.get("message", {}).get("method") == "session/prompt" for row in rows) == 2


def test_a_change_during_a_turn_is_recorded_and_the_next_turn_restores_the_model(turn):
    settings = {
        "models": {"one": [], "two": []},
        "names": {"two": "Second"},
        "aliases": {"another": "two"},
    }
    events, _ = turn("another", during="one", **settings)
    events, rows = turn("another", thread=events[0]["id"], **settings)
    assert events[-1]["type"] == "end"
    notes = [row for row in rows if "model" in row]
    assert [(row["model"], "asked" in row) for row in notes] == [
        ("mine:another", True),
        ("mine:one", False),
        ("mine:another", True),
    ]
    records = [
        {"document": row, "start": i, "end": i + 1}
        for i, row in enumerate([*rows, {"from": "durin", "model": "old"}])
    ]
    decoded = list(acp.decode(records, source="session"))
    assert [each["held"] for each in decoded if each["kind"] == "context"] == [
        {"model": "Second", "effort": None, "moved": []},
        {"model": "one", "effort": None, "moved": ["model"]},
        {"model": "Second", "effort": None, "moved": []},
        None,
    ]
    assert [each["model"] for each in decoded if each["kind"] == "usage"] == [
        "mine:one",
        "mine:another",
    ]


def test_a_working_login_keeps_the_methods_the_agent_offers_to_add_another(tmp_path):
    said = {
        "agentCapabilities": {"loadSession": True},
        "authMethods": [{"id": "browser", "name": "Use your browser"}, {"id": "device"}],
    }
    result = harnesses._opened(_Spoken({"sessionId": "s"}), said, tmp_path, None, {})
    assert not result.signed_out and result.why is None
    assert result.sign_in == (("browser", "Use your browser"), ("device", "device"))


def test_the_doctor_sets_a_harness_in_its_facts_mode_as_its_labs_are_set(
    scripted, tmp_path, monkeypatch
):
    """A harness is checked in the mode its facts name, as a lab's turn sets it, so that one it
    refuses (Antigravity's `auto` on Linux without a terminal sandbox) blocks it here rather than
    every turn of its labs; one it does not offer is left as its own."""
    monkeypatch.setenv("HOME", str(tmp_path))
    offered: list[dict] = [MODES]
    call = acp_client._Connection.call

    def spied(self, method, params):
        if method == "session/set_config_option" and params["configId"] == "mode":
            raise acp_client._Refused({"message": "it needs a terminal sandbox"})
        said = call(self, method, params)
        if method == "session/new":
            said = {**said, "configOptions": [*said["configOptions"], *offered]}
        return said

    monkeypatch.setattr(acp_client._Connection, "call", spied)
    claude = harnesses.Harness(
        "claude", "@agentclientprotocol/claude-agent-acp", "1", "claude-acp", (str(scripted),), "/"
    )
    claude = dataclasses.replace(claude, path=os.environ["PATH"])
    assert harnesses.check(claude).why is None
    offered[0] = {**MODES, "options": [*MODES["options"], {"value": "bypassPermissions"}]}
    said = harnesses.check(claude).why
    assert said is not None and "it needs a terminal sandbox" in said
    assert "it offers the modes Default, Auto, bypassPermissions" in said


def test_one_signed_out_in_its_sandbox_but_in_outside_it_is_told_where_its_login_is(monkeypatch):
    """A harness signed out within its sandbox on its person's own login, but signed in outside
    it, keeps its login where Durin keeps no copy of it (a vendor that moved its token, as
    Antigravity 1.5.29 did): it is told so, and how to sign it in by Durin, rather than to sign in
    again in a loop; on an account, or signed out outside it too, it is told only that it is
    signed out."""
    out = harnesses.Checked("it is not signed in", signed_out=True)
    started = []

    def opened(harness, fence=None, account=None, **settings):
        started.append(fence)
        return out if fence is not None else harnesses.Checked(None)

    monkeypatch.setattr(harnesses, "_started", opened)
    mine = harnesses.Harness("mine", "mine", "1", None, ("/m",), "/bin")
    fence = isolation.Fence(Path.home(), (), ())
    said = harnesses.check(mine, fence)
    assert said.signed_out and said.why.startswith(out.why)
    assert "signed in outside the sandbox" in said.why and "add mine --sign-in WAY" in said.why
    assert started == [fence, None]
    assert harnesses.check(mine, fence, logins.Account("work", Path("/w"))) == out
    monkeypatch.setattr(harnesses, "_started", lambda *args, **settings: out)
    assert harnesses.check(mine, fence) == out


def test_on_wsl_a_sign_in_opens_its_link_in_windows_browser_reading_none_of_it_as_words(
    tmp_path, monkeypatch
):
    """On WSL, where nothing opens a link, a harness signing in opens it in Windows' browser: by
    wslview where it is, else by PowerShell, given the link in a variable that WSL passes on, so
    that no word of the link is read as PowerShell's or the shell's. Elsewhere, or where a link
    opens already, nothing is laid."""
    kernel = tmp_path / "version"
    kernel.write_text("Linux version 6.6.87.2-microsoft-standard-WSL2\n")
    monkeypatch.setattr(harnesses, "KERNEL", kernel)
    windows, seen = tmp_path / "windows", tmp_path / "seen"
    windows.mkdir()
    for name in ("powershell.exe", "wslview"):
        program = windows / name
        program.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$0" "$@" "$DURIN_LINK" "$WSLENV" > {seen}\n'
        )
        program.chmod(0o755)
    link = "https://accounts.example/o?a=1&b=$(touch {pwned});'\"`id`"
    link = link.format(pwned=tmp_path / "pwned")

    def opened(path: str) -> list[str]:
        laid = tmp_path / "laid"
        shutil.rmtree(laid, ignore_errors=True)
        laid.mkdir()
        assert harnesses._opener(laid, path)
        environment = {"PATH": f"{laid}:{path}", "WSLENV": "USERPROFILE/p"}
        subprocess.run(["xdg-open", link], env=environment, check=True)
        return seen.read_text().splitlines()

    said = opened(str(windows))
    assert Path(said[0]).name == "wslview" and said[1] == link
    (windows / "wslview").unlink()
    said = opened(str(windows))
    assert Path(said[0]).name == "powershell.exe"
    assert said[1:] == [
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "Start-Process $env:DURIN_LINK",
        link,
        "USERPROFILE/p:DURIN_LINK/w",
    ]
    assert not (tmp_path / "pwned").exists()
    (windows / "xdg-open").symlink_to(windows / "powershell.exe")
    assert not harnesses._opener(tmp_path, str(windows))
    kernel.write_text("Linux version 6.12.115+deb13.1-cloud-amd64\n")
    assert not harnesses._opener(tmp_path, "/nowhere")


def test_a_claude_code_older_than_its_adapter_takes_gives_way_to_the_adapters_own(
    tmp_path, monkeypatch
):
    """An old one refuses the rules a turn gives it, so that its person's agents would run no turn:
    the adapter is named none and runs the one it came with. One that is new enough, or that does
    not say its version, is the person's own as before."""
    monkeypatch.setenv("HOME", str(tmp_path))
    for says, runs in (("2.1.99", False), ("2.1.327", True), ("2.2.0", True), ("no", True)):
        own = tmp_path / says / "claude"
        own.parent.mkdir()
        own.write_text(f"#!/bin/sh\necho '{says} (Claude Code)'\n")
        own.chmod(0o755)
        path = f"{own.parent}{os.pathsep}{os.defpath}"
        claude = harnesses.Harness("claude", "claude", "1", "claude-acp", ("/x",), path)
        _, environment, _ = harnesses.start(claude, None, None, tmp_path / "session")
        assert environment.get("CLAUDE_CODE_EXECUTABLE") == (str(own) if runs else None), says


def test_a_link_a_harness_opens_in_its_sandbox_is_opened_outside_it(tmp_path):
    """A sandbox holds no browser: a person who signs a harness in there still sees its page."""
    opens, opened = "open" if sys.platform == "darwin" else "xdg-open", tmp_path / "opened"
    (tmp_path / opens).write_text(f'#!/bin/sh\necho "$1" > {opened}\n')
    (tmp_path / opens).chmod(0o755)
    outside = {"PATH": f"{tmp_path}{os.pathsep}{os.defpath}"}
    link = "https://sign.in/?state=abc"
    with harnesses._browsing(tmp_path / "links", outside) as inside:
        subprocess.run([inside["BROWSER"], link], env=inside, check=True)
        deadline = time.monotonic() + 10
        while not (opened.exists() and opened.read_text()) and time.monotonic() < deadline:
            time.sleep(0.01)
    assert opened.read_text() == link + "\n"


def test_one_signed_out_is_added_saying_how_to_sign_in(monkeypatch):
    out = harnesses.Checked("it is not signed in", "x", "1", (("web", "Browser"),), signed_out=True)
    monkeypatch.setattr(harnesses, "check", lambda harness, fence=None, account=None: out)
    _, said = harnesses.add("mine", (sys.executable,), yes=True, fence=_bare)
    assert said.sign_in == (("web", "Browser"),) and len(harnesses.added()) == 1


def test_a_lab_waits_for_a_command_no_longer_than_its_harness_does():
    """Durin leaves every harness's default command fuse untouched (``BASH_DEFAULT_TIMEOUT_MS`` is
    absent across all harnesses), lifts Claude Code's 10-minute ceiling on explicit model
    ``timeout`` requests to 2 hours (``BASH_MAX_TIMEOUT_MS=7200000``), and disables Claude Code
    background tasks at the harness boundary."""
    assert not [
        name for held in harnesses.known() for name in held.env if "DEFAULT_TIMEOUT" in name
    ]
    assert not [
        name
        for held in harnesses.known()
        if held.word != "claude"
        for name in held.env
        if "TIMEOUT" in name
    ]
    expected = {
        "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
        "BASH_MAX_TIMEOUT_MS": "7200000",
    }
    claude_env = harnesses.facts("claude").env
    assert {k: claude_env[k] for k in expected} == expected
    assert "BASH_MAX_TIMEOUT_MS" in claude_code.SHELL


@pytest.mark.parametrize("word", [held.word for held in harnesses.known()])
def test_a_sessions_folder_says_the_harness_it_ran(tmp_path, monkeypatch, word):
    """Whoever reads a session reads its harness from the command it kept: the word its client was
    told, or the program it started, under its own name or as Node runs the package it is laid
    in."""
    monkeypatch.setenv("HOME", str(tmp_path))
    held = harnesses.facts(word)
    packaged = ("/bin/node", f"/laid/node_modules/{held.command}/dist/index.js")
    for start in ((f"/bin/{held.command}",), packaged):
        harness = harnesses.Harness(word, next(iter(held.names), word), "1", None, start, "")
        command, _, _ = harnesses.start(harness, None, None, tmp_path)
        (tmp_path / "command.json").write_text(json.dumps(command))
        assert adapter.at(tmp_path) is harness.program


def test_what_we_hold_of_a_harness_keeps_its_persons_accounts_out_of_a_lab(tmp_path, monkeypatch):
    """An agent is granted everything it asks, so Claude Code is opened with none of its person's
    settings and no server but those its client gives it, on a folder of its own that holds nothing
    of theirs, its login found where its person signed in, and Codex on a folder of its own that
    holds the copy of its person's login alone (``durin.harness.logins``), at the model and effort
    it runs at; found by the name a harness says of itself. Hermes, whose sessions of one folder
    share one program, has a folder of its own that links its person's."""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".codex").mkdir()
    for name in ("auth.json", "config.toml", "AGENTS.md", "hooks.json"):
        (tmp_path / ".codex" / name).write_text("theirs\n")
    (tmp_path / ".hermes").mkdir()
    (tmp_path / ".hermes/config.yaml").write_text("model: gemma4\n")
    claude = harnesses.Harness(
        "claude", "@agentclientprotocol/claude-agent-acp", "1", "claude-acp", ("/c",), "/bin"
    )
    command, environment, _ = harnesses.start(claude, "claude-haiku-5-5", None, tmp_path / "a")
    meta = json.loads(command[command.index("--meta") + 1])
    options = meta["claudeCode"]["options"]
    deny = options.pop("settings")["permissions"]["deny"]
    assert f"Read(/{logins.folder('claude')}/**)" in deny
    assert f"Edit(/{tmp_path}/.claude/.credentials.json)" in deny
    for tool in ("Read", "Edit", "MultiEdit", "Write", "Glob", "Grep", "NotebookEdit"):
        for protected in (
            tmp_path / "a" / adapter.HOME,
            tmp_path / "a/tmp/home",
            logins.folder("claude"),
            harnesses.FOLDERS.expanduser(),
            Path("/proc"),
        ):
            assert f"{tool}(/{protected})" in deny
            assert f"{tool}(/{protected}/**)" in deny
    assert options == {"settingSources": [], "strictMcpConfig": True}
    assert command[command.index("--model") + 1] == "claude-haiku-5-5"
    own = Path(environment["CLAUDE_CONFIG_DIR"])
    assert own.is_relative_to(tmp_path / "a") and not any(own.iterdir())
    assert environment["CLAUDE_SECURESTORAGE_CONFIG_DIR"] == ""
    codex = harnesses.Harness(
        "codex", "@agentclientprotocol/codex-acp", "1", "codex-acp", ("/x",), "/bin"
    )
    command, environment, _ = harnesses.start(codex, "gpt-6-luna", "low", tmp_path / "b")
    given = json.loads(environment["CODEX_CONFIG"])
    assert (given["model"], given["model_reasoning_effort"]) == ("gpt-6-luna", "low")
    # By the folder it works in, which Codex would else say on every turn that it does not trust;
    # and by none where there is no lab, as its plan's limits are read.
    trusted = {str((tmp_path / "b" / "lab").resolve()): {"trust_level": "trusted"}}
    assert given["projects"] == trusted
    unopened = harnesses._environment(codex, harnesses.facts("codex"), session=str(tmp_path))
    assert json.loads(unopened["CODEX_CONFIG"])["projects"] == {}
    own = Path(environment["CODEX_HOME"])
    assert own.is_relative_to(tmp_path / "b") and [path.name for path in own.iterdir()] == [
        "auth.json"
    ]
    copy = (own / "auth.json").resolve()
    assert copy.is_relative_to(logins.folder("codex")) and copy.read_text() == "theirs\n"
    assert command[command.index("--fails") + 1] == harnesses.facts("codex").fails
    # At its own default it is given no model and no effort.
    _, environment, _ = harnesses.start(codex, "codex:", None, tmp_path / "b")
    assert "model" not in json.loads(environment["CODEX_CONFIG"])
    hermes = harnesses.Harness("hermes", "hermes-agent", "1", None, ("/h", "acp"), "/bin")
    command, environment, _ = harnesses.start(hermes, "hermes:gemma4:12b", None, tmp_path / "c")
    assert command[command.index("--model") + 1] == "hermes:gemma4:12b"
    assert command[command.index("--word") + 1] == "hermes:"
    own = Path(environment["HERMES_HOME"])
    assert own.is_relative_to(tmp_path / "c")
    assert (own / "config.yaml").resolve() == tmp_path / ".hermes/config.yaml"


def test_a_harness_started_with_no_tools_of_its_own_keeps_none_in_any_room(tmp_path, monkeypatch):
    """Started for its MCP servers alone, a harness is opened with its own tools taken away and in a
    mode that asks for what is left, its other facts as they were; and the fence of each turn's
    room, laid over the command as it goes on with its thread, still refuses them."""
    monkeypatch.setenv("HOME", str(tmp_path))
    servers = [{"type": "http", "name": "program", "url": "http://127.0.0.1:1/mcp", "headers": []}]
    given = {"mcp_servers": servers, "local_tools": False}
    claude = harnesses.Harness("claude", "", "1", "claude-acp", ("/c",), "/bin")
    command, _, _ = harnesses.start(claude, None, None, tmp_path / "a", **given)
    options = json.loads(command[command.index("--meta") + 1])["claudeCode"]["options"]
    assert options["tools"] == [] and options["strictMcpConfig"] is True
    assert command[command.index("--mode") + 1] == "default"
    codex = harnesses.Harness("codex", "", "1", "codex-acp", ("/x",), "/bin")
    command, environment, _ = harnesses.start(codex, None, None, tmp_path / "b", **given)
    features = json.loads(environment["CODEX_CONFIG"])["features"]
    assert features["shell_tool"] is features["apps"] is False
    assert command[command.index("--mode") + 1] == "read-only"

    room = harnesses.RoomContract(writable=(tmp_path,))
    resumed, _ = harnesses.apply_contract(harnesses.resume(command, "t-1"), None, room)
    assert json.loads(resumed[resumed.index("--mcp-servers") + 1]) == servers
    policy = json.loads(resumed[resumed.index("--fence") + 1])
    assert policy["local_tools"] is False and policy["writable"] == [str(tmp_path)]


def test_a_codex_signed_out_with_no_login_file_says_its_agents_read_one(tmp_path, monkeypatch):
    """A person whose Codex keeps its login in the system keychain, which no agent's own folder
    reaches, is told that its agents read the file and how to keep it there; one who has the file
    is told only that it is signed out."""
    monkeypatch.setenv("HOME", str(tmp_path))
    out = harnesses.Checked("it refuses: Authentication required", signed_out=True)
    monkeypatch.setattr(harnesses, "_started", lambda *args, **settings: out)
    codex = harnesses.Harness(
        "codex", "@agentclientprotocol/codex-acp", "1", "codex-acp", ("/x",), "/bin"
    )
    said = harnesses.check(codex).why
    assert said.startswith(out.why) and 'cli_auth_credentials_store = "file"' in said
    # An unsigned-in account is told only that it is signed out, never to edit ~/.codex/config.toml.
    assert harnesses.check(codex, account=logins.Account("work", tmp_path / "work")) == out
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex/auth.json").write_text("{}\n")
    assert harnesses.check(codex) == out


def test_a_labs_home_shows_its_persons_but_their_shells_files(tmp_path, monkeypatch):
    """A harness finds its login where its person signed in; a login shell still has the lab's PATH,
    and Git none of their settings."""
    theirs, ours = tmp_path / "theirs", tmp_path / "ours"
    for name in (".claude", ".profile", ".bashrc", ".gitconfig", ".zshrc"):
        (theirs / name).mkdir(parents=True)
    ours.mkdir()
    (ours / ".profile").write_text("export PATH=/lab\n")
    monkeypatch.setenv("HOME", str(theirs))
    harnesses.home(ours)
    harnesses.home(ours)
    assert (ours / ".claude").resolve() == theirs / ".claude"
    assert sorted(path.name for path in ours.iterdir()) == [".claude", ".profile"]
    assert (ours / ".profile").read_text() == "export PATH=/lab\n"


def test_a_labs_home_shows_only_what_its_fence_reaches_and_its_logins_copy(tmp_path, monkeypatch):
    """Within a fence, a lab's home shows of its person's only what the fence reaches, so that its
    harness finds none of their servers, hooks or rules to start (an OpenCode agent started its
    person's MCP servers, 8 December 2026): a folder that holds some of it is a folder of links to
    that alone, one a home laid before as a link too. Fenced or not, the folder of a file of its
    login shows as the folder of its copy, where its harness renames a new one over it, and nothing
    else of its person's folder is there."""
    theirs, ours = tmp_path / "theirs", tmp_path / "ours"
    for path in (".config/cursor", ".config/opencode", ".local/share/opencode", ".codex"):
        (theirs / path).mkdir(parents=True)
    for path in (".config/cursor/auth.json", ".config/cursor/mcp.json", ".codex/config.toml"):
        (theirs / path).write_text("theirs\n")
    ours.mkdir()
    (ours / ".config").symlink_to(theirs / ".config")
    monkeypatch.setenv("HOME", str(theirs))
    login = (f"{theirs}/.config/cursor/auth.json", f"{theirs}/.local/share/opencode/")
    mine = harnesses.Harness("mine", "mine", "1", None, ("/m",), "", login=login)
    logins.keep("mine", login)
    copy = logins.folder("mine") / ".config/cursor"
    harnesses.home(ours, isolation.Fence(theirs, (), harnesses.reach(mine)[1]), mine)
    assert [path.name for path in (ours / ".config").iterdir()] == ["cursor"]
    assert (ours / ".config/cursor").readlink() == copy
    assert [path.name for path in copy.iterdir()] == ["auth.json"]
    assert (ours / ".local/share/opencode").readlink() == theirs / ".local/share/opencode"
    assert not (ours / ".codex").exists()
    unfenced = tmp_path / "unfenced"
    unfenced.mkdir()
    harnesses.home(unfenced, None, mine)
    assert (unfenced / ".config/cursor").readlink() == copy
    assert (unfenced / ".config/opencode").readlink() == theirs / ".config/opencode"


@pytest.mark.parametrize(
    ("platform", "variables", "kept"),
    [
        ("linux", {}, "1"),
        ("linux", {"AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "0"}, "0"),
        ("linux", {"DISPLAY": ":0"}, None),
        ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, None),
        ("darwin", {}, None),
    ],
)
def test_antigravity_keeps_its_token_in_a_file_on_linux_with_no_display(
    tmp_path, monkeypatch, platform, variables, kept
):
    """There is no desktop keyring for it to ask there, so that it neither signed in nor started: an
    agent's start and a sign-in each tell it so, unless its person says otherwise. A Mac's Keychain
    and a Linux desktop's keyring stay as they were, as does every other harness."""
    name = "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"
    monkeypatch.setenv("HOME", str(tmp_path))
    for each in ("DISPLAY", "WAYLAND_DISPLAY", name):
        monkeypatch.delenv(each, raising=False)
    for each, value in variables.items():
        monkeypatch.setenv(each, value)
    monkeypatch.setattr(
        harnesses, "sys", SimpleNamespace(platform=platform, executable=sys.executable)
    )
    google = harnesses.Harness(
        "antigravity", "Antigravity ACP Server", "1.6.4", None, ("/bin/agy", "acp"), "/bin"
    )
    _, agents, _ = harnesses.start(google, None, None, tmp_path / "a")
    given = (agents, harnesses._signing(google, None))
    assert [each.get(name) for each in given] == [kept] * 2
    # A `work` job, which is no program of Google's, is not given it.
    assert rmd._among(name, google.program.shell)
    other = harnesses.Harness("codex", "codex-acp", "1", None, ("/bin/codex",), "/bin")
    assert name not in harnesses.start(other, None, None, tmp_path / "b")[1]


def test_an_antigravity_agent_signs_in_as_its_person_did_on_none_of_their_gemini_settings(
    tmp_path, monkeypatch
):
    """Antigravity's ACP server keeps the way it signs in and its token in
    ``~/.gemini/antigravity-cli`` (``antigravity-acp`` before 1.5.29), beside the hooks and
    conversations of its person's own, and every Gemini program's settings, skills and plugins in
    the rest of ``~/.gemini``. Found by its registry id whatever name it says of itself, a lab of
    it finds that folder as the copies' (``durin.harness.logins``), holding the way and the token
    alone, sees nothing else of ``~/.gemini`` within its fence, and runs in its own mode, which
    asks before each tool and is granted each. Signed in with Google on a Mac, its token is the
    Keychain's, which it reads only where the empty ``~/.gemini/antigravity-unified-session`` is
    (1.5.31, 15 December 2026): a lab finds that file too."""
    theirs, ours = tmp_path / "theirs", tmp_path / "ours"
    for path in (".gemini/antigravity-cli/conversations", ".gemini/config"):
        (theirs / path).mkdir(parents=True)
    for name in ("settings.json", "antigravity-oauth-token", "acp-auth-state.json", "hooks.json"):
        (theirs / ".gemini/antigravity-cli" / name).write_text("theirs\n")
    (theirs / ".gemini/config/GEMINI.md").write_text("theirs\n")
    (theirs / ".gemini/antigravity-unified-session").touch()
    ours.mkdir()
    monkeypatch.setenv("HOME", str(theirs))
    google = harnesses.Harness(
        "antigravity", "Antigravity ACP Server", "1.5.29", "antigravity-acp", ("/a",), "/bin"
    )
    renamed = dataclasses.replace(google, name="Google's Next Name")
    assert google.facts == renamed.facts == harnesses.facts("antigravity")
    rows, _ = setups.persons([(google, None)])
    assert setups.serving(setups.said(rows), "antigravity:chosen", "high")["name"] == "antigravity"
    logins.keep("antigravity", harnesses.login(google))
    copy = logins.folder("antigravity") / ".gemini/antigravity-cli"
    harnesses.home(ours, isolation.Fence(theirs, (), harnesses.reach(google)[1]), google)
    assert sorted(path.name for path in (ours / ".gemini").iterdir()) == [
        "antigravity-cli",
        "antigravity-unified-session",
    ]
    assert (ours / ".gemini/antigravity-cli").readlink() == copy
    assert (ours / ".gemini/antigravity-unified-session").readlink() == copy.with_name(
        "antigravity-unified-session"
    )
    assert sorted(path.name for path in copy.iterdir()) == [
        "acp-auth-state.json",
        "antigravity-oauth-token",
        "settings.json",
    ]
    command, _, _ = harnesses.start(google, "antigravity:gemini-4-neon", None, tmp_path / "a")
    assert "--mode" not in command
    assert command[command.index("--model") + 1] == "antigravity:gemini-4-neon"


def test_a_declared_login_joins_its_harnesses_facts_and_nests_cleanly_in_a_labs_home(
    tmp_path, monkeypatch
):
    """A person's ``--login`` adds to what Durin knows of a harness rather than replacing it, so
    facts that arrive in a later release (such as macOS's Keychains and a harness's current token
    file) take effect even where the person declared files before. Outer files beside a nested
    login folder show as their own copies while the rest of the outer folder stays out."""
    theirs, ours = tmp_path / "theirs", tmp_path / "ours"
    for path in (".gemini/antigravity-cli", ".gemini/config", "Library/Keychains"):
        (theirs / path).mkdir(parents=True)
    (theirs / ".gemini/settings.json").write_text("outer\n")
    (theirs / ".gemini/antigravity-unified-session").touch()
    (theirs / ".gemini/antigravity-cli/antigravity-oauth-token").write_text("token\n")
    (theirs / ".gemini/config/GEMINI.md").write_text("private\n")
    ours.mkdir()
    monkeypatch.setenv("HOME", str(theirs))
    google = harnesses.Harness(
        "antigravity",
        "Antigravity ACP Server",
        "1.5.31",
        None,
        ("/local/agy", "acp"),
        "/bin",
        login=(str(theirs / ".gemini/settings.json"),),
    )
    named = harnesses.login(google)
    assert "~/Library/Keychains/" in named
    assert "~/.gemini/antigravity-cli/antigravity-oauth-token" in named
    assert "~/.gemini/antigravity-unified-session" in named
    assert str(theirs / ".gemini/settings.json") in named
    _, writable = harnesses.reach(google)
    assert theirs / "Library/Keychains" in writable
    logins.keep("antigravity", named)
    harnesses.home(ours, isolation.Fence(theirs, (), writable), google)
    assert not (ours / ".gemini").is_symlink()
    assert (ours / ".gemini/settings.json").read_text() == "outer\n"
    assert (ours / ".gemini/antigravity-unified-session").exists()
    assert (ours / ".gemini/antigravity-cli/antigravity-oauth-token").read_text() == "token\n"
    assert not (ours / ".gemini/config").exists()
    assert (ours / "Library/Keychains").readlink() == theirs / "Library/Keychains"


def test_initialize_advertises_what_a_sign_in_takes_only_when_requested():
    """A turn has no person to show a link to, so its agent is not told that it can ask for one."""
    turn = acp_client.initialize("1.0")
    assert not {"auth", "elicitation"} & turn["clientCapabilities"].keys()
    signing = acp_client.initialize("1.0", terminal_auth=True)
    assert signing["clientCapabilities"]["auth"] == {"terminal": True}
    assert signing["clientCapabilities"]["elicitation"] == {"url": {}}


def test_a_logins_copy_and_its_persons_file_each_take_the_others_newer(tmp_path, monkeypatch):
    """A token its person's own harness refreshes reaches the copy its agents share, and one an
    agent refreshes reaches its person, the newer written over the older; neither is ever removed,
    and its person's file is never made."""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".codex").mkdir()
    theirs = tmp_path / ".codex/auth.json"
    theirs.write_text("1")
    login = ("~/.codex/auth.json", "~/.absent/auth.json")
    logins.keep("codex", login)
    (copy,) = logins.copies("codex", login).values()
    assert copy.read_text() == "1" and copy.stat().st_mode & 0o777 == 0o600

    def written(path, text, at):
        path.write_text(text)
        os.utime(path, ns=(at, at))

    written(copy, "2", theirs.stat().st_mtime_ns + 10**9)
    logins.keep("codex", login)
    assert theirs.read_text() == "2"
    written(theirs, "3", copy.stat().st_mtime_ns + 10**9)
    logins.keep("codex", login)
    assert copy.read_text() == "3"
    theirs.unlink()
    logins.keep("codex", login)
    assert copy.read_text() == "3" and not theirs.exists()


def test_a_login_its_person_declares_is_kept_and_must_be_in_their_home(tmp_path, monkeypatch):
    """A harness its person says the login of, each file or folder, is added on it, keeps it when
    it is added again without one, and runs its agents in the sandbox (``reach``); a path outside
    their home is refused."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(
        harnesses, "check", lambda harness, fence=None, account=None: harnesses.Checked(None)
    )
    declared = ("~/.mine/auth.json", "~/.mine/data/")
    harnesses.add("mine", (sys.executable,), yes=True, login=declared, fence=_bare)
    login = (f"{tmp_path}/.mine/auth.json", f"{tmp_path}/.mine/data/")
    assert harnesses.added()[0].login == login
    harnesses.add("mine", (sys.executable,), yes=True, fence=_bare)
    (mine,) = harnesses.added()
    assert mine.login == login and harnesses.reach(mine) is not None
    with pytest.raises(harnesses.Refused, match="not in your home"):
        harnesses.add("mine", (sys.executable,), yes=True, login=["/etc/mine.json"], fence=_bare)


def test_a_harness_is_added_on_its_words_facts_before_it_says_its_name(tmp_path, monkeypatch):
    """A harness added by a word we hold facts of, which name it, is checked on those facts, and so
    in the fence their login gives its agents (``sandbox.fence``), before it has said its name:
    checked on none, Claude Code, Codex and OpenCode were started outside any sandbox, on their
    person's own settings, so the MCP servers named there started and outlived the check."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(
        harnesses, "check", lambda harness, fence=None, account=None: harnesses.Checked(None)
    )
    checked = {}

    def fence(harness: harnesses.Harness, **given) -> None:
        checked[harness.word] = harness.facts

    named = [each for each in harnesses.known() if each.names]
    for held in named:
        harnesses.add(held.word, (sys.executable,), yes=True, fence=fence)
    assert checked == {held.word: held for held in named}


def test_the_harness_whose_chat_runs_setup_is_told_by_its_shells_variable():
    assert harnesses.chat({"CLAUDECODE": "1"}) == "claude"
    assert harnesses.chat({"CODEX_SANDBOX": "seatbelt"}) == "codex"
    assert harnesses.chat({"ANTIGRAVITY_AGENT": "1"}) == "antigravity"
    assert harnesses.chat({"PATH": "/bin"}) is None


def _added(scripted, tmp_path, monkeypatch, model, fence=None, during=lambda: None):
    """A lab of two turns on a harness its person added by its word, one no release of ours knows,
    its turns within ``fence`` where one is given, and ``during`` called in each: how it ended, what
    its model was asked, and its session's folder."""
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    (tmp_path / "person").mkdir(exist_ok=True)
    mine, _ = harnesses.add("mine", (scripted_harness.COMMAND,), yes=True, fence=_bare)
    directory = tmp_path / "session"
    for name in ("lab", "client"):
        (directory / name).mkdir(parents=True)
    with messages.ScriptedMessagesServer(
        lambda request, turn: during() or [messages.text("Rested.")]
    ) as server:
        # What its registry entry would give it: here, where its model is.
        held = {"SCRIPTED_URL": server.base_url, "SCRIPTED_API_KEY": "placeholder"}
        held[scripted_harness.VARIABLE] = str(tmp_path / "agent")
        added = dataclasses.replace(mine, env=held)
        monkeypatch.setattr(harnesses, "added", lambda: (added,))
        lab = session_program.Lab(session_program.Network.of("off"), (), {}, 100, 2**30)
        session = session_program.Session(
            directory=directory,
            model=model,
            effort=None,
            prompt="Improve the program.",
            lab=lab,
            harness=mine.program.command,
        )
        wakes = iter([session_program.Message("wake", (("words", "Go on."),)), None])

        async def wake(failed):
            assert failed is None
            return next(wakes)

        session_program.write_texts(session)
        ended = asyncio.run(
            session_program.turns(
                session, wake=wake, fence=None if fence is None else lambda: fence
            )
        )
        return ended, server.requests, directory


@pytest.mark.parametrize("model", ["mine:one", "mine:"], ids=["a model", "its own default"])
def test_a_lab_on_an_added_harness_runs_and_goes_on_with_its_thread(
    scripted, tmp_path, monkeypatch, model
):
    """A lab on a person's computer runs the harness they added by its word: at the model its run
    names, or its own default, its wake goes on with its thread, and every reader reads its record
    by the word its command says."""
    ended, requests, directory = _added(scripted, tmp_path, monkeypatch, model)
    assert ended == session_program.Ended("exit", 0, None)
    assert len(requests) == 2
    program = adapter.at(directory)
    assert program is adapter.harness("mine") and adapter.thread_of(directory)
    assert len(adapter.rollouts(directory)) == 1


def test_a_labs_turns_run_within_its_fence_in_a_home_of_only_what_it_reaches(
    scripted, tmp_path, monkeypatch, sandbox
):
    """Each turn of a lab on its person's computer runs within the fence its host gives it as the
    turn starts (`durin.computer.sandbox`), in a home that shows of its person's only what the fence
    lets it reach, so that its harness finds its login and nothing else of theirs is there."""
    person = tmp_path / "person"
    for name in ("login", "papers"):
        (person / name).mkdir(parents=True)
    fence = isolation.Fence(
        home=person, readable=(Path(sys.executable).parent,), writable=(person / "login",)
    )
    ended, requests, directory = _added(scripted, tmp_path, monkeypatch, "mine:one", fence)
    assert ended == session_program.Ended("exit", 0, None)
    assert len(requests) == 2
    assert len(list(sandbox.iterdir())) == 2
    home = directory / "tmp" / "home"
    assert sorted(entry.name for entry in home.iterdir() if entry.is_symlink()) == ["login"]


def test_a_session_holds_its_computers_memory_while_its_turn_runs_and_none_at_rest(
    scripted, tmp_path, monkeypatch
):
    """What each of a computer's sessions holds is said of those with a turn running, by the run
    and the name their folder gives them."""
    seen = []
    _added(
        scripted,
        tmp_path,
        monkeypatch,
        "mine:one",
        during=lambda: seen.append(resources.sample(tmp_path.parent)["sessions"]),
    )
    assert len(seen) == 2
    for each in seen:
        assert each.keys() == {tmp_path.name} and each[tmp_path.name].keys() == {"session"}
        assert each[tmp_path.name]["session"] > 0
    assert resources.sample(tmp_path.parent)["sessions"] == {}


def test_a_lab_switched_to_another_effort_goes_on_with_its_thread(scripted, tmp_path, monkeypatch):
    """A message that wakes a lab may switch its model and effort: its next turn runs at them on
    the same thread, its record says each turn's, and its sent line says the switch. A switch to a
    model another harness runs is never made: its wake is told why, and the lab rests."""
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    (tmp_path / "person").mkdir()
    mine, _ = harnesses.add("mine", (scripted_harness.COMMAND,), yes=True, fence=_bare)
    directory = tmp_path / "session"
    for name in ("lab", "client"):
        (directory / name).mkdir(parents=True)
    with messages.ScriptedMessagesServer(
        lambda request, turn: [messages.text("Rested.")]
    ) as server:
        held = {"SCRIPTED_URL": server.base_url, "SCRIPTED_API_KEY": "placeholder"}
        held[scripted_harness.VARIABLE] = str(tmp_path / "agent")
        monkeypatch.setattr(harnesses, "added", lambda: (dataclasses.replace(mine, env=held),))
        lab = session_program.Lab(session_program.Network.of("off"), (), {}, 100, 2**30)
        session = session_program.Session(
            directory=directory,
            model="mine:one",
            effort="low",
            prompt="Improve the program.",
            lab=lab,
            harness=mine.program.command,
        )
        switch = session_program.Message("wake", (("words", "Go on."),), ("mine:one", "high"))
        other = session_program.Message("wake", (("words", "Go on."),), ("gpt-6-luna", None))
        wakes = iter([switch, other, None])
        told = []

        async def wake(failed):
            told.append(failed)
            return next(wakes)

        session_program.write_texts(session)
        ended = asyncio.run(session_program.turns(session, wake=wake))
    assert ended == session_program.Ended("exit", 0, None)
    assert len(server.requests) == 2
    (record,) = adapter.rollouts(directory)
    rows = map(json.loads, record.read_text().splitlines())
    ran = [(row["model"], row["effort"]) for row in rows if "model" in row]
    assert ran == [("mine:one", "low"), ("mine:one", "high")]
    sent = [
        json.loads(line) for line in (directory / session_program.SENT).read_text().splitlines()
    ]
    assert [line.get("switch") for line in sent] == [{"model": "mine:one", "effort": "high"}]
    assert told[:2] == [None, None] and "gpt-6-luna" in told[2]


def test_a_message_without_a_switch_reads_as_before():
    """A message's document says a switch only where it has one, and reads back whole."""
    plain = session_program.Message("wake", (("words", "Go on."),))
    assert plain.document == {"kind": "wake", "parts": [["words", "Go on."]]}
    switched = dataclasses.replace(plain, switch=("cursor:Auto", None))
    assert session_program.Message.of(switched.document) == switched
    assert session_program.Message.of(plain.document) == plain


def test_claude_meta_deny_includes_account_folder_and_resolved_symlink_variants(
    tmp_path, monkeypatch
):
    """Claude Code deny rules include account folders and symlink-resolved variants (such as macOS
    ``/var`` -> ``/private/var``) with Claude Code's ``//abs/path`` syntax intact."""
    real_base = tmp_path / "real"
    real_base.mkdir()
    link_base = tmp_path / "link"
    link_base.symlink_to(real_base)
    monkeypatch.setenv("HOME", str(link_base))
    account_dir = link_base / "acct"
    account_dir.mkdir()
    claude = harnesses.Harness(
        "claude", "@agentclientprotocol/claude-agent-acp", "1", "claude-acp", ("/c",), "/bin"
    )
    meta = harnesses._meta(claude, link_base / "session", logins.Account("work", account_dir))
    deny = set(meta["claudeCode"]["options"]["settings"]["permissions"]["deny"])
    for tool in ("Read", "Edit", "MultiEdit", "Write", "Glob", "Grep", "NotebookEdit"):
        assert f"{tool}(/{account_dir}/**)" in deny
        assert f"{tool}(/{account_dir.resolve()}/**)" in deny
        assert f"{tool}(/{link_base / 'session' / adapter.HOME}/**)" in deny
        assert f"{tool}(/{(link_base / 'session' / adapter.HOME).resolve()}/**)" in deny
        assert f"{tool}(//proc/**)" in deny


def test_acp_client_fence_enforces_paths_and_symlinks_on_request_permission(
    scripted, tmp_path, monkeypatch
):
    """When ``--fence`` is given, ``acp_client`` checks every ``session/request_permission`` target
    path (resolving symlinks) against readable/writable roots and protected folders, grants allowed
    requests once (never ``allow_always``), and refuses out-of-fence or symlink-escaped targets."""
    real_root = tmp_path / "private_root"
    work = real_root / "work"
    shared = real_root / "shared"
    protected = real_root / "native-home"
    outside = real_root / "outside"
    kept_dir = work / ".agents"
    for folder in (work, shared, protected, outside, kept_dir):
        folder.mkdir(parents=True)
    alias = tmp_path / "var_alias"
    alias.symlink_to(real_root)
    (work / "escape_file").symlink_to(outside / "secret.txt")
    (work / "escape_dir").symlink_to(outside)
    (work / "home_link").symlink_to(protected)

    fence = acp_client._Fence(
        {
            "readable": [str(alias / "shared")],
            "writable": [str(alias / "work")],
            "denied": [str(alias / "native-home"), "/proc"],
            "read_only": [str(alias / "work/.agents")],
        },
        cwd=alias / "work",
    )
    # Allowed reads & writes (including through symlinked root alias).
    assert fence.allows({"kind": "read", "rawInput": {"path": "ok.py"}})
    assert fence.allows({"kind": "edit", "rawInput": {"path": str(alias / "work/ok.py")}})
    assert fence.allows({"kind": "read", "rawInput": {"path": str(shared / "data.csv")}})
    assert fence.allows({"kind": "read", "rawInput": {"path": ".agents/readme.md"}})
    # Refused: write into read-only or readable-only, outside fence, protected, symlink escapes.
    assert not fence.allows({"kind": "edit", "rawInput": {"path": str(shared / "data.csv")}})
    assert not fence.allows({"kind": "edit", "rawInput": {"path": ".agents/hook.sh"}})
    assert not fence.allows({"kind": "read", "rawInput": {"path": str(outside / "secret.txt")}})
    assert not fence.allows({"kind": "read", "rawInput": {"path": "../outside/secret.txt"}})
    assert not fence.allows({"kind": "read", "rawInput": {"path": str(protected / "auth.json")}})
    assert not fence.allows({"kind": "read", "rawInput": {"path": "/proc/self/environ"}})
    assert not fence.allows({"kind": "read", "rawInput": {"path": "escape_file"}})
    assert not fence.allows({"kind": "edit", "rawInput": {"path": "escape_dir/new.txt"}})
    assert not fence.allows({"kind": "read", "rawInput": {"path": "home_link/tok"}})
    assert not fence.allows({"kind": "search", "rawInput": {"pattern": "/etc/*"}})
    assert not fence.allows({"kind": "search", "rawInput": {"pattern": "../outside/*"}})
    assert not fence.allows({"kind": "execute", "rawInput": {"command": "ls", "cwd": str(outside)}})
    assert fence.allows({"kind": "execute", "rawInput": {"command": "ls", "cwd": str(work)}})

    # End-to-end through real acp_client + scripted_harness: write inside work succeeds (using
    # allow_once), while write through symlink outside work is refused.
    def script(request, turn):
        if turn == 0:
            return [
                messages.tool("write", {"path": "good.txt", "text": "ok"}),
                messages.tool("write", {"path": "escape_dir/bad.txt", "text": "pwn"}),
            ]
        return [messages.text("Done.")]

    with messages.ScriptedMessagesServer(script) as server:
        monkeypatch.setenv("SCRIPTED_URL", server.base_url)
        policy = {
            "readable": [str(shared)],
            "writable": [str(work)],
            "denied": [str(protected), "/proc"],
            "read_only": [],
        }
        record = tmp_path / "record"
        ran = subprocess.run(
            [
                sys.executable,
                "-I",
                acp_client.__file__,
                "--record",
                str(record),
                "--fence",
                json.dumps(policy),
                "--",
                str(scripted),
            ],
            cwd=work,
            input="Go.",
            text=True,
            capture_output=True,
        )
    assert ran.returncode == 0, ran.stderr
    assert (work / "good.txt").read_text() == "ok"
    assert not (outside / "bad.txt").exists()
    (rec_path,) = record.glob("*.jsonl")
    rows = [json.loads(line) for line in rec_path.read_text().splitlines()]
    outcomes = [
        row["message"]["result"]["outcome"]
        for row in rows
        if row.get("from") == "client"
        and isinstance(row.get("message", {}).get("result"), dict)
        and "outcome" in row["message"]["result"]
    ]
    assert outcomes == [
        {"outcome": "selected", "optionId": "once"},
        {"outcome": "selected", "optionId": "no"},
    ]


@pytest.fixture
def remote(scripted, tmp_path, monkeypatch):
    """One real client process per turn whose session has a server of a run's, ``scripted_mcp``:
    what its model was asked, and the session's record."""
    monkeypatch.setenv(scripted_harness.RESUME, "1")
    work = tmp_path / "work"
    work.mkdir()

    def run(script, server, *given, settings=None):
        monkeypatch.setenv(scripted_harness.SETTINGS, json.dumps(settings or {}))
        said = {
            "type": "http",
            "name": "program",
            "url": server.url,
            "headers": [{"name": "Authorization", "value": f"Bearer {server.key}"}],
        }
        record = tmp_path / "record"
        with messages.ScriptedMessagesServer(script) as model:
            monkeypatch.setenv("SCRIPTED_URL", model.base_url)
            ran = subprocess.run(
                [sys.executable, "-I", acp_client.__file__, "--record", str(record)]
                + ["--mcp-servers", json.dumps([said]), *given, "--", str(scripted)],
                cwd=work,
                input="Go.",
                text=True,
                capture_output=True,
            )
        assert ran.returncode == 0, ran.stdout + ran.stderr
        (path,) = record.glob("*.jsonl")
        return model.requests, path

    return run


def _ended(path: Path) -> list[tuple[str, str]]:
    """How each tool call of a session's record ended, and what it answered."""
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    updates = [row["message"].get("params", {}).get("update") for row in rows if "message" in row]
    return [
        (update["status"], update["content"][-1]["content"]["text"])
        for update in updates
        if update and update["sessionUpdate"] == "tool_call_update"
    ]


@pytest.mark.parametrize(
    ("settings", "events"),
    [({"mcp_http": True}, False), ({}, False), ({}, True)],
    ids=["over HTTP", "by the bridge", "by the bridge, answered as events"],
)
def test_a_session_works_by_the_mcp_server_it_is_given_on_every_turn(remote, settings, events):
    """Whether its agent reaches one over HTTP or not, its model has what the server says of itself
    and its tools, on its first turn and as it goes on with its thread; what a tool answers, or that
    it failed, is in the session's record, which never holds the server's key."""

    def script(request, turn):
        path = {0: "src/lib.rs", 2: "none.rs"}.get(turn)
        return [
            messages.tool("mcp__program__read", {"path": path}) if path else messages.text("Ok")
        ]

    with ScriptedMcpServer({"src/lib.rs": "fn main() {}"}, "k-1", events=events) as server:
        first, path = remote(script, server, settings=settings)
        later, path = remote(script, server, "--thread", path.stem, settings=settings)
    assert len(first) == len(later) == 2
    for request in (*first, *later):
        assert request["system"].endswith(scripted_mcp_server.INSTRUCTIONS)
        assert "mcp__program__read" in [tool["name"] for tool in request["tools"]]
    assert _ended(path) == [("completed", "fn main() {}"), ("failed", "no such file")]
    assert "k-1" not in path.read_text()


def test_the_bridge_answers_a_request_its_server_does_not():
    """An agent waits for an answer to each request, so one the server refuses has the reason."""
    asked = {"jsonrpc": "2.0", "id": 7, "method": "tools/list"}
    with ScriptedMcpServer({}, "k-1") as server:
        ran = subprocess.run(
            [sys.executable, "-I", acp_client.__file__, "--mcp-http-bridge", server.url],
            input="".join(json.dumps(each) + "\n" for each in ({"method": "told"}, asked)),
            text=True,
            capture_output=True,
        )
    (answer,) = [json.loads(line) for line in ran.stdout.splitlines()]
    assert answer["id"] == 7 and "401" in answer["error"]["message"]


@pytest.mark.parametrize("local_tools", [True, False])
def test_the_fence_lets_a_servers_call_name_any_path_and_holds_the_agents_own(
    remote, tmp_path, monkeypatch, local_tools
):
    """What a call of the session's server names is the server's, so a fence grants it where it
    refuses the same path to a tool of the agent's own; and with ``local_tools`` false it refuses
    each of those, inside its folders too, should a model call one it is not offered."""
    monkeypatch.setenv(scripted_harness.LOCAL_TOOLS, str(int(local_tools)))
    outside = tmp_path / "outside.txt"

    def script(request, turn):
        if turn:
            return [messages.text("Done.")]
        return [
            messages.tool("mcp__program__read", {"path": str(outside)}),
            messages.tool("write", {"path": str(outside), "text": "out"}),
            messages.tool("write", {"path": "in.txt", "text": "in"}),
            messages.tool("shell", {"command": "echo ran"}),
        ]

    policy = {"writable": [str(tmp_path / "work")], "local_tools": local_tools}
    with ScriptedMcpServer({str(outside): "theirs"}, "k-1") as server:
        (request, _), path = remote(script, server, "--fence", json.dumps(policy))
    offered = {tool["name"] for tool in request["tools"]}
    assert offered == {"mcp__program__read", *(("shell", "write") if local_tools else ())}
    refused = ("failed", "its user refused this call")
    own = [("completed", "wrote in.txt"), ("completed", "ran\n")] if local_tools else [refused] * 2
    assert _ended(path) == [("completed", "theirs"), refused, *own]
    assert not outside.exists()


@pytest.mark.parametrize(
    ("call", "served"),
    [
        ({"name": "mcp__my_program__read", "rawInput": {"path": "/etc"}}, True),
        ({"name": "mcp__other__read", "title": "my program: read"}, False),
        # Codex's, which names no tool, and its asking for one of several at once.
        ({"title": "my_program: read", "rawInput": "called"}, True),
        ({"title": "MCP tool call approval", "rawInput": "asked"}, True),
        # A command whose words are those of a server's call, as its model may write one.
        ({"name": "Bash", "title": "my_program: read", "rawInput": "called"}, False),
        ({"title": "my_program: read", "rawInput": {"command": "my_program: read"}}, False),
    ],
)
def test_only_its_adapters_words_make_a_call_a_servers(tmp_path, call, served):
    """Claude Code's adapter and Codex's each say a server's call in words of their own, and no
    words a model writes in a call of another tool pass for them."""
    inputs = {
        "called": {"server": "my_program", "tool": "read", "arguments": {"path": "/etc"}},
        "asked": {"serverName": "my_program", "description": "Allow?", "schema": {}},
    }
    raw = call.get("rawInput")
    call = {**call, "kind": "execute", "rawInput": inputs[raw] if isinstance(raw, str) else raw}
    fence = acp_client._Fence({"local_tools": False}, tmp_path, ["my program"])
    assert fence.allows(call) is served


def test_the_fence_refuses_no_search_or_read_for_words_that_are_no_path(tmp_path):
    """An agent that may only read still greps for ``/api/v1``, reads with words of its own beside
    the path, and fetches a page; and none of these opens a path outside its fence."""
    work, outside = tmp_path / "work", tmp_path / "outside"
    for folder in (work / "x:", outside):
        folder.mkdir(parents=True)
    fence = acp_client._Fence({"readable": [str(work)]}, cwd=work)
    secret = str(outside / "secret.txt")
    for call in (
        {"kind": "search", "name": "Grep", "rawInput": {"pattern": "/api/v1"}},
        {"kind": "search", "name": "grep_search", "rawInput": {"pattern": "~/", "path": "."}},
        {"kind": "read", "rawInput": {"path": "a.py", "text": "why", "content": "the loop"}},
        {"kind": "search", "name": "find_replacements", "rawInput": {"path": "."}},
        {"kind": "fetch", "rawInput": {"uri": "https://example.org/../../page"}},
    ):
        assert fence.allows(call), call
    for call in (
        {"kind": "search", "name": "Grep", "rawInput": {"pattern": "a", "path": str(outside)}},
        {"kind": "search", "name": "Grep", "rawInput": {"pattern": "a", "glob": f"{outside}/*"}},
        {"kind": "search", "name": "Glob", "rawInput": {"pattern": f"{outside}/*"}},
        {"kind": "read", "rawInput": {"uri": f"file://{secret}"}},
        {"kind": "read", "rawInput": {"uri": f"FILE://{secret}"}},
        # The computer opens this one through the folder `x:`.
        {"kind": "read", "rawInput": {"path": "x://../../outside/secret.txt"}},
        {"kind": "other", "rawInput": {"path": "a.py", "content": "new"}},
        {"kind": "edit", "rawInput": {"path": "a.py"}},
    ):
        assert not fence.allows(call), call


@pytest.mark.parametrize(
    "holds",
    [
        ("@openai/codex-any/vendor/any/bin/codex", ".bin/codex"),
        ("@openai/codex-any/vendor/any/codex/codex", ".bin/codex"),
        (".bin/codex",),
    ],
    ids=["its program", "its program, as laid before", "npm's script"],
)
def test_a_person_with_no_codex_runs_the_one_its_adapter_came_with(tmp_path, monkeypatch, holds):
    """The desktop app alone puts no ``codex`` on a PATH. The doctor and a turn both name the one
    beside the adapter, whose commands' room reads it, with Node where it is a script; and a
    person's own ``codex`` still comes first."""
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    node = harnesses.ROOT / ".node/bin/node"
    packages = harnesses.ROOT / "codex/1/node_modules"
    for path in (node, *(packages / each for each in holds)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/usr/bin/env node\n")
        path.chmod(0o755)
    adapter_ = packages / "@agentclientprotocol/codex-acp/dist/index.js"
    adapter_.parent.mkdir(parents=True)
    adapter_.touch()
    name, start = "@agentclientprotocol/codex-acp", (str(node), str(adapter_))
    codex = harnesses.Harness("codex", name, "1", "codex-acp", start, str(tmp_path / "bin"))
    program = (packages / holds[0]).resolve()
    _, environment, path = harnesses.start(codex, None, None, tmp_path / "session")
    assert Path(environment["CODEX_PATH"]) == program
    read = [each.resolve() for each in harnesses.serves(codex)]
    assert any(program.is_relative_to(each) for each in read)
    script = program.parent.name == ".bin"
    assert (str(node.parent) in path.split(os.pathsep)) == script == (node.resolve() in read)
    own = tmp_path / "bin/codex"
    own.parent.mkdir()
    own.write_text("#!/bin/sh\n")
    own.chmod(0o755)
    _, environment, path = harnesses.start(codex, None, None, tmp_path / "session")
    assert environment["CODEX_PATH"] == str(own) and str(node.parent) not in path


def test_a_harness_starts_though_the_temporary_folder_of_this_process_has_gone(
    scripted, tmp_path, monkeypatch
):
    """A host outlives the temporary folder its shell was given. A check runs in Durin's own, open
    to its person alone, where what a killed process left goes after a day; or in the system's,
    where their home takes none."""
    monkeypatch.setenv("TMPDIR", str(tmp_path / "gone"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "gone"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(harnesses, "TEMPORARY", Path("~/state/tmp"))
    harness = harnesses.Harness("mine", "mine", "1", None, (str(scripted),), os.environ["PATH"])
    assert harnesses.check(harness).why is None
    place = tmp_path / "state/tmp"
    assert place.stat().st_mode & 0o777 == 0o700 and not any(place.iterdir())
    for name, age in (("left", 2 * harnesses.LEFT_SECONDS), ("used", 0)):
        (place / name).mkdir()
        os.utime(place / name, (time.time() - age,) * 2)
    with harnesses.temporary("one-") as one:
        assert Path(one).parent == place
        assert sorted(each.name for each in place.iterdir()) == [Path(one).name, "used"]
    shutil.rmtree(tmp_path / "state")
    (tmp_path / "state").touch()  # so that no folder can be made there
    with harnesses.temporary("one-") as one:
        assert Path(one).parent == Path("/var/tmp")


def test_what_a_read_or_a_search_asked_for_is_no_command_its_agent_typed():
    """A reader looks for the verbs an agent used in the commands it typed."""
    words = '{"pattern": "post --refs"}'
    for kind in ("read", "search", "edit"):
        assert acp.typed_commands({"name": kind, "arguments": words}) == []
    assert acp.typed_commands({"name": "execute", "arguments": "post hello"}) == ["post hello"]


def test_the_record_holds_a_tools_answer_once_and_reads_as_the_whole_message_does(tmp_path):
    """Claude Code's adapter says each answer of a tool three times. A session with a thousand
    helpers met its run's bound on what it keeps within half a day, most of it those copies. The
    record keeps the one its readers take, and any raw output that says something else."""
    answer = "12 passed in 0.31s"

    def update(call: str, **given) -> dict:
        said = {"sessionUpdate": "tool_call_update", "toolCallId": call, **given}
        return {"jsonrpc": "2.0", "method": "session/update", "params": {"update": said}}

    def shown(text: str) -> list[dict]:
        return [{"type": "content", "content": {"type": "text", "text": text}}]

    started = {"kind": "execute", "rawInput": {"command": "pytest"}, "status": "in_progress"}
    own = {"toolName": "Bash", "parentToolUseId": "helper"}
    messages = [
        update("one", **started),
        update("one", _meta={"claudeCode": {**own, "toolResponse": {"stdout": answer}}}),
        update(
            "one",
            status="completed",
            content=shown(f"```console\n{answer}\n```"),
            rawOutput=f"{answer}\n",
            _meta={"claudeCode": own},
        ),
        # What its content does not say stays: an exit code, and an answer with no content.
        update("two", **started),
        update("two", status="completed", content=shown("no tests"), rawOutput={"exit_code": 5}),
        update("three", **started),
        update("three", status="failed", rawOutput="it was stopped"),
    ]
    agent = subprocess.Popen(
        ["cat"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    client, record = acp_client._Connection(agent, quiet=True), tmp_path / "session.jsonl"
    client.named(record)
    agent.stdin.write(b"".join(json.dumps(each).encode() + b"\n" for each in messages))
    agent.stdin.close()
    client.reader.join(10)
    kept = [json.loads(line) for line in record.read_text().splitlines()]
    assert record.read_text().count(answer) == 1

    def read(rows: list[dict]) -> list[dict]:
        found = ({"document": row, "start": at, "end": at} for at, row in enumerate(rows))
        return list(acp.decode(found, source="session"))

    whole = [{**row, "message": said} for row, said in zip(kept, messages, strict=True)]
    assert read(kept) == read(whole)
    commands = [each["exit_code"] for each in read(kept) if each["kind"] == "command"]
    assert commands == [0, 5, None]


def test_acp_decode_distinguishes_user_message_chunk_from_prompt_turns():
    """Mid-turn or replayed ``user_message_chunk`` updates carry ``"chunk": True`` so downstream
    readers distinguish them from real ``session/prompt`` user turns."""
    rows = [
        {
            "from": "client",
            "message": {
                "id": 1,
                "method": "session/prompt",
                "params": {"prompt": [{"type": "text", "text": "Real user turn."}]},
            },
        },
        {
            "from": "agent",
            "message": {
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "user_message_chunk",
                        "content": {"type": "text", "text": "Replayed "},
                    }
                },
            },
        },
        {
            "from": "agent",
            "message": {
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "user_message_chunk",
                        "content": {"type": "text", "text": "chunk."},
                    }
                },
            },
        },
        {
            "from": "agent",
            "message": {
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Reply."},
                    }
                },
            },
        },
    ]
    records = [{"document": row, "start": i, "end": i + 1} for i, row in enumerate(rows)]
    messages_out = [e for e in acp.decode(records, source="s") if e["kind"] == "message"]
    assert [(m["role"], m["text"], m.get("chunk")) for m in messages_out] == [
        ("user", "Real user turn.", None),
        ("user", "Replayed chunk.", True),
        ("assistant", "Reply.", None),
    ]


def test_acp_decode_advances_pending_tool_call_timestamps_until_execution_starts():
    """Unstarted (``pending``) ACP tool calls advance their start timestamp across streamed input
    refinements, parallel tool calls, and model output chunks until execution actually begins
    (``in_progress``, ``session/request_permission``, or execution output), while preserving the
    full interval on a direct ``pending`` -> ``completed`` adapter."""

    def row_update(at: str, update: dict) -> dict:
        return {
            "at": at,
            "from": "agent",
            "message": {"method": "session/update", "params": {"update": update}},
        }

    # 1. Streamed pending -> partialRefinement -> refinement -> terminal_output_delta -> completed.
    streamed = [
        row_update(
            "2026-12-23T10:00:00Z",
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "c1",
                "kind": "execute",
                "status": "pending",
                "rawInput": {},
            },
        ),
        row_update(
            "2026-12-23T10:00:15Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "c1", "title": "work --cores 16"},
        ),
        row_update(
            "2026-12-23T10:00:45Z",
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "c1",
                "rawInput": {"command": "work --cores 16 -- python run.py"},
            },
        ),
        row_update(
            "2026-12-23T10:01:00Z",
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "c1",
                "_meta": {"terminal_output_delta": {"data": "running\n"}},
            },
        ),
        row_update(
            "2026-12-23T10:01:40Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "c1", "status": "completed"},
        ),
    ]
    events_1 = list(
        acp.decode(
            [{"document": r, "start": i, "end": i + 1} for i, r in enumerate(streamed)],
            source="s",
        )
    )
    (call_1,) = [e for e in events_1 if e["kind"] == "call"]
    (cmd_1,) = [e for e in events_1 if e["kind"] == "command"]
    assert call_1["timestamp"] == "2026-12-23T10:00:45Z"
    assert cmd_1["completed_at_ms"] - cmd_1["started_at_ms"] == 55_000

    # 2. pending -> in_progress -> completed.
    progressed = [
        row_update(
            "2026-12-23T10:00:00Z",
            {"sessionUpdate": "tool_call", "toolCallId": "c2", "kind": "edit", "status": "pending"},
        ),
        row_update(
            "2026-12-23T10:00:30Z",
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "c2",
                "status": "in_progress",
                "rawInput": {"path": "a.py"},
            },
        ),
        row_update(
            "2026-12-23T10:00:35Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "c2", "title": "editing a.py"},
        ),
        row_update(
            "2026-12-23T10:00:50Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "c2", "status": "completed"},
        ),
    ]
    events_2 = list(
        acp.decode(
            [{"document": r, "start": i, "end": i + 1} for i, r in enumerate(progressed)],
            source="s",
        )
    )
    (call_2,) = [e for e in events_2 if e["kind"] == "call"]
    (patch_2,) = [e for e in events_2 if e["kind"] == "patch"]
    assert call_2["timestamp"] == "2026-12-23T10:00:30Z"
    assert patch_2["completed_at_ms"] - patch_2["started_at_ms"] == 20_000

    # 3. Parallel tool calls + trailing agent_message_chunk before execution + permission request.
    parallel = [
        row_update(
            "2026-12-23T10:00:00Z",
            {"sessionUpdate": "tool_call", "toolCallId": "p1", "kind": "read", "status": "pending"},
        ),
        row_update(
            "2026-12-23T10:00:10Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "p1", "rawInput": {"path": "x"}},
        ),
        row_update(
            "2026-12-23T10:00:12Z",
            {"sessionUpdate": "tool_call", "toolCallId": "p2", "kind": "read", "status": "pending"},
        ),
        row_update(
            "2026-12-23T10:00:25Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "p2", "rawInput": {"path": "y"}},
        ),
        row_update(
            "2026-12-23T10:00:28Z",
            {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Reading both."},
            },
        ),
        {
            "at": "2026-12-23T10:00:29Z",
            "from": "agent",
            "message": {
                "method": "session/request_permission",
                "params": {"toolCall": {"toolCallId": "p1"}},
            },
        },
        row_update(
            "2026-12-23T10:00:31Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "p1", "status": "completed"},
        ),
        row_update(
            "2026-12-23T10:00:33Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "p2", "status": "completed"},
        ),
    ]
    calls_3 = {
        e["call_id"]: e["timestamp"]
        for e in acp.decode(
            [{"document": r, "start": i, "end": i + 1} for i, r in enumerate(parallel)],
            source="s",
        )
        if e["kind"] == "call"
    }
    assert calls_3 == {"p1": "2026-12-23T10:00:29Z", "p2": "2026-12-23T10:00:28Z"}

    # 4. Direct pending -> completed fallback retains its interval.
    direct = [
        row_update(
            "2026-12-23T10:00:05Z",
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "d1",
                "kind": "execute",
                "status": "pending",
                "rawInput": {"command": "true"},
            },
        ),
        row_update(
            "2026-12-23T10:00:08Z",
            {"sessionUpdate": "tool_call_update", "toolCallId": "d1", "status": "completed"},
        ),
    ]
    events_4 = list(
        acp.decode(
            [{"document": r, "start": i, "end": i + 1} for i, r in enumerate(direct)],
            source="s",
        )
    )
    (cmd_4,) = [e for e in events_4 if e["kind"] == "command"]
    assert cmd_4["completed_at_ms"] - cmd_4["started_at_ms"] == 3_000


def test_a_probe_names_a_timeout_only_when_its_timer_ended_the_program(monkeypatch):
    harness = harnesses.Harness("mine", "mine", "1", None, (sys.executable, "-c", "pass"), "")
    assert harnesses.check(harness).why == "it ended before it opened a session"
    monkeypatch.setattr(harnesses, "CHECK_SECONDS", 0.1)
    stuck = dataclasses.replace(
        harness, start=(sys.executable, "-c", "import time; time.sleep(30)")
    )
    assert harnesses.check(stuck).why == "did not open a session within 0.1s"
