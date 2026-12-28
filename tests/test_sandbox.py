"""An agent on a person's computer reaches of their home only what its fence names
(``durin.session.isolation.Fence``): its run's folder, its harness and its login, and what its
person adds (``durin.computer.sandbox``). What the Mac's sandbox does with a profile is its own;
what the profile says, and that each turn and job runs in it, is ours."""

from __future__ import annotations

import contextlib
import dataclasses
import getpass
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import verifier
from durin.computer import cli
from durin.computer import sandbox as sandboxes
from durin.harness import harnesses, logins
from durin.session import isolation
from durin.session.isolation import Fence
from durin.session.session_program import python_roots

CODEX = harnesses.Harness("codex", "@agentclientprotocol/codex-acp", "1", "codex-acp", ("/x",), "")


def test_a_mac_fence_opens_only_what_it_names_and_the_keychain_only_to_a_login_there(tmp_path):
    """A Mac's fence is closed but for ``MAC_ROOM``: of the folders it is given it opens each for
    reading, those writable for writing, and in a grading room neither for sockets, which has no
    network; the Keychain's services are open where the fence writes its person's Keychains."""
    tools, run = tmp_path / "tools", tmp_path / "run"
    keychains = tmp_path / "Library/Keychains"
    keychains.mkdir(parents=True)
    said = isolation.profile(Fence(tmp_path, (tools,), (run,)))
    assert "(deny default)" in said and "(allow default)" not in said
    for path, writes in ((tools, False), (run, True)):
        assert f'(allow file-read* file-map-executable (subpath "{path}"))' in said
        assert f'(allow network-bind network-outbound (subpath "{path}"))' in said
        assert (f'(allow file-write* (subpath "{path}"))' in said) is writes
    assert "(define keychains #f)" in said and "(define network #t)" in said
    assert "(define keychains #t)" in isolation.profile(Fence(tmp_path, (), (keychains,)))
    room = isolation.profile(Fence(tmp_path, (tools,), (run,), deny_network=True))
    assert "(define network #f)" in room and "(allow network-bind network-outbound (sub" not in room
    # `(allow process-info-listpids)` is top-level (unconditional), outside `(if network)`.
    for text in (said, room):
        depth = 0
        found_at = None
        for line in text.splitlines():
            code = line.split(";", 1)[0]
            if "(allow process-info-listpids)" in code:
                found_at = depth
            depth += code.count("(") - code.count(")")
            assert depth >= 0
        assert depth == 0 and found_at == 0


def test_a_mac_room_of_its_own_network_keeps_its_files_sockets_and_its_proxy_alone(tmp_path):
    """An agent's commands on a Mac keep all they read and write and the sockets of files there, as
    their session's bridge, and lose every address: but the one port their proxy is at, and, for a
    server its harness asks, one to be asked at."""
    fence = Fence(tmp_path, (), (tmp_path / "work",), isolated_network=True)
    held = f'(subpath "{tmp_path / "work"}")'
    dials = '(allow network-outbound (remote tcp "localhost:4321"))'
    binds = '(allow network-bind network-inbound (local tcp "localhost:*"))'
    said = isolation.profile(fence)
    assert "(define network #f)" in said
    assert f"(allow network-bind network-outbound {held})" in said
    assert f"(allow file-write* {held})" in said
    assert dials not in said and binds not in said and "trustd.agent)" not in said
    proxied = isolation.profile(dataclasses.replace(fence, proxy_port=4321))
    assert dials in proxied and '(global-name "com.apple.trustd.agent")' in proxied
    assert binds in isolation.profile(dataclasses.replace(fence, allow_local_bind=True))


@pytest.mark.skipif(sys.platform != "linux", reason="Linux's fence is told in words")
@pytest.mark.parametrize(
    "given",
    [
        {"deny_network": True},
        {"isolated_network": True, "proxy_port": 4321, "allow_local_bind": True, "room": 7},
        {"empty": (Path("/a"),), "kept": (Path("/b"), Path("/c")), "scratch": Path("/d")},
    ],
)
def test_linuxs_program_reads_the_fence_it_was_told(monkeypatch, given):
    """A word of a fence lost on its way would open what it shuts, with nothing said."""
    fence = Fence(Path("/home/person"), (Path("/r"),), (Path("/w"),), **given)
    read = []

    @contextlib.contextmanager
    def held(told):
        read.append(told)
        raise OSError("read")
        yield

    monkeypatch.setattr(isolation, "held", held)
    words = isolation.fenced(["/bin/true"], fence)
    with pytest.raises(SystemExit):
        isolation._fence(words[words.index(isolation.FENCE) + 1 :])
    assert read == [fence]


