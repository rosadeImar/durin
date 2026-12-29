"""A computer's durin updating itself (`durin.rosadelmar.update`, `durin.computer.host`), which its
person relies on never to run a release no key of ours signed, never to cut a turn for one, and
never to keep one that serves worse than the one before: it takes only a newer release a key it
carries signed that it did not set aside, from a relay that may name none; it lays one only as the
file its SHA-256 names; a version laid newer and not set aside waits, whoever laid it, and a host
starts no new turn for a few minutes once one waits and puts it on trial only once no session it
holds is mid-turn;
and a version on trial keeps itself only once it connected and its doctor got as far as before. A
host whose own files changed beneath it starts no turn on them. The relay, its keys and the doctor's
checks are stand-ins."""

from __future__ import annotations

import asyncio
import base64
import functools
import hashlib
import http.server
import os
import tarfile
import threading
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from durin import __version__
from durin import _json as json
from durin.computer import doctor, host
from durin.harness import harnesses
from durin.rosadelmar import relay, release, site, update
from durin.rosadelmar.relay import Unpaired

NEWER = "99.0.0"


def _entry(key: Ed25519PrivateKey, version: str = NEWER, sha: str = "a" * 64) -> dict:
    said = release.statement(version, "linux-amd64", sha)
    signature = base64.b64encode(key.sign(said)).decode()
    return {"version": version, "url": "u", "sha256": sha, "bytes": 1, "signature": signature}


def _public(key: Ed25519PrivateKey) -> str:
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def test_a_computer_takes_only_a_newer_release_a_key_it_carries_signed_and_did_not_set_aside(
    tmp_path, monkeypatch
):
    holder, stranger = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    keys = [_public(holder)]
    monkeypatch.setattr(release, "PLATFORM", "linux-amd64")
    named: list[dict | None] = []
    monkeypatch.setattr(relay, "release", lambda url, token, platform: named[-1])

    def offered(entry: dict | None) -> tuple[dict | None, str]:
        named.append(entry)
        return update.offered("wss://relay.test", "key", tmp_path, keys)

    assert offered(_entry(holder)) == (_entry(holder), f"rosadelmar {NEWER}")
    assert offered(None)[0] is None
    assert "signed by no key" in offered(_entry(stranger))[1]
    assert "not newer" in offered(_entry(holder, __version__))[1]
    (tmp_path / release.ASIDE).mkdir()
    (tmp_path / release.ASIDE / NEWER).touch()
    assert "set aside" in offered(_entry(holder))[1]
    # Its person asks for it by hand: tried again.
    assert update.offered("u", "key", tmp_path, keys, again=True)[0] == _entry(holder)
    # A release no key durin carries signed is not taken, whatever the relay names.
    named.append(_entry(holder))
    assert update.offered("wss://relay.test", "key", tmp_path)[0] is None


def test_a_relay_before_the_route_names_no_release(monkeypatch):
    """The relay answers the route with the release for the key's platform; one before the route
    answers 404, which names none; a refused key is the relay's refusal."""
    said = {"/v1/computer/release?platform=mac": (200, {"release": {"version": NEWER}})}

    class Relay(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = said.get(self.path, (404, {"error": "no such route"}))
            if self.headers["Authorization"] != "Bearer key":
                status, body = 401, {"error": "revoked"}
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"ws://127.0.0.1:{server.server_address[1]}"
        assert relay.release(url, "key", "mac") == {"version": NEWER}
        assert relay.release(url, "key", "linux-amd64") is None
        with pytest.raises(Unpaired, match="revoked"):
            relay.release(url, "other", "mac")
    finally:
        server.shutdown()


def test_a_release_is_laid_only_as_the_file_its_sha256_names(tmp_path):
    made = tmp_path / "made/durin/bin"
    made.mkdir(parents=True)
    (made / "durin").write_text("#!/bin/sh\n")
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tmp_path / "made/durin", "durin")
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    root = tmp_path / "share/durin"
    entry = {"version": NEWER, "url": f"file://{archive}", "sha256": "b" * 64}
    with pytest.raises(ValueError, match="not b"):
        update.lay(entry, root)
    assert not list(root.iterdir())
    assert update.lay({**entry, "sha256": sha}, root) == root / NEWER
    assert (root / NEWER / "bin/durin").read_text() == "#!/bin/sh\n"
    assert sorted(path.name for path in root.iterdir()) == [NEWER]
    # Laid again, it is whole again.
    (root / NEWER / "bin/durin").unlink()
    assert update.lay({**entry, "sha256": sha}, root) == root / NEWER
    assert (root / NEWER / "bin/durin").read_text() == "#!/bin/sh\n"
    assert sorted(path.name for path in root.iterdir()) == [NEWER]


