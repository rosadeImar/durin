"""A lab's job on its computer finds each large file of its commit by the SHA-256 its pointer names,
where its computer holds it (`durin.session.jobs.Runs`): its cache (`durin.computer.host.Cache`),
else its lab's folder, where the file there is those bytes, with no network; and only where it
holds them nowhere does it ask its run, for what its job says its run holds, which then comes once
by its link into its cache. Its run's end is the test's: what the job sends up it answers itself,
a link a file on this computer."""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from durin.computer import resources
from durin.computer.host import Cache
from durin.session import jobs, mask
from durin.session.frames import decoded
from durin.session.isolation import Fence
from durin.session.jobs import Runs

DATA = os.urandom(2**20 + 1)
SHA = hashlib.sha256(DATA).hexdigest()
# What a lab's folder holds of a file whose bytes it does not: the pointer its commit holds.
POINTER = f"version https://git-lfs.github.com/spec/v1\noid sha256:{SHA}\nsize {len(DATA)}\n"
# The job's body: the SHA-256 of each large file's bytes as its source holds them, in its output.
BODY = """import hashlib, os
made = os.path.join(os.environ["COMPUTE_OUTPUT"], "made")
os.makedirs(made)
for name in os.listdir("large"):
    with open(os.path.join("large", name), "rb") as stream:
        seen = hashlib.sha256(stream.read()).hexdigest()
    with open(os.path.join(made, name), "w") as out:
        out.write(seen)
"""


@pytest.fixture
def computer(tmp_path):
    """A session's folder on a computer, its lab's clone at ``lab``, its helpers beside it, and the
    computer's cache."""
    directory = tmp_path / "run" / "island" / "session"
    (directory / "lab").mkdir(parents=True)
    tools = directory.parent / "tools"
    tools.mkdir()
    (tools / "body.py").write_text(BODY)
    return SimpleNamespace(directory=directory, cache=Cache(tmp_path / "cache"), tmp=tmp_path)


def _job(held: list[str]) -> dict:
    return {
        "kind": "job",
        "job": "one",
        "cores": 1,
        "bound": 2**30,
        "source": "../tools",
        "argv": ["body.py"],
        "environment": {},
        "logs": ["stdout.log", "stderr.log"],
        "large": {"model.bin": SHA},
        "held": held,
        "trees": [],
        "output": "made",
        "place": "compute/one",
    }


def _ran(
    computer, job: dict, links: Callable[[list[str]], dict | None], fence: Fence | None = None
) -> list[dict]:
    """Every frame the computer sent up of ``job``, each ``lacks`` answered with ``links``, or
    left unanswered where it gives None, run within ``fence`` where one is given."""
    up: list[dict] = []

    async def run() -> None:
        ended = asyncio.Event()

        async def send(frame) -> None:
            up.append(dict(frame))
            if "lacks" in frame and (answer := links(frame["lacks"])) is not None:
                await runs.handle({"job": frame["job"], "links": answer})
            if "ended" in frame:
                ended.set()

        python = SimpleNamespace(python=(Path(sys.executable).parent,))
        session = SimpleNamespace(directory=computer.directory, lab=python)
        root = computer.directory.parents[1]
        runs = Runs(
            session, root, send, mask.Mask(computer.directory), computer.cache, lambda: fence
        )
        await runs.handle(job)
        await asyncio.wait_for(ended.wait(), 60)

    asyncio.run(run())
    return up


def _linked(path: Path) -> dict:
    """A run's link to the file at ``path``, as its store signs one: here, a file of this
    computer's own."""
    size = path.stat().st_size
    return {
        "size": size,
        "parts": [{"url": path.as_uri(), "offset": 0, "length": size, "headers": {}}],
    }


