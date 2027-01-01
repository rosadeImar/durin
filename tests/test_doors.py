"""What a room's commands reach of the network (``durin.session.doors``): nothing of the computer's
own, whose addresses, local network and listeners they find no way to, but a proxy where the agent's
network names hosts, which carries them to those alone, each only at a public address
(``durin.session.proxy``), and to the Git host its clone's ``origin`` names; and that all of it ends
with the turn or the job (``durin.session.door``). The hosts here are the test's own, on this
computer: no network."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import http.client
import http.server
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from durin.computer import host
from durin.rosadelmar import relay
from durin.session import door, doors, isolation, proxy, session_program
from durin.session.doors import Doors, RoomDoors
from durin.session.session_program import PROXY, Network, proxy_environment

OFF = Network(())
SANDBOXED = pytest.mark.skipif(
    sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST,
    reason="no agent sandbox",
)
ROOMS = pytest.mark.skipif(
    sys.platform != "linux" or isolation.unsandboxed() is not None, reason="no room here"
)


@contextlib.contextmanager
def _site(said: bytes = b"there"):
    """A web server of this computer's own, answering ``said`` and what it was sent: its port."""

    class Answers(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = said + self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET

        def log_message(self, *_):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answers) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server.server_port
        server.shutdown()


@contextlib.contextmanager
def _served(network: Network, *endpoints: tuple[str, int]):
    """The proxy, on a listener of its own: its port."""
    listener = socket.create_server(("127.0.0.1", 0))
    port, carried = listener.getsockname()[1], door.Carried()
    serving = threading.Thread(
        target=proxy.serve, args=(listener, carried, network, frozenset(endpoints)), daemon=True
    )
    serving.start()
    try:
        yield port
    finally:
        door.shut(listener, carried)
        serving.join(10)
        assert not serving.is_alive()


def _asked(port: int, url: str, **given) -> tuple[int, bytes, str | None]:
    """What the proxy at ``port`` answers a plain request of ``url``."""
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    with contextlib.closing(client):
        client.request("POST" if "body" in given else "GET", url, **given)
        answer = client.getresponse()
        return answer.status, answer.read(), answer.getheader("Connection")


@pytest.mark.parametrize(
    ("network", "host", "reached"),
    [
        ("off", "pypi.org", False),
        (("pypi.org",), "PyPI.org.", True),
        (("pypi.org",), "files.pythonhosted.org", False),
        (("*.pythonhosted.org",), "files.pythonhosted.org", True),
        (("*.pythonhosted.org",), "pythonhosted.org.example.com", False),
        ("open", "anything.example.com", True),
    ],
)
def test_a_proxy_grants_a_host_its_network_names_and_never_one_it_denies(network, host, reached):
    network = Network.of(network)
    assert proxy.granted(network, host) is reached
    assert not proxy.granted(dataclasses.replace(network, denied=(host,)), host)


@pytest.mark.parametrize(
    ("address", "public"),
    [
        *((each, True) for each in ("93.184.215.14", "2606:4700:4700::1111")),
        *((each, False) for each in ("127.8.9.10", "::1", "0.0.0.0", "::ffff:127.0.0.1")),
        *((each, False) for each in ("10.0.0.1", "172.16.0.1", "192.168.1.1", "100.100.100.100")),
        *((each, False) for each in ("169.254.169.254", "fe80::1%eth0", "224.0.0.1", "240.0.0.1")),
        *((each, False) for each in ("64:ff9b::7f00:1", "fec0::1")),
    ],
)
def test_only_an_address_of_the_internets_is_public(address, public):
    assert proxy.public(address) is public