def test_a_release_is_downloaded_named_as_durin(tmp_path):
    """Our domain's edge refuses a download named as Python's own client (403), as it did each
    durin from 0.2.9 to 0.2.11 that asked: a release is asked for by durin's name, as
    every request of durin's to our domain is, and laid."""
    made = tmp_path / "made/durin/bin"
    made.mkdir(parents=True)
    (made / "durin").write_text("#!/bin/sh\n")
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tmp_path / "made/durin", "durin")
    data = archive.read_bytes()

    class Edge(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            named = self.headers.get("User-Agent", "")
            status, body = (200, data) if named == site.USER_AGENT else (403, b"refused")
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Edge)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/release.tar.gz"
        entry = {"version": NEWER, "url": url, "sha256": hashlib.sha256(data).hexdigest()}
        root = tmp_path / "share/durin"
        assert update.lay(entry, root) == root / NEWER
    finally:
        server.shutdown()


def _report(failed: str | None, code: int = 0) -> doctor.Report:
    """The doctor's report of a computer whose checks passed up to ``failed``, which failed."""
    report = doctor.Report()
    for check in doctor.CHECKS:
        if check == failed:
            report.fail(check, code, "what to do")
            break
        report.passed(check, "ok")
    return report


@pytest.mark.parametrize(
    ("before", "reports", "goes_on"),
    [
        (5, [_report("held", doctor.UNREACHED), _report(None)], True),
        (4, [_report("service", doctor.SERVICE_OFF)], True),
        (6, [_report("service", doctor.SERVICE_OFF)], False),
        # Not connected, whatever the one before reached.
        (2, [_report("held", doctor.REFUSED)], False),
        (0, [_report("addresses", doctor.ADDRESSES)], False),
        (5, [_report("held", doctor.UNREACHED)] * 3, False),
    ],
)
def test_a_version_on_trial_serves_only_once_it_connected_and_got_as_far_as_before(
    tmp_path, monkeypatch, before, reports, goes_on
):
    """It waits while the relay is out of reach, within its bound; then it goes on to serve only
    where it connected and its doctor got as far as the one before it, and otherwise ends
    ``TRIED``, for the launcher to set it aside."""
    monkeypatch.setattr(host, "LIST_SECONDS", 0.0)
    monkeypatch.setattr(update, "TRIAL_SECONDS", 0.0 if len(reports) > 2 else 60.0)
    read = iter(reports)
    monkeypatch.setattr(doctor, "check", lambda key, service: next(read))
    arguments = SimpleNamespace(token_file=tmp_path / "key", home=tmp_path / "home")
    if goes_on:
        host._trial(arguments, before)
    else:
        with pytest.raises(SystemExit) as end:
            host._trial(arguments, before)
        assert end.value.code == host.TRIED


class _Awake:
    held = refused = None

    def want(self, wanted: bool) -> None:
        pass


