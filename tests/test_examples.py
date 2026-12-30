"""One real document of each message Durin's ends say to the relay and read from it, in
`examples/relay/` (`computer/` a computer's one connection, `ours/` our end's own connection, each
`up/` what Durin writes and `down/` what the relay writes), whose promise the relay's side and a
reader of an older or newer Durin rely on: the newest example of each kind Durin writes is what its
writer writes now, and every example of each kind the relay writes, however old, is read by this
Durin with nothing passed over as unknown. Examples only grow: a writer that changes a kind's shape
adds `KIND.N.json` beside the last, which stays, so that what an older Durin wrote is still on
record and the relay's reader can be held to it too. `session/` holds, the same way, what the two
ends of a session say to each other in a `frame`, which the relay carries unread: `up/` what a
computer writes and `down/` what our end does."""

from __future__ import annotations

import asyncio
import hashlib
import re
import sys
from pathlib import Path
from types import SimpleNamespace

from durin import _json as json
from durin.computer import host, quota, sandbox, setups
from durin.rosadelmar.relay import BEAT, Computer, Relay
from durin.session import jobs, mask

EXAMPLES = Path(__file__).resolve().parents[1] / "examples/relay"
RUN = "0b5e4d3c-2a19-4f8e-9d7c-6b5a49382716"
OTHER = "1c6f5e4d-3b2a-4f9e-8d7c-6b5a49382717"


def _examples(where: str) -> dict[str, list[dict]]:
    """The examples of ``where`` by kind, oldest first."""
    kinds: dict[str, list[tuple[int, dict]]] = {}
    for path in (EXAMPLES / where).glob("*.json"):
        kind, number = re.fullmatch(r"([a-z]+)\.([0-9]+)\.json", path.name).groups()
        kinds.setdefault(kind, []).append((int(number), json.loads(path.read_text())))
    return {kind: [one for _, one in sorted(each)] for kind, each in kinds.items()}


def _newest(where: str) -> dict[str, dict]:
    return {kind: each[-1] for kind, each in _examples(where).items()}


async def _listening(handler) -> tuple[object, str]:
    from websockets.asyncio.server import serve

    server = await serve(handler, "127.0.0.1", 0, max_size=None)
    return server, f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"


def _text(document) -> str:
    return json.dumps(document, separators=(",", ":"))