def test_a_proxy_refuses_malformed_hosts_and_this_computers_own_public_address(monkeypatch):
    with pytest.raises(proxy.Refused) as refused:
        proxy._request(b"CONNECT evil.example.com\x00.good.example.com:443 HTTP/1.1")
    assert refused.value.status == "400 Bad Request"
    real_resolve = socket.getaddrinfo
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: (
            [(None, None, None, "", ("93.184.215.14", port))]
            if host == "self.example.com"
            else real_resolve(host, port, *a, **kw)
        ),
    )
    monkeypatch.setattr(proxy, "_this_network", lambda address: address == "93.184.215.14")
    with _served(Network(("*.example.com",))) as port:
        status, why, _ = _asked(port, "http://self.example.com/")
        assert status == 403 and b"93.184.215.14" in why


def test_a_proxy_reaches_a_granted_host_only_at_an_address_it_has_checked(monkeypatch):
    """A name of a granted host that leads to this computer, or to any address of its network beside
    a public one, is refused; and the proxy connects to the address it checked, never by the name,
    which could lead elsewhere the next time it is asked."""
    leads = {"good.example.com": ["93.184.215.14"], "bad.example.com": ["93.184.215.14", "::1"]}
    asked, reached = [], []
    connect, resolve = socket.create_connection, socket.getaddrinfo

    def resolved(host, port, *given, **options):
        if host not in leads:
            return resolve(host, port, *given, **options)
        asked.append(host)
        return [(None, None, None, "", (address, port)) for address in leads[host]]

    with _site() as there, _served(Network(("*.example.com",))) as port:

        def connected(address, *given, **options):
            if address[0] == "127.0.0.1":
                return connect(address, *given, **options)
            reached.append(address)
            return connect(("127.0.0.1", there))

        monkeypatch.setattr(socket, "create_connection", connected)
        monkeypatch.setattr(socket, "getaddrinfo", resolved)
        assert _asked(port, "http://good.example.com/")[:2] == (200, b"there")
        status, why, _ = _asked(port, "http://bad.example.com/")
        assert status == 403 and b"bad.example.com is at ::1" in why
    assert asked == list(leads) and reached == [("93.184.215.14", 80)]


def test_a_proxy_lets_an_endpoint_through_by_its_host_and_port_alone():
    with _site() as there, _site() as other, _served(OFF, ("127.0.0.1", there)) as port:
        assert _asked(port, f"http://127.0.0.1:{there}/")[0] == 200
        assert _asked(port, f"http://127.0.0.1:{other}/")[0] == 403
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        client.set_tunnel("127.0.0.1", there)
        with contextlib.closing(client):
            client.request("GET", "/")
            assert client.getresponse().read() == b"there"


def test_a_plain_request_goes_whole_and_alone_on_its_connection():
    """A client that keeps its connections would ask its next request, of another host, on the
    first one's; and a server that answers only once it has all it is sent is sent it all."""
    body = os.urandom(2**21)
    with _site() as there, _served(OFF, ("127.0.0.1", there)) as port:
        said = _asked(port, f"http://127.0.0.1:{there}/", body=body)
    assert said == (200, b"there" + body, "close")


def test_a_door_holds_no_more_than_it_may_and_ends_what_it_holds(monkeypatch):
    """Every agent here is served by one process's threads, which one agent's connections must not
    take; and none outlives its door."""
    monkeypatch.setattr(door, "MOST", 4)
    threads = threading.active_count()
    with socket.create_server(("127.0.0.1", 0)) as far:
        listener, carried = socket.create_server(("127.0.0.1", 0)), door.Carried()
        connect = lambda: socket.create_connection(far.getsockname())  # noqa: E731
        threading.Thread(target=door.carry, args=(listener, carried, connect), daemon=True).start()
        near, ends = [], []
        for _ in range(2):
            near.append(socket.create_connection(listener.getsockname(), timeout=10))
            ends.append(far.accept()[0])
            ends[-1].sendall(b"here")
            assert near[-1].recv(4) == b"here"
        with socket.create_connection(listener.getsockname(), timeout=10) as third:
            assert third.recv(4) == b""
        door.shut(listener, carried)
        assert [each.recv(4) for each in (*near, *ends)] == [b""] * 4
        for each in (*near, *ends):
            each.close()
        assert _ended(threads)