def test_a_host_puts_a_newer_release_on_trial_only_once_no_session_is_mid_turn(
    tmp_path, monkeypatch
):
    """Started by the launcher, it lays the newer release it takes as it starts, and puts it on
    trial, with how far the doctor got, only once every session it holds rests; then it ends for
    its service to serve it."""
    root = tmp_path / "share/durin"
    root.mkdir(parents=True)
    monkeypatch.setenv(release.RELEASES, str(root))
    monkeypatch.setattr(host, "LIST_SECONDS", 0.01)
    monkeypatch.setattr(host.awake, "Awake", _Awake)
    entry = {"version": NEWER}
    laid, lists, standings = [], [], []
    monkeypatch.setattr(
        update, "offered", lambda url, token, root, again=False: (entry, f"rosadelmar {NEWER}")
    )
    monkeypatch.setattr(
        update, "lay", lambda entry, root: (laid.append(entry), (root / entry["version"]).mkdir())
    )
    monkeypatch.setattr(doctor, "check", lambda key, service: _report(None))

    class Standing(host._Standing):
        def __init__(self, path):
            super().__init__(path)
            self.sessions = {"run": {"lab": {"state": "working", "why": None}}}
            standings.append(self)

    def listed(url, token):
        lists.append(token)
        if len(lists) == 5:
            standings[0].sessions["run"]["lab"]["state"] = "resting"
        return {"computer": {"name": "c"}, "login": "l", "runs": [], "ended": []}

    monkeypatch.setattr(host, "_Standing", Standing)
    monkeypatch.setattr(host, "runs", listed)
    key = tmp_path / "config/key"
    key.parent.mkdir()
    key.write_text("key\n")
    (tmp_path / "runs").mkdir()
    arguments = SimpleNamespace(
        relay="wss://relay.test",
        wire=1,
        root=tmp_path / "runs",
        token_file=key,
        home=tmp_path / "home",
    )
    with pytest.raises(host._Updating):
        asyncio.run(host._serving(arguments))
    # Asked and laid at its first list, holding new turns from then; tried only once the working
    # lab rested, at its fifth.
    assert laid == [entry] and len(lists) >= 5 and standings[0].holding.is_set()
    assert release.trial(root) == (NEWER, len(doctor.CHECKS))
    # Its person turned its own updates off: it asks for none.
    update.turn(key, False)
    assert host._updating(arguments) is None and update.releases() == root
    # A service with no labs home, its programs reaching their model by its environment, updates
    # as any person's does.
    update.turn(key, True)
    assert host._updating(SimpleNamespace(**{**vars(arguments), "home": None})) == root


@pytest.mark.parametrize("updates", [True, False], ids=["updates on", "updates off"])
def test_a_person_who_asks_from_the_website_has_everything_looked_at_now(
    tmp_path, monkeypatch, updates
):
    """Asked on its one connection to look again (``recheck``), a computer starts its harnesses
    again, reads their plans' limits and takes the release the relay names, one set aside here too,
    well before its next look at each. Asked over and over, it lays one release, once; and with its
    updates off it asks for none."""
    from websockets.asyncio.server import serve

    root = tmp_path / "share/durin"
    (root / release.ASIDE).mkdir(parents=True)
    (root / release.ASIDE / NEWER).touch()
    monkeypatch.setenv(release.RELEASES, str(root))
    monkeypatch.setattr(host.awake, "Awake", _Awake)
    mine = harnesses.Harness("mine", "mine", None, None, ("/x",), "")
    monkeypatch.setattr(harnesses, "added", lambda: [mine])
    monkeypatch.setattr(host, "_unsandboxed", lambda rows: {})
    checked, read, asked, laid = [], [], [], []
    started, downloaded = threading.Event(), threading.Event()

    def check(harness, account):
        checked.append(harness.word)
        # Asked for, it takes a while, which holds nothing else up.
        assert len(checked) == 1 or started.wait(10)
        return harnesses.Checked(None, "mine")

    def offered(url, token, root, again=False):
        asked.append(again)
        return ({"version": NEWER} if again else None), f"rosadelmar {NEWER}"

    def lay(entry, root):
        assert downloaded.wait(10)
        laid.append(entry["version"])
        (root / entry["version"]).mkdir()

    monkeypatch.setattr(host.sandbox, "checked", check)
    monkeypatch.setattr(host, "_quotas", lambda rows: read.append(rows) or {})
    monkeypatch.setattr(update, "offered", offered)
    monkeypatch.setattr(update, "lay", lay)
    monkeypatch.setattr(doctor, "check", lambda key, service: _report(None))
    arguments = _arguments(tmp_path)
    arguments.wire = 2
    update.turn(arguments.token_file, updates)
    listed = {"computer": {"name": "c"}, "login": "l", "runs": [], "ended": []}

    async def until(found):
        while not found():
            await asyncio.sleep(0.01)

    async def scripted():
        sockets = asyncio.Queue()

        async def relaying(socket):
            await socket.send(json.dumps(listed))
            sockets.put_nowait(socket)
            await socket.wait_closed()

        async with serve(relaying, "127.0.0.1", 0) as server:
            arguments.relay = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            serving = asyncio.ensure_future(host._serving(arguments))
            socket = await sockets.get()
            # What it looks at by itself as it starts, and then not again for minutes or hours.
            await until(lambda: checked and read and (asked or not updates))
            await asyncio.sleep(0.2)
            before = len(checked), len(read)
            for _ in range(3):
                await socket.send(json.dumps({"recheck": {}}))
            await until(lambda: len(checked) > before[0] and len(read) > before[1])
            await until(lambda: len(asked) > 1 or not updates)
            started.set()
            if updates:
                await socket.send(json.dumps({"recheck": {}}))
                # What another download would take to begin beside the one under way.
                await asyncio.sleep(0.2)
                downloaded.set()
                with pytest.raises(host._Updating):
                    await serving
            else:
                serving.cancel()
                await asyncio.wait({serving})

    async def soon():
        # Sooner than its loop looks by itself.
        async with asyncio.timeout(host.LIST_SECONDS / 2):
            await scripted()

    asyncio.run(soon())
    assert asked == ([False, True] if updates else [])
    assert laid == ([NEWER] if updates else [])
    assert release.trial(root) == ((NEWER, len(doctor.CHECKS)) if updates else None)


