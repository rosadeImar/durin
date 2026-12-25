"""A thread's turns on a person's computer (``durin.session.threads``), as its host is asked for
them and for a harness's sign-in on its one connection to the relay
(``durin.computer.host._Control``), and a lab's end where its folder holds no Git, whose promises
the people of a thread rely on: a turn runs its harness as a lab's turn does and says what its
agent says as it comes, then its session and usage; a later turn goes on with its session where
this computer holds it, and opens a new one where it does not; a turn that meets its plan's limit
goes on on another account; a cancelled turn stops its harness; nothing that leaves the computer
holds a token of a shape Durin knows; a turn works only in a folder of its person's home, never
above it, at it or in a hidden one; one turn of a thread and one sign-in of a login run at a time,
and each is answered in the relay's words; and a lab whose folder holds no Git ends saying nothing
of Git. The scripted agent stands for every harness and the scripted Messages server for its model:
no network."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from support import scripted_harness
from support import scripted_messages_server as messages

from durin.computer import host, sandbox, setups
from durin.harness import acp_client, harnesses
from durin.session import isolation, mask, session_program, threads

TOKEN = "sk-ant-api03-" + "A" * 20 + "B" * 20


def _bare(harness: harnesses.Harness, **given) -> None:
    """No fence: what a harness is added as, not where its agents run."""


@pytest.fixture
def person(tmp_path, monkeypatch) -> Path:
    """A person's home, with the scripted agent on its shell's PATH."""
    program = scripted_harness.install(tmp_path / "scripted")
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv(scripted_harness.VARIABLE, str(tmp_path / "agent"))
    home = tmp_path / "person"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@contextlib.contextmanager
def _mine(tmp_path, monkeypatch, script):
    """The scripted agent added as ``mine``, its model the scripted Messages server answering by
    ``script``: the server."""
    added, _ = harnesses.add("mine", (scripted_harness.COMMAND,), yes=True, fence=_bare)
    with messages.ScriptedMessagesServer(script) as server:
        held = {
            "SCRIPTED_URL": server.base_url,
            "SCRIPTED_API_KEY": "placeholder",
            scripted_harness.VARIABLE: str(tmp_path / "agent"),
        }
        mine = dataclasses.replace(added, env=held)
        monkeypatch.setattr(harnesses, "added", lambda: (mine,))
        yield server


def _turn(prompt: str = "What is here?", **given) -> threads.Turn:
    return threads.Turn(
        **{"thread": "t1", "turn": "u1", "harness": "mine", "prompt": prompt, **given}
    )


def _ran(turn: threads.Turn, root: Path, **given) -> list[dict]:
    events: list[dict] = []
    threads.run(turn, root, emit=events.append, **given)
    return events


def _kinds(events: list[dict]) -> list[str]:
    return [event["event"] for event in events]


def _words(events: list[dict]) -> str:
    return "".join(event["text"] for event in events if event["event"] == "chunk")


def test_a_turn_says_what_its_agent_says_then_its_session_and_usage(person, tmp_path, monkeypatch):
    """A thread's turn runs its harness as a lab's turn does, in its thread's own folder where it
    names none: it says it started, with the session its harness opened, each tool its agent calls
    and its words as they come, then that it is done, with its session and the usage its harness
    says."""

    def script(request, turn):
        if turn == 0:
            return [messages.tool("shell", {"command": "pwd > where.txt"})]
        return [messages.text("It holds "), messages.text("one file.")]

    with _mine(tmp_path, monkeypatch, script) as server:
        events = _ran(_turn(), tmp_path / "root")
    assert _kinds(events)[0] == "started" and _kinds(events)[-1] == "done"
    session = events[0]["session_id"]
    assert {"event": "tool", "name": "pwd > where.txt"} in events
    assert _kinds(events).index("tool") < _kinds(events).index("chunk")
    assert _words(events) == "It holds one file."
    assert events[-1]["session_id"] == session
    assert events[-1]["usage"]["inputTokens"] == sum(each["input_tokens"] for each in server.usages)
    work = tmp_path / "root" / threads.THREADS / "t1" / threads.WORK
    assert (work / "where.txt").read_text().strip() == str(work)
    # No Git, and so nothing said of it.
    assert not (work / ".git").exists()


@pytest.mark.skipif(
    sys.platform != "linux" or isolation.unsandboxed() is not None, reason="no room here"
)
def test_a_sandboxed_turn_leaves_nothing_of_its_own_in_its_persons_folder(
    person, tmp_path, monkeypatch
):
    """A thread may work in a project of its person's, where their own harnesses read the names its
    sandbox shuts: what it made there to shut them goes as the turn ends, and what was there, or
    the turn made, stays."""
    project = person / "project"
    (project / ".claude").mkdir(parents=True)
    (project / ".mcp.json").write_text("theirs")

    def fence(harness, login, writable):
        return isolation.Fence(
            person,
            (*session_program.installed(), tmp_path / "scripted"),
            (*writable, tmp_path / "agent"),
            empty=tuple(project / name for name in harnesses.WORKSPACE_CONTROL_MASK),
        )

    def script(request, turn):
        if turn == 0:
            return [messages.tool("shell", {"command": "ls -A > found.txt"})]
        return [messages.text("Done.")]

    (tmp_path / "agent").mkdir(exist_ok=True)
    with _mine(tmp_path, monkeypatch, script):
        events = _ran(_turn(cwd="project"), tmp_path / "root", fence=fence)
    assert _kinds(events)[-1] == "done", events
    found = (project / "found.txt").read_text().split()
    assert set(harnesses.WORKSPACE_CONTROL_MASK) <= set(found)
    assert {path.name for path in project.iterdir()} == {".claude", ".mcp.json", "found.txt"}
    assert (project / ".mcp.json").read_text() == "theirs"


def test_a_later_turn_goes_on_with_its_session_where_this_computer_holds_it(
    person, tmp_path, monkeypatch
):
    """A turn that names its thread's session goes on with it, its agent given what came before and
    saying only what is new; one that names a session this computer does not hold opens a new one
    and says so, as it would a first."""
    with _mine(tmp_path, monkeypatch, lambda request, turn: [messages.text(f"Answer {turn}.")]):
        first = _ran(_turn("One?"), tmp_path / "root")
        session = first[-1]["session_id"]
        second = _ran(_turn("Two?", turn="u2", session_id=session), tmp_path / "root")
        assert second[0] == {"event": "started", "session_id": session}
        assert _words(second) == "Answer 1." and second[-1]["session_id"] == session
        elsewhere = _ran(_turn("Three?", turn="u3", session_id="from-elsewhere"), tmp_path / "root")
        assert elsewhere[0]["session_id"] not in (session, "from-elsewhere")
        assert _words(elsewhere) == "Answer 0." and _kinds(elsewhere)[-1] == "done"


def test_a_turn_that_meets_its_limit_goes_on_from_its_session_on_another_account(
    person, tmp_path, monkeypatch
):
    """A turn whose harness fails is given to its host's failover in its harness's words; where it
    names another account, the turn goes on at once on it, from the session it began, saying it
    started only once; where it names none, the turn ends in those words."""
    asked: list[tuple] = []

    def script(request, turn):
        return 429 if len(asked) == 0 else [messages.text("Done on work.")]

    with _mine(tmp_path, monkeypatch, script):
        work = harnesses.add_account("mine", "work")

        def failover(account, words):
            asked.append((account, words))
            return threads.Moved("work") if len(asked) == 1 else None

        events = _ran(_turn(), tmp_path / "root", failover=failover)
    assert [account for account, _ in asked] == [None]
    assert "429" in asked[0][1]
    assert _kinds(events).count("started") == 1 and _kinds(events)[-1] == "done"
    assert _words(events) == "Done on work."
    assert events[-1]["session_id"] == events[0]["session_id"]
    assert work.folder.is_dir()
    with _mine(tmp_path, monkeypatch, lambda request, turn: 429):
        events = _ran(_turn(turn="u2"), tmp_path / "root", failover=lambda account, words: None)
    assert _kinds(events)[-1] == "error" and "429" in events[-1]["why"]
    assert events[-1]["session_id"] == events[0]["session_id"]


def test_stop_process_accepts_a_group_waiting_to_be_reaped_on_a_mac():
    """Once the leader has ended, signalling the group can report PermissionError on a Mac."""
    running = isolation.launch_process([sys.executable, "-c", ""])
    running.process.communicate()
    with patch.object(os, "killpg", side_effect=PermissionError) as killpg:
        isolation.stop_process(running)
    killpg.assert_called_once_with(running.process.pid, signal.SIGKILL)


def test_a_cancelled_turn_stops_its_harness_and_says_so(person, tmp_path, monkeypatch):
    """A turn cancelled while its model answers stops its harness and all it started, and says it
    was cancelled, with its session."""
    asked, released = threading.Event(), threading.Event()
    groups: list[int] = []
    launch = isolation.launch_process

    def launched(*args, **kwargs):
        running = launch(*args, **kwargs)
        groups.append(running.process.pid)
        return running

    monkeypatch.setattr(isolation, "launch_process", launched)

    def script(request, turn):
        asked.set()
        released.wait(30)
        return [messages.text("Too late.")]

    cancel = threading.Event()
    with _mine(tmp_path, monkeypatch, script):
        threading.Thread(target=lambda: asked.wait(30) and cancel.set(), daemon=True).start()
        began = time.monotonic()
        events = _ran(_turn(), tmp_path / "root", cancel=cancel)
        released.set()
    assert time.monotonic() - began < 20
    assert events[-1] == {
        "event": "error",
        "why": threads.CANCELLED,
        "session_id": events[0]["session_id"],
    }
    deadline = time.monotonic() + 5
    while True:
        try:
            os.killpg(groups[0], 0)
        except (ProcessLookupError, PermissionError):
            break
        assert time.monotonic() < deadline, "its harness outlived its turn"
        time.sleep(0.05)


def test_no_text_that_leaves_holds_a_token_even_one_its_words_split(person, tmp_path, monkeypatch):
    """A token the agent's words carry is masked whole in what is said, though two chunks split it,
    and the mask is kept in its thread's folder; so is one in why a turn could not start."""
    with _mine(
        tmp_path,
        monkeypatch,
        lambda request, turn: [
            messages.text(f"Your key is {TOKEN[:24]}"),
            messages.text(f"{TOKEN[24:]} - keep it."),
        ],
    ):
        events = _ran(_turn(), tmp_path / "root")
    assert _words(events) == f"Your key is {'*' * len(TOKEN)} - keep it."
    assert "A" * 10 not in json.dumps(events) and "B" * 10 not in json.dumps(events)
    folder = tmp_path / "root" / threads.THREADS / "t1"
    assert (folder / mask.MASKED).read_text().count('"length"') == 1
    events = _ran(_turn(cwd=f"/{TOKEN}"), tmp_path / "root")
    assert _kinds(events) == ["error"] and TOKEN not in events[0]["why"]
    assert "*" * len(TOKEN) in events[0]["why"]


