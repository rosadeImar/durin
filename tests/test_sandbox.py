"""An agent on a person's computer reaches of their home only what its fence names
(``durin.session.isolation.Fence``): its run's folder, its harness and its login, and what its
person adds (``durin.computer.sandbox``). What the Mac's sandbox does with a profile is its own;
what the profile says, and that each turn and job runs in it, is ours."""

from __future__ import annotations

import dataclasses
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
    assert sandboxes.fence(hermes) is None
    login = (f"{tmp_path}/.hermes/auth.json", f"{tmp_path}/d/")
    declared = dataclasses.replace(hermes, login=login)
    fence = sandboxes.fence(declared)
    assert fence is not None and fence.writable == (logins.folder("hermes"), tmp_path / "d")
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