def test_a_host_whose_files_changed_starts_no_turn_and_ends_once_none_is_under_way(
    tmp_path, monkeypatch
):
    """A host that ran on in memory over a newer checkout started its turns' sandbox from the new
    file, which hid the agent's socket from it: the agent worked for hours and could neither post
    nor push. So it holds new turns from the change on, however long the one under way lasts, and
    then ends for its service to serve what lies there."""
    package = tmp_path / "package"
    package.mkdir()
    (package / "isolation.py").write_text("as it started")
    monkeypatch.setattr(host, "_PACKAGE", package)
    monkeypatch.setattr(host, "LIST_SECONDS", 0.01)
    monkeypatch.setattr(host.awake, "Awake", _Awake)
    monkeypatch.setattr(update, "HOLD_SECONDS", 0.0)
    standings, held = [], []

    class Standing(host._Standing):
        def __init__(self, path):
            super().__init__(path)
            self.sessions = {"run": {"lab": {"state": "working", "why": None}}}
            standings.append(self)

    def listed(url, token):
        assert len(held) < 5
        held.append(standings[0].holding.is_set())
        if len(held) == 2:
            (package / "isolation.py").write_text("as a pull left it")
        if len(held) == 5:
            standings[0].sessions["run"]["lab"]["state"] = "resting"
        return {"computer": {"name": "c"}, "login": "l", "runs": [], "ended": []}

    monkeypatch.setattr(host, "_Standing", Standing)
    monkeypatch.setattr(host, "runs", listed)
    with pytest.raises(host._Updating):
        asyncio.run(host._serving(_arguments(tmp_path)))
    assert held == [False, False, True, True, True]


def test_a_version_waits_where_it_is_laid_newer_and_not_set_aside(tmp_path):
    """The newest version laid newer than this durin waits, whoever laid it; one set aside, one
    older and what is no version's folder do not."""
    root = tmp_path / "share/durin"
    for name in ("0.0.1", "98.0.0", NEWER, "100.0.0", "bin", ".incoming-x"):
        (root / name).mkdir(parents=True)
    (root / "current").symlink_to("0.0.1")
    (root / release.ASIDE).mkdir()
    (root / release.ASIDE / "100.0.0").touch()
    assert update.waiting(root) == NEWER
    (root / release.ASIDE / NEWER).touch()
    assert update.waiting(root) == "98.0.0"