def test_a_computers_one_connection_says_its_examples_and_reads_the_relays(monkeypatch, tmp_path):
    """A computer holding a run on its one connection says its word, beats, holds the run, sends a
    frame, says it has seen and had what came, and lets the run go, each as its newest example
    says; and reads every example the relay says down it, the list of its runs, a run held and one
    refused, a pong, a frame and a receipt, passing none over. Asked what is no run's, a sign-in
    and a thread's turn and a seat to try on a harness it does not have, its host answers
    each as its newest example says (``host._Control``); asked to look again, it answers nothing."""
    size = {"cores": 8, "memory_bytes": 17179869184, "gpus": 1}
    monkeypatch.setattr(setups, "size", lambda: size)
    monkeypatch.setattr(setups.isolation, "can_grade", lambda: True)
    up, down = _newest("computer/up"), _examples("computer/down")
    said = {"harness": "codex", "name": "codex-acp", "version": "0.9.0", "models": ["gpt-6"]}
    # Its person's own login of Codex and an account of it, each with its plan's limits as read.
    rows = [
        setups.Setup("codex", "codex", None, sign_in=(("web", "Open browser"),)),
        setups.Setup(
            "codex/work",
            "codex",
            Path("/home/person/work"),
            why="it is not signed in",
            account="work",
            sign_in=(("device", "Use a device code"),),
        ),
    ]
    readings = {
        name: quota.reading("codex", name, {"rateLimits": limits}, 1765101600)
        for name, limits in (
            (
                "codex",
                {
                    "primary": {
                        "usedPercent": 100,
                        "windowDurationMins": 300,
                        "resetsAt": 1765105200,
                    },
                    "secondary": {
                        "usedPercent": 63,
                        "windowDurationMins": 10080,
                        "resetsAt": 1765620000,
                    },
                    "planType": "plus",
                },
            ),
            (
                "codex/work",
                {
                    "primary": {
                        "usedPercent": 12.5,
                        "windowDurationMins": 300,
                        "resetsAt": 1765112400,
                    },
                    "secondary": {
                        "usedPercent": 4,
                        "windowDurationMins": 10080,
                        "resetsAt": 1765620000,
                    },
                    "planType": "pro",
                },
            ),
        )
    }
    resources = {
        "pressure": "warn",
        "ram_available_gib": 1.3,
        "ram_total_gib": 16.0,
        "swap_used_gib": 2.0,
        "agents": 3,
        "woke": {"at": 1765101600, "slept_s": 90},
    }
    pending = setups.word([setups.Setup("codex", "codex", None)], False, None, private=True)
    unsandboxed = dict.fromkeys(("codex", "codex/work"), sandbox.PASTE.format(sandbox.ALLOWS))
    word = setups.word(rows, False, [said], readings, resources, unsandboxed, private=True)
    assert pending in _examples("computer/up")["word"]
    assert "resources" not in setups.word(rows, True, resources=resources)

    async def scripted():
        came: list[dict] = []
        done, answered = asyncio.Event(), asyncio.Event()

        async def handler(socket):
            for listed in down["listed"]:
                await socket.send(_text(listed))
            for kind in (
                "try",
                "signin",
                "signininput",
                "signincancel",
                "threadturn",
                "threadcancel",
                "recheck",
            ):
                for each in down[kind]:
                    await socket.send(_text(each))
            async for message in socket:
                said = json.loads(message)
                came.append(said)
                if all(up[kind] in came for kind in ("signinevent", "threadevent", "trydone")):
                    answered.set()
                if said.get("hold") == RUN:
                    for held in down["held"]:
                        await socket.send(_text(held))
                    for each in (*down["refused"], *down["pong"], *down["frame"]):
                        await socket.send(_text(each))
                if said.get("id") == 1:
                    for have in down["have"]:
                        await socket.send(_text(have))
                if said.get("let") == RUN:
                    done.set()

        server, address = await _listening(handler)
        computer = Computer(address, "key")
        control = host._Control(computer, tmp_path)
        computer.control = control.take
        await computer.say(pending)
        running = asyncio.ensure_future(computer.run())
        one, other = computer.relay(RUN), computer.relay(OTHER)
        held = [asyncio.ensure_future(each.run()) for each in (one, other)]
        frames = await asyncio.wait_for(anext(one.sessions()), 5)
        opened = await asyncio.wait_for(frames.receive(), 5)
        await computer.say(word)
        await frames.send({"kind": "hello"})
        # Its receipt goes once its session has acted on the open, as it asks for what follows.
        following = asyncio.ensure_future(frames.receive())
        async with asyncio.timeout(5):
            while not any(said.get("have") == 1 for said in came):
                await asyncio.sleep(0.01)
        following.cancel()
        held[0].cancel()
        await asyncio.wait_for(done.wait(), 5)
        await asyncio.wait_for(answered.wait(), 30)
        held[1].cancel()
        control.close()
        running.cancel()
        server.close()
        return came, opened, computer.listed, one._unknown + other._unknown

    came, opened, listed, unknown = asyncio.run(scripted())
    assert listed == down["listed"][-1] and opened == {"kind": "open"} and unknown == 0
    assert json.loads(BEAT) == up["beat"]
    assert pending in came
    for kind, example in up.items():
        assert example in came, f"{kind}: {example} is not what Durin says now: {came}"
    assert word == up["word"]