@pytest.mark.parametrize(
    ("line", "code"), [("exit 3", 3), ("kill -9 $$", 137), ("exec sleep 600", 143)]
)
def test_a_door_that_runs_a_command_says_so_and_ends_as_it_ends(line, code):
    """As a container's first process: its starter hears that the command started, and stops it by
    closing its control."""
    ours, theirs = socket.socketpair()
    with ours, theirs:
        words = ["--control", str(theirs.fileno()), "--", "/bin/sh", "-c", line]
        command = [sys.executable, "-I", door.__file__, *words]
        with subprocess.Popen(command, pass_fds=[theirs.fileno()]) as process:
            theirs.close()
            ours.settimeout(10)
            assert ours.recv(64) == door.STARTED
            if code == 128 + signal.SIGTERM:
                ours.close()
            assert process.wait(10) == code


REACH = """
import json, os, socket, sys, urllib.request
def dial(family, address):
    with socket.socket(family) as dialled:
        dialled.settimeout(5)
        try:
            dialled.connect(address)
        except OSError:
            return False
        return True
def fetched(url):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler())
        os.environ.pop("no_proxy", None), os.environ.pop("NO_PROXY", None)
        return opener.open(url, timeout=10).read().decode()
    except OSError as error:
        return getattr(error, "code", None)
there, other, named = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
print(json.dumps({
    "dialled": dial(socket.AF_INET, ("127.0.0.1", there)),
    "bridge": dial(socket.AF_UNIX, named),
    "origin": fetched(f"http://127.0.0.1:{there}/"),
    "other": fetched(f"http://127.0.0.1:{other}/"),
}))
"""


@pytest.fixture
def room(tmp_path):
    """The fence of an agent's commands, which holds a socket as its session's bridge."""
    work = tmp_path / "work"
    work.mkdir()
    # A socket's path holds 108 characters at most, 104 on a Mac.
    with tempfile.TemporaryDirectory(dir="/var/tmp") as short:
        folder = Path(short).resolve()
        with door.listening(str(folder / "s")):
            fence = isolation.Fence(
                tmp_path, (*session_program.installed(), folder), (work,), isolated_network=True
            )
            yield SimpleNamespace(fence=fence, named=str(folder / "s"), work=work, session=tmp_path)


def _reached(room, network: Network, origin, there: int, other: int, fenced=isolation.fenced):
    async def run():
        async with RoomDoors(network, origin).opened(room.fence, room.session) as (fence, given):
            words = [sys.executable, "-I", "-c", REACH, str(there), str(other), room.named]
            process = await isolation.launch_async(
                fenced(words, fence), environment={"PATH": os.defpath, **given}, cwd=room.work
            )
            out, err = await asyncio.wait_for(process.communicate(), 60)
            assert process.returncode == 0, err
            return json.loads(out), given

    return asyncio.run(run())


def _ended(threads: int) -> bool:
    """Whether this process is back to ``threads``, soon: what a connection held goes as it ends."""
    until = time.monotonic() + 10
    while threading.active_count() > threads and time.monotonic() < until:
        time.sleep(0.01)
    return threading.active_count() <= threads


@SANDBOXED
@pytest.mark.skipif(
    sys.platform == "linux" and isolation.unsandboxed() is not None and isolation.landlock() < 4,
    reason="this kernel keeps no program from the network",
)
def test_a_command_reaches_its_origin_and_its_bridge_and_nothing_else_of_the_computer(room):
    """What listens on a person's own address, a database or a notebook, is not an agent's to
    reach, whatever its network; its session's socket is, and by its proxy its Git host, though its
    network is off."""
    with _site() as there, _site() as other:
        threads = threading.active_count()
        reached, given = _reached(room, OFF, None, there, other)
        assert given == {}
        assert reached == {"dialled": False, "bridge": True, "origin": None, "other": None}
        # An open network is the internet's, never this computer's.
        reached, given = _reached(room, Network(), ("127.0.0.1", there), there, other)
        assert reached == {"dialled": False, "bridge": True, "origin": "there", "other": 403}
        assert given["HTTPS_PROXY"] == given["http_proxy"]
        assert _ended(threads) and not isolation.GROUPS


