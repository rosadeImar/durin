"""What a computer keeps of its runs, and for how long (`durin.computer.host`): an agent's folder
until it has ended and the relay has all it said, a run's until its list says it ended or has long
left it out, however long it is paused, and what its cache holds until five days after the last run
that used it. No test reaches a network: each
list, file and session is the test's."""

from __future__ import annotations

import asyncio
import fcntl
import functools
import gzip
import hashlib
import io
import os
import stat
import tarfile
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from durin import _json as json
from durin.computer import host
from durin.rosadelmar.relay import Refused, _Run
from durin.session import frames, jobs

DAY = 86400.0
RUN, OTHER, OLD = (f"{n}" * 8 + "-0000-4000-8000-000000000000" for n in (1, 2, 3))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _files(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*"))


# Removing a tree.


def test_a_tree_no_one_may_write_goes_and_the_caches_file_it_links_stays_as_it_was(tmp_path):
    kept, tree = tmp_path / "kept", tmp_path / "run/client"
    kept.write_bytes(b"data")
    kept.chmod(0o444)
    (tree / "deep/deeper").mkdir(parents=True)
    os.link(kept, tree / "deep/deeper/data")
    # As an agent may leave one.
    (tree / "shut").mkdir()
    (tree / "shut/file").write_text("x")
    (tree / "shut").chmod(0)
    for folder in (tree / "deep/deeper", tree / "deep", tree):
        folder.chmod(0o555)

    host._remove_tree(tree)

    assert list((tmp_path / "run").iterdir()) == []
    assert kept.read_bytes() == b"data" and stat.S_IMODE(kept.stat().st_mode) == 0o444


def test_a_link_goes_and_what_it_names_stays_as_it_was(tmp_path):
    """A lab of an older run works in its island's folder, which its groupmates share, by a link."""
    island = tmp_path / "islands/0/Ada/lab"
    island.mkdir(parents=True)
    (island / "work.py").write_text("work")
    island.chmod(0o555)
    lab = tmp_path / "Ada"
    lab.mkdir()
    (lab / "lab").symlink_to("../islands/0/Ada/lab")
    (tmp_path / "beside").symlink_to(island)

    host._remove_tree(lab)
    host._remove_tree(tmp_path / "beside")
    host._remove_tree(tmp_path / "never there")

    assert _files(tmp_path) == [
        "islands", "islands/0", "islands/0/Ada", "islands/0/Ada/lab", "islands/0/Ada/lab/work.py"
    ]  # fmt: skip
    assert stat.S_IMODE(island.stat().st_mode) == 0o555


# An agent that has ended.


class _Sessions:
    """A run's connection whose end opens a session of each name in turn, and closes once each has
    been served."""

    def __init__(self, *names: str) -> None:
        self.names, self.closed = names, []

    def session(self, name: str, end: str = "campaign") -> SimpleNamespace:
        async def close() -> None:
            self.closed.append(name)

        return SimpleNamespace(name=name, end=end, close=close)

    async def run(self) -> None:
        return None

    async def sessions(self):
        for name in self.names:
            yield self.session(name)


def _host_serves(monkeypatch, tmp_path: Path, connection, states: dict[str, str]) -> Path:
    """The run's folder once a host served ``connection``, each session of which left work there
    and stands as ``states`` says."""
    root = tmp_path / RUN

    async def serve(frames, root, *, held, **given):
        for place in ("lab", "scratch", "tmp", "native-home/own"):
            (root / frames.name / place).mkdir(parents=True, exist_ok=True)
        (root / frames.name / "scratch/notes").write_text(frames.name)
        (root / jobs.KEEP / frames.name / "job").mkdir(parents=True, exist_ok=True)
        held.parent.mkdir(parents=True, exist_ok=True)
        if not held.is_file():
            held.write_text(json.dumps({states[frames.name]: {"kind": "ended"}}))

    monkeypatch.setattr(host, "serve", serve)
    arguments = SimpleNamespace(setups=(), cache=None, root=tmp_path, wall=None)
    asyncio.run(asyncio.wait_for(host._served(connection, root, arguments), 30))
    return root


def test_an_agents_folder_goes_as_it_ends_and_how_it_ended_stays(tmp_path, monkeypatch):
    """One at rest keeps its home, its scratch and its thread, which its next turn goes on from."""
    states = {"ada": "ended", "bob": "origin"}

    root = _host_serves(monkeypatch, tmp_path, _Sessions("ada", "bob"), states)

    assert not (root / "ada").exists() and not (root / jobs.KEEP / "ada").exists()
    kept = root / host.HELD / "campaign/ada.json"
    assert json.loads(kept.read_text()) == {"ended": {"kind": "ended"}}
    assert (root / "bob/scratch/notes").read_text() == "bob"
    assert (root / "bob/native-home/own").is_dir() and (root / jobs.KEEP / "bob/job").is_dir()


def test_a_session_that_ended_is_told_again_with_its_folder_gone(tmp_path):
    """Our end, connected again, asks how it ended and has the same answer, from no folder."""
    kept, said = tmp_path / host.HELD / "campaign/ada.json", []
    kept.parent.mkdir(parents=True)
    kept.write_text(json.dumps({"ended": {"kind": "ended", "ended": "exit"}}))

    async def send(frame):
        said.append(frame)

    asyncio.run(host.serve(SimpleNamespace(name="ada", send=send), tmp_path, held=kept))

    assert said == [{"kind": "ended", "ended": "exit"}] and not (tmp_path / "ada").exists()


def test_a_runs_graders_keep_the_folder_they_share(tmp_path, monkeypatch):
    names = (host.GRADER, f"{host.GRADER}-2")

    root = _host_serves(monkeypatch, tmp_path, _Sessions(*names), dict.fromkeys(names, "ended"))

    assert all((root / name / "scratch/notes").is_file() for name in names)


class _Relayed(_Run, _Sessions):
    """A run's connection to the relay, down as its agent ends with two frames the relay has not
    said it has."""

    def __init__(self) -> None:
        _Run.__init__(self, None)
        _Sessions.__init__(self, "ada")
        self._unsent["campaign"] = {1: "files", 2: "ended"}
        self.sent: list[str] = []

    def session(self, name: str, end: str = "campaign"):
        async def close() -> None:
            self.closed.append(name)

        made = _Run.session(self, name, end)
        made.close = close
        return made

    sessions = _Sessions.sessions

    async def send(self, text: str) -> None:
        self.sent.append(text)


def test_an_agents_folder_waits_for_the_relay_to_have_all_it_said(tmp_path, monkeypatch):
    """However long it is out of reach: until then what it said last is in this process alone. What
    was sent on its run after it does not hold it."""
    there: list[bool] = []

    class Connection(_Relayed):
        async def run(self) -> None:
            def look() -> None:
                there.append((tmp_path / RUN / "ada").is_dir())

            while not self.closed:
                await asyncio.sleep(0)
            await asyncio.sleep(0.05)
            look()
            await self._connected(self)
            await asyncio.sleep(0.05)
            look()
            self._unsent["campaign"][3] = "another's"
            await self._took({"end": "campaign", "have": 1})
            await asyncio.sleep(0.05)
            look()
            await self._took({"end": "campaign", "have": 2})

    connection = Connection()

    root = _host_serves(monkeypatch, tmp_path, connection, {"ada": "ended"})

    assert there == [True, True, True] and connection.sent[:2] == ["files", "ended"]
    assert not (root / "ada").exists()


def test_a_run_let_go_as_an_agent_waits_for_the_relay_leaves_its_folder(tmp_path, monkeypatch):
    class Connection(_Relayed):
        async def run(self) -> None:
            while not self.closed:
                await asyncio.sleep(0)
            await asyncio.sleep(0.05)
            raise Refused("409: another computer holds it")

    with pytest.raises(ExceptionGroup):
        _host_serves(monkeypatch, tmp_path, Connection(), {"ada": "ended"})

    assert (tmp_path / RUN / "ada").is_dir()


def test_an_agent_that_had_ended_as_the_host_started_keeps_its_folder_for_its_run(
    tmp_path, monkeypatch
):
    """The last process may have stopped before the relay had its last files, so how it ended is
    said again and nothing of it goes."""
    kept = tmp_path / RUN / host.HELD / "campaign/ada.json"
    kept.parent.mkdir(parents=True)
    kept.write_text(json.dumps({"ended": {"kind": "ended"}}))
    broken = kept.with_name("bob.json")
    broken.write_text("{")

    root = _host_serves(monkeypatch, tmp_path, _Sessions(), {})

    assert (root / "ada/scratch/notes").is_file() and (root / "bob").is_dir()


def test_a_removal_the_last_process_left_half_done_is_ended_as_its_run_is_served(
    tmp_path, monkeypatch
):
    left = tmp_path / RUN / f"{host._GONE}1"
    (left / "lab").mkdir(parents=True)
    (tmp_path / RUN / jobs.KEEP / f"{host._GONE}2").mkdir(parents=True)

    root = _host_serves(monkeypatch, tmp_path, _Sessions(), {})

    assert _files(root) == [jobs.KEEP]


# A run its list no longer names.


def _run_of(root: Path, name: str) -> Path:
    """The folder of a run a host served under ``root``."""
    (root / name / host.HELD / "campaign").mkdir(parents=True)
    (root / name / "ada/lab").mkdir(parents=True)
    return root / name


def _said(runs=(), ended=()) -> dict:
    return {
        "computer": {"name": "c"},
        "login": "l",
        "runs": [{"id": id, "standing": standing} for id, standing in runs],
        "ended": [{"id": id} for id in ended],
    }


class _Clock:
    """The host's clock, on by ``passed`` seconds."""

    passed = 0.0

    def __getattr__(self, name):
        return getattr(time, name)

    def time(self) -> float:
        return time.time() + self.passed

    def monotonic(self) -> float:
        return time.monotonic() + self.passed


@pytest.fixture
def serving(tmp_path, monkeypatch):
    """A host serving each list it is given in turn, or failing to list where one is an exception:
    what ``look`` sees after each."""
    monkeypatch.setattr(host, "LIST_SECONDS", 0.0)
    monkeypatch.setattr(host, "ENDING_SECONDS", 0.0)
    monkeypatch.setattr(host, "ABSENT_SECONDS", 0.0)
    monkeypatch.setattr(host, "time", clock := _Clock())
    monkeypatch.setattr(host.Cache, "collect", lambda self, root, **given: None)
    (tmp_path / "key").write_text("key\n")

    async def run(arguments, token, run, standing, computer=None):
        """A run served until it is let go, whose sessions take a moment to stop."""
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.02)
            served.stopped[run] = (arguments.root / run).is_dir()

    monkeypatch.setattr(host, "_run", run)

    def served(lists, look):
        """Each of ``lists`` is a list, or one and how long after the last it comes."""
        seen, coming = [], iter([*lists, host.Unpaired("over")])

        def listed(url, token):
            # Before the first too, dropped below.
            seen.append(look())
            said = next(coming)
            if isinstance(said, tuple):
                said, later = said
                clock.passed += later
            if isinstance(said, Exception):
                raise said
            return said

        monkeypatch.setattr(host, "runs", listed)
        arguments = SimpleNamespace(
            relay="wss://relay.test", wire=1, root=tmp_path / "runs", token_file=tmp_path / "key"
        )
        with pytest.raises(host.Unpaired, match="over"):
            asyncio.run(asyncio.wait_for(host._serving(arguments), 30))
        return seen[1:]

    # Whether each run's folder was still there once its sessions had stopped.
    served.stopped = {}
    return served