@pytest.mark.parametrize("where", ["folder", "cache", "run"])
def test_a_large_file_comes_from_its_folder_or_its_cache_and_only_else_from_its_run(
    computer, where
):
    """A pointer a run committed, as a task's starter network, stands in its lab's folder as the
    pointer, its bytes the run's data in the computer's cache: every `work` job of a lab on a Mac
    ended at once while the job looked for them in the folder alone (4 December 2026). A file its
    computer holds nowhere, as one another lab's job made, comes from its run, asked for once."""
    lab = computer.directory / "lab" / "model.bin"
    lab.write_bytes(DATA if where == "folder" else POINTER.encode())
    if where == "cache":
        computer.cache.path(SHA).write_bytes(DATA)
    store = computer.tmp / "store"
    store.write_bytes(DATA)
    asked = []

    def links(lacks: list[str]) -> dict:
        asked.append(lacks)
        return {sha: _linked(store) for sha in lacks}

    up = _ran(computer, _job([SHA]), links)
    (ended,) = [frame["ended"] for frame in up if "ended" in frame]
    assert ended["status"]["state"] == "succeeded", ended
    assert (computer.directory / "compute" / "one" / SHA).read_text() == SHA
    # Asked for only where the computer held it nowhere, and then kept, for every later job.
    assert asked == ([[SHA]] if where == "run" else [])
    assert computer.cache.path(SHA).is_file() == (where != "folder")


def test_a_job_runs_within_its_labs_fence(computer, sandbox):
    """A job runs what its lab wrote, so on a computer that fences its lab's turns it runs within
    the same fence, which it is given as it starts (`durin.computer.sandbox`)."""
    (computer.directory / "lab" / "model.bin").write_bytes(DATA)
    root = computer.directory.parents[1]
    fence = Fence(home=computer.tmp, readable=(Path(sys.executable).parent,), writable=(root,))
    up = _ran(computer, _job([SHA]), lambda lacks: None, fence)
    (ended,) = [frame["ended"] for frame in up if "ended" in frame]
    assert ended["status"]["state"] == "succeeded", ended
    (profile,) = [path.read_text() for path in sandbox.iterdir()]
    if sys.platform == "darwin":
        assert f'(allow file-write* (subpath "{root.resolve()}")' in profile
    else:
        assert f"--write\n{root}\n" in profile


def test_a_large_file_held_nowhere_is_refused_unasked(computer):
    (computer.directory / "lab" / "model.bin").write_text(POINTER)
    asked = []
    up = _ran(computer, _job([]), lambda lacks: asked.append(lacks) or {})
    (ended,) = [frame["ended"] for frame in up if "ended" in frame]
    assert ended["status"]["state"] == "failed"
    assert "nowhere else on this computer or in its run" in ended["error"], ended
    assert asked == [] and not computer.cache.path(SHA).exists()


def test_a_job_whose_run_never_answers_goes_without_and_gives_its_turn_back(computer, monkeypatch):
    """A job waits for its run's links while it holds its turn of the computer's queue: an end that
    has gone, or whose store does not answer, would hold it, and every job behind it, until the
    session ended. It waits ``ASK_SECONDS`` and goes without, in words that say so."""
    monkeypatch.setattr(jobs, "ASK_SECONDS", 0.2)
    (computer.directory / "lab" / "model.bin").write_text(POINTER)
    up = _ran(computer, _job([SHA]), lambda lacks: None)
    (ended,) = [frame["ended"] for frame in up if "ended" in frame]
    assert ended["status"]["state"] == "failed"
    assert "its run did not answer" in ended["error"] and "run the command again" in ended["error"]
    assert jobs._HELD == 0


@pytest.mark.parametrize("link", ["x", {}, [1], None])
def test_what_is_no_link_fails_its_job_in_words_and_keeps_nothing(computer, link):
    """What comes down as a file's link and is none fails the job that asked, in the words of a
    file that did not come, and nothing of it is kept."""
    (computer.directory / "lab" / "model.bin").write_text(POINTER)
    up = _ran(computer, _job([SHA]), lambda lacks: {sha: link for sha in lacks})
    (ended,) = [frame["ended"] for frame in up if "ended" in frame]
    assert ended["status"]["state"] == "failed"
    assert "did not come here" in ended["error"] and "run the command again" in ended["error"]
    assert not computer.cache.path(SHA).exists()