@pytest.mark.skipif(isolation.landlock() < 4, reason="Landlock refuses no port before 4")
def test_a_linux_that_makes_no_room_leaves_its_commands_their_proxys_port_alone(room, monkeypatch):
    monkeypatch.setattr(isolation, "BWRAP_PATH", "/none")
    program = (
        "import sys; from durin.session import isolation; isolation.BWRAP_PATH = '/none'; "
        "isolation._fence(sys.argv[1:])"
    )

    def fenced(command, fence):
        words = isolation.fenced(command, fence)
        return [sys.executable, "-c", program, *words[words.index(isolation.FENCE) + 1 :]]

    with _site() as there, _site() as other:
        reached, _ = _reached(room, OFF, None, there, other, fenced)
        assert not reached["dialled"] and reached["bridge"]
        reached, _ = _reached(room, OFF, ("127.0.0.1", there), there, other, fenced)
        assert reached == {"dialled": False, "bridge": True, "origin": "there", "other": 403}
        # A program that serves its starter binds a port the kernel picks, and dials none.
        serves = (
            "import socket\nwith socket.create_server(('127.0.0.1', 0)) as own:\n    try:\n"
            "        socket.create_connection(own.getsockname())\n"
            "    except PermissionError:\n        print('bound')"
        )
        fence = dataclasses.replace(room.fence, allow_local_bind=True)
        done = subprocess.run(
            fenced([sys.executable, "-I", "-c", serves], fence), capture_output=True, text=True
        )
        assert done.stdout == "bound\n", done.stderr


@ROOMS
def test_a_rooms_commands_have_a_loopback_of_their_own(room):
    """Programs that speak to each other by an address, as a data-parallel trainer's do, go on: in
    one command, and, in a room held for a turn, from one command to the next."""
    serves = "import socket, time; s = socket.create_server(('127.0.0.1', 5005)); time.sleep(60)"
    dials = "import socket; socket.create_connection(('127.0.0.1', 5005))"

    with isolation.held(room.fence) as first:
        held = dataclasses.replace(room.fence, room=first)
        with subprocess.Popen(isolation.fenced([sys.executable, "-c", serves], held)) as server:
            until = time.monotonic() + 30
            dialling = isolation.fenced([sys.executable, "-c", dials], held)
            while subprocess.run(dialling, stderr=subprocess.DEVNULL).returncode:
                assert time.monotonic() < until
            with pytest.raises(OSError):
                socket.create_connection(("127.0.0.1", 5005), timeout=1)
            server.kill()


@pytest.mark.parametrize(
    ("url", "found"),
    [
        ("https://git.example.com/team/board.git", ("git.example.com", 443)),
        ("https://Git.Example.com:8443/board", ("git.example.com", 8443)),
        ("durin::island", None),
        ("ssh://git.example.com/team/board.git", None),
        ("https://git.example.com:none/", None),
    ],
)
def test_an_origin_over_https_is_read_from_the_clones_own_settings(tmp_path, url, found):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    assert doors.origin(tmp_path / ".git") is None
    subprocess.run(["git", "-C", tmp_path, "remote", "add", "origin", url], check=True)
    assert doors.origin(tmp_path / ".git") == found


