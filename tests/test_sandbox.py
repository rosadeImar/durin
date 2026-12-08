"""An agent on a person's computer reaches of their home only what its fence names
(``durin.session.isolation.Fence``): its run's folder, its harness and its login, and what its
person adds (``durin.computer.sandbox``). What the Mac's sandbox does with a profile is its own;
what the profile says, and that each turn and job runs in it, is ours."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from durin.computer import sandbox as sandboxes
from durin.harness import harnesses
from durin.session import isolation
from durin.session.isolation import Fence

CODEX = harnesses.Harness("codex", "@agentclientprotocol/codex-acp", "1", "codex-acp", ("/x",), "")


def test_a_fence_reads_only_what_it_names_of_its_home_and_writes_only_what_it_may(tmp_path):
    """Nothing of the home is read but what the fence names, and nothing anywhere written but what
    it names writable and the system's devices and temporary folders; a name with ``*`` is each
    name of its own folder that it matches, and no other."""
    home = tmp_path / "home"
    run, tools, login = home / "durin/runs/r", home / ".local/share/durin", home / ".codex"
    for folder in (run, tools, login):
        folder.mkdir(parents=True)
    fence = Fence(home=home, readable=(tools,), writable=(run, login / ".auth-*"))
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
    (pattern,) = re.findall(r'\(regex "(.*?)"\)', writes)
    matches = re.compile(pattern.replace("\\\\", "\\"))
    assert matches.fullmatch(f"{login}/.auth-x1Y2z3")
    for other in (f"{login}/config.toml", f"{login}/sub/.auth-x1", f"{login}x/.auth-x1"):
        assert not matches.fullmatch(other)


def test_an_agent_is_fenced_unless_its_person_turned_it_off_or_its_login_is_unknown(
    tmp_path, monkeypatch
):
    """Where the sandbox is made, an agent of a harness whose login its facts name writes its run's
    folder and its login, and reads what its person adds; turned off, or of a harness whose login
    Durin does not know, it runs in none."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sandboxes, "MADE", (sys.platform,))
    monkeypatch.setattr(isolation, "landlock", lambda: isolation.LANDLOCK_LEAST)
    run = tmp_path / "durin/runs/r"
    (tmp_path / ".config/durin").mkdir(parents=True)
    (tmp_path / ".config/durin" / sandboxes.READS).write_text("# mine\n~/toolchains\n")
    fence = sandboxes.fence(CODEX, writable=(run,))
    assert fence is not None and fence.writable[0] == run
    assert tmp_path / ".codex/auth.json" in fence.writable
    assert tmp_path / "toolchains" in fence.readable
    hermes = harnesses.Harness("hermes", "hermes-agent", "1", None, ("/h", "acp"), "")
    assert sandboxes.fence(hermes) is None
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


def test_landlocks_rules_read_all_but_the_home_and_hold_a_login_by_its_folder(tmp_path):
    """Of the home, Landlock reads only what the fence names, and changes only what it names
    writable, a login file or pattern by its folder, since a harness saves its login by a file
    renamed over it there, but never by the home itself; the rest of the computer it reads, but a
    link back to the home or above it, and changes its devices, processes and temporary folders,
    but never one that holds the home."""
    home = tmp_path / "home"
    run, tools, codex, data = home / "durin/runs/r", home / "tools", home / ".codex", home / "data"
    for folder in (run, tools, codex, data):
        folder.mkdir(parents=True)
    (codex / "auth.json").write_text("{}")
    (tmp_path / "up").symlink_to(tmp_path)
    (home / ".netrc").write_text("")
    writable = (run, codex / "auth.json", data, home / ".netrc")
    fence = Fence(home=home, readable=(tools,), writable=writable)
    granted = isolation.rules(fence, 6)
    reads = {path for path, rights in granted if rights == isolation.READS}
    changes = {path for path, rights in granted if rights == isolation.READS | isolation.CHANGES}
    assert tools in reads and {run, codex, data, home / ".netrc"} <= changes
    assert not any(path == home or home.is_relative_to(path) for path in reads | changes)
    assert all(path.parent == home or path.is_relative_to(home) for path in {tools, run, codex})
    assert Path("/dev") in changes and tmp_path.parent in {path.parent for path in reads}
    assert tmp_path / "up" not in reads
    old = isolation.rules(fence, 2)
    assert all(rights & ~isolation.KNOWN[2] == 0 for _, rights in old)


@pytest.mark.skipif(
    isolation.landlock() < isolation.LANDLOCK_LEAST, reason="this kernel takes no Landlock 2"
)
def test_a_fenced_command_reaches_only_its_fence_of_its_home(tmp_path):
    """Within its fence a command reads what it names of its home, writes its run's folder, and
    saves a login by a file renamed over it; the rest of its home it neither reads nor writes."""
    home = tmp_path / "home"
    run, codex = home / "durin/runs/r", home / ".codex"
    for folder in (run, codex):
        folder.mkdir(parents=True)
    (codex / "auth.json").write_text("old")
    (home / "secret.txt").write_text("planted")
    fence = Fence(home=home, readable=(), writable=(run, codex / "auth.json"))
    script = (
        f'echo made > "{run}/made" && echo new > "{codex}/.auth-1" '
        f'&& mv "{codex}/.auth-1" "{codex}/auth.json" '
        f'&& ! cat "{home}/secret.txt" && ! touch "{home}/mine" && ! ls "{home}"'
    )
    done = subprocess.run(isolation.fenced(["/bin/sh", "-c", script], fence), capture_output=True)
    assert done.returncode == 0, done.stderr
    assert (run / "made").exists() and (codex / "auth.json").read_text() == "new\n"
    assert not (home / "mine").exists()