@pytest.mark.parametrize(
    "store", ["takes", "holds already", "gives no link", "fails", "refuses", "is silent"]
)
def test_a_large_output_goes_to_its_runs_store_or_else_comes_home(computer, monkeypatch, store):
    """An output over ``home`` of a job that says ``store_puts`` goes to its run's store by a link,
    each file once, and none of it in a frame; where it cannot, it comes home whole, as a small one
    does, and is never said to be kept. One that holds a login always comes home, masked."""
    monkeypatch.setattr(jobs, "ASK_SECONDS", 0.2 if store == "is silent" else 60)
    login = b"rdmc_" + b"k" * 40
    outputs = {
        "large": DATA,
        "again": DATA,
        "small": b"small",
        "login": DATA[:500_000] + b" " + login + b" " + DATA[500_000:],
    }
    given = computer.directory / "lab" / "given"
    given.mkdir()
    for name, data in outputs.items():
        (given / name).write_bytes(data)
    (computer.directory.parent / "tools" / "body.py").write_text(
        "import os, shutil\n"
        f"shutil.copytree({str(given)!r}, os.path.join(os.environ['COMPUTE_OUTPUT'], 'made'))"
    )
    held, asked, frames = computer.tmp / "store", [], []

    def puts(sizes: dict[str, int]) -> dict:
        asked.append(sizes)
        if store == "fails":
            raise OSError("its store is away")
        if store == "holds already":
            return dict.fromkeys(sizes)
        # A store with no place for it: a folder's name that is a file's.
        place = given / "small" if store == "refuses" else held
        links = {sha: {"parts": [{"url": (place / sha).as_uri()}]} for sha in sizes}
        return (
            {} if store == "gives no link" else {s: {**links[s], "size": sizes[s]} for s in links}
        )

    async def run() -> dict:
        ours, loop = jobs.Jobs(), asyncio.get_running_loop()

        async def send(frame) -> None:
            frames.append(frame)
            if store != "is silent" or "puts" not in frame:
                for answer in ours.received(frame):
                    await runs.handle(answer)

        python = SimpleNamespace(python=(Path(sys.executable).parent,))
        session = SimpleNamespace(directory=computer.directory, lab=python)
        root = computer.directory.parents[1]
        runs = Runs(session, root, send, mask.Mask(computer.directory), computer.cache)
        ours.bind(lambda frame: asyncio.run_coroutine_threadsafe(runs.handle(frame), loop))
        job = {**_job([]), "large": {}, "home": 1000, "store_puts": True}
        landed = {"logs": computer.tmp / "logs", "files": computer.tmp / "files"}
        result = await asyncio.wait_for(asyncio.to_thread(ours.run, job, **landed, puts=puts), 60)
        await asyncio.gather(*runs.tasks.values())
        return result

    result = asyncio.run(run())
    assert result["status"]["state"] == "succeeded", result
    masked = outputs["login"].replace(login, b"*" * len(login))
    home = {**outputs, "login": masked}
    if store in ("takes", "holds already"):
        if store == "takes":
            assert [path.name for path in held.iterdir()] == [SHA]
            assert (held / SHA).read_bytes() == DATA
        else:
            assert not held.exists()
        assert result["on_computer"] == dict.fromkeys(("again", "large"), len(DATA))
        del home["large"], home["again"]
    else:
        assert not held.exists() and result["on_computer"] == {}
    assert {path.name: path.read_bytes() for path in (computer.tmp / "files").iterdir()} == home
    assert result["outputs"] == {
        name: hashlib.sha256(home.get(name, DATA)).hexdigest() for name in sorted(outputs)
    }
    assert asked == ([] if store == "is silent" else [{SHA: len(DATA)}])
    # What goes by a link goes by no frame.
    said = {frame["file"] for frame in frames if "file" in frame}
    assert said == home.keys()