@pytest.mark.parametrize("ended", [(RUN,), ()], ids=["listed as ended", "listed no more"])
def test_a_runs_folder_stays_while_it_is_listed_and_goes_once_it_is_not(tmp_path, serving, ended):
    """A run paused for however long is listed; one that ended while the computer slept for longer
    than the list says so is only listed no more. Its sessions have stopped before it goes."""
    ours, other = _run_of(tmp_path / "runs", RUN), _run_of(tmp_path / "runs", OTHER)
    both = [(RUN, "paused"), (OTHER, "running")]

    seen = serving(
        [_said(both), _said(both), _said([(OTHER, "running")], ended)],
        lambda: (ours.exists(), (other / "ada/lab").is_dir()),
    )

    assert seen == [(True, True), (True, True), (False, True)] and serving.stopped[RUN]


def test_a_run_let_go_is_served_on_until_our_end_has_ended_its_labs(tmp_path, serving, monkeypatch):
    monkeypatch.setattr(host, "ENDING_SECONDS", 3600.0)
    ours = _run_of(tmp_path / "runs", RUN)

    seen = serving([_said([(RUN, "running")]), _said(ended=[RUN]), _said()], ours.exists)

    assert seen == [True, True, True]


def test_runs_an_older_durin_left_go_and_nothing_else_does(tmp_path, serving):
    root = tmp_path / "runs"
    old = _run_of(root, OLD)
    (root / f"{host._GONE}1/lab").mkdir(parents=True)
    # A thread's folder, a person's own by a run's name, and a link to a run's elsewhere.
    (root / "threads" / OLD / host.HELD).mkdir(parents=True)
    (root / OTHER).mkdir()
    (root / RUN).symlink_to(_run_of(tmp_path / "elsewhere", RUN))

    (seen,) = serving([_said()], lambda: sorted(path.name for path in root.glob("[!.]*")))

    assert not old.exists() and seen == [RUN, OTHER, "threads"]
    assert (root / "threads" / OLD / host.HELD).is_dir()
    assert (tmp_path / "elsewhere" / RUN / "ada/lab").is_dir()
    assert not list(root.glob(f"{host._GONE}*"))