def test_our_end_says_its_examples_and_reads_the_relays():
    """Our end of a run, on its own connection, sends a frame to a person's computer and says it
    has seen and had one that came, each as its newest example says; and reads every example the
    relay says down it, where the computers stand and what each said of itself, a frame from one,
    and a receipt, passing none over."""
    up, down = _newest("ours/up"), _examples("ours/down")

    async def scripted():
        came: list[dict] = []
        had = asyncio.Event()

        async def handler(socket):
            for each in (*down["have"], *down["computers"], *down["frame"]):
                await socket.send(_text(each))
            async for message in socket:
                said = json.loads(message)
                came.append(said)
                if "have" in said:
                    had.set()

        server, address = await _listening(handler)
        relay = Relay(address, RUN, "token", end="campaign")
        frames = relay.session("lab-ada", person="sub_ada")
        running = asyncio.ensure_future(relay.run())
        await frames.send({"kind": "open"})
        answered = await asyncio.wait_for(frames.receive(), 5)
        await frames.close()
        await asyncio.wait_for(had.wait(), 5)
        running.cancel()
        server.close()
        said = (
            relay.computers,
            relay.offered,
            relay.unready,
            relay.unsandboxed,
            relay.room,
            relay.wire,
            relay.size,
            relay.resources,
            relay.grader,
        )
        return came, answered, said, relay._unknown

    came, answered, said, unknown = asyncio.run(scripted())
    computers = down["computers"][-1]
    keys = ("computers", "setups", "unready", "unsandboxed")
    keys += ("room", "wire", "size", "resources", "grader")
    assert said == tuple(computers[key] for key in keys) and unknown == 0
    assert answered == down["frame"][-1]["frame"]
    for kind, example in up.items():
        assert example in came, f"{kind}: {example} is not what Durin says now: {came}"


def test_a_jobs_large_output_is_asked_for_and_linked_as_the_examples_say(monkeypatch, tmp_path):
    """A computer that started again before a job's large output had gone to its run's store asks
    our end for its link, our end answers, and the computer sends the file by it and names it in the
    job's end, each as its newest example says; and each reads every example of the other's."""
    up, down = _examples("session/up")["job"], _examples("session/down")["job"]
    made, name = b"weights " * 4, up[-1]["job"]
    sha = hashlib.sha256(made).hexdigest()
    links, sent = down[-1]["put_links"], []
    monkeypatch.setattr(host.links, "put", sent.append)

    async def scripted(answer: dict) -> list[dict]:
        directory = tmp_path / f"run-{len(sent)}" / "session"
        kept = directory.parent / jobs.KEEP / directory.name / name
        for folder in (kept, directory / "made"):
            folder.mkdir(parents=True)
        (directory / "made" / "large").write_bytes(made)
        ended = {"status": {"state": "succeeded"}, "outputs": {"large": len(made)}}
        ended |= {"on_computer": {"large": sha}, "logs": [], "place": "made"}
        (kept / jobs.JOB).write_text(json.dumps({"logs": [], "place": "made", "store_puts": True}))
        (kept / jobs.END).write_text(json.dumps(ended))
        came: list[dict] = []

        async def send(frame) -> None:
            came.append(frame)
            if "puts" in frame:
                await runs.handle(answer)

        lab = SimpleNamespace(python=(Path(sys.executable).parent,))
        session = SimpleNamespace(directory=directory, lab=lab)
        cache = host.Cache(tmp_path / "cache")
        runs = jobs.Runs(session, directory.parent, send, mask.Mask(directory), cache)
        await runs.resume()
        await asyncio.wait_for(asyncio.gather(*runs.tasks.values()), 5)
        return came

    for answer in down:
        asked, ended = asyncio.run(scripted(answer))
        assert asked == up[-1] and ended["ended"]["on_computer"] == {"large": sha}
        assert [dict(files) for files in sent[-1:]] == [
            {tmp_path / "cache" / "files" / sha: answer["put_links"][sha]}
        ]

    ours, said = jobs.Jobs(), []
    ours.bind(said.append)
    waiting = {"job": name, "bound": 2**20, "logs": []}
    landed = {"logs": tmp_path, "files": tmp_path / "files"}

    async def answered(example: dict) -> dict:
        said.clear()
        running = asyncio.create_task(
            asyncio.to_thread(ours.run, waiting, **landed, puts=lambda sizes: links)
        )
        async with asyncio.timeout(5):
            while not said:
                await asyncio.sleep(0.01)
            assert ours.received(example) == []
            while len(said) < 2:
                await asyncio.sleep(0.01)
        ours.received({"job": name, "ended": {"status": {"state": "succeeded"}}})
        await running
        return said[-1]

    for example in up:
        assert asyncio.run(answered(example)) == down[-1]
    # A job our end waits on no more has no link, and is told so at once.
    assert ours.received(up[-1]) == [{"kind": "job", "job": name, "put_links": {}}]