@pytest.mark.parametrize("when", ["it lacks a file", "it runs", "it stores", "it has ended"])
def test_a_job_whose_board_moves_is_heard_whole_by_the_end_it_moves_to(computer, monkeypatch, when):
    """The end a board moves to sends the job again and has heard nothing of it. The job goes on,
    begun once, and that end has its logs, its outputs and its end from their start, and is asked
    again for what the one before it did not give; a piece that set out for that one spoils
    nothing."""
    monkeypatch.setattr(jobs, "LIVE_SECONDS", 0.05)
    (computer.directory / "lab" / "model.bin").write_text(POINTER)
    store, go = computer.tmp / "store", computer.tmp / "go"
    store.write_bytes(DATA)
    (computer.directory.parent / "tools" / "body.py").write_text(
        "import os, sys, time\n"
        "print('begun', flush=True)\n"
        f"while not os.path.exists({str(go)!r}):\n    time.sleep(0.01)\n"
        "print('over')\n"
        "os.makedirs(os.path.join(os.environ['COMPUTE_OUTPUT'], 'made'))\n"
        "for name, size in (('small', 10), ('large', 2000)):\n"
        "    with open(os.path.join(os.environ['COMPUTE_OUTPUT'], 'made', name), 'w') as out:\n"
        "        out.write('x' * size)\n"
    )
    job = {**_job([SHA]), "home": 1000, "store_puts": True}
    if when != "it runs":
        go.touch()
    sign = {"it lacks a file": "lacks", "it runs": "log", "it stores": "puts"}.get(when, "ended")

    async def run() -> dict:
        loop, seen = asyncio.get_running_loop(), asyncio.Event()
        ends = [jobs.Jobs()]

        async def send(frame) -> None:
            first = len(ends) == 1
            if first and sign in frame:
                seen.set()  # and the end it is sent to has gone
                return
            for answer in ends[-1].received(frame):
                await runs.handle(answer)

        python = SimpleNamespace(python=(Path(sys.executable).parent,))
        session = SimpleNamespace(directory=computer.directory, lab=python)
        root = computer.directory.parents[1]
        runs = Runs(session, root, send, mask.Mask(computer.directory), computer.cache)

        def asked(end: jobs.Jobs, name: str) -> asyncio.Task:
            end.bind(lambda frame: asyncio.run_coroutine_threadsafe(runs.handle(frame), loop))
            held = computer.tmp / name
            return asyncio.create_task(
                asyncio.to_thread(
                    end.run,
                    job,
                    logs=held / "logs",
                    files=held / "files",
                    links=lambda lacks: {sha: _linked(store) for sha in lacks},
                    puts=dict.fromkeys,
                )
            )

        before = asked(ends[0], "before")
        await asyncio.wait_for(seen.wait(), 30)
        moved = jobs.Jobs()
        down = moved.bind

        def late(send_down) -> None:
            def first(frame) -> None:
                stray = {"log": "stdout.log", "offset": 6, "data": jobs.encoded(b"late")}
                moved.received({"kind": "job", "job": "one", **stray})
                down(send_down)
                send_down(frame)

            down(first)

        monkeypatch.setattr(moved, "bind", late)
        ends.append(moved)
        after = asked(moved, "after")
        try:
            async with asyncio.timeout(20):
                if when == "it runs":
                    while moved.logged("one") != len("begun\n"):
                        await asyncio.sleep(0.01)
                    assert moved.reading("one")["where"] == "running"
                    go.touch()
                result = await asyncio.shield(after)
                await asyncio.gather(*runs.tasks.values())
                return result
        finally:
            go.touch()
            for end in ends:
                end.close("it has gone")
            await asyncio.gather(before, after)

    result = asyncio.run(run())
    assert result["status"]["state"] == "succeeded", result
    assert (computer.tmp / "after/logs/stdout.log").read_text() == "begun\nover\n"
    assert (computer.tmp / "after/files/small").read_text() == "x" * 10
    assert result["on_computer"] == {"large": 2000} and jobs._HELD == 0
    assert not any((computer.directory.parents[1] / jobs.KEEP).glob("*/*"))


