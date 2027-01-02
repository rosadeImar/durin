"""A session's frames by way of the relay (`durin.rosadelmar.relay`), each end against a scripted
peer that says and does what the relay does (the website's `relay/`, whose own tests hold it to
that): what an end sends while the relay is away goes when it is back, in order and in pieces the
relay keeps, until its receipt; what comes, however often, opens its session once, whole, and is
said to be had only once its session has acted on it, though it says it has seen each as it comes;
and a computer that starts again goes on from where the relay stands. A computer's one connection
(wire 2) holds each run it serves as it connects, each message naming its run, and is brought the
runs that want it."""

from __future__ import annotations

import asyncio
import time
from http import HTTPStatus

import pytest
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

from durin import __version__
from durin import _json as json
from durin.computer import host
from durin.rosadelmar import relay as relays
from durin.rosadelmar import site
from durin.rosadelmar.relay import (
    LABS,
    PIECE,
    RUNS,
    SOCKET,
    WHOLE,
    WIRE,
    Computer,
    Refused,
    Relay,
    Unpaired,
    negotiate_wire,
    runs,
)

RUN = "0b5e4d3c-2a19-4f8e-9d7c-6b5a49382716"
OTHER, THIRD = "1c6f5e4d-3b2a-4f9e-8d7c-6b5a49382717", "2d7a6f5e-4c3b-4a0f-9e8d-7c6b5a493827"


def _text(document) -> str:
    return json.dumps(document, separators=(",", ":"))


async def _listening(handler) -> tuple[object, str]:
    """A scripted relay on a port of this machine's, whose ``handler`` takes each connection with
    its number, from 1, and the relay's address."""
    count = 0

    async def each(socket):
        nonlocal count
        count += 1
        await handler(count, socket)

    server = await serve(each, "127.0.0.1", 0, max_size=None)
    return server, f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"


async def _gathered(socket, seconds: float) -> list[dict]:
    """What comes on ``socket`` within ``seconds``."""
    came = []
    try:
        async with asyncio.timeout(seconds):
            async for message in socket:
                came.append(json.loads(message))
    except TimeoutError:
        pass
    return came


