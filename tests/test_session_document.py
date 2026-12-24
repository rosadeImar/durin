"""A session's document (`durin.session.session_program.Session.document`), which a person's
computer opens as the session our run made, under a root of its own."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from durin import _json as json
from durin.harness import codex
from durin.session import frames
from durin.session.session_program import Lab, Message, Network, Session


def _session(root: Path, provider: codex.Provider | None = None) -> Session:
    sessions = root / "codex-sessions"
    directory, folder = sessions / "0123", sessions / "islands" / "0" / "ada"
    return Session(
        directory=directory,
        model="gpt-6.1-sol",
        effort="high",
        prompt="Start from main.",
        task_brief="The task.",
        thread="thread-1",
        retry=Message("retry", (("words", "Go on."),)),
        restart=Message("restart", (("words", "Your computer stopped. Go on."),)),
        provider=provider,
        lab=Lab(
            network=Network(("pypi.org",), ("example.com",)),
            readable=(folder, Path("/task/data")),
            environment={
                "PYTHONPATH": os.pathsep.join((str(folder / "tools"), "/opt/site")),
                "MPLCONFIGDIR": str(folder / "lab" / "matplotlib"),
                "MPLBACKEND": "Agg",
            },
            cpu_percent=200,
            memory_bytes=2**30,
            writable=(folder / "lab" / ".git",),
            task=Path("/task"),
            python=(Path("/opt/compute/runtimes/abc/python/bin"),),
            path=("/task/bin",),
            cores=8,
            socket=directory / "socket",
        ),
    )


def test_a_computer_opens_the_session_the_run_made_under_its_own_root(tmp_path):
    ours, theirs = tmp_path / "run", tmp_path / "computer"
    session = _session(ours)
    clock = SimpleNamespace(remaining=60.0, check=lambda: None)

    document = json.loads(json.dumps(session.document(ours / "codex-sessions")))
    opened = Session.of(document, theirs / "codex-sessions", clock=clock)

    assert opened == replace(_session(theirs), clock=clock)
    # What lies outside the sessions folder is a path of the lab's world, the same at both ends.
    assert opened.lab.task == Path("/task")
    assert opened.lab.environment["PYTHONPATH"].endswith(os.pathsep + "/opt/site")


def test_a_sessions_document_never_holds_its_providers_key(tmp_path):
    provider = codex.Provider("https://proxy.example", "sk-the-key")
    session = _session(tmp_path, provider)

    assert "sk-the-key" not in json.dumps(session.document(tmp_path / "codex-sessions"))


@pytest.mark.parametrize("directory", ["/home/person", "../person", "0123/../.."])
def test_a_computer_refuses_a_session_folder_outside_its_root(tmp_path, directory):
    """A computer lays and writes a session's folder, so one its document names outside the root it
    opens it under is refused before anything is laid."""
    document = json.loads(json.dumps(_session(tmp_path).document(tmp_path / "codex-sessions")))
    document["directory"] = directory
    with pytest.raises(ValueError, match="no path below"):
        Session.of(document, tmp_path / "computer")


def test_sandbox_required_round_trips_and_defaults_false_when_omitted(tmp_path):
    """``sandbox_required`` keeps wire 4 backward-compatible: omitted when false, defaulting to
    False when absent on older wire payloads, and preserved when true."""
    base = _session(tmp_path)
    doc_default = json.loads(json.dumps(base.document(tmp_path / "codex-sessions")))
    assert "sandbox_required" not in doc_default["lab"]
    assert Session.of(doc_default, tmp_path / "computer").lab.sandbox_required is False

    required = replace(base, lab=replace(base.lab, sandbox_required=True))
    doc_req = json.loads(json.dumps(required.document(tmp_path / "codex-sessions")))
    assert doc_req["lab"]["sandbox_required"] is True
    assert Session.of(doc_req, tmp_path / "computer").lab.sandbox_required is True


def test_what_an_agents_helpers_wrote_stays_on_the_computer_and_its_own_thread_comes_up(tmp_path):
    """On a run's machine Claude Code's own thread, which prices the session, comes up beside the
    record. Its helpers' threads were half of what an agent with a thousand of them sent up, and
    nothing reads them: what they used is in its thread's own counts."""
    session = replace(_session(tmp_path), model="claude-opus-5-5")
    home = session.directory / "native-home"
    thread = home / "claude/projects/-lab/thread-1.jsonl"
    own = (home / "acp/thread-1.jsonl", thread, thread.parent / "thread-1/tool-results/1.txt")
    for path in own:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n")
    helper = thread.parent / "thread-1/subagents/agent-1.jsonl"
    helper.parent.mkdir()
    helper.write_text("{}\n")
    assert sorted(path for _, path in frames.up_files(session, tmp_path)) == sorted(own)


def test_dead_peer_reads_is_absent_from_frames_up():
    from durin.session import frames

    assert "tmp/peer-reads.jsonl" not in frames.UP