def test_a_job_holds_its_sessions_memory_while_it_runs(computer):
    """What a job holds is its session's, beside its turn's (``durin.computer.resources``): the job
    here runs until it has been seen."""
    seen = computer.tmp / "seen"
    waits = f"import os, time\nwhile not os.path.exists({str(seen)!r}):\n    time.sleep(0.01)\n"
    (computer.directory.parent / "tools" / "body.py").write_text(waits)
    held = []

    def look() -> None:
        until = time.monotonic() + 30
        while time.monotonic() < until:
            # In its first instant a job may hold less than is told.
            sessions = resources.sample(computer.tmp)["sessions"]
            if any(sessions.get("run", {}).values()):
                held.extend(sessions.items())
                break
        seen.touch()

    looking = threading.Thread(target=look)
    looking.start()
    up = _ran(computer, {**_job([]), "large": {}}, lambda asked: None)
    looking.join()
    assert up[-1]["ended"]["status"]["state"] == "succeeded", up[-1]
    [(run, sessions)] = held
    assert run == "run" and sessions.keys() == {"session"} and sessions["session"] > 0
    assert resources.sample(computer.tmp)["sessions"] == {}


@pytest.mark.parametrize("platform", [None, "macos-arm64", "linux-aarch64"])
def test_a_runs_grader_uses_its_own_python_and_shares_the_job_queue_and_cache(
    tmp_path, monkeypatch, platform
):
    """A non-agent session receives ordinary jobs. The driver uses Durin's Python, the rooms
    use the task's, and only the first job asks for a shared input."""
    from durin import _json as json
    from durin.computer import host
    from durin.rosadelmar import relay
    from durin.session import frames, isolation

    monkeypatch.setattr(isolation, "can_grade", lambda: True)
    root, cache = tmp_path / "run", Cache(tmp_path / "cache")
    grader = root / ".grader"
    session = {"kind": "grader"}
    world = {}
    if platform:
        monkeypatch.setattr(host, "PLATFORM", platform)
        monkeypatch.setattr(host.platform, "mac_ver", lambda: ("14.0", "", ""))
        # The tree, wheels and native tool are already in the cache, as after an agent opened.
        tree = cache.root / "images" / ("a" * 64)
        (tree / "python").mkdir(parents=True)
        wheels = {"program": [], "lab": [], "minimum": "12.0"}
        (tree / "python/platforms.json").write_text(json.dumps({platform: wheels}))
        (cache.libraries(wheels) / "program/task_library.py").write_text("answer = 42")
        tool = b"#!/bin/sh\necho native\n"
        digest = hashlib.sha256(tool).hexdigest()
        row = {
            "url": "https://example.org/tool",
            "path": "tool",
            "file": "bin/tool",
            "sha256": digest,
            "bytes": len(tool),
        }
        native = {"path": ["bin"], "rows": [row]}
        with monkeypatch.context() as vendor:
            vendor.setattr(
                host.links, "fetch", lambda files: [path.write_bytes(tool) for path in files]
            )
            cache.toolchain(native)
        world = {
            "task": {"sha256": tree.name},
            "toolchains": [{"name": "tool", "platforms": {platform: native}}],
        }
        session.update(
            environment={"TASK_SITE": "/task/python"},
            libraries={
                "site": ["/task/python/program"],
                "scripts": [],
                "python": host._PYTHON,
                "platforms": "/task/python/platforms.json",
            },
        )
    script = b"""
import importlib.util, os, sys, subprocess
from pathlib import Path
assert sys.executable == os.environ["DRIVER"]
assert importlib.util.find_spec("task_library") is None
room = os.environ["RESEARCH_ROOM_PYTHON"]
if "COMPUTE_TASK" in os.environ:
    assert Path(os.environ["TASK_SITE"]) == Path(os.environ["COMPUTE_TASK"]) / "python"
    assert subprocess.check_output(["tool"]).strip() == b"native"
    check = "from task_library import answer; assert answer == 42"
    subprocess.run([room, "-I", "-c", check], check=True)
else:
    assert room == sys.executable
""" + BODY.encode()
    entry = {"path": "source/driver.py", "type": "file", "mode": 0o444}
    store = tmp_path / "input"
    store.write_bytes(DATA)
    asked = []

    def links(lacks):
        asked.append(lacks)
        return {SHA: _linked(store)}

    async def serve():
        loop, down = asyncio.get_running_loop(), asyncio.Queue()
        ours = jobs.Jobs()
        ours.bind(lambda frame: loop.call_soon_threadsafe(down.put_nowait, frame))
        ended = []
        down.put_nowait(
            {
                "kind": "open",
                "wire": relay.OTHERS,
                "session": session,
                "wakes": False,
                "world": world,
                "lay": [entry],
            }
        )

        async def send(frame):
            if frame["kind"] == "lacks":
                assert frame["paths"] == [entry["path"]]
                down.put_nowait({"kind": "lay", "lay": [{**entry, "data": frames.encoded(script)}]})
            elif frame["kind"] == "job":
                if "running" in frame:
                    assert jobs._queue().held == 1
                for answer in ours.received(frame):
                    down.put_nowait(answer)
            else:
                ended.append(frame)
                ours.close(str(frame))

        channel = SimpleNamespace(send=send, receive=down.get)
        serving = asyncio.create_task(host.serve(channel, root, cache=cache.root))
        serving.add_done_callback(lambda _: ours.close("the host stopped"))
        for name in ("first", "second"):
            job = dict(
                _job([SHA]),
                source="source",
                argv=["driver.py"],
                job=name,
                place=f"results/{name}",
                environment={"DRIVER": sys.executable},
            )
            files = tmp_path / name
            result = await asyncio.to_thread(ours.run, job, logs=tmp_path, files=files, links=links)
            assert result["status"]["state"] == "succeeded", (
                result,
                (tmp_path / "stderr.log").read_text()
                if (tmp_path / "stderr.log").exists()
                else ended,
            )
            assert (files / SHA).read_text() == SHA
        down.put_nowait({"kind": "stop"})
        await serving
        assert ended == [{"kind": "ended", "ended": "exit", "exit_code": 0, "error": None}]

    asyncio.run(asyncio.wait_for(serve(), 30))
    assert asked == [[SHA]] and cache.path(SHA).read_bytes() == DATA
    assert grader.stat().st_mode & 0o777 == 0o700
    assert not (root / jobs.KEEP).exists()


