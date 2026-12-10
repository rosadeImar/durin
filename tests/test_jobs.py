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
        assert f'(allow file-write* (subpath "{root.resolve()}"))' in profile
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


def test_a_job_holds_its_sessions_memory_while_it_runs(computer):
    """What a job holds is its session's, beside its turn's (``durin.computer.resources``): the job
    here runs until it has been seen."""
    seen = computer.tmp / "seen"
    waits = f"import os, time\nwhile not os.path.exists({str(seen)!r}):\n    time.sleep(0.01)\n"
    (computer.directory.parent / "tools" / "body.py").write_text(waits)
    held = []

    def look() -> None:
        until = time.monotonic() + 30
        while not held and time.monotonic() < until:
            held.extend(resources.sample(computer.tmp)["sessions"].items())
        seen.touch()

    looking = threading.Thread(target=look)
    looking.start()
    up = _ran(computer, {**_job([]), "large": {}}, lambda asked: None)
    looking.join()
    assert up[-1]["ended"]["status"]["state"] == "succeeded", up[-1]
    [(run, sessions)] = held
    assert run == "run" and sessions.keys() == {"session"} and sessions["session"] > 0
    assert resources.sample(computer.tmp)["sessions"] == {}