def test_a_room_holds_none_of_the_computers_own_services_files(tmp_path):
    """Of /etc and of Homebrew's folder a room holds what programs read, their certificates and
    their users' names, and not what its person's services keep there."""
    for shut in ("/opt/homebrew/var", "/opt/homebrew/etc"):
        assert f'(require-not (subpath "{shut}"))' in isolation.MAC_ROOM
    assert '(subpath "/opt") (subpath' not in isolation.MAC_ROOM
    # Homebrew's OpenSSL reads its configuration in a folder named by its version.
    (openssl,) = re.findall(r'\(regex #"(.*openssl.*)"\)', isolation.MAC_ROOM)
    etc = "/opt/homebrew/etc"
    for name, opened in {
        "openssl": True,
        "openssl/openssl.cnf": True,
        "openssl@3/openssl.cnf": True,
        "openssl@4/certs/ca.pem": True,
        "openssl@4-kept/openssl.cnf": False,
        "openssl-kept/key.pem": False,
        "postgresql@17/pg_hba.conf": False,
    }.items():
        assert bool(re.search(openssl, f"{etc}/{name}")) is opened, name
    assert not re.search(openssl, f"/tmp{etc}/openssl@3/openssl.cnf")
    if sys.platform != "linux" or isolation.unsandboxed() is not None:
        return
    work = tmp_path / "work"
    work.mkdir()
    fence = Fence(tmp_path, python_roots(), (work,))
    look = "import getpass, os, ssl; ssl.create_default_context(); "
    look += "print(getpass.getuser(), *os.listdir('/etc'))"
    done = subprocess.run(
        isolation.fenced([sys.executable, "-I", "-c", look], fence), capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    user, *found = done.stdout.split()
    assert user == getpass.getuser() and {"passwd", "hosts"} <= set(found) <= set(isolation.ETC)


def test_sandbox_required_refuses_unsandboxed_turn_every_time(tmp_path, monkeypatch):
    """A session with ``sandbox_required=True`` refuses to execute on any turn where no real OS
    sandbox / command room is active, including when the sandbox is turned off between turns."""
    import asyncio
    from types import SimpleNamespace

    from durin.computer import host, setups
    from durin.rosadelmar import relay
    from durin.session import session_program

    lab = session_program.Lab(
        session_program.Network.of("off"),
        (),
        {},
        100,
        2**30,
        walled=False,
        sandbox_required=True,
    )
    directory = tmp_path / "session"
    (directory / "lab").mkdir(parents=True)
    session = session_program.Session(directory, "claude-haiku-5-5", None, "Go.", lab=lab)
    with pytest.raises(harnesses.Refused, match="requires a sandbox"):
        asyncio.run(
            session_program._turn(
                session,
                session_program.program_of(session),
                ["/bin/true"],
                {},
                "Go.",
                directory / "r.json",
                None,
                None,
                lambda: None,
            )
        )

    # Through host.serve: turning the sandbox off before a turn raises Refused and sends `ended`.
    person = tmp_path / "person"
    person.mkdir()
    monkeypatch.setenv("HOME", str(person))
    claude = harnesses.Harness(
        "claude", "@agentclientprotocol/claude-agent-acp", "1", "claude-acp", ("/c",), "/bin"
    )
    monkeypatch.setattr(harnesses, "added", lambda: (claude,))
    sandboxes.turn(False)
    row = setups.Setup("claude", "claude", None)
    ours = tmp_path / "ours"
    (ours / "ada/lab").mkdir(parents=True)
    remote = session_program.Session(
        directory=ours / "ada",
        model="claude-haiku-5-5",
        effort=None,
        prompt="Go.",
        harness="claude",
        setup="claude",
        one_launch=True,
        lab=lab,
    )
    sent: list[dict] = []

    async def run():
        down: asyncio.Queue[dict] = asyncio.Queue()
        down.put_nowait(
            {
                "kind": "open",
                "wire": relay.WIRE,
                "wakes": False,
                "cut": False,
                "socket": None,
                "session": remote.document(ours),
                "lay": [],
            }
        )
        channel = SimpleNamespace(
            send=lambda f: asyncio.sleep(0, sent.append(dict(f))), receive=down.get
        )
        with pytest.raises(harnesses.Refused, match="requires a sandbox"):
            await host.serve(channel, tmp_path / "host", rows=(row,))

    asyncio.run(run())
    (ended,) = [frame for frame in sent if frame["kind"] == "ended"]
    assert ended["exit_code"] is None and "requires a sandbox" in ended["error"]

    # Mid-run enforcement: Turn 1 runs while sandbox is on, then sandbox is turned off before
    # Turn 2 -> real session_program._turn raises Refused on Turn 2 and never runs unsandboxed.
    if sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST:
        return
    from support import scripted_harness
    from support import scripted_messages_server as messages

    program = scripted_harness.install(tmp_path / "scripted")
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv(scripted_harness.VARIABLE, str(tmp_path / "agent"))
    mine, _ = harnesses.add(
        "mine", (scripted_harness.COMMAND,), yes=True, fence=lambda *a, **k: None
    )
    sandboxes.turn(True)
    turn_dir = tmp_path / "midrun"
    for sub in ("lab", "client"):
        (turn_dir / sub).mkdir(parents=True)
    with messages.ScriptedMessagesServer(lambda *_: [messages.text("Ok.")]) as server:
        held = {
            "SCRIPTED_URL": server.base_url,
            "SCRIPTED_API_KEY": "placeholder",
            scripted_harness.VARIABLE: str(tmp_path / "agent"),
        }
        monkeypatch.setattr(harnesses, "added", lambda: (dataclasses.replace(mine, env=held),))
        mid_session = session_program.Session(
            directory=turn_dir,
            model="mine:one",
            effort=None,
            prompt="Turn 1.",
            lab=lab,
            harness=mine.program.command,
            one_launch=True,
        )
        session_program.write_texts(mid_session)
        wakes = [session_program.Message("wake", (("words", "Turn 2."),)), None]

        async def wake(failed):
            assert failed is None
            sandboxes.turn(False)
            return wakes.pop(0)

        turn1_fence = Fence(
            home=person,
            readable=(*session_program.installed(), program.parent, tmp_path / "scripted"),
            writable=(turn_dir, tmp_path / "agent"),
        )
        with pytest.raises(harnesses.Refused, match="requires a sandbox"):
            asyncio.run(
                session_program.turns(
                    mid_session,
                    wake=wake,
                    fence=lambda: turn1_fence if sandboxes.on() else None,
                )
            )
        assert len(server.requests) == 1


@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac's sandbox")
def test_a_mac_fence_holds_a_command_to_its_folders_and_sockets(tmp_path):
    """A command in a Mac's fence runs Python's process pool, a pseudo-terminal and a server of its
    own, and connects to the socket its fence names; it lists no temporary folder, reads and links
    in no file outside its fence, connects to no other socket, and is told of no Keychain nor of
    the arguments of a process outside."""
    with tempfile.TemporaryDirectory(dir="/tmp") as short:  # a socket's path holds 104 bytes
        root = Path(short).resolve()
        for name in ("work", "named", "other"):
            (root / name).mkdir()
        (root / "other/secret").write_text("theirs")
        with (
            socket.socket(socket.AF_UNIX) as named,
            socket.socket(socket.AF_UNIX) as other,
        ):
            for held, name in ((named, "named"), (other, "other")):
                held.bind(str(root / name / "s"))
                held.listen()
            program = root / "work/program.py"
            program.write_text(MAC_COMMAND)
            fence = Fence(Path.home(), (*python_roots(), root / "named"), (root / "work",))
            done = subprocess.run(
                isolation.fenced(
                    [sys.executable, "-I", str(program), str(root), str(os.getpid())], fence
                ),
                env={"TMPDIR": str(root / "work"), "PATH": "/usr/bin:/bin"},
                cwd=root / "work",
                capture_output=True,
            )
    assert done.returncode == 0, done.stderr


@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac's Keychain")
def test_a_mac_fence_saves_a_login_in_the_keychains_it_writes(tmp_path):
    """A harness whose login a Mac's Keychain holds saves the one it refreshed there, and reads it
    back: here in a keychain of the test's own, by its path, in a home of its own."""
    keychain = tmp_path / "Library/Keychains/own.keychain-db"
    keychain.parent.mkdir(parents=True)
    fence = Fence(tmp_path, (), (keychain.parent,))
    item = ("-s", "durin-test", "-a", "durin")

    def security(*words: str, within: Fence | None = fence) -> str:
        done = subprocess.run(
            isolation.fenced(["/usr/bin/security", *words, str(keychain)], within),
            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    security("create-keychain", "-p", "test", within=None)
    try:
        for held in ("first", "second"):
            security("add-generic-password", "-U", *item, "-w", held)
            assert security("find-generic-password", *item, "-w") == held
    finally:
        security("delete-keychain", within=None)


MAC_COMMAND = """
import ctypes, multiprocessing, os, pty, socket, subprocess, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

def dial(path):
    with socket.socket(socket.AF_UNIX) as dialled:
        dialled.connect(str(path))

if __name__ == "__main__":
    root = Path(sys.argv[1])
    for way in ("spawn", "forkserver"):
        with ProcessPoolExecutor(2, multiprocessing.get_context(way)) as pool:
            assert list(pool.map(abs, [-1, -2])) == [1, 2]
    assert pty.spawn(["/bin/ls"]) == 0
    with socket.create_server(("127.0.0.1", 0)) as server:
        socket.create_connection(server.getsockname()).close()
    dial(root / "named/s")
    secret = root / "other/secret"
    for refused in (
        lambda: os.listdir("/private/tmp"),
        lambda: secret.read_text(),
        lambda: os.link(secret, root / "work/linked"),
        lambda: (root / "named/mine").touch(),
        lambda: dial(root / "other/s"),
    ):
        try:
            refused()
        except PermissionError:
            continue
        raise AssertionError("reached what its fence does not name")
    asked = ["/usr/bin/security", "find-generic-password", "-s", "none"]
    assert subprocess.run(asked, capture_output=True).returncode == 44
    size = ctypes.c_size_t(1 << 20)
    process = (ctypes.c_int * 3)(1, 49, int(sys.argv[2]))  # KERN_PROCARGS2 of its starter
    held = ctypes.create_string_buffer(size.value)
    assert ctypes.CDLL(None).sysctl(process, 3, held, ctypes.byref(size), None, 0)
"""


def test_every_harness_we_hold_facts_of_names_its_login():
    for held in harnesses.known():
        assert held.login, held.word


def test_an_agent_is_fenced_unless_its_person_turned_it_off_or_its_login_is_unknown(
    tmp_path, monkeypatch
):
    """Where the sandbox is made, an agent of a harness whose login its facts or its person name
    writes its run's folder, its login's copies and each folder of its login, and reads what its
    person adds; turned off, or of a harness whose login no one names, it runs in none."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sandboxes, "MADE", (sys.platform,))
    monkeypatch.setattr(isolation, "landlock", lambda: isolation.LANDLOCK_LEAST)
    run = tmp_path / "durin/runs/r"
    (tmp_path / ".config/durin").mkdir(parents=True)
    (tmp_path / ".config/durin" / sandboxes.READS).write_text("# mine\n~/toolchains\n")
    fence = sandboxes.fence(CODEX, writable=(run,))
    assert fence is not None and fence.writable[0] == run
    assert logins.folder("codex") in fence.writable
    assert not any(path.is_relative_to(tmp_path / ".codex") for path in fence.writable)
    assert tmp_path / "toolchains" in fence.readable
    hermes = harnesses.Harness("hermes", "hermes-agent", "1", None, ("/h", "acp"), "")
    fence = sandboxes.fence(hermes)
    assert fence is not None and fence.writable == (logins.folder("hermes"),)
    assert tmp_path / ".hermes/hermes-agent" in fence.readable
    assert tmp_path / ".hermes/auth.json" not in fence.readable
    mine = harnesses.Harness("mine", "mine", "1", None, ("/m",), "")
    assert sandboxes.fence(mine) is None
    login = (f"{tmp_path}/.mine/auth.json", f"{tmp_path}/d/")
    declared = dataclasses.replace(mine, login=login)
    fence = sandboxes.fence(declared)
    assert fence is not None and fence.writable == (logins.folder("mine"), tmp_path / "d")
    # On a public board it reads none of what its person added for their own runs.
    for agent in (False, True):
        fence = sandboxes.fence(CODEX, writable=(run,), agent=agent, sandbox_required=True)
        assert fence is not None and tmp_path / "toolchains" not in fence.readable
        # Its commands alone have no network of this computer's: the harness calls its model.
        assert fence.isolated_network is agent
    sandboxes.turn(False)
    assert sandboxes.fence(CODEX) is None
    sandboxes.turn(True)
    assert sandboxes.fence(CODEX) is not None


def test_linux_without_landlock_runs_its_agents_in_no_fence_and_says_why(tmp_path, monkeypatch):
    """Linux's fence is Landlock's: on a kernel that takes none, or too old a version to move a
    file between folders, an agent runs in none, which the doctor says."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(isolation, "landlock", lambda: 1)
    assert sandboxes.fence(CODEX) is None
    assert "kernel takes Landlock 1" in sandboxes.said(CODEX)


@pytest.mark.parametrize(
    ("version", "room", "grades"),
    [(2, True, False), (3, False, False), (3, True, True), (4, False, True)],
)
def test_a_linux_grades_only_where_a_grade_has_no_network(monkeypatch, version, room, grades):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(isolation, "landlock", lambda: version)
    monkeypatch.setattr(isolation, "unsandboxed", lambda: None if room else "no bubblewrap")
    assert isolation.can_grade() is grades


def test_a_computer_says_whose_commands_run_in_no_sandbox_and_the_line_to_paste(monkeypatch):
    """A public board asks for it: a harness whose commands Durin holds in no sandbox, and, where
    this computer makes none yet, the one line that lets it, which the doctor says too."""
    claude = harnesses.Harness("claude", "claude", "1", "claude-acp", ("/x",), "")
    cursor = dataclasses.replace(claude, word="cursor", id="cursor", name="cursor")
    monkeypatch.setattr(sandboxes, "_unmade", lambda: None)
    monkeypatch.setattr(sandboxes, "RESTRICTED", Path("/none"))
    monkeypatch.setattr(sandboxes, "PROFILE", Path("/none"))
    monkeypatch.setattr(
        sandboxes.shutil, "which", lambda name, path=None: "/dnf" if name == "dnf" else None
    )
    monkeypatch.setattr(isolation, "unsandboxed", lambda: None)
    assert sandboxes.unsandboxed(claude) is None
    assert sandboxes.unsandboxed(cursor) == "No sandbox yet, so it can't join."
    monkeypatch.setattr(isolation, "unsandboxed", lambda: "this computer has no bubblewrap")
    line = sandboxes.PASTE.format("sudo dnf install bubblewrap")
    assert sandboxes.unsandboxed(claude) == line == sandboxes.said(claude)
    monkeypatch.setattr(sandboxes, "RESTRICTED", Path(__file__))
    assert sandboxes.unsandboxed(claude) == sandboxes.PASTE.format(sandboxes.ALLOWS)


def test_landlocks_rules_read_all_but_the_home_and_change_what_the_fence_names(tmp_path):
    """Of the home, Landlock reads only what the fence names, and changes only what it names
    writable; the rest of the computer it reads, but a link back to the home or above it, and
    changes its devices, processes and temporary folders, but never one that holds the home."""
    home = tmp_path / "home"
    run, tools, data = home / "durin/runs/r", home / "tools", home / "data"
    for folder in (run, tools, data):
        folder.mkdir(parents=True)
    (tmp_path / "up").symlink_to(tmp_path)
    fence = Fence(home=home, readable=(tools,), writable=(run, data))
    granted = isolation.rules(fence, 6)
    reads = {path for path, rights in granted if rights == isolation.READS}
    changes = {path for path, rights in granted if rights == isolation.READS | isolation.CHANGES}
    assert tools in reads and {run, data} <= changes
    assert not any(path == home or home.is_relative_to(path) for path in reads | changes)
    assert all(path.is_relative_to(home) for path in {tools, run, data})
    assert Path("/dev") in changes and tmp_path.parent in {path.parent for path in reads}
    assert tmp_path / "up" not in reads
    old = isolation.rules(fence, 2)
    assert all(rights & ~isolation.KNOWN[2] == 0 for _, rights in old)


@pytest.mark.skipif(
    isolation.landlock() < isolation.LANDLOCK_LEAST, reason="this kernel takes no Landlock 2"
)
def test_a_fenced_command_reaches_only_its_fence_of_its_home(tmp_path):
    """Within its fence a command reads what it names of its home, writes its run's folder, and
    saves a login by a file renamed over its copy; the rest of its home, its person's login among
    it, it neither reads nor writes."""
    home = tmp_path / "home"
    run, codex, copy = home / "durin/runs/r", home / ".codex", home / "logins/codex"
    for folder in (run, codex, copy):
        folder.mkdir(parents=True)
    (codex / "auth.json").write_text("theirs")
    (copy / "auth.json").write_text("old")
    fence = Fence(home=home, readable=(), writable=(run, copy))
    script = (
        f'echo made > "{run}/made" && echo new > "{copy}/.auth-1" '
        f'&& mv "{copy}/.auth-1" "{copy}/auth.json" '
        f'&& ! cat "{codex}/auth.json" && ! touch "{home}/mine" && ! ls "{home}"'
    )
    done = subprocess.run(isolation.fenced(["/bin/sh", "-c", script], fence), capture_output=True)
    assert done.returncode == 0, done.stderr
    assert (run / "made").exists() and (copy / "auth.json").read_text() == "new\n"
    assert not (home / "mine").exists()


def test_harness_add_as_its_person_writes_it_checks_it_in_its_agents_sandbox(monkeypatch):
    """`harness add WORD --login PATH --yes -- COMMAND` adds WORD on that login by that command,
    its options its own, checked in the sandbox its agents run in (`sandbox.fence`): an option
    after the word was taken for its command, and a harness added was checked outside any sandbox,
    on its person's settings, so their own MCP servers started and outlived the check."""
    asked = {}

    def add(word, command, **given):
        asked.update(word=word, command=command, **given)
        return harnesses.Harness(word, word, None, None, tuple(command), ""), harnesses.Checked(
            None
        )

    monkeypatch.setattr(harnesses, "add", add)
    with pytest.raises(SystemExit) as ended:
        cli.main(["harness", "add", "mine", "--login", "~/.mine/", "--yes", "--", "mine", "--acp"])
    assert ended.value.code == 0
    assert asked == {
        "word": "mine",
        "command": ["mine", "--acp"],
        "yes": True,
        "login": ["~/.mine/"],
        "fence": sandboxes.fence,
    }


def test_harness_add_with_sign_in_adds_first_then_signs_in_and_checks(monkeypatch):
    """`harness add WORD --sign-in WAY` adds WORD first (so it works for a harness not added yet
    or with a new `-- COMMAND`), signs in the added harness, and then checks it in its sandbox."""
    order = []

    def add(word, command, **given):
        order.append(("add", word, command))
        return harnesses.Harness(
            "antigravity", "Antigravity ACP Server", "1", None, tuple(command), ""
        ), (harnesses.Checked("it is not signed in", signed_out=True))

    def sign_in(word, way, *, fence=None):
        order.append(("sign_in", word, way, fence))

    def checked(harness):
        order.append(("checked", harness.word))
        return harnesses.Checked(None, name=harness.name, version=harness.version)

    monkeypatch.setattr(harnesses, "add", add)
    monkeypatch.setattr(harnesses, "sign_in", sign_in)
    monkeypatch.setattr(sandboxes, "checked", checked)
    with pytest.raises(SystemExit) as ended:
        cli.main(
            ["harness", "add", "antigravity", "--sign-in", "oauth-personal", "--", "agy", "acp"]
        )
    assert ended.value.code == 0
    assert order == [
        ("add", "antigravity", ["agy", "acp"]),
        ("sign_in", "antigravity", "oauth-personal", sandboxes.fence),
        ("checked", "antigravity"),
    ]


@pytest.mark.skipif(not isolation.can_grade(), reason="no room sandbox")
def test_a_room_reads_only_its_inputs_and_cannot_dial_a_local_listener(tmp_path):
    private = tmp_path / "private"
    private.write_text("for the other room")
    scratch = tmp_path / "work"
    scratch.mkdir()
    fence = Fence(Path.home(), python_roots(), (scratch,), deny_network=True)
    program = """
import socket, sys
from pathlib import Path
private, work = map(Path, sys.argv[1:3])
try:
    private.read_bytes()
except OSError:
    pass
else:
    raise AssertionError("read the other room")
(work / "mine").touch()
try:
    socket.create_connection(("127.0.0.1", int(sys.argv[3])), timeout=1)
except OSError:
    pass
else:
    raise AssertionError("reached the listener")
"""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        command = [sys.executable, "-I", "-c", program, str(private), str(scratch), str(port)]
        done = subprocess.run(isolation.fenced(command, fence), capture_output=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.skipif(
    sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST,
    reason="no agent sandbox",
)
def test_a_fenced_agent_cannot_list_or_read_the_grader_or_the_cache(tmp_path, monkeypatch):
    from durin.computer import host
    from durin.session.session_program import Lab, Network, Session

    # The run and cache need the same limits even under a system temporary directory,
    # outside the person's home, and even if the person added their parent for reading.
    home, root = tmp_path / "home", tmp_path / "runs/run"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(harnesses, "named", lambda name: CODEX)
    monkeypatch.setattr(sandboxes, "reads", lambda: (tmp_path,))
    cache = host.Cache(tmp_path / "cache")
    agent, grader = root / "sessions/one", root / ".grader"
    for folder in (home, agent, agent.parent / "two", grader, root / "written"):
        folder.mkdir(parents=True)
    (grader / "grading.py").write_text("private")
    (agent / "link").symlink_to(grader)
    (root / "written/reply").write_text("shared")
    cached = cache.path("a" * 64)
    cached.write_text("private")
    checkout = root / "agents/ada/lab"
    checkout.mkdir(parents=True)
    (agent / "lab").symlink_to(checkout)
    (agent / "compute").mkdir()
    (agent / "compute/result").write_text("finished")
    lab = Lab(
        Network.of("off"),
        (root, agent.parent, agent / "link", agent / "compute"),
        {},
        100,
        2**30,
        writable=(checkout / ".git",),
        walled=False,
    )
    session = Session(agent, None, None, "try", lab=lab, harness="codex")
    login = logins.folder("codex") / "auth.json"
    login.parent.mkdir(parents=True)
    login.write_text("dummy")
    (agent / "own").write_text("private")
    host._lab_python(agent / "python", None)
    (agent / "lab/link").symlink_to(login)
    (agent / "lab/old").write_text("new")
    account = tmp_path / "other-account"
    account.mkdir()
    (account / "auth").write_text("dummy")
    monkeypatch.setattr(harnesses, "accounts", lambda _: (logins.Account("second", account),))
    fence = host._fence(session, root, cache, agent=True)
    assert fence is not None
    program = """
import os, sys
from pathlib import Path
agent, root, cached, login, account, checkout = map(Path, sys.argv[1:])
assert Path(sys.prefix).resolve() == (agent / "python").resolve(), sys.prefix
(checkout / "work").touch()
assert (root / "written/reply").read_text() == "shared"
assert (agent / "compute/result").read_text() == "finished"
for path in (root / ".grader", root / ".grader/grading.py", agent / "link/grading.py",
             cached, agent.parent / "two", agent / "own", checkout / "link", account / "auth"):
    try:
        list(path.iterdir()) if path.is_dir() else path.read_bytes()
    except OSError:
        continue
    raise AssertionError(f"agent reached {path}")
(agent / "scratch/file").touch()
for operation in [lambda: (checkout / "link").write_text(""),
                  lambda: (checkout / "old").replace(login),
                  lambda: os.link(login, checkout / "hard")]:
    try:
        operation()
    except OSError:
        continue
    raise AssertionError("agent changed or linked the login")
"""
    command = [
        str(agent / "python/bin/python"),
        "-I",
        "-c",
        program,
        str(agent),
        str(root),
        str(cached),
        str(login),
        str(account),
        str(checkout),
    ]
    done = subprocess.run(isolation.fenced(command, fence), capture_output=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.skipif(
    sys.platform != "darwin" and isolation.landlock() < isolation.LANDLOCK_LEAST,
    reason="no agent sandbox",
)
@pytest.mark.parametrize("room", [False, True], ids=["harness", "commands"])
def test_a_fenced_agent_reads_its_tasks_public_data_and_no_other_agents(
    tmp_path, monkeypatch, room
):
    """A run lays an agent's public data and tools beside its checkout: the agent reads them there
    and changes none, though the cache they come from is kept from it, and pointing its session's
    link to its checkout at another agent's gains it nothing."""
    from durin.computer import host
    from durin.session.session_program import Lab, Network, Session

    home, root = tmp_path / "home", tmp_path / "runs/run"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(harnesses, "named", lambda name: CODEX)
    cache = host.Cache(tmp_path / "cache")
    agent, own, other = root / "sessions/one", root / "agents/ada", root / "agents/bo"
    for folder in (home, agent, own / "lab", own / "inputs/data", own / "tools", other / "lab"):
        folder.mkdir(parents=True)
    (agent / "lab").symlink_to(other / "lab")
    cached = cache.path("a" * 64)
    cached.write_text("public")
    cached.chmod(0o444)
    os.link(cached, own / "inputs/data/practice")
    (own / "tools/help.py").write_text("tool")
    (other / "lab/theirs").write_text("theirs")
    git = (own / "lab/.git",)
    lab = Lab(Network.of("off"), (own,), {}, 100, 2**30, writable=git, walled=False)
    session = Session(agent, None, None, "try", lab=lab, harness="codex")
    fence = host._fence(session, root, cache, agent=room)
    assert fence is not None
    monkeypatch.setattr(sandboxes, "reads", lambda: (tmp_path / "added",))
    for required in (False, True):
        board = dataclasses.replace(lab, sandbox_required=required)
        its = host._fence(dataclasses.replace(session, lab=board), root, cache, agent=room)
        assert (tmp_path / "added" in its.readable) is not required
    program = """
import sys
from pathlib import Path
own, other, cached = map(Path, sys.argv[1:])
assert (own / "inputs/data/practice").read_text() == "public"
assert (own / "tools/help.py").read_text() == "tool"
(own / "lab/work").touch()
for act in (cached.read_bytes, (other / "lab/theirs").read_bytes, (other / "lab/mine").touch,
            (own / "inputs/more").touch, (own / "tools/help.py").unlink):
    try:
        act()
    except OSError:
        continue
    raise AssertionError(f"agent did {act}")
"""
    command = [sys.executable, "-I", "-c", program, str(own), str(other), str(cached)]
    done = subprocess.run(isolation.fenced(command, fence), capture_output=True)
    assert done.returncode == 0, done.stderr


DRIVER = """
import subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from verifier import confine
confine.confine(Path(sys.argv[2]))
quiet = dict.fromkeys(("stdout", "stderr"), subprocess.DEVNULL)
left = [subprocess.Popen(["sleep", "600"], start_new_session=own, **quiet) for own in (False, True)]
if sys.platform == "linux":  # a Mac gives what its parent left behind to no one here
    subprocess.run(["/bin/sh", "-c", "sleep 600 &"], check=True, **quiet)
confine.sweep()
assert not confine._children() and all(each.poll() is not None for each in left)
"""


@pytest.mark.skipif(not isolation.can_grade(), reason="no room sandbox")
@pytest.mark.parametrize("made", [True, False], ids=["room", "rules alone"])
def test_a_grades_driver_finds_and_ends_what_a_program_left(tmp_path, made):
    """Between two scenarios a grade's driver ends every process the first one's program left. It
    sees its own children in its room, and on a Linux that makes no room too."""
    room, scratch = tmp_path / "room", tmp_path / "scratch"
    for folder in (room, scratch):
        folder.mkdir()
    shutil.copytree(Path(verifier.__file__).parent, room / "verifier")
    fence = Fence(tmp_path, (*python_roots(), room), (scratch,), deny_network=True)
    command = [sys.executable, "-I", "-c", DRIVER, str(room), str(scratch)]
    fenced = isolation.fenced(command, fence)
    if sys.platform == "linux" and not made:
        program = "import sys; from durin.session import isolation; isolation.BWRAP_PATH = '/none'"
        fenced = [
            *(sys.executable, "-c", f"{program}; isolation._fence(sys.argv[1:])"),
            *fenced[fenced.index(isolation.FENCE) + 1 :],
        ]
    done = subprocess.run(fenced, cwd=room, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_a_mac_room_denies_attach_and_sweeps_only_its_own_tools(monkeypatch):
    import signal
    from types import SimpleNamespace

    from verifier import confine as room

    calls = []
    groups = iter([[21, 22], []])

    def list_children(pid, buffer, size):
        if buffer is None:
            return 2
        children = next(groups)
        for index, child in enumerate(children):
            buffer[index] = child
        return len(children)

    libc = SimpleNamespace(
        ptrace=lambda *args: calls.append(args), proc_listchildpids=list_children
    )
    processes = SimpleNamespace(
        getpid=lambda: 20,
        getpgid=lambda pid: 20 if pid == 21 else pid,
        kill=lambda pid, sig: calls.append(("child", pid, sig)),
        killpg=lambda pid, sig: calls.append(("group", pid, sig)),
        waitpid=lambda *_: None,
        WNOHANG=1,
    )
    monkeypatch.setattr(room, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(room, "os", processes)
    monkeypatch.setattr(room, "LIBC", libc)
    monkeypatch.setattr(room.resource, "setrlimit", lambda *_: None)
    room.confine()
    room.sweep()
    assert calls == [(31, 0, 0, 0), ("child", 21, signal.SIGKILL), ("group", 22, signal.SIGKILL)]
