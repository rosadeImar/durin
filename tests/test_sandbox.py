"""An agent on a person's computer reaches of their home only what its fence names
(``durin.session.isolation.Fence``): its run's folder, its harness and its login, and what its
person adds (``durin.computer.sandbox``). What the Mac's sandbox does with a profile is its own;
what the profile says, and that each turn and job runs in it, is ours."""

from __future__ import annotations

import re
import sys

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