def test_what_our_end_sends_while_the_relay_is_away_goes_when_it_is_back_until_its_receipt():
    """Our end sends again, in order, what the relay has not said it has, each time it connects:
    a frame sent while it is away goes then, a long one in pieces of what the relay keeps, and
    nothing goes again once the relay's receipt covers it. Its connection runs on a thread of its
    own, as a run's does, and a session's frames cross to it from the session's loop."""
    big = {"kind": "files", "data": "x" * (2 * WHOLE)}
    pieces = -(-len(_text(big)) // PIECE)

    async def scripted():
        queued, done = asyncio.Event(), asyncio.Event()
        came: dict[int, list[dict]] = {}

        async def handler(count, socket):
            if count == 1:
                # Takes the first frame, says nothing of it, and goes away.
                await socket.send(_text({"have": 0, "end": "campaign"}))
                came[1] = [json.loads(await socket.recv())]
            elif count == 2:
                await queued.wait()
                await socket.send(_text({"have": 0, "end": "campaign"}))
                came[2] = []
                async for message in socket:
                    assert len(message) <= 2 * WHOLE
                    came[2].append(json.loads(message))
                    if len(came[2]) == 1 + pieces:
                        break
                await socket.send(_text({"have": came[2][-1]["id"], "end": "campaign"}))
            else:
                await socket.send(_text({"have": came[2][-1]["id"], "end": "campaign"}))
                came[3] = await _gathered(socket, 0.5)
                done.set()
                await socket.wait_closed()

        server, address = await _listening(handler)
        relay = Relay(address, RUN, "token", end="campaign")
        relay.start()
        frames = relay.session("ada")
        await frames.send({"kind": "open"})
        while 1 not in came:
            await asyncio.sleep(0.01)
        await frames.send(big)
        queued.set()
        await asyncio.wait_for(done.wait(), 10)
        await asyncio.to_thread(relay.stop)
        server.close()
        return came

    came = asyncio.run(scripted())
    assert [frame["frame"] for frame in came[1]] == [{"kind": "open"}]
    again = came[2]
    assert [frame["id"] for frame in again] == list(range(1, pieces + 2))
    assert again[0]["frame"] == {"kind": "open"}
    assert json.loads("".join(piece["piece"] for piece in again[1:])) == big
    assert {frame["session"] for frame in again} == {"ada"}
    assert came[3] == []


def test_a_frame_sent_while_a_connection_opens_goes_on_it_after_what_was_kept():
    """What this end kept goes again on a connection that opens, with its receipts, and a frame a
    session sends meanwhile goes on it after them, never kept back for the next connection."""

    class Socket:
        def __init__(self):
            self.sent = []

        async def send(self, text):
            # As websockets' drain yields once a write buffer passes its limit.
            await asyncio.sleep(0.01)
            self.sent.append(json.loads(text))

    async def both():
        relay = Relay("ws://unused", "0b5e4d3c-2a19-4f8e-9d7c-6b5a49382716", "t", end="campaign")
        relay._base("campaign").set()
        relay._sent["campaign"] = 1
        kept = {"id": 1, "end": "campaign", "session": "ada", "frame": {"kind": "kept"}}
        relay._unsent["campaign"] = {1: json.dumps(kept)}
        # And the receipt of what it has had, which goes again too.
        relay._have["campaign"] = 4
        socket = Socket()
        opening = asyncio.ensure_future(relay._connected(socket))
        await asyncio.sleep(0.001)
        await relay._send("campaign", "ada", {"kind": "answer"}, "person")
        await opening
        return [each.get("frame", {}).get("kind", each.get("have")) for each in socket.sent]

    assert asyncio.run(both()) == ["kept", 4, "answer"]


def test_what_comes_opens_its_session_once_whole_and_is_had_once_its_session_acted_on_it():
    """At the computer, the pieces of an `open` open its session once, whole, however often they
    come; the relay is told the computer has seen each as it comes, which paces what the relay
    sends, and has them only once its session asks for its next frame, and that one once the
    session ends."""
    opening = {"kind": "open", "lay": "y" * (PIECE + 10)}
    text = _text(opening)
    pieces = [
        {"id": 1, "end": "campaign", "session": "ada", "piece": text[:PIECE], "pieces": 2},
        {"id": 2, "end": "campaign", "session": "ada", "piece": text[PIECE:], "pieces": 2},
    ]
    answer = {"id": 3, "end": "campaign", "session": "ada", "frame": {"kind": "answer"}}

    async def scripted():
        receipts: asyncio.Queue = asyncio.Queue()
        seen = []
        again = asyncio.Event()

        async def handler(count, socket):
            # What waits for the computer comes each time it connects, the first time with a piece
            # twice, until its receipt.
            for piece in [*pieces, pieces[0]] if count == 1 else pieces:
                await socket.send(_text(piece))
            if count == 1:
                return
            again.set()
            async for message in socket:
                said = json.loads(message)
                if "seen" in said:
                    seen.append(said)
                    continue
                receipts.put_nowait(said)
                if said["have"] == 2:
                    await socket.send(_text(answer))

        server, address = await _listening(handler)
        relay = Relay(address, RUN, "token", computer="mac")
        running = asyncio.ensure_future(relay.run())
        sessions = relay.sessions()
        frames = await asyncio.wait_for(anext(sessions), 5)
        await asyncio.wait_for(again.wait(), 5)
        opened = await asyncio.wait_for(frames.receive(), 5)
        await asyncio.sleep(0.3)
        unsaid = receipts.empty()
        another = asyncio.ensure_future(anext(sessions))
        following = await asyncio.wait_for(frames.receive(), 5)
        had = [await asyncio.wait_for(receipts.get(), 5)]
        await frames.close()
        had.append(await asyncio.wait_for(receipts.get(), 5))
        opened_again = another.done()
        another.cancel()
        running.cancel()
        server.close()
        return (frames.end, frames.name), opened, unsaid, following, had, opened_again, seen

    session, opened, unsaid, following, had, opened_again, seen = asyncio.run(scripted())
    assert session == ("campaign", "ada")
    assert opened == opening
    assert unsaid
    assert following == {"kind": "answer"}
    assert had == [{"have": 2, "end": "campaign"}, {"have": 3, "end": "campaign"}]
    assert not opened_again
    assert seen == [{"seen": count, "end": "campaign"} for count in (1, 2, 3)]


@pytest.mark.parametrize("taken", [0, 5])
def test_a_computer_that_starts_again_goes_on_from_where_the_relay_stands(taken):
    """A computer that starts again holding a session, and speaks before anything has come to it,
    counts its frames on from what the relay has taken of it, whether that is any or none, so the
    relay takes what it says as new; and its receipts go on from what the relay still holds for
    it, here from frame 9."""
    waiting = {"id": 9, "end": "campaign", "session": "ada", "frame": {"kind": "woken"}}

    async def scripted():
        kept, receipts = [], []
        done = asyncio.Event()

        async def handler(_count, socket):
            # As the relay does: what it has taken of the computer first, then what waits for it,
            # then each frame taken once and each answered with a receipt.
            have = taken
            if have:
                await socket.send(_text({"have": have, "end": "campaign"}))
            await socket.send(_text(waiting))
            async for message in socket:
                said = json.loads(message)
                if "have" in said:
                    receipts.append(said)
                    done.set()
                    continue
                if "id" not in said:
                    continue
                if said["id"] > have:
                    kept.append(said)
                have = max(have, said["id"])
                await socket.send(_text({"have": have, "end": "campaign"}))

        server, address = await _listening(handler)
        relay = Relay(address, RUN, "token", computer="mac")
        frames = relay.session("ada", end="campaign")
        hello = asyncio.ensure_future(frames.send({"kind": "hello"}))
        running = asyncio.ensure_future(relay.run())
        await asyncio.wait_for(hello, 5)
        came = await asyncio.wait_for(frames.receive(), 5)
        await frames.close()
        await asyncio.wait_for(done.wait(), 5)
        running.cancel()
        server.close()
        return kept, came, receipts

    kept, came, receipts = asyncio.run(scripted())
    assert [said["frame"] for said in kept if said["session"] == "ada"] == [{"kind": "hello"}]
    assert came == {"kind": "woken"}
    assert receipts == [{"have": 9, "end": "campaign"}]


def test_our_end_sends_each_session_to_its_persons_computer_and_takes_from_that_one_alone():
    """Our end names the person whose computer each session's frames go to, says where each
    computer stands as the relay tells it, with what each that said it offers, cannot run now and
    holds its labs in (none for one that said none), and takes a session's frame only from its own
    person's computer, as the relay names who sent it: another's frame naming it is had and
    dropped."""
    luna = {"name": "luna", "harness": "codex", "model": "gpt-6-luna", "effort": "high"}
    unready = {"luna": "Codex is not signed in: its folder holds no login"}

    async def scripted():
        sent: asyncio.Queue = asyncio.Queue()
        receipts: list[dict] = []

        async def handler(_count, socket):
            await socket.send(_text({"have": 0, "end": "campaign"}))
            await socket.send(
                _text(
                    {
                        "computers": {"sub_ada": "there", "sub_bo": "away"},
                        "setups": {"sub_ada": [luna]},
                        "unready": {"sub_ada": unready},
                        "room": {"sub_ada": False},
                        "wire": {"sub_ada": [relays.LABS, relays.WIRE]},
                    }
                )
            )
            # Bo's computer sends a frame for Ada's session, then Ada's computer its own.
            for frame in (
                {"id": 1, "computer": "sub_bo", "frame": {"kind": "forged"}},
                {"id": 2, "computer": "sub_ada", "frame": {"kind": "answer"}},
            ):
                await socket.send(_text({**frame, "end": "campaign", "session": "lab-ada"}))
            async for message in socket:
                said = json.loads(message)
                (sent.put_nowait if "id" in said else receipts.append)(said)

        server, address = await _listening(handler)
        relay = Relay(address, RUN, "token", end="campaign")
        frames = relay.session("lab-ada", person="sub_ada")
        running = asyncio.ensure_future(relay.run())
        await frames.send({"kind": "open"})
        out = await asyncio.wait_for(sent.get(), 5)
        came = await asyncio.wait_for(frames.receive(), 5)
        there = relay.there(), frames.there, relay.session("lab-bo", person="sub_bo").there
        there += (relay.offered, relay.unready, relay.room, relay.wire)
        await frames.close()
        await asyncio.sleep(0.3)
        running.cancel()
        server.close()
        return out, came, there, receipts

    out, came, there, receipts = asyncio.run(scripted())
    assert out["computer"] == "sub_ada" and out["frame"] == {"kind": "open"}
    assert came == {"kind": "answer"}
    assert there == (
        ["sub_ada"],
        True,
        False,
        {"sub_ada": [luna]},
        {"sub_ada": unready},
        {"sub_ada": False},
        {"sub_ada": [relays.LABS, relays.WIRE]},
    )
    assert receipts[-1] == {"have": 2, "end": "campaign"}


def test_a_computer_names_its_durin_on_each_question_of_the_relay():
    """The relay holds a computer's durin against the website's ``min_version`` by the version
    it names (the website's ``versionOf``) and refuses one below it as ``outdated``: so a computer
    names it as it lists its runs, every ``LIST_SECONDS``, and as it dials, and a floor raised
    reaches a host that runs on."""

    async def scripted():
        said = []

        def asked(connection, request):
            said.append((request.path, request.headers["User-Agent"]))
            if request.path == RUNS:
                return connection.respond(HTTPStatus.OK, '{"runs": [], "ended": []}')
            return None

        server = await serve(
            lambda socket: socket.wait_closed(), "127.0.0.1", 0, process_request=asked
        )
        address = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        await asyncio.to_thread(runs, address, "key")
        running = asyncio.ensure_future(Relay(address, RUN, "key", computer="mac").run())
        while len(said) < 2:
            await asyncio.sleep(0.01)
        running.cancel()
        server.close()
        return said

    said = asyncio.run(scripted())
    assert [agent for _, agent in said] == [f"durin/{__version__}"] * 2
    assert said[0][0] == RUNS and said[1][0].startswith(f"/v1/runs/{RUN}/")


def test_a_computers_key_follows_no_redirect_of_the_relay():
    """urllib and websockets send the key on to wherever a redirect points: a computer's
    questions and its dial are refused there instead, and the place it was sent is never asked."""

    async def scripted():
        said = []

        def asked(connection, request):
            said.append(request.path)
            moved = connection.respond(HTTPStatus.FOUND, "")
            moved.headers["Location"] = "/elsewhere"
            return moved

        server = await serve(
            lambda socket: socket.wait_closed(), "127.0.0.1", 0, process_request=asked
        )
        address = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        with pytest.raises(site.Redirected, match="/elsewhere"):
            await asyncio.to_thread(runs, address, "key")
        with pytest.raises(InvalidStatus):
            await Relay(address, RUN, "key", computer="mac").run()
        server.close()
        return said

    said = asyncio.run(scripted())
    assert said[0] == RUNS and said[1].startswith(f"/v1/runs/{RUN}/")
    assert "/elsewhere" not in said


def test_a_document_names_only_our_relay_unless_its_website_was_named():
    """A document's relay elsewhere, or ours without TLS, is refused, so no answer of the website's
    sends a computer's key there; a website its person named, a development one, may name any."""

    async def read(relay):
        document = {"site": "https://app.rosadelmar.com", "relay": relay}

        def asked(connection, request):
            return connection.respond(HTTPStatus.OK, json.dumps(document))

        server = await serve(
            lambda socket: socket.wait_closed(), "127.0.0.1", 0, process_request=asked
        )
        origin = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        try:
            named = (await asyncio.to_thread(site.fetch, origin, named=True)).relay
            try:
                await asyncio.to_thread(site.fetch, origin)
            except site.NotOurs:
                return named, False
            return named, True
        finally:
            server.close()

    for ours in ("wss://relay.rosadelmar.com", "ws://127.0.0.1:8788"):
        assert asyncio.run(read(ours)) == (ours, True)
    for elsewhere in ("wss://relay.example.net", "ws://relay.rosadelmar.com"):
        assert asyncio.run(read(elsewhere)) == (elsewhere, False)


def test_a_computers_one_connection_holds_each_run_it_serves_naming_it_on_every_message(
    monkeypatch,
):
    """On the relay's second wire a computer dials once: it asks to hold each run it serves as it
    connects, and again where the relay refuses one for now (503); one refused otherwise ends with
    the relay's status and words. A run held, its frames and receipts are its own, as on a
    connection of its own, each naming its run: what it sent and the relay has not said it has
    goes again once it holds the run again, and a run let go is said so. The runs that want the
    computer come down the same connection."""
    monkeypatch.setattr(relays, "HOLD_SECONDS", 0.05)
    listed = {"computer": {"id": "c" * 32, "name": "mac"}, "login": "wren", "runs": [], "ended": []}
    opening = {"run": RUN, "id": 1, "end": "campaign", "session": "ada", "frame": {"kind": "open"}}

    async def scripted():
        came: dict[int, list[dict]] = {1: [], 2: []}
        asked: list[str] = []
        hello, back = asyncio.Event(), asyncio.Event()

        async def handler(count, socket):
            assert socket.request.path == SOCKET
            await socket.send(_text(listed))
            async for message in socket:
                said = json.loads(message)
                came[count].append(said)
                run = said.get("hold")
                if run is not None:
                    asked.append(run)
                if run == RUN:
                    await socket.send(_text({"held": RUN}))
                    if count == 1:
                        await socket.send(_text(opening))
                elif run == OTHER:
                    later = asked.count(OTHER) >= 3
                    refused = {"refused": OTHER, "status": 503, "error": "not yet"}
                    await socket.send(_text({"held": OTHER} if later else refused))
                elif run == THIRD:
                    error = "another computer of yours holds this run"
                    await socket.send(_text({"refused": THIRD, "status": 409, "error": error}))
                if count == 1 and said.get("id") == 1:
                    # The computer's frame taken, and no receipt given: the relay goes away.
                    hello.set()
                    return
                if count == 2 and said.get("have") == 1:
                    back.set()

        server, address = await _listening(handler)
        computer = Computer(address, "key")
        running = asyncio.ensure_future(computer.run())
        one, other, third = (computer.relay(run) for run in (RUN, OTHER, THIRD))
        held = [asyncio.ensure_future(each.run()) for each in (one, other, third)]
        await asyncio.wait_for(computer.changed.wait(), 5)
        frames = await asyncio.wait_for(anext(one.sessions()), 5)
        opened = await asyncio.wait_for(frames.receive(), 5)
        await frames.send({"kind": "hello"})
        await asyncio.wait_for(hello.wait(), 5)
        with pytest.raises(Refused) as refused:
            await asyncio.wait_for(held[2], 5)
        following = asyncio.ensure_future(frames.receive())
        await asyncio.wait_for(back.wait(), 5)
        while not other.connected:
            await asyncio.sleep(0.01)
        held[0].cancel()
        while not any("let" in said for said in came[2]):
            await asyncio.sleep(0.01)
        following.cancel()
        held[1].cancel()
        running.cancel()
        server.close()
        return computer.listed, opened, str(refused.value), came, asked

    listed_said, opened, refused, came, asked = asyncio.run(scripted())
    assert listed_said == listed
    assert opened == {"kind": "open"}
    assert refused == "409: another computer of yours holds this run"
    hello = {"run": RUN, "id": 1, "end": "campaign", "session": "ada", "frame": {"kind": "hello"}}
    assert {"run": RUN, "seen": 1, "end": "campaign"} in came[1] and hello in came[1]
    # Connected again, it asks to hold what it serves, sends again what the relay did not say it
    # has, gives its receipt once its session acted, and lets the run go as it stops serving it.
    assert {"hold": RUN} in came[2] and hello in came[2]
    assert {"run": RUN, "have": 1, "end": "campaign"} in came[2]
    assert {"let": RUN} in came[2]
    assert asked.count(OTHER) >= 3


def test_a_computer_sends_on_its_one_connection_no_more_than_a_window_the_relay_has_not_taken(
    monkeypatch,
):
    """On its one connection a computer sends no more than ``UP`` that the relay has not taken,
    which the relay's object of the computer holds in its memory until the run's object takes it:
    what comes after waits, and the relay's receipt lets it go."""
    monkeypatch.setattr(relays, "UP", 3000)
    listed = {"computer": {"id": "c" * 32, "name": "mac"}, "login": "wren", "runs": [], "ended": []}
    opening = {"run": RUN, "id": 1, "end": "campaign", "session": "ada", "frame": {"kind": "open"}}
    pad = "a" * 1100

    async def scripted():
        sent: list[int] = []
        three, all_six = asyncio.Event(), asyncio.Event()
        relay: list = []

        async def handler(count, socket):
            relay.append(socket)
            await socket.send(_text(listed))
            async for message in socket:
                said = json.loads(message)
                if said.get("hold") == RUN:
                    await socket.send(_text({"held": RUN}))
                    await socket.send(_text(opening))
                if "frame" in said and said["frame"].get("kind") == "note":
                    sent.append(said["id"])
                    if len(sent) == 3:
                        three.set()
                    if len(sent) == 6:
                        all_six.set()

        server, address = await _listening(handler)
        computer = Computer(address, "key")
        running = asyncio.ensure_future(computer.run())
        one = computer.relay(RUN)
        holding = asyncio.ensure_future(one.run())
        frames = await asyncio.wait_for(anext(one.sessions()), 5)
        await asyncio.wait_for(frames.receive(), 5)

        async def notes():
            for _ in range(6):
                await frames.send({"kind": "note", "pad": pad})

        sending = asyncio.ensure_future(notes())
        await asyncio.wait_for(three.wait(), 5)
        await asyncio.sleep(0.2)
        held_back = list(sent)
        await relay[0].send(_text({"run": RUN, "have": sent[-1], "end": "campaign"}))
        await asyncio.wait_for(all_six.wait(), 5)
        for task in (sending, holding, running):
            task.cancel()
        server.close()
        return held_back, sent

    held_back, sent = asyncio.run(scripted())
    assert len(held_back) == 3
    assert len(sent) == 6


def test_a_list_goes_with_the_connection_that_brought_it():
    """A computer removes the folder of a run its lists leave out for long: one brought before the
    connection dropped says nothing of the runs since."""
    listed = {"computer": {"id": "c" * 32, "name": "mac"}, "login": "wren", "runs": [], "ended": []}

    async def scripted():
        again = asyncio.Event()

        async def handler(count, socket):
            if count == 1:
                await socket.send(_text(listed))
                return
            again.set()
            await socket.wait_closed()

        server, address = await _listening(handler)
        computer = Computer(address, "key")
        running = asyncio.ensure_future(computer.run())
        await asyncio.wait_for(computer.changed.wait(), 5)
        brought = computer.listed
        await asyncio.wait_for(again.wait(), 5)
        since = computer.listed
        running.cancel()
        server.close()
        return brought, since

    assert asyncio.run(scripted()) == (listed, None)


def test_a_computer_beats_on_its_one_connection_as_it_opens_and_while_it_is_open(monkeypatch):
    """A computer says its beat up its one connection, in exactly the text the relay answers by
    itself, as it opens and every ``BEAT_SECONDS`` after: the relay takes one that has beaten and
    falls silent, as a computer asleep does without closing it, as away from its runs."""
    monkeypatch.setattr(relays, "BEAT_SECONDS", 0.05)
    listed = {"computer": {"id": "c" * 32, "name": "mac"}, "login": "wren", "runs": [], "ended": []}

    async def scripted():
        beats: list[float] = []
        three = asyncio.Event()

        async def handler(count, socket):
            await socket.send(_text(listed))
            async for message in socket:
                if message == '{"ping":true}':
                    beats.append(asyncio.get_running_loop().time())
                    await socket.send('{"pong":true}')
                    if len(beats) == 3:
                        three.set()

        server, address = await _listening(handler)
        computer = Computer(address, "key")
        began = asyncio.get_running_loop().time()
        running = asyncio.ensure_future(computer.run())
        await asyncio.wait_for(three.wait(), 5)
        running.cancel()
        server.close()
        return began, beats, computer.listed

    began, beats, listed_said = asyncio.run(scripted())
    assert beats[0] - began < 1
    assert all(later - earlier >= 0.04 for earlier, later in zip(beats, beats[1:]))
    assert listed_said == listed


def test_a_computer_whose_key_the_relay_refuses_as_it_dials_its_one_connection_is_unpaired():
    """The relay refuses a computer's key as it dials its one connection, as it does a run's (401,
    its reason), and the computer is unpaired with the relay's words."""

    def refuse(connection, request):
        body = b'{"error":"revoked"}'
        return Response(401, "", Headers({"Content-Length": str(len(body))}), body)

    async def scripted():
        server = await serve(lambda socket: None, "127.0.0.1", 0, process_request=refuse)
        address = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        try:
            with pytest.raises(Unpaired) as unpaired:
                await asyncio.wait_for(Computer(address, "key").run(), 5)
        finally:
            server.close()
        return str(unpaired.value)

    assert asyncio.run(scripted()) == '{"error":"revoked"}'


def test_a_host_serves_the_labs_of_every_wire_since_its_oldest():
    """A host serves a lab of its own wire and of the oldest it still serves, since a lab of that
    one starts as its own does and its end never sends what is newer; a lab of an older wire, or of
    a newer one, rests with why. A session its run never wakes it serves at any wire up to its
    own."""
    assert host._spoken({"wire": relays.WIRE, "wakes": True}) is None
    assert host._spoken({"wire": relays.LABS, "wakes": True}) is None
    assert "update" in host._spoken({"wire": relays.WIRE + 1, "wakes": True})
    assert "start a new run" in host._spoken({"wire": relays.LABS - 1, "wakes": True})
    assert host._spoken({"wire": relays.OTHERS, "wakes": False}) is None


def test_a_host_opened_at_a_newer_wire_asks_for_a_newer_release_now(tmp_path, monkeypatch):
    """A run that speaks a newer wire than its computer's host rests its labs there until the
    computer updates, which its host otherwise asks for only every six hours: so the open itself
    tells the host to ask now, and one it ends for another reason, at a wire it serves, does
    not."""

    class Frames:
        def __init__(self, wire):
            session = {"kind": "grader"}
            self.opened = {"kind": "open", "wire": wire, "wakes": False, "session": session}
            self.sent = []

        async def send(self, frame):
            self.sent.append(frame)

        async def receive(self):
            return self.opened

    async def opened(wire):
        newer = asyncio.Event()
        frames = Frames(wire)
        await host.serve(frames, tmp_path, newer=newer)
        return newer.is_set(), frames.sent

    monkeypatch.setattr(host.isolation, "can_grade", lambda: False)
    asked, sent = asyncio.run(opened(relays.WIRE + 1))
    assert asked and sent[0]["kind"] == "ended" and "update" in sent[0]["error"]
    asked, sent = asyncio.run(opened(relays.WIRE))
    assert not asked and sent[0]["kind"] == "ended" and "local grading needs" in sent[0]["error"]


def _quick_redial(monkeypatch) -> None:
    """websockets dials again after a tenth of a second each time, not its seconds' backoff."""
    import websockets.asyncio.client

    monkeypatch.setattr(websockets.asyncio.client, "backoff", lambda: iter(lambda: 0.1, None))


@pytest.mark.parametrize("status", [404, 409, 429, 520, 530])
def test_our_end_dials_again_whatever_status_the_relay_answers_its_dial(monkeypatch, status):
    """A dial of our end answered a status, as a relay mid-deploy or the edge in front of it may
    answer it, is dialled again until the relay takes it, so that our end's frames still go: it
    never stops for good with its sessions left waiting."""
    _quick_redial(monkeypatch)

    async def scripted():
        dials, refusing = [0], [False]
        came = asyncio.Queue()

        def answer(connection, request):
            dials[0] += 1
            if refusing[0] and dials[0] <= 4:
                body = b'{"error":"scripted"}'
                return Response(status, "", Headers({"Content-Length": str(len(body))}), body)
            return None

        async def handler(socket):
            await socket.send(_text({"have": 0, "end": "campaign"}))
            if not refusing[0]:
                refusing[0] = True
                await socket.close(1012, "service restart")
                return
            async for message in socket:
                await came.put(json.loads(message))

        server = await serve(handler, "127.0.0.1", 0, process_request=answer, max_size=None)
        address = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        relay = Relay(address, RUN, "token", end="campaign")
        relay.start()
        try:
            frames = relay.session("ada")
            await asyncio.wait_for(frames.send({"kind": "open"}), 5)
            got = await asyncio.wait_for(came.get(), 5)
        finally:
            if relay._thread.is_alive():
                await asyncio.to_thread(relay.stop)
            server.close()
        return got, dials[0]

    got, dials = asyncio.run(scripted())
    assert got["frame"] == {"kind": "open"}
    assert dials >= 5


def test_a_message_an_end_does_not_know_is_counted_and_passed_over(capsys):
    """A message of the relay's that this end does not know, as a newer relay may send, is
    written on stderr with how many there have been and passed over: the connection goes on and
    what comes after it reaches its session."""

    async def scripted():
        async def handler(count, socket):
            await socket.send(_text({"have": 0, "end": "campaign"}))
            await socket.send(_text({"news": 1}))
            await socket.send(_text({"end": "lab", "news": 2}))
            frame = {"id": 1, "end": "lab", "session": "ada", "frame": {"kind": "ok"}}
            await socket.send(_text({**frame, "computer": "wren"}))
            await socket.wait_closed()

        server, address = await _listening(handler)
        relay = Relay(address, RUN, "token", end="campaign")
        relay.start()
        try:
            frames = relay.session("ada", "lab", person="wren")
            return await asyncio.wait_for(frames.receive(), 5)
        finally:
            await asyncio.to_thread(relay.stop)
            server.close()

    assert asyncio.run(scripted()) == {"kind": "ok"}
    said = capsys.readouterr().err
    assert "a message it does not know (1 so far)" in said
    assert "a message it does not know (2 so far)" in said


def test_a_computers_one_connection_passes_over_a_message_of_a_run_it_does_not_know(capsys):
    """On a computer's one connection, a message naming a run it holds that it does not know is
    passed over, and the connection goes on."""

    async def scripted():
        async def handler(count, socket):
            async for message in socket:
                said = json.loads(message)
                if said.get("hold") == RUN:
                    await socket.send(_text({"held": RUN}))
                    await socket.send(_text({"run": RUN, "news": 1}))
                    await socket.send(_text({"runs": [], "ended": []}))
            await socket.wait_closed()

        server, address = await _listening(handler)
        computer = Computer(address, "key")
        held = computer.relay(RUN)
        running = asyncio.ensure_future(computer.run())
        holding = asyncio.ensure_future(held.run())
        try:
            await asyncio.wait_for(computer.changed.wait(), 5)
            return running.done()
        finally:
            running.cancel()
            holding.cancel()
            await asyncio.gather(running, holding, return_exceptions=True)
            server.close()

    assert asyncio.run(scripted()) is False
    assert "a message it does not know (1 so far)" in capsys.readouterr().err


@pytest.mark.parametrize("wire", [1, 2])
def test_a_connection_still_moving_what_it_sent_is_not_cut_for_a_late_receipt(monkeypatch, wire):
    """On a slow link a long frame takes longer than ``RECEIPT_SECONDS`` to leave the computer, and
    no receipt can come meanwhile: while what it sent is still leaving, the connection is left
    alone, and only once nothing more leaves and no receipt comes is it closed and dialled again,
    rather than cut every ``RECEIPT_SECONDS`` with nothing gained."""
    monkeypatch.setattr(relays, "RECEIPT_SECONDS", 0.4)
    listed = {"computer": {"id": "c" * 32, "name": "mac"}, "login": "wren", "runs": [], "ended": []}
    moving = [True]
    began = time.monotonic()

    def queued(socket):
        # A link that moves a byte a microsecond while `moving`, then nothing.
        return 10**9 - int((time.monotonic() - began) * 1e6) if moving[0] else 10**9

    monkeypatch.setattr(relays, "_queued", queued)

    async def scripted():
        again = asyncio.Event()
        dials = [0]

        async def handler(count, socket):
            dials[0] = count
            if wire == 1:
                await socket.send(_text({"have": 0, "end": "campaign"}))
            else:
                await socket.send(_text(listed))
            async for message in socket:
                said = json.loads(message)
                if said.get("hold") == RUN:
                    await socket.send(_text({"held": RUN}))
                    if count == 1:
                        await socket.send(_text({"run": RUN, "have": 0, "end": "campaign"}))
                if said.get("frame") == {"kind": "said"} and count > 1:
                    again.set()

        server, address = await _listening(handler)
        if wire == 1:
            relay = Relay(address, RUN, "token", end="campaign")
            relay.start()
            stop = lambda: asyncio.to_thread(relay.stop)  # noqa: E731
            frames = relay.session("ada", person="wren")
        else:
            computer = Computer(address, "key")
            held = computer.relay(RUN)
            tasks = [asyncio.ensure_future(computer.run()), asyncio.ensure_future(held.run())]

            async def stop():
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

            while not held.connected:
                await asyncio.sleep(0.01)
            frames = held.session("ada", "campaign")
        try:
            await frames.send({"kind": "said"})
            # Five times the bound, still moving: one connection.
            await asyncio.sleep(2.0)
            kept = dials[0]
            moving[0] = False
            await asyncio.wait_for(again.wait(), 5)
        finally:
            await stop()
            server.close()
        return kept

    assert asyncio.run(scripted()) == 1


@pytest.mark.parametrize("wire", [1, 2])
def test_a_frame_the_relay_never_receipts_closes_the_connection_which_dials_again(
    monkeypatch, wire
):
    """A connection on which a frame sent waits for the relay's receipt past ``RECEIPT_SECONDS``
    is closed by this end and dialled again, and the frame goes again on the new one: a socket
    the relay no longer has, left open at this end, is mended by this rule and not by the
    library's keepalive, which takes most of a minute."""
    monkeypatch.setattr(relays, "RECEIPT_SECONDS", 0.5)
    listed = {"computer": {"id": "c" * 32, "name": "mac"}, "login": "wren", "runs": [], "ended": []}

    async def scripted():
        again = asyncio.Event()
        came: dict[int, list[dict]] = {}

        async def handler(count, socket):
            came[count] = []
            if wire == 1:
                await socket.send(_text({"have": 0, "end": "campaign"}))
            else:
                await socket.send(_text(listed))
            async for message in socket:
                said = json.loads(message)
                came[count].append(said)
                if said.get("hold") == RUN:
                    await socket.send(_text({"held": RUN}))
                    if count == 1:
                        await socket.send(_text({"run": RUN, "have": 0, "end": "campaign"}))
                if said.get("frame") == {"kind": "said"} and count == 1:
                    # The relay no longer has the socket: nothing comes on it, and nothing it
                    # sends is read, the keepalive's pings among them.
                    socket.transport.pause_reading()
                if said.get("frame") == {"kind": "said"} and count > 1:
                    again.set()

        server, address = await _listening(handler)
        if wire == 1:
            relay = Relay(address, RUN, "token", end="campaign")
            relay.start()
            stop = lambda: asyncio.to_thread(relay.stop)  # noqa: E731
            frames = relay.session("ada", person="wren")
        else:
            computer = Computer(address, "key")
            held = computer.relay(RUN)
            tasks = [asyncio.ensure_future(computer.run()), asyncio.ensure_future(held.run())]

            async def stop():
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

            while not held.connected:
                await asyncio.sleep(0.01)
            frames = held.session("ada", "campaign")
        try:
            await frames.send({"kind": "said"})
            await asyncio.wait_for(again.wait(), 5)
        finally:
            await stop()
            server.close()
        return came

    came = asyncio.run(scripted())
    first = [said["frame"] for said in came[1] if "id" in said]
    later = [said["frame"] for said in came[2] if "id" in said]
    assert {"kind": "said"} in first
    assert {"kind": "said"} in later


@pytest.mark.parametrize(
    ("said", "opened"),
    [
        (None, WIRE),
        ([LABS, WIRE], WIRE),
        ([LABS, WIRE - 1], WIRE - 1),
        ([LABS, WIRE + 3], WIRE),
        ([1, LABS - 1], LABS),
    ],
)
def test_a_lab_opens_at_the_newest_number_both_ends_serve(said, opened):
    """So that a run opens its agents on a computer of an older release, and of a newer one."""
    assert negotiate_wire(said) == opened