def test_a_list_that_did_not_come_removes_nothing(tmp_path, serving):
    old = _run_of(tmp_path / "runs", OLD)
    failed = [OSError("the relay is out of reach"), ValueError("no list")]

    assert serving(failed, old.exists) == [True, True] and old.exists()


def test_a_run_a_list_says_ended_goes_two_minutes_later(tmp_path, serving, monkeypatch):
    """One this computer serves no more too, and one first only left out."""
    monkeypatch.setattr(host, "ENDING_SECONDS", 120.0)
    monkeypatch.setattr(host, "ABSENT_SECONDS", 900.0)
    ours, old = _run_of(tmp_path / "runs", RUN), _run_of(tmp_path / "runs", OLD)
    ended = _said(ended=[RUN, OLD])

    seen = serving(
        [_said([(RUN, "running")]), ended, (ended, 100), (ended, 30)],
        lambda: (ours.exists(), old.exists()),
    )

    assert seen == [(True, True)] * 3 + [(False, False)]


@pytest.mark.parametrize("served", [True, False], ids=["served", "on the disk alone"])
def test_a_run_missing_from_a_few_lists_is_kept_and_waits_anew_once_listed(
    tmp_path, serving, monkeypatch, served
):
    """The relay's end, starting again, brings its list in pieces: a paused run may be in neither
    part of it at first. One in neither for fifteen minutes goes."""
    monkeypatch.setattr(host, "ABSENT_SECONDS", 900.0)
    ours, listed = _run_of(tmp_path / "runs", RUN), _said([(RUN, "paused")])

    seen = serving(
        [
            *([listed] if served else []),
            _said(),
            (_said(), 800),
            (listed, 200),
            _said(),
            (_said(), 800),
            (_said(), 200),
        ],
        ours.exists,
    )

    assert seen == [True] * (len(seen) - 1) + [False]