def _arguments(tmp_path) -> SimpleNamespace:
    key = tmp_path / "config/key"
    key.parent.mkdir(exist_ok=True)
    key.write_text("key\n")
    (tmp_path / "runs").mkdir(exist_ok=True)
    return SimpleNamespace(
        relay="wss://relay.test",
        wire=1,
        root=tmp_path / "runs",
        token_file=key,
        home=tmp_path / "home",
    )


@pytest.mark.parametrize("lists", [True, False])
def test_a_version_on_trial_keeps_itself_only_once_its_own_serving_listed_its_runs(
    tmp_path, monkeypatch, lists
):
    """A version whose doctor passed but whose serving ends before it lists its runs is not kept,
    so the launcher sets it aside; one that lists them is used from then on."""
    root, bin = tmp_path / "share/durin", tmp_path / "bin"
    (root / __version__ / "bin").mkdir(parents=True)
    (root / __version__ / "bin/durin").write_text("#!/bin/sh\n")
    release.begin(__version__, 5, root)
    monkeypatch.setattr(release, "keep", functools.partial(release.keep, bin=bin))
    monkeypatch.setattr(host, "LIST_SECONDS", 0.0)
    monkeypatch.setattr(host.awake, "Awake", _Awake)
    asked = []

    def listed(url, token):
        asked.append(token)
        if not lists or len(asked) > 1:
            raise host.Unpaired('{"error": "revoked"}')
        return {"computer": {"name": "c"}, "login": "l", "runs": [], "ended": []}

    monkeypatch.setattr(host, "runs", listed)
    with pytest.raises(host.Unpaired):
        asyncio.run(host._serving(_arguments(tmp_path), root))
    if lists:
        assert release.trial(root) is None and (root / "current").resolve() == root / __version__
    else:
        assert release.trial(root) == (__version__, 5) and not (root / "current").exists()


def test_a_host_the_launcher_starts_tries_its_own_version_alone_and_updates_before_it_ends_outdated(
    tmp_path, monkeypatch
):
    """As it starts, a host on trial checks itself before it serves, and serves its trial; one the
    launcher started as another version's trial, its folder holding another durin, ends
    ``TRIED``; and one the website's document names outdated lays the newer release it takes, one
    it set aside too, which the relay's floor demands, though not one it set aside just now, and
    puts it on trial before it ends, exiting ``UPDATING``, measured by the doctor."""
    root = tmp_path / "share/durin"
    root.mkdir(parents=True)
    monkeypatch.setenv(release.RELEASES, str(root))
    monkeypatch.setattr(
        host.site, "fetch", lambda origin, **_: host.site.Document(origin, "ws://r")
    )
    arguments = _arguments(tmp_path)
    argv = [str(arguments.root), "--token-file", str(arguments.token_file)]
    monkeypatch.setattr(host, "FLOOR_SECONDS", 0.0)
    done = []
    monkeypatch.setattr(host, "_trial", lambda arguments, before: done.append(("trial", before)))

    async def serving(arguments, trying):
        done.append(("serving", trying))

    monkeypatch.setattr(host, "_serving", serving)
    release.begin(__version__, 4, root)
    host.main(argv)
    assert done == [("trial", 4), ("serving", root)]
    release.begin(NEWER, 4, root)
    with pytest.raises(SystemExit) as end:
        host.main(argv)
    assert end.value.code == host.TRIED and done[2:] == []
    (root / release.TRYING).unlink()
    host.main(argv)
    assert done[2:] == [("serving", None)]
    # Outdated, it updates itself first, to the release the relay names though it set it aside.
    monkeypatch.setattr(
        host.site, "fetch", lambda origin, **_: host.site.Document(origin, "ws://r", "99.0.0")
    )
    holder = Ed25519PrivateKey.generate()
    monkeypatch.setattr(release, "PLATFORM", "linux-amd64")
    monkeypatch.setattr(relay, "release", lambda url, token, platform: _entry(holder))
    monkeypatch.setattr(
        update, "offered", functools.partial(update.offered, keys=[_public(holder)])
    )
    (root / release.ASIDE).mkdir(exist_ok=True)
    mark = root / release.ASIDE / NEWER
    mark.touch()
    laid = []
    monkeypatch.setattr(update, "lay", lambda entry, root: laid.append(entry) or root / NEWER)
    read = []
    monkeypatch.setattr(doctor, "check", lambda key, service: read.append(key) or _report(None))
    # Set aside just now, it is not fetched and tried at each start of the service: outdated, it
    # says it waits, holding nothing, until it starts again.
    with pytest.raises(SystemExit) as end:
        host.main(argv)
    assert end.value.code == host.OUTDATED and laid == [] and release.trial(root) is None
    assert host.floored(arguments.root)
    # Set aside longer ago than a host waits between its own updates, it is tried again.
    long_ago = time.time() - update.SECONDS - 1
    os.utime(mark, (long_ago, long_ago))
    with pytest.raises(SystemExit) as end:
        host.main(argv)
    assert end.value.code == host.UPDATING and release.trial(root) == (NEWER, len(doctor.CHECKS))
    assert len(laid) == 1 and set(read) == {arguments.token_file}
    assert not host.floored(arguments.root)


