"""An agent on a person's computer reaches of their home only what its fence names
(``durin.session.isolation.Fence``): its run's folder, its harness and its login, and what its
person adds (``durin.computer.sandbox``). What the Mac's sandbox does with a profile is its own;
what the profile says, and that each turn and job runs in it, is ours."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from pathlib import Path

import pytest

from durin.computer import cli
from durin.computer import sandbox as sandboxes
from durin.harness import harnesses, logins
from durin.session import isolation
from durin.session.isolation import Fence

CODEX = harnesses.Harness("codex", "@agentclientprotocol/codex-acp", "1", "codex-acp", ("/x",), "")


def test_a_fence_reads_only_what_it_names_of_its_home_and_writes_only_what_it_may(tmp_path):
    """Nothing of the home is read but what the fence names, and nothing anywhere written but what
    it names writable and the system's devices and temporary folders."""
    home = tmp_path / "home"
    run, tools = home / "durin/runs/r", home / ".local/share/durin"
    for folder in (run, tools):
        folder.mkdir(parents=True)
    fence = Fence(home=home, readable=(tools,), writable=(run,))
    profile = isolation.profile(fence).splitlines()
    assert profile[:4] == [
        "(version 1)",
        "(allow default)",
        f'(deny file-read-data (subpath "{home}"))',
        '(deny file-write* (subpath "/"))',
    ]
    reads, writes = profile[-2], profile[-1]
    assert reads.startswith("(allow file-read-data ") and writes.startswith("(allow file-write* ")
    assert f'(subpath "{tools}")' in reads and f'(subpath "{tools}")' not in writes
    assert f'(subpath "{run}")' in reads and f'(subpath "{run}")' in writes
    assert '(deny process-exec (literal "/usr/bin/security"))' in profile
    keychains = home / "Library/Keychains"
    keychains.mkdir(parents=True)
    with_keychains = isolation.profile(Fence(home=home, readable=(tools,), writable=(keychains,)))
    assert '(deny process-exec (literal "/usr/bin/security"))' not in with_keychains


def test_a_mac_fence_without_keychains_puts_the_no_keychain_security_shim_first_on_path(
    tmp_path, monkeypatch
):
    """On a Mac without Keychain access, ``isolation.fenced`` prepends ``NO_KEYCHAIN`` to PATH so
    tools that run ``security`` by name (Claude Code) see exit 44 on finds and exit 1 on writes
    and fall back to plaintext files, while ``/usr/bin/security`` remains blocked by the profile."""
    home = tmp_path / "home"
    account, keychains = home / "accounts/claude/work", home / "Library/Keychains"
    for folder in (account, keychains):
        folder.mkdir(parents=True)
    monkeypatch.setattr(sys, "platform", "darwin")
    without = isolation.fenced(["/bin/true"], Fence(home=home, readable=(), writable=(account,)))
    assert str(isolation.NO_KEYCHAIN) in without
    with_kc = isolation.fenced(["/bin/true"], Fence(home=home, readable=(), writable=(keychains,)))
    assert with_kc[-1] == "/bin/true" and str(isolation.NO_KEYCHAIN) not in with_kc
    # The shim itself exits 44 on find-* and 1 on writes.
    shim = str(isolation.NO_KEYCHAIN / "security")
    assert subprocess.run([shim, "find-generic-password", "-s", "x"]).returncode == 44
    assert subprocess.run([shim, "add-generic-password", "-s", "x"]).returncode == 1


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


def test_an_offline_room_denies_network_and_has_no_general_scratch_on_a_mac(tmp_path):
    fence = Fence(tmp_path, (), (), deny_network=True)
    profile = isolation.profile(fence)
    assert "(deny network*)" in profile
    assert '(deny file-read-data (subpath "/Users")' in profile
    assert f'(subpath "{tmp_path.resolve()}")' in profile
    assert "/private/var/folders" not in profile.split("(allow file-write*")[1]
    assert '(allow file-write* (subpath "/dev/null"))' in profile
    assert "(deny network*)" not in isolation.profile(Fence(tmp_path, (), ()))


@pytest.mark.skipif(not isolation.can_grade(), reason="no room sandbox")
def test_a_room_reads_only_its_inputs_and_cannot_dial_a_local_listener(tmp_path):
    import socket

    from durin.session.session_program import python_roots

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
except PermissionError:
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


@pytest.mark.skipif(sys.platform != "linux", reason="Linux user namespaces")
def test_a_kernel_refusing_user_namespaces_still_applies_landlock(monkeypatch):
    from types import SimpleNamespace

    seen = []
    monkeypatch.setattr(isolation, "landlock", lambda: 4)
    monkeypatch.setattr(isolation, "_libc", lambda: SimpleNamespace(unshare=lambda flags: -1))
    monkeypatch.setattr(isolation, "_restrict", lambda rules, version, offline: seen.append(rules))
    monkeypatch.setattr(isolation.os, "execvp", lambda *args: None)
    isolation._fence(["/", "--offline", "--read", "/inputs", "--", "driver"])
    assert (Path("/inputs"), isolation.READS) in seen[0]


@pytest.mark.skipif(sys.platform != "linux", reason="Linux AppArmor userns restriction")
def test_an_apparmor_restricted_userns_that_fails_uid_map_falls_back_to_landlock(monkeypatch):
    seen = []
    monkeypatch.setattr(isolation, "landlock", lambda: 4)

    def broken_unshare(uid: int, gid: int) -> bool:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(isolation, "_unshare_net", broken_unshare)
    monkeypatch.setattr(isolation, "_restrict", lambda rules, version, offline: seen.append(rules))
    monkeypatch.setattr(isolation.os, "execvp", lambda *args: None)
    isolation._fence(["/", "--offline", "--read", "/inputs", "--", "driver"])
    assert (Path("/inputs"), isolation.READS) in seen[0]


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
agent, root, cached, login, account = map(Path, sys.argv[1:])
assert Path(sys.prefix).resolve() == (agent / "python").resolve(), sys.prefix
(agent / "lab" / "work").touch()
assert (root / "written/reply").read_text() == "shared"
assert (agent / "compute/result").read_text() == "finished"
for path in (root / ".grader", root / ".grader/grading.py", agent / "link/grading.py",
             cached, agent.parent / "two", agent / "own", agent / "lab/link", account / "auth"):
    try:
        list(path.iterdir()) if path.is_dir() else path.read_bytes()
    except PermissionError:
        continue
    raise AssertionError(f"agent reached {path}")
(agent / "scratch/file").touch()
for operation in [lambda: (agent / "lab/link").write_text(""),
                  lambda: (agent / "lab/old").replace(login),
                  lambda: os.link(login, agent / "lab/hard")]:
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
    except PermissionError:
        continue
    raise AssertionError(f"agent did {act}")
"""
    command = [sys.executable, "-I", "-c", program, str(own), str(other), str(cached)]
    done = subprocess.run(isolation.fenced(command, fence), capture_output=True)
    assert done.returncode == 0, done.stderr


def test_a_mac_room_denies_attach_and_sweeps_only_its_own_tools(monkeypatch):
    import signal
    from types import SimpleNamespace

    from durin import scenario_process as room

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