def test_a_run_left_out_waits_anew_after_a_list_that_did_not_come(tmp_path, serving, monkeypatch):
    """Else the first list after an hour with none, itself in pieces, would remove it."""
    monkeypatch.setattr(host, "ABSENT_SECONDS", 900.0)
    ours = _run_of(tmp_path / "runs", RUN)

    seen = serving([_said(), OSError("out of reach"), (_said(), 3600)], ours.exists)

    assert seen == [True, True, True]


def test_a_run_the_relay_refused_waits_as_any_other_while_it_is_only_left_out(
    tmp_path, serving, monkeypatch
):
    monkeypatch.setattr(host, "ABSENT_SECONDS", 900.0)

    async def refused(arguments, token, run, standing, computer=None):
        return None

    monkeypatch.setattr(host, "_run", refused)
    ours = _run_of(tmp_path / "runs", RUN)

    seen = serving([_said([(RUN, "running")]), _said(), _said(), _said(ended=[RUN])], ours.exists)

    assert seen == [True, True, True, False]


def test_a_session_slow_to_stop_keeps_its_folder_and_holds_up_no_list(
    tmp_path, serving, monkeypatch
):
    monkeypatch.setattr(jobs, "STOP_SECONDS", 0.01)
    ours, let, cancels = _run_of(tmp_path / "runs", RUN), [], []

    async def slow(arguments, token, run, standing, computer=None):
        try:
            await asyncio.Event().wait()
        finally:
            while not let:
                try:
                    await asyncio.sleep(0.001)
                except asyncio.CancelledError:
                    cancels.append(run)

    monkeypatch.setattr(host, "_run", slow)

    def look() -> bool:
        looks.append(ours.exists())
        if len(looks) == 4:
            let.append(True)
        return looks[-1]

    looks: list[bool] = []

    seen = serving([_said([(RUN, "running")]), *[_said(ended=[RUN])] * 4], look)

    assert seen == [True, True, True, False, False] and cancels == []