def _computer(monkeypatch, tmp_path, *, serving: bool, offered) -> list:
    """A paired release whose service serves or not, the relay naming what ``offered`` says: what
    was done to the releases, as ``[(what, version)]``."""
    from durin.computer import cli, service
    from durin.rosadelmar import pair

    key, done = tmp_path / "config/computer-key", []
    key.parent.mkdir(parents=True)
    key.write_text("k")
    monkeypatch.setattr(pair, "KEY", key)
    monkeypatch.setattr(release, "ROOT", tmp_path / "share")
    (tmp_path / "share").mkdir(parents=True)
    monkeypatch.setattr(release, "laid", lambda root=None: True)
    document = SimpleNamespace(site="https://s", relay="wss://r")
    monkeypatch.setattr(cli.site, "read", lambda path=None: SimpleNamespace(document=document))
    monkeypatch.setattr(update, "offered", lambda *_, **__: offered())
    monkeypatch.setattr(update, "lay", lambda entry, root: done.append(("laid", entry["version"])))
    monkeypatch.setattr(release, "keep", lambda version: done.append(("kept", version)))
    monkeypatch.setattr(service, "launched", lambda: serving)
    monkeypatch.setattr(service, "status", lambda: {"on": serving, "active": serving})
    monkeypatch.setattr(service, "again", lambda: done.append(("again", None)))
    return done


def test_with_no_service_an_update_is_kept_at_once_and_said_once_a_day(monkeypatch, tmp_path):
    """Where no service serves, as on a computer that uses only the site's command, `rosadelmar
    update` lays the newer release and uses it at once, cutting nothing and trying nothing; and a
    command run there says a newer one is out at most once a day, which a running service, which
    updates itself, never needs said, and which a refused key never fails."""
    from durin.computer import cli

    named = {"version": NEWER}
    done = _computer(
        monkeypatch, tmp_path, serving=False, offered=lambda: (named, f"rosadelmar {NEWER}")
    )
    arguments = SimpleNamespace(switch=None, now=False)
    assert cli.updated(arguments) == 0
    assert done == [("laid", NEWER), ("kept", NEWER)]
    said = cli.notice()
    assert said is not None and "rosadelmar update" in said
    assert cli.notice() is None
    (tmp_path / "share" / cli.ASKED).unlink()
    _computer(monkeypatch, tmp_path / "served", serving=True, offered=lambda: (named, "durin"))
    assert cli.notice() is None

    def refused():
        raise Unpaired("a key the relay does not hold")

    # A key the relay refuses says nothing here, and fails no command: the doctor says it.
    _computer(monkeypatch, tmp_path / "refused", serving=False, offered=refused)
    assert cli.notice() is None