def test_a_fenced_work_job_sees_its_own_spool_but_no_grader_or_login(computer, monkeypatch):
    from durin.computer import host
    from durin.harness import harnesses, logins
    from durin.session import isolation, session_program

    if sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST:
        pytest.skip("no agent sandbox")
    root = computer.directory.parents[1]
    grader = root / ".grader"
    grader.mkdir()
    (grader / "private").write_text("private")
    monkeypatch.setenv("HOME", str(computer.tmp))
    harness = harnesses.Harness("codex", "codex", "1", "codex-acp", ("/x",), "")
    monkeypatch.setattr(harnesses, "named", lambda _: harness)
    login = logins.folder("codex") / "auth.json"
    login.parent.mkdir(parents=True)
    login.write_text("dummy")
    script = f"""
from pathlib import Path
for path in ({str(grader / "private")!r}, {str(login)!r}):
    try:
        Path(path).read_bytes()
    except OSError:
        continue
    raise AssertionError(f"work read {{path}}")
"""
    (computer.directory.parent / "tools/body.py").write_text(script + BODY)
    (computer.directory / "lab/model.bin").write_bytes(DATA)
    lab = session_program.Lab(session_program.Network.of("off"), (), {}, 100, 2**30)
    session = session_program.Session(computer.directory, None, None, "", lab=lab, harness="codex")
    fence = host._fence(session, root, computer.cache, agent=True)
    up = _ran(computer, _job([]), lambda _: None, fence)
    assert up[-1]["ended"]["status"]["state"] == "succeeded", up
    assert (computer.directory / "compute" / "one" / SHA).read_text() == SHA