def test_a_folder_that_cannot_be_removed_is_tried_again_and_stops_nothing(
    tmp_path, serving, monkeypatch, capsys
):
    stuck, other = _run_of(tmp_path / "runs", RUN), _run_of(tmp_path / "runs", OTHER)
    remove, tried = host._remove_tree, []

    def removed(path):
        if path == stuck:
            tried.append(path)
            if len(tried) == 1:
                raise PermissionError("not now")
        remove(path)

    monkeypatch.setattr(host, "_remove_tree", removed)

    seen = serving([_said(), _said()], lambda: (stuck.exists(), other.exists()))

    assert seen == [(True, False), (False, False)] and "not now" in capsys.readouterr().err


def test_the_cache_is_looked_through_at_the_first_list_and_as_a_run_goes(
    tmp_path, serving, monkeypatch
):
    """With what the run held, whose five days start then."""
    looks = []
    monkeypatch.setattr(
        host.Cache, "collect", lambda self, root, *, released: looks.append(set(released))
    )
    ours = _run_of(tmp_path / "runs", RUN)
    host.Cache(tmp_path / "cache", hold=ours / host.HELD_CACHE).hold_file("a" * 64)
    running = _said([(RUN, "running")])

    serving([running, running, _said(), _said()], lambda: None)

    assert looks == [set(), {("files", "a" * 64)}]


# What the cache keeps of what it downloads.


@functools.cache  # each names the time it was made
def _archive() -> bytes:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        member = tarfile.TarInfo("pkg/bin/tool")
        member.size, member.mode = 4, 0o755
        archive.addfile(member, io.BytesIO(b"tool"))
    return data.getvalue()


