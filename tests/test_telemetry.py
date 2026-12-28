"""What a session has used and done so far, folded into one small file as its transcripts grow
(``durin.session.telemetry``), whose promises the page that draws a running session relies on: no
response is counted twice, whichever way its agent says its use; a file read as it grows says what
one read at the end does; each second is told once, a call still running never as its model's; a
long session's file stays small, its totals exact; and it goes up only to an end that takes it."""

from __future__ import annotations

import asyncio
import json
import os
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from durin.computer import host, setups
from durin.harness import acp, adapter
from durin.rosadelmar import relay
from durin.session import frames, session_program
from durin.session.telemetry import MOST, TELEMETRY, SessionTelemetry

START = datetime(2026, 1, 1, tzinfo=UTC)
SECOND = 10**9
ZERO = int(START.timestamp())


def _at(seconds: float) -> str:
    return (START + timedelta(seconds=seconds)).isoformat()


def _update(seconds: float, what: str, **said) -> dict:
    update = {"sessionUpdate": what, **said}
    message = {"method": "session/update", "params": {"sessionId": "s", "update": update}}
    return {"at": _at(seconds), "from": "agent", "message": message}


def _asked(seconds: float, turn: int) -> list[dict]:
    """A turn starting: our client's note of its session, and the prompt it sends."""
    message = {"id": turn, "method": "session/prompt", "params": {"prompt": []}}
    return [
        {"at": _at(seconds), "from": "durin", "cwd": "/lab"},
        {"at": _at(seconds), "from": "client", "message": message},
    ]


def _answered(seconds: float, turn: int, read: object, wrote: int) -> dict:
    usage = {"inputTokens": read, "outputTokens": wrote}
    message = {"id": turn, "result": {"stopReason": "end_turn", "usage": usage}}
    return {"at": _at(seconds), "from": "agent", "message": message}


def _held(seconds: float, used: int, cost: float | None = None) -> dict:
    said = {} if cost is None else {"cost": {"amount": cost, "currency": "USD"}}
    return _update(seconds, "usage_update", used=used, size=200_000, **said)


def _ran(begun: float, ended: float, call: str, command: str = "make") -> list[dict]:
    given = {"toolCallId": call, "kind": "execute", "rawInput": {"command": command}}
    return [
        _update(begun, "tool_call", status="in_progress", **given),
        _update(ended, "tool_call_update", status="completed", toolCallId=call),
    ]


def _write(path: Path, rows: list[dict], mode: str = "a") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as file:
        file.writelines(json.dumps(row) + "\n" for row in rows)


def _record(directory: Path) -> Path:
    return directory / acp.THREAD / "thread-1.jsonl"


def _document(directory: Path) -> dict:
    return json.loads((directory / TELEMETRY).read_text())


def _lanes(document: dict) -> list[tuple]:
    return [(begun - ZERO, ended - ZERO, kind) for begun, ended, kind in document["lanes"]]


def _points(document: dict) -> list[tuple]:
    return [(at / SECOND - ZERO, tokens) for at, tokens in document["points"]]


# Two turns whose agent says what its context holds and what it has cost, each in a process of its
# own that counts its cost from nothing: the first runs two commands, one of them a `work`, and the
# second is cut as it runs its third.
TURNS = [
    *_asked(0, 1),
    _held(10, 1_000, 0.10),
    *_ran(12, 20, "a"),
    _held(25, 1_500, 0.25),
    *_ran(30, 130, "b", "work -- make"),
    _held(140, 1_600, 0.30),
    _answered(150, 1, 3_900, 200),
    *_asked(400, 2),
    _held(410, 2_000, 0.05),
    _ran(415, 0, "c")[0],
    {"at": _at(430), "from": "durin", "error": {"message": "it was cut"}},
]


def test_a_session_whose_agent_says_its_cost_is_told_by_it_and_by_its_turns(tmp_path):
    """An agent on a person's computer says no request's usage: its cost adds over the processes
    that each count their own, its tokens come at each turn's end, exact, and as one runs, at most
    each minute, by what its context held; a turn that was cut keeps what it held."""
    _write(_record(tmp_path), TURNS)
    SessionTelemetry(tmp_path, "a-model").update(final=True)
    document = _document(tmp_path)
    assert (document["schema"], document["how"], document["error"]) == (1, "agent_cost", None)
    assert document["agent_cost_usd"] == "0.35" and document["models"] == {}
    assert (document["turns"]["input_tokens"], document["turns"]["output_tokens"]) == (3_900, 200)
    assert document["turns"]["turns"] == 1
    assert _points(document) == [
        (10, 1_000),
        (140, 4_100),
        (150, 4_100),
        (410, 6_100),
        (430, 6_100),
    ]
    assert document["context"] == {"window": 200_000, "high_water": 2_000, "compactions": 0}
    assert (document["first_at"], document["last_at"]) == (ZERO * SECOND, (ZERO + 430) * SECOND)
    assert _lanes(document) == [
        (0, 12, "model"),
        (12, 20, "tool"),
        (20, 30, "model"),
        (30, 130, "work"),
        (130, 150, "model"),
        (400, 415, "model"),
        (415, 430, "tool"),
    ]