def test_a_jobs_command_reaches_its_labs_origin_and_not_the_computers_network(computer):
    """A job runs what its lab wrote, so it has its lab's network, as the lab's own commands have:
    what listens on this computer is out of its reach but by its proxy, where its clone's origin
    is. It writes its own output by its name, as any does."""
    from durin.session import isolation, session_program
    from durin.session.doors import RoomDoors

    if sys.platform != "darwin" and isolation.landlock() < 4:
        pytest.skip("no agent sandbox that keeps a program from the network")
    script = """
import os, socket, urllib.request
there = int(os.environ["THERE"])
try:
    socket.create_connection(("127.0.0.1", there), timeout=5)
except OSError:
    pass
else:
    raise AssertionError("reached the computer's own network")
for name in ("no_proxy", "NO_PROXY"):
    os.environ.pop(name, None)
with open("/dev/stderr", "w") as said:
    said.write(urllib.request.urlopen(f"http://127.0.0.1:{there}/", timeout=10).read().decode())
"""
    (computer.directory.parent / "tools" / "body.py").write_text(script)

    async def answer(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\norigin")
        await writer.drain()
        writer.close()

    fence = Fence(computer.tmp, session_program.installed(), (), isolated_network=True)
    up = []

    async def run():
        site = await asyncio.start_server(answer, "127.0.0.1", 0)
        port = site.sockets[0].getsockname()[1]
        ended = asyncio.Event()

        async def send(frame):
            up.append(dict(frame))
            if "ended" in frame:
                ended.set()

        python = SimpleNamespace(python=(Path(sys.executable).parent,))
        session = SimpleNamespace(directory=computer.directory, lab=python)
        reaches = RoomDoors(session_program.Network(()), ("127.0.0.1", port))
        root, masks = computer.directory.parents[1], mask.Mask(computer.directory)
        runs = Runs(session, root, send, masks, computer.cache, lambda: fence, reaches)
        await runs.handle({**_job([]), "large": {}, "environment": {"THERE": str(port)}})
        await asyncio.wait_for(ended.wait(), 60)
        site.close()

    asyncio.run(run())
    logs = b"".join(decoded(frame["data"]) for frame in up if frame.get("log") == "stderr.log")
    assert up[-1]["ended"]["status"]["state"] == "succeeded", logs
    assert logs == b"origin" and not isolation.GROUPS


@pytest.mark.parametrize(
    ("limit", "said", "state"),
    [
        ({"WORK_WALL_SECONDS": 0}, {}, "timed_out"),
        ({}, {"wall_seconds": 0}, "timed_out"),
        ({"WORK_WALL_SECONDS": 0}, {"wall_seconds": 60}, "succeeded"),
        ({"FREE_DISK_BYTES": 2**62}, {}, "disk_limit"),
    ],
)
def test_a_job_ends_past_its_time_or_once_its_computers_disk_is_low(
    computer, monkeypatch, limit, said, state
):
    """A job that hangs would hold its cores for good, and one that fills the disk its person's
    whole computer: each ends, saying which, by its run's own time where that says one."""
    monkeypatch.setattr(jobs, "LIVE_SECONDS", 0.05)
    started = computer.tmp / "started"
    waits = f"import time\nopen({str(started)!r}, 'w').close()\ntime.sleep({{}})\n"
    seconds = 0.5 if state == "succeeded" else 600
    (computer.directory.parent / "tools" / "body.py").write_text(waits.format(seconds))
    full = jobs._full

    def low(folder):
        # The disk is low only once the job runs: before, it would not start.
        for name, value in limit.items() if started.exists() else ():
            monkeypatch.setattr(jobs, name, value)
        return full(folder)

    monkeypatch.setattr(jobs, "_full", low)
    up = _ran(computer, {**_job([]), "large": {}, **said}, lambda asked: None)
    ended = up[-1]["ended"]
    assert ended["status"]["state"] == state, ended
    assert ("error" in ended) == (state != "succeeded")


def test_a_job_does_not_start_on_a_disk_that_is_nearly_full(computer, monkeypatch):
    monkeypatch.setattr(jobs, "FREE_DISK_BYTES", 2**62)
    up = _ran(computer, {**_job([]), "large": {}}, lambda asked: None)
    ended = up[-1]["ended"]
    assert ended["status"]["state"] == "failed" and "disk left" in ended["error"]
    assert not (computer.directory / "compute" / "one").exists()