@functools.cache
def _wheel() -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as wheel:
        wheel.writestr("tasklib.py", "seven = 7\n")
        info = "tasklib-1.0.dist-info"
        wheel.writestr(f"{info}/METADATA", "Metadata-Version: 2.1\nName: tasklib\nVersion: 1.0\n")
        wheel.writestr(
            f"{info}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        )
        wheel.writestr(f"{info}/RECORD", "")
    return data.getvalue()


IMAGE = gzip.compress(b"an image", mtime=0)


@pytest.fixture
def fetched(monkeypatch) -> list[bytes]:
    """What each download brings, whatever it asks for: a run's or a vendor's file (``links``), or
    a wheel; and an image that extracts to a tree no one may write, as old as its author made it."""
    brings: list[bytes] = []

    def extract(image, tree):
        assert Path(image).read_bytes() == b"an image"
        (tree / "lib").mkdir(parents=True)
        (tree / "lib/data").write_bytes(b"data")
        (tree / "lib").chmod(0o555)
        os.utime(tree, (0, 0))

    monkeypatch.setattr(
        host.links, "fetch", lambda files: [path.write_bytes(brings[-1]) for path in files]
    )
    monkeypatch.setattr(host.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(brings[-1]))
    monkeypatch.setattr(host.erofs, "extract", extract)
    return brings


def _image(cache: host.Cache, brings: list[bytes]) -> Path:
    brings.append(IMAGE)
    return cache.image({"sha256": _sha(IMAGE), "file": {}, "gzip": True})


def _libraries(cache: host.Cache, brings: list[bytes]) -> Path:
    brings.append(_wheel())
    row = {"path": "python/tasklib-1.0-py3-none-any.whl", "url": "https://files.example/tasklib"}
    return cache.libraries({"program": [{**row, "sha256": _sha(brings[-1])}], "lab": []})


def _toolchain(cache: host.Cache, brings: list[bytes]) -> Path:
    brings.append(_archive())
    where = {"path": "tool", "url": "https://vendor.example/tool", "folder": "pkg"}
    row = {**where, "sha256": _sha(brings[-1]), "bytes": len(brings[-1])}
    (folder,), _ = cache.toolchain({"path": ["bin"], "rows": [row]})
    return folder.parent


MADE = {"images": _image, "libraries": _libraries, "toolchains": _toolchain}


@pytest.mark.parametrize("kind", MADE)
def test_what_is_made_of_a_download_is_kept_and_the_download_is_not(tmp_path, fetched, kind):
    cache = host.Cache(tmp_path / "cache", hold=tmp_path / "hold")

    made = MADE[kind](cache, fetched)

    assert made.parent == cache.root / kind and any(path.is_file() for path in made.rglob("*"))
    assert list(cache.files.iterdir()) == []
    assert {path.name for path in cache.root.iterdir()} <= {"files", kind, host.MAKING}
    assert _files(tmp_path / "hold") == [kind, f"{kind}/{made.name}"]
    # Found again with nothing downloaded.
    fetched.clear()
    assert MADE[kind](cache, []) == made


def test_a_wheel_that_is_another_file_installs_nothing(tmp_path, fetched):
    cache = host.Cache(tmp_path)
    fetched.append(b"another")
    row = {"path": "a.whl", "url": "https://files.example/a", "sha256": _sha(b"a wheel")}

    with pytest.raises(ValueError, match="another file"):
        cache.libraries({"program": [row], "lab": []})

    assert _files(tmp_path) == [host.MAKING, "files"]


def test_an_image_an_older_durin_downloaded_is_used_and_not_kept(tmp_path, fetched):
    cache = host.Cache(tmp_path)
    cache.keep({_sha(IMAGE): frames.encoded(IMAGE)})
    fetched.append(b"nothing is fetched")

    tree = cache.image({"sha256": _sha(IMAGE), "file": None, "gzip": True})

    assert (tree / "lib/data").read_bytes() == b"data" and list(cache.files.iterdir()) == []


# How long the cache keeps it.


def _filled(tmp_path: Path, brings: list[bytes], hold: Path | None) -> tuple[host.Cache, set[Path]]:
    """A cache with one entry of each kind, held under ``hold``, and those entries."""
    cache = host.Cache(tmp_path / "cache", hold=hold)
    cache.keep({_sha(b"data"): frames.encoded(b"data")})
    made = {make(cache, brings) for make in MADE.values()}
    return cache, {cache.path(_sha(b"data")), *made}


def test_a_run_paused_for_ten_days_keeps_what_it_uses_and_five_days_start_as_it_goes(
    tmp_path, fetched
):
    runs, start = tmp_path / "runs", 1e9
    first, last = _run_of(runs, RUN), _run_of(runs, OTHER)
    cache, entries = _filled(tmp_path, fetched, first / host.HELD_CACHE)
    _filled(tmp_path, fetched, last / host.HELD_CACHE)
    assert len(entries) == 4

    def there(after: float) -> int:
        cache.collect(runs, now=start + after * DAY)
        return sum(entry.exists() for entry in entries)

    assert there(0) == 4
    host._remove_tree(first)
    assert there(10) == 4
    host._remove_tree(last)
    assert there(14.99) == 4
    assert there(15) == 0
    # Nothing of any is left: not a toolchain's lock, nor when each was used.
    assert {path.name for path in cache.root.iterdir()} == {*host.CACHE_KINDS, host.MAKING}
    assert not any(any((cache.root / kind).iterdir()) for kind in host.CACHE_KINDS)


def test_what_a_run_shorter_than_a_look_held_is_kept_five_days_too(tmp_path, fetched):
    """No look saw the run hold it, and the last that saw it was days before."""
    runs, start = tmp_path / "runs", 1e9
    cache, entries = _filled(tmp_path, fetched, None)
    cache.collect(runs, now=start)
    _filled(tmp_path, fetched, _run_of(runs, RUN) / host.HELD_CACHE)
    released = host._retired(runs, [RUN])

    cache.collect(runs, released=released, now=start + 4 * DAY)
    cache.collect(runs, now=start + 8.99 * DAY)
    assert all(entry.exists() for entry in entries)

    cache.collect(runs, now=start + 9 * DAY)
    assert not any(entry.exists() for entry in entries)


def test_an_image_no_look_has_seen_counts_from_the_first_that_finds_it(tmp_path):
    """Its tree is as old as its author made it, not as when it was extracted here. A file laid in a
    folder by a hard link is that folder's run's, however old."""
    cache, start = host.Cache(tmp_path / "cache"), 1e9
    image = cache.root / "images" / _sha(b"an image")
    image.mkdir(parents=True)
    cache.keep({_sha(b"laid"): frames.encoded(b"laid")})
    laid = cache.path(_sha(b"laid"))
    os.link(laid, tmp_path / "in a run")
    for entry in (image, laid):
        os.utime(entry, (start - 30 * DAY, start - 30 * DAY))

    cache.collect(tmp_path / "runs", now=start)
    assert json.loads((cache.root / host.CACHE_USED).read_text()) == {
        f"images/{image.name}": start,
        f"files/{laid.name}": start,
    }
    cache.collect(tmp_path / "runs", now=start + 5 * DAY - 1)
    assert image.is_dir()
    cache.collect(tmp_path / "runs", now=start + 5 * DAY)
    assert not image.exists() and laid.is_file()


@pytest.mark.parametrize("then", ["resumed", "gone"])
def test_a_run_paused_since_an_older_durin_keeps_the_whole_cache(tmp_path, then):
    """It held nothing, so what it uses is known only once it is opened again. A run of this durin
    beside it, which has used nothing of the cache yet, is no such run."""
    runs, start = tmp_path / "runs", 1e9
    old = _run_of(runs, OLD)
    host.Cache(tmp_path / "cache", hold=_run_of(runs, RUN) / host.HELD_CACHE)
    cache = host.Cache(tmp_path / "cache")
    used, other = (cache.root / "images" / _sha(name) for name in (b"used", b"other"))
    for image in (used, other):
        image.mkdir(parents=True)

    for day in (0, 10):
        cache.collect(runs, now=start + day * DAY)
        assert used.is_dir() and other.is_dir()

    if then == "resumed":
        host.Cache(tmp_path / "cache", hold=old / host.HELD_CACHE).hold_entry("images", used.name)
    else:
        host._remove_tree(old)
    cache.collect(runs, now=start + 14.99 * DAY)
    assert used.is_dir() and other.is_dir()
    cache.collect(runs, now=start + 15 * DAY)
    assert used.is_dir() == (then == "resumed") and not other.exists()


def test_a_run_holds_the_files_it_finds_in_the_cache(tmp_path):
    """Laid at its open, asked for by an open that waits for others, or a job's input: none of them
    fetches it, and each uses it."""
    data, sha = b"data", _sha(b"data")
    host.Cache(tmp_path / "cache").keep({sha: frames.encoded(data)})
    entry = {"type": "file", "path": "view/data", "sha256": sha, "mode": 0o644, "size": 4}

    def held(name: str) -> tuple[host.Cache, Path]:
        hold = tmp_path / name
        return host.Cache(tmp_path / "cache", hold=hold), hold / "files" / sha

    cache, laid = held("laid")
    host.lay([entry], tmp_path / "run", cache)
    cache, asked = held("asked")
    asyncio.run(host._asked([entry], tmp_path / "run", cache, SimpleNamespace(), []))
    cache, job = held("job")
    runs = SimpleNamespace(cache=cache, clone=None)
    assert jobs.Runs._found(runs, {"data": sha}) == {sha: cache.path(sha)}

    assert laid.is_file() and asked.is_file() and job.is_file()


def test_a_toolchain_being_made_stays_and_the_lock_of_one_that_never_was_goes(tmp_path, fetched):
    cache = host.Cache(tmp_path / "cache")
    tree = _toolchain(cache, fetched)
    lock, orphan = (tree.with_name(name + host.MAKING) for name in (tree.name, _sha(b"never made")))
    orphan.touch()

    with lock.open("a") as making:
        fcntl.flock(making, fcntl.LOCK_EX)
        cache.collect(tmp_path / "runs", ttl=0)
        assert tree.is_dir() and not orphan.exists()

    cache.collect(tmp_path / "runs", ttl=0)
    assert list(tree.parent.iterdir()) == []


@pytest.mark.parametrize("kind", ["libraries", "toolchains"])
def test_what_is_going_as_a_run_opens_is_made_again_and_never_found_half_gone(
    tmp_path, fetched, monkeypatch, kind
):
    """The run asks for it as it is being removed: it waits for that, and has one of its own, made
    under the lock the next to ask for it takes too."""
    cache = host.Cache(tmp_path / "cache")
    made = MADE[kind](cache, fetched)
    opened = host.Cache(cache.root, hold=_run_of(tmp_path / "runs", RUN) / host.HELD_CACHE)
    found: list[Path] = []
    opening = threading.Thread(target=lambda: found.append(MADE[kind](opened, fetched)))
    remove, lay, locked = host._remove_tree, host.Cache._lay, []

    def removed(path):
        if path == made:
            opening.start()
            opening.join(0.2)
            assert found == []
        remove(path)

    def laid(self, laying, root):
        # Once the look has gone on past it.
        time.sleep(0.1)
        with root.with_name(root.name + host.MAKING).open("a") as making:
            try:
                fcntl.flock(making, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                locked.append(root)
        lay(self, laying, root)

    monkeypatch.setattr(host, "_remove_tree", removed)
    monkeypatch.setattr(host.Cache, "_lay", laid)
    cache.collect(tmp_path / "runs", ttl=0)
    opening.join(60)

    assert found == [made] and any(path.is_file() for path in made.rglob("*"))
    assert locked == ([made] if kind == "toolchains" else [])


def test_what_a_run_comes_to_hold_as_the_cache_is_looked_through_stays(tmp_path, monkeypatch):
    """A run that opens then finds the file there, and lays it a moment later."""
    run = _run_of(tmp_path / "runs", RUN)
    cache = host.Cache(tmp_path / "cache", hold=run / host.HELD_CACHE)
    path = cache.path(_sha(b"data"))
    path.write_bytes(b"data")
    holds = host._holds

    def opening(folder):
        found = holds(folder)
        cache.hold_file(path.name)
        return found

    monkeypatch.setattr(host, "_holds", opening)
    cache.collect(tmp_path / "runs", ttl=0)

    assert path.is_file()