@pytest.mark.parametrize(
    "cwd", ["../outside", "/etc", "projects/../../outside", ".ssh", "projects/.git", ".", "a\\b"]
)
def test_a_turn_works_only_in_a_folder_of_its_persons_home(person, tmp_path, cwd):
    """A turn's folder is one of its person's home by its path there: one that is absolute, climbs
    out, is hidden or is the home itself is refused, and nothing is made for it."""
    with pytest.raises(ValueError):
        threads.working(cwd, tmp_path / "own", person)
    assert not (tmp_path / "outside").exists() and not (tmp_path / "own").exists()


def test_a_turns_folder_is_made_in_its_persons_home_and_no_link_leads_it_out(person, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (person / "elsewhere").symlink_to(outside)
    with pytest.raises(ValueError, match="leads out of your home"):
        threads.working("elsewhere/work", tmp_path / "own", person)
    assert not (outside / "work").exists()
    secret = person / ".ssh"
    secret.mkdir()
    (person / "sneaky").symlink_to(secret)
    with pytest.raises(ValueError, match="hidden folder"):
        threads.working("sneaky/work", tmp_path / "own", person)
    assert not (secret / "work").exists()
    assert threads.working("projects/demo", tmp_path / "own", person) == person / "projects/demo"
    assert (person / "projects/demo").is_dir()
    assert threads.working(None, tmp_path / "own", person) == tmp_path / "own"


def test_a_turn_runs_its_agent_in_the_folder_it_names(person, tmp_path, monkeypatch):
    """A turn that names a folder of its person's home runs its agent there."""
    with _mine(
        tmp_path,
        monkeypatch,
        lambda request, turn: (
            [messages.tool("shell", {"command": "pwd > where.txt"})]
            if turn == 0
            else [messages.text("Here.")]
        ),
    ):
        events = _ran(_turn(cwd="projects/demo"), tmp_path / "root")
    assert _kinds(events)[-1] == "done"
    assert (person / "projects/demo/where.txt").read_text().strip() == str(person / "projects/demo")
    events = _ran(_turn(turn="u2", cwd="../outside"), tmp_path / "root")
    assert _kinds(events) == ["error"] and "climbs out" in events[0]["why"]


@pytest.mark.parametrize(
    ("said", "why"),
    [
        ({"thread": "../t1"}, "no thread's name"),
        ({"turn": ""}, "names its turn"),
        ({"prompt": 3}, "names its prompt"),
        ({"model": ["one"]}, "model is text"),
    ],
)
def test_a_turn_that_names_no_thread_turn_or_prompt_is_refused(said, why):
    whole = {"thread": "t1", "turn": "u1", "harness": "mine", "prompt": "Hi", **said}
    with pytest.raises(ValueError, match=why):
        threads.Turn.of(whole)


class _Told:
    """A computer's one connection as ``_Control`` tells it, each message kept."""

    def __init__(self) -> None:
        self.told: list[dict] = []

    async def tell(self, document) -> None:
        self.told.append(dict(document))

    async def until(self, found, seconds: float = 30.0) -> list[dict]:
        async with asyncio.timeout(seconds):
            while not found(self.told):
                await asyncio.sleep(0.02)
        return self.told


def _events(told: list[dict], kind: str, **tags) -> list[dict]:
    return [
        document[kind]
        for document in told
        if kind in document and all(document[kind].get(key) == value for key, value in tags.items())
    ]


def test_a_computer_runs_a_threads_turn_as_the_relay_asks_and_says_each_event_in_its_words(
    person, tmp_path, monkeypatch
):
    """Asked for a thread's turn on its one connection, a person's computer runs it and says each
    event as ``thread_event``, its thread and turn beside it; asked for another turn of that thread
    while one runs, it says that one is under way; told to cancel a turn, it stops it."""
    asked, released = threading.Event(), threading.Event()

    def script(request, turn):
        if "Wait." in json.dumps(request["messages"][-1]):
            asked.set()
            released.wait(30)
        return [messages.text("Hello there.")]

    async def scripted() -> list[dict]:
        computer = _Told()
        control = host._Control(computer, tmp_path / "root")
        turn = {
            "thread": "t1",
            "turn": "u1",
            "harness": "mine",
            "model": None,
            "session_id": None,
            "prompt": "Hi",
            "cwd": None,
            "system": "Be brief.",
        }
        await control.take({"thread_turn": turn})
        await computer.until(lambda told: _events(told, "thread_event", turn="u1", event="done"))
        # The last event can arrive before the host clears the turn.
        await computer.until(lambda _: not control.busy(), seconds=5)
        session = _events(computer.told, "thread_event", event="started")[0]["session_id"]
        await control.take(
            {"thread_turn": {**turn, "turn": "u2", "prompt": "Wait.", "session_id": session}}
        )
        await asyncio.to_thread(asked.wait, 30)
        await control.take({"thread_turn": {**turn, "turn": "u3"}})
        await control.take({"thread_cancel": {"thread": "t1", "turn": "u2"}})
        await computer.until(lambda told: _events(told, "thread_event", turn="u2", event="error"))
        released.set()
        await computer.until(lambda _: not control.busy(), seconds=5)
        control.close()
        return computer.told

    with _mine(tmp_path, monkeypatch, script) as server:
        told = asyncio.run(scripted())
    first = _events(told, "thread_event", turn="u1")
    session = first[0]["session_id"]
    assert first[0] == {"thread": "t1", "turn": "u1", "event": "started", "session_id": session}
    assert {each["event"] for each in first[1:-1]} == {"chunk"}
    assert all({"thread": "t1", "turn": "u1"}.items() <= each.items() for each in first)
    assert _words(first) == "Hello there."
    assert first[-1]["event"] == "done" and first[-1]["session_id"] == session
    assert set(first[-1]) == {"thread", "turn", "event", "session_id", "usage"}
    assert "Be brief." in server.requests[0]["system"]
    assert _events(told, "thread_event", turn="u3") == [
        {
            "thread": "t1",
            "turn": "u3",
            "event": "error",
            "why": "a turn of this thread is under way here already",
        }
    ]
    second = _events(told, "thread_event", turn="u2")
    assert second[0] == {"thread": "t1", "turn": "u2", "event": "started", "session_id": session}
    assert second[-1] == {
        "thread": "t1",
        "turn": "u2",
        "event": "error",
        "why": threads.CANCELLED,
        "session_id": session,
    }


def test_a_computer_tries_each_seat_once_on_the_first_ready_login_without_a_prompt(
    person, tmp_path, monkeypatch
):
    mine, _ = harnesses.add("mine", (scripted_harness.COMMAND,), yes=True, fence=_bare)
    work = harnesses.add_account("mine", "work")
    rows, _ = setups.persons(
        [(mine, harnesses.Checked("signed out"))], {"mine": [(work, harnesses.Checked(None))]}
    )
    fenced = []
    methods = []
    call = acp_client._Connection.call

    def spied(self, method, params):
        methods.append(method)
        return call(self, method, params)

    def fence(harness, *, account):
        fenced.append((harness.word, account))
        return None

    monkeypatch.setattr(sandbox, "fence", fence)
    monkeypatch.setattr(acp_client._Connection, "call", spied)
    good = {"model": "mine:one", "effort": "high"}
    bad = {"model": "mine:one", "effort": TOKEN}
    missing = {"model": "mine:absent", "effort": None}

    async def scripted():
        computer = _Told()
        control = host._Control(computer, tmp_path, host._Limits(rows))
        await control.take({"try": {"session": "s", "seats": [good, bad, good, missing]}})
        await computer.until(
            lambda told: told and told[-1].get("try_event", {}).get("event") == "done"
        )
        control.close()
        return _events(computer.told, "try_event", session="s")

    events = asyncio.run(scripted())
    assert events.pop() == {"session": "s", "event": "done"}
    assert len(events) == 3 and {"session": "s", **good, "why": None} in events
    assert any("low, high" in (each["why"] or "") for each in events)
    assert any("holds one" in (each["why"] or "") for each in events)
    assert TOKEN not in str(events)
    assert fenced == [("mine", work)] * 3
    assert methods.count("session/new") == 3 and "session/prompt" not in methods


def test_a_computer_signs_a_harness_in_as_the_relay_asks_one_at_a_time_of_each_login(
    tmp_path, monkeypatch
):
    """Asked to sign a harness in on its one connection, a person's computer signs it in with no
    screen (``harnesses.sign_in_headless``) and says each event as ``sign_in_event``, masked; it
    gives it the lines its person pastes, stops it as they cancel, and signs one login in at a
    time, saying so of another asked meanwhile."""
    given: list[tuple] = []

    def signing(word, way, name, *, emit, adding, read_input, timeout, cancel, fence=None):
        assert fence is sandbox.fence
        given.append((word, way, name, adding))
        emit({"event": "device_code", "url": "https://fake.example/device", "code": "ABCD-EFGH"})
        emit({"event": "prompt", "text": "Paste the code:"})
        pasted = read_input()
        if cancel.is_set():
            emit({"event": "error", "why": "its sign-in was cancelled"})
            return
        emit({"event": "output", "text": f"took {pasted}, your key {TOKEN}"})
        emit({"event": "signed_in"})

    monkeypatch.setattr(harnesses, "sign_in_headless", signing)

    async def scripted() -> list[dict]:
        computer, listed = _Told(), asyncio.Event()
        control = host._Control(computer, tmp_path / "root", relist=listed)
        asking = {"session": "s1", "word": "codex", "way": "device", "account": None}
        await control.take({"sign_in": asking})
        await computer.until(lambda told: _events(told, "sign_in_event", event="prompt"))
        await control.take({"sign_in": {**asking, "session": "s2"}})
        await control.take({"sign_in": {**asking, "session": "s3", "account": "work", "add": True}})
        await control.take({"sign_in_input": {"session": "s1", "text": "123456"}})
        await computer.until(
            lambda told: _events(told, "sign_in_event", session="s1", event="signed_in")
        )
        await asyncio.wait_for(listed.wait(), timeout=5)
        await computer.until(
            lambda told: _events(told, "sign_in_event", session="s3", event="prompt")
        )
        await control.take({"sign_in_cancel": {"session": "s3"}})
        await computer.until(
            lambda told: _events(told, "sign_in_event", session="s3", event="error")
        )
        control.close()
        return computer.told

    told = asyncio.run(scripted())
    assert given == [("codex", "device", None, False), ("codex", "device", "work", True)]
    assert _events(told, "sign_in_event", session="s1") == [
        {
            "session": "s1",
            "event": "device_code",
            "url": "https://fake.example/device",
            "code": "ABCD-EFGH",
        },
        {"session": "s1", "event": "prompt", "text": "Paste the code:"},
        {"session": "s1", "event": "output", "text": f"took 123456, your key {'*' * len(TOKEN)}"},
        {"session": "s1", "event": "signed_in"},
    ]
    assert _events(told, "sign_in_event", session="s2") == [
        {"session": "s2", "event": "error", "why": "a sign-in of codex is under way here already"}
    ]
    assert _events(told, "sign_in_event", session="s3")[-1] == {
        "session": "s3",
        "event": "error",
        "why": "its sign-in was cancelled",
    }


def test_a_lab_whose_folder_holds_no_git_ends_saying_nothing_of_git(tmp_path, monkeypatch, capfd):
    """A lab that works in no repository, its folder holding no Git, has no end to push: its end
    runs no Git and says nothing of it."""
    directory = tmp_path / "session"
    (directory / "lab").mkdir(parents=True)
    lab = session_program.Lab(session_program.Network.of("off"), (), {}, 100, 2**30, walled=False)
    session = session_program.Session(
        directory=directory, model="mine:one", effort=None, prompt="Look.", lab=lab
    )

    async def ran(*args, **kwargs):
        raise AssertionError(f"Git was run: {args}")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", ran)
    asyncio.run(host._push_end(session))
    assert capfd.readouterr().err == ""


def test_missing_git_holds_only_an_agent_with_a_checkout(tmp_path, monkeypatch):
    lab = session_program.Lab(session_program.Network.of("off"), (), {}, 100, 2**30, walled=False)
    session = session_program.Session(
        directory=tmp_path, model="mine:one", effort=None, prompt="Look.", lab=lab
    )
    monkeypatch.setattr(host.git, "present", lambda path: False)
    assert host._unready(None, None, session) is None
    (tmp_path / "lab" / ".git").mkdir(parents=True)
    assert "Board checkouts need Git" in host._unready(None, None, session)


def test_what_a_computer_tells_while_its_connection_is_down_goes_up_as_it_opens(tmp_path):
    """An event its host tells while the relay is out of reach is kept, and goes up, in order,
    as its one connection opens again, before anything else is answered."""
    from websockets.asyncio.server import serve

    from durin.rosadelmar.relay import Computer

    async def scripted() -> list[dict]:
        came: list[dict] = []

        async def handler(socket):
            async for message in socket:
                said = json.loads(message)
                if "ping" not in said:
                    came.append(said)

        server = await serve(handler, "127.0.0.1", 0)
        computer = Computer(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}", "key")
        await computer.tell({"thread_event": {"thread": "t1", "turn": "u1", "event": "started"}})
        await computer.tell({"thread_event": {"thread": "t1", "turn": "u1", "event": "done"}})
        running = asyncio.ensure_future(computer.run())
        async with asyncio.timeout(10):
            while len(came) < 2:
                await asyncio.sleep(0.02)
        await computer.tell({"sign_in_event": {"session": "s1", "event": "signed_in"}})
        async with asyncio.timeout(10):
            while len(came) < 3:
                await asyncio.sleep(0.02)
        running.cancel()
        server.close()
        return came

    came = asyncio.run(scripted())
    assert [list(each.values())[0]["event"] for each in came] == ["started", "done", "signed_in"]


def test_a_control_message_a_computer_cannot_read_is_passed_over(tmp_path, capsys):
    """A message of what is no run's that names nothing, or names it in what is not text, is passed
    over, saying so on stderr, and what comes after it is acted on as before."""

    async def scripted() -> list[dict]:
        computer = _Told()
        control = host._Control(computer, tmp_path / "root")
        for said in (
            {"try": {"session": "s", "seats": [{"model": "mine:one", "effort": []}]}},
            {
                "try": {
                    "session": "s",
                    "seats": [{"model": "mine:one", "effort": None}] * (setups.MOST + 1),
                }
            },
            {"thread_turn": "nope"},
            {"sign_in_input": {"session": ["s1"], "text": "x"}},
            {"thread_cancel": {"thread": {"a": 1}, "turn": "u1"}},
            {"sign_in": {"word": "codex", "way": "device"}},
        ):
            await control.take(said)
        await control.take({"sign_in": {"session": "s1", "word": 3, "way": "device"}})
        await computer.until(lambda told: told)
        control.close()
        return computer.told

    assert asyncio.run(scripted()) == [
        {
            "sign_in_event": {
                "session": "s1",
                "event": "error",
                "why": "a sign-in names its harness's word and one of its ways",
            }
        }
    ]
    printed = capsys.readouterr().err
    assert "thread_turn names nothing" in printed and "sign_in_input could not be read" in printed


def test_standing_and_turning_reflect_active_threads_and_signin(tmp_path):
    """Active thread turns and sign-ins keep `_Control.busy()` true and land in `.serving.json`
    so `host.turning()` (and Brain Box reclaim quiesce) waits for them."""
    serving = tmp_path / host.SERVING
    standing = host._Standing(serving)
    control = host._Control(_Told(), tmp_path / "root")
    standing.control = control

    assert not control.busy()
    assert "threads" not in standing.document()
    assert "signing" not in standing.document()

    control.turns["t1"] = host._Asked(("t1", "u1"))
    control.signing["s1"] = host._Asked(("codex", None))
    assert control.busy()
    standing.write()
    written = json.loads(serving.read_text())
    assert written["threads"] == ["t1"]
    assert written["signing"] == 1
    assert host.turning(serving) == 1

    del control.turns["t1"]
    assert control.busy()  # still signing in
    standing.write()
    assert host.turning(serving) == 0

    del control.signing["s1"]
    assert not control.busy()