def test_a_version_on_trial_that_never_lists_its_runs_is_set_aside_within_its_bound(
    tmp_path, monkeypatch
):
    """A version whose doctor passed but whose serving lists no runs within ``TRIAL_SECONDS``
    ends ``TRIED``, for the launcher to set it aside, rather than waiting on trial for ever."""
    root = tmp_path / "share/durin"
    (root / __version__).mkdir(parents=True)
    release.begin(__version__, 5, root)
    monkeypatch.setattr(host, "LIST_SECONDS", 0.01)
    monkeypatch.setattr(update, "TRIAL_SECONDS", 0.2)
    monkeypatch.setattr(host.awake, "Awake", _Awake)

    def listed(url, token):
        raise OSError("the relay is out of reach")

    monkeypatch.setattr(host, "runs", listed)

    async def served():
        await asyncio.wait_for(host._serving(_arguments(tmp_path), root), 5)

    with pytest.raises(SystemExit) as end:
        asyncio.run(served())
    assert end.value.code == host.TRIED
    assert release.trial(root) == (__version__, 5)
    # The relay out of reach says nothing of the version: it is tried again a day after.
    assert (root / release.UNREACHED / __version__).exists()


def test_a_version_set_aside_as_its_trial_never_reached_the_relay_waits_again_a_day_after(
    tmp_path, monkeypatch
):
    """A version whose trial ended as the relay stayed out of reach says so as it ends, and is
    tried again a day after the launcher set it aside, where one set aside otherwise is not."""
    root = tmp_path / "share/durin"
    for version in (NEWER, "100.0.0"):
        (root / version).mkdir(parents=True)
    monkeypatch.setenv(release.RELEASES, str(root))
    monkeypatch.setattr(host, "LIST_SECONDS", 0.0)
    monkeypatch.setattr(update, "TRIAL_SECONDS", 0.0)
    monkeypatch.setattr(host, "__version__", NEWER)
    monkeypatch.setattr(doctor, "check", lambda key, service: _report("held", doctor.UNREACHED))
    arguments = SimpleNamespace(token_file=tmp_path / "key", home=tmp_path / "home")
    with pytest.raises(SystemExit) as end:
        host._trial(arguments, 5)
    assert end.value.code == host.TRIED
    # The launcher sets both aside as it starts again: the newer one ended otherwise.
    (root / release.ASIDE).mkdir(exist_ok=True)
    for version in (NEWER, "100.0.0"):
        (root / release.ASIDE / version).touch()
    assert update.waiting(root) is None
    a_day_ago = time.time() - update.AGAIN_SECONDS - 60
    for mark in (root / release.ASIDE).iterdir():
        os.utime(mark, (a_day_ago, a_day_ago))
    assert update.waiting(root) == NEWER
    # Put on trial again, it is set aside afresh, and its mark of the relay goes.
    release.begin(NEWER, 5, root)
    (root / release.ASIDE / NEWER).touch()
    os.utime(root / release.ASIDE / NEWER, (a_day_ago, a_day_ago))
    assert update.waiting(root) is None


def test_a_version_on_trial_whose_doctor_fails_itself_is_not_tried_again(tmp_path, monkeypatch):
    """A doctor that raises measures nothing, as the relay out of reach does, but says something of
    the version: its trial ends ``TRIED`` with no mark of the relay, so it is never taken again,
    where one marked would be held and set aside again every day."""
    root = tmp_path / "share/durin"
    monkeypatch.setenv(release.RELEASES, str(root))
    monkeypatch.setattr(host, "LIST_SECONDS", 0.0)
    monkeypatch.setattr(update, "TRIAL_SECONDS", 0.0)

    def failed(key, service):
        raise RuntimeError("the doctor failed itself")

    monkeypatch.setattr(doctor, "check", failed)
    arguments = SimpleNamespace(token_file=tmp_path / "key", home=tmp_path / "home")
    with pytest.raises(SystemExit) as end:
        host._trial(arguments, 5)
    assert end.value.code == host.TRIED
    assert not (root / release.UNREACHED / __version__).exists()