def test_a_harness_that_keeps_its_own_thread_is_told_by_each_request_once(tmp_path):
    """The thread of a harness on a run's machine says each request, so the turns' sums, which
    count the same ones, are added to nothing; a request a resumed thread repeats counts once; and
    one that names no model is the session's own."""
    _write(_record(tmp_path), [*_asked(0, 1), _answered(30, 1, 900, 90)])
    thread = tmp_path / adapter.harness_home(adapter.of("gpt-6").acp) / "sessions/rollout-1.jsonl"

    def used(seconds: float, response: str, read: int, wrote: int) -> dict:
        usage = {"input_tokens": read, "cached_input_tokens": read // 2, "output_tokens": wrote}
        said = {"response_id": response, "usage": usage}
        return {"timestamp": _at(seconds), "type": "token_usage_record", "payload": said}

    context = {"model": "gpt-6-small", "model_context_window": 100_000}
    _write(
        thread,
        [
            used(5, "one", 100, 10),
            {"timestamp": _at(6), "type": "turn_context", "payload": context},
            used(10, "two", 300, 30),
            used(11, "two", 300, 30),
            {"timestamp": _at(12), "type": "compacted", "payload": {"message": ""}},
            used(20, "three", 200, 20),
        ],
    )
    SessionTelemetry(tmp_path, "gpt-6").update(final=True)
    document = _document(tmp_path)
    assert document["how"] == "requests" and document["agent_cost_usd"] is None
    counted = {
        model: (used["requests"], used["input_tokens"], used["cached_input_tokens"])
        for model, used in document["models"].items()
    }
    assert counted == {"gpt-6": (1, 100, 50), "gpt-6-small": (2, 500, 250)}
    assert _points(document) == [(5, 110), (10, 440), (20, 660)]
    assert document["context"]["high_water"] == 300 and document["context"]["compactions"] == 1


def test_a_file_read_as_it_grows_says_what_one_read_at_its_end_does(tmp_path):
    """A call is one record's start and another's end: while it runs, no second past its start is
    told, as its model's or any other's."""
    live, whole = tmp_path / "live", tmp_path / "whole"
    telemetry = SessionTelemetry(live, "a-model")
    telemetry.update()
    assert not (live / TELEMETRY).exists()  # a session that has said nothing yet
    for row in TURNS:
        _write(_record(live), [row])
        telemetry.update()
        document = _document(live)
        running = row["at"] == _at(30)
        assert not running or _lanes(document)[-1] == (12, 20, "tool")
    telemetry.update(final=True)
    _write(_record(whole), TURNS)
    SessionTelemetry(whole, "a-model").update(final=True)
    assert _document(live) == _document(whole)


def test_a_transcript_replaced_by_another_is_read_anew(tmp_path):
    record = _record(tmp_path)
    _write(record, TURNS)
    telemetry = SessionTelemetry(tmp_path, "a-model")
    telemetry.update()
    _write(record, [*_asked(500, 1), _answered(510, 1, 70, 7)], "w")
    telemetry.update(final=True)
    document = _document(tmp_path)
    assert document["how"] == "turns" and document["error"] is None
    assert _points(document) == [(510, 77)]


def test_nothing_new_writes_nothing(tmp_path):
    """Its file goes up whole each time it is another, so one that says the same stays."""
    _write(_record(tmp_path), TURNS)
    telemetry = SessionTelemetry(tmp_path, "a-model")
    telemetry.update()
    written = (tmp_path / TELEMETRY).stat()
    telemetry.update()
    assert (tmp_path / TELEMETRY).stat() == written
    assert [path.name for path in tmp_path.iterdir() if path.is_file()] == [TELEMETRY]


def test_a_long_sessions_file_stays_small_and_its_totals_exact(tmp_path):
    """Days of turns, each of a command and a `work`: the older are thinned, and what is left still
    says every token, and the seconds of each kind, up to the last."""
    telemetry, turns = SessionTelemetry(tmp_path, "a-model"), 1_500
    for turn in range(turns):
        start = turn * 300
        rows = [
            *_asked(start, turn),
            *_ran(start + 10, start + 40, f"{turn}-a"),
            *_ran(start + 50, start + 150, f"{turn}-b", "work -- make"),
            _answered(start + 170, turn, 1_000, 100),
        ]
        _write(_record(tmp_path), rows)
        if turn % 100 == 0 or turn == turns - 1:
            telemetry.update(final=True)
    document = _document(tmp_path)
    assert (tmp_path / TELEMETRY).stat().st_size < 64 * 1024 / 2
    points, lanes = _points(document), _lanes(document)
    end = (turns - 1) * 300 + 170
    assert len(points) <= MOST and points == sorted(points)
    assert points[0] == (170, 1_100) and points[-1] == (end, turns * 1_100)
    assert all(tokens == ((at - 170) / 300 + 1) * 1_100 for at, tokens in points)
    assert len(lanes) <= MOST and (lanes[0][0], lanes[-1][1]) == (0, end)
    assert all(one[1] <= two[0] for one, two in zip(lanes, lanes[1:], strict=False))
    held: Counter[str] = Counter()
    for begun, ended, kind in lanes:
        held[kind] += ended - begun
    assert held == {"model": turns * 40, "tool": turns * 30, "work": turns * 100}


def test_what_cannot_be_read_is_said_and_stops_neither_the_session_nor_the_count(tmp_path):
    telemetry = SessionTelemetry(tmp_path, "a-model")
    _write(_record(tmp_path), [*_asked(0, 1), _answered(10, 1, 100, 10)])
    telemetry.update()
    _write(_record(tmp_path), [*_asked(20, 2), _answered(25, 2, "many", 20)])
    telemetry.update()
    assert _document(tmp_path)["error"].startswith("ValueError: ")
    _write(_record(tmp_path), [*_asked(30, 3), _answered(40, 3, 200, 20)])
    telemetry.update(final=True)
    document = _document(tmp_path)
    assert document["turns"]["turns"] == 2 and _points(document)[-1] == (40, 330)
    assert document["error"].startswith("ValueError: ")


@pytest.mark.parametrize("takes", [True, False], ids=["an end that takes it", "an older end"])
def test_a_host_sends_it_up_only_to_an_end_that_takes_it(tmp_path, monkeypatch, takes):
    """An end from before it refuses a file it does not name, so to one its host makes none."""
    from support import scripted_harness
    from support import scripted_messages_server as messages

    program = scripted_harness.install(tmp_path / "scripted")
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    programs = adapter.programs
    monkeypatch.setattr(adapter, "programs", lambda: (*programs(), scripted_harness.ADAPTER))
    ours = tmp_path / "ours"
    for root in (ours, tmp_path / "host"):
        (root / "ada/lab").mkdir(parents=True)
    row = setups.Setup("one", scripted_harness.COMMAND, None, scripted_harness.MODEL, "low")
    sent: list[dict] = []

    async def run(server: messages.ScriptedMessagesServer) -> None:
        variables = {
            scripted_harness.VARIABLE: str(tmp_path / "agent"),
            "SCRIPTED_URL": server.base_url,
            "SCRIPTED_API_KEY": "placeholder",
        }
        network = session_program.Network(())
        session = session_program.Session(
            directory=ours / "ada",
            model=scripted_harness.MODEL,
            effort="low",
            prompt="Hello.",
            harness=scripted_harness.COMMAND,
            setup=row.name,
            one_launch=True,
            lab=session_program.Lab(network, (), variables, 100, 2**30, walled=True),
        )
        opened = {"kind": "open", "wire": relay.WIRE, "wakes": False, "cut": False, "socket": None}
        opened |= {"session": session.document(ours), "lay": []}
        down: asyncio.Queue[dict] = asyncio.Queue()
        down.put_nowait({**opened, "up": list(frames.UP)} if takes else opened)

        async def send(frame) -> None:
            sent.append(dict(frame))

        await asyncio.wait_for(
            host.serve(
                SimpleNamespace(send=send, receive=down.get),
                tmp_path / "host",
                provider=session_program.Provider(server.base_url, "placeholder", websockets=False),
                rows=(row,),
                wall=["sh", "-c", 'shift 2; exec "$@"', "wall"],
            ),
            30,
        )

    with messages.ScriptedMessagesServer(lambda *_: [messages.text("Done.")]) as server:
        asyncio.run(run(server))
    assert sent[-1]["kind"] == "ended" and sent[-1]["exit_code"] == 0, sent[-1]
    changes = [change for frame in sent if frame["kind"] == "files" for change in frame["changes"]]
    told = [change for change in changes if change["path"] == f"ada/{TELEMETRY}"]
    assert any(change["path"].startswith(f"ada/{acp.THREAD}") for change in changes)
    if not takes:
        assert told == []
        return
    document = json.loads(frames.decoded(told[-1]["whole"]))
    assert document["how"] == "turns" and document["error"] is None
    assert document["turns"]["turns"] == 1 and document["turns"]["output_tokens"] > 0