def test_a_session_reaches_the_origin_its_run_laid_and_none_its_agent_writes(tmp_path, monkeypatch):
    """A clone's settings are its agent's to write, so a host of its choosing there would be a way
    out of a network that is off: the origin is read before its first turn, and kept as the
    computer starts again."""
    root, held = tmp_path / "host", tmp_path / "held.json"
    ours, clone = tmp_path / "ours", root / "ada" / "lab"
    clone.mkdir(parents=True)
    (ours / "ada" / "lab").mkdir(parents=True)
    git = ["git", "-C", str(clone)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "remote", "add", "origin", "https://git.example.com/a"], check=True)
    lab = session_program.Lab(OFF, (), {}, 100, 2**30, walled=False)
    session = session_program.Session(ours / "ada", "mine:one", None, "Go.", lab=lab)
    opened = {
        **{"kind": "open", "wire": relay.WIRE, "wakes": False, "cut": False, "socket": None},
        **{"session": session.document(ours), "lay": [], "resting": False},
    }
    given, kept = [], []

    def doors_of(network, origin=None):
        given.append((network, origin))
        return RoomDoors(network, origin)

    async def turns(*_, **__):
        kept.append(held.read_text())
        subprocess.run([*git, "remote", "set-url", "origin", "https://out.example.com/"])
        raise RuntimeError("the computer stopped")

    monkeypatch.setattr(host, "RoomDoors", doors_of)
    monkeypatch.setattr(host.session_program, "turns", turns)

    async def served(frame):
        down = asyncio.Queue()
        down.put_nowait(frame)
        channel = SimpleNamespace(send=lambda _: asyncio.sleep(0), receive=down.get)
        await host.serve(channel, root, held=held)

    with pytest.raises(RuntimeError, match="stopped"):
        asyncio.run(served(opened))
    assert (OFF, ("git.example.com", 443)) in given
    # As the first process left it, had it not said how the session ended.
    held.write_text(kept[0])
    given.clear()
    asyncio.run(served({**opened, "held": {}}))
    assert (OFF, ("git.example.com", 443)) in given
    assert not any(origin and origin[0] == "out.example.com" for _, origin in given)


def _through(path: Path, url: str) -> int:
    """The status of a plain request of ``url`` sent to the Unix socket at ``path``."""
    client = http.client.HTTPConnection("none", timeout=10)
    client.sock = door.unix(str(path))
    with contextlib.closing(client):
        client.request("GET", url)
        return client.getresponse().status


def test_a_walls_model_on_this_machine_has_a_door_of_its_own_and_nothing_else():
    """At the address its program calls it at, so that a network that is off needs no proxy; and
    the doors end with their turn, with what they carry."""
    with _site() as there:
        with Doors(f"http://127.0.0.1:{there}/v1", OFF) as opened:
            assert opened.listening == [("127.0.0.1", there, "model")]
            assert opened.environment == {}
            assert "127.0.0.1\tlocalhost" in (opened.folder / "hosts").read_text()
            assert _through(opened.folder / "model", "/") == 200
            held = door.unix(str(opened.folder / "model"))
            held.settimeout(10)
            held.sendall(b"GET / HTTP/1.1\r\n\r\n")
            assert held.recv(4) == b"HTTP"
        with held:
            while held.recv(65536):
                pass
        assert not opened.folder.exists()


def test_a_walls_proxy_lets_through_its_model_elsewhere_and_its_hosts_alone():
    """With its network off. ``localhost`` is a name as any other, not this machine's address."""
    with _site() as model, _site() as login, _site() as other, tempfile.TemporaryDirectory() as at:
        url, hosts = f"http://localhost:{model}/v1", (f"LocalHost:{login}",)
        with Doors(url, OFF, hosts, directory=at) as opened:
            assert opened.folder.parent == Path(at)
            assert opened.listening == [(*PROXY, "proxy")]
            assert opened.environment == proxy_environment()
            asked = [
                _through(opened.folder / "proxy", f"http://localhost:{port}/")
                for port in (model, login, other)
            ]
        assert asked == [200, 200, 403]


def test_a_wall_whose_model_is_here_still_has_a_proxy_for_what_its_network_reaches():
    with Doors("http://[::1]:8080", Network(("pypi.org",))) as opened:
        assert opened.listening == [("::1", 8080, "model"), (*PROXY, "proxy")]
        # The model is at its own door, never at the proxy.
        assert _through(opened.folder / "proxy", "http://[::1]:8080/") == 403
