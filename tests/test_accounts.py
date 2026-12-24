"""A harness's accounts on a person's computer (``durin.harness.harnesses.accounts``) and how its
host fails over among them (``durin.computer.host``), whose promises its person relies on: an
account is a login of its own, which its harness signs in to, refreshes and runs on in its own
folder, a lab on it shown and fenced to that login alone and never another's; one is added only
where its harness's login is known, in a folder of its person's home, and its removal leaves that
login where it is; a lab whose turn met its plan's limit goes on at once, from its thread, on
another account that can run it, each move kept with the readings our end reads; and a limit holds
its setup only until it resets. The scripted agent stands for every harness."""

from __future__ import annotations

import asyncio
import dataclasses
import os
import sys
from pathlib import Path

import pytest
from support import scripted_harness
from support import scripted_messages_server as messages

from durin import _json as json
from durin.computer import cli, host, quota, sandbox, setups
from durin.harness import adapter, harnesses, logins
from durin.session import session_program

CODEX = "@agentclientprotocol/codex-acp"


def _bare(harness: harnesses.Harness, **given) -> None:
    """No fence: what a harness is added as, not where its agents run."""


def _added(word: str, name: str, monkeypatch, login=None) -> harnesses.Harness:
    """The harness ``word`` added by a command of its person's own, saying ``name`` of itself."""
    said = harnesses.Checked(None, name=name)
    monkeypatch.setattr(harnesses, "check", lambda harness, fence=None, account=None: said)
    added, _ = harnesses.add(word, (sys.executable,), yes=True, login=login, fence=_bare)
    return added


@pytest.fixture
def person(tmp_path, monkeypatch) -> Path:
    """A person's home, signed in to Codex and Claude Code as themselves."""
    home = tmp_path / "person"
    for path, words in ((".codex/auth.json", "theirs"), (".claude/.credentials.json", "theirs")):
        (home / path).parent.mkdir(parents=True, exist_ok=True)
        (home / path).write_text(words)
    (home / ".codex/config.toml").write_text("theirs")
    monkeypatch.setenv("HOME", str(home))
    return home


def test_an_account_is_a_login_of_its_own_that_its_labs_alone_are_shown_and_reach(
    person, tmp_path, monkeypatch
):
    """An account's login is in its own folder, laid out as its person's home is, which its labs run
    on itself (``logins``): a lab on it links its folder's files where it would link its person's
    copy, its home shows its folder's entries in place of its person's, its variables' homes are its
    folder's, a token one refreshes is that account's file alone, and its sandbox lets it write that
    folder and no other login."""
    codex = _added("codex", CODEX, monkeypatch)
    work = harnesses.add_account("codex", "work")
    assert work.folder == harnesses.FOLDERS.expanduser() / "codex/work"
    assert work.folder.stat().st_mode & 0o777 == 0o700
    assert harnesses.accounts(codex) == (work,)
    (work.folder / ".codex").mkdir()
    (work.folder / ".codex/auth.json").write_text("work")
    _, environment, _ = harnesses.start(codex, "gpt-6-luna", "low", tmp_path / "a", work)
    login = (Path(environment["CODEX_HOME"]) / "auth.json").resolve()
    assert login == work.folder / ".codex/auth.json"
    assert sorted(path.name for path in Path(environment["CODEX_HOME"]).iterdir()) == ["auth.json"]
    _, environment, _ = harnesses.start(codex, "gpt-6-luna", "low", tmp_path / "b")
    assert (Path(environment["CODEX_HOME"]) / "auth.json").read_text() == "theirs"
    # A token an agent on it refreshes is its account's, and its person's stays.
    login.write_text("refreshed")
    harnesses.kept()
    assert (work.folder / ".codex/auth.json").read_text() == "refreshed"
    assert (person / ".codex/auth.json").read_text() == "theirs"
    _, writable = harnesses.reach(codex, work)
    assert writable == (work.folder,)
    # Claude Code's login is found in its home, which shows the account's folder there, whatever
    # files it keeps, and a folder every program shares holds the account's entries beside the
    # person's.
    claude = _added("claude", "@agentclientprotocol/claude-agent-acp", monkeypatch)
    team = harnesses.add_account("claude", "team", tmp_path / "person/logins/team")
    for path in (".claude/.credentials.json", ".claude/new-token", ".config/claude/state"):
        (team.folder / path).parent.mkdir(parents=True, exist_ok=True)
        (team.folder / path).write_text("team")
    (person / ".config/gh").mkdir(parents=True)
    lab = tmp_path / "home"
    lab.mkdir()
    harnesses.home(lab, None, claude, team)
    assert (lab / ".claude").readlink() == team.folder / ".claude"
    assert (lab / ".claude/new-token").read_text() == "team"
    assert (lab / ".config/claude").readlink() == team.folder / ".config/claude"
    assert (lab / ".config/gh").readlink() == person / ".config/gh"
    # A folder its facts name under `~` is its account's.
    opencode = harnesses.Harness("opencode", "OpenCode", "2", "opencode", ("/o", "acp"), "/bin")
    _, environment, _ = harnesses.start(opencode, None, None, tmp_path / "c", team)
    assert environment["XDG_DATA_HOME"] == str(team.folder / ".local/share")


def test_an_account_is_added_of_a_harness_in_a_folder_of_its_persons_home(
    person, tmp_path, monkeypatch
):
    """An account is refused of a harness not added here, by a name that is no word or is its own
    login's, and in a folder out of its person's home; one whose login neither its facts nor its
    person name has one all the same, its folder keeping it apart from another's, in a sandbox of
    that folder. Removed, it goes from its harness, and its folder, its person's login, stays."""
    with pytest.raises(harnesses.Refused, match="add it first"):
        harnesses.add_account("codex", "work")
    mine = _added("mine", "mine", monkeypatch)
    assert harnesses.reach(mine) is None
    theirs = harnesses.add_account("mine", "work")
    assert harnesses.reach(mine, theirs)[1] == (theirs.folder,)
    codex = _added("codex", CODEX, monkeypatch)
    for name in ("Work/Two", harnesses.DEFAULT):
        with pytest.raises(harnesses.Refused, match="no account's name"):
            harnesses.add_account("codex", name)
    with pytest.raises(harnesses.Refused, match="not a folder of your home"):
        harnesses.add_account("codex", "work", "/etc/work")
    with pytest.raises(harnesses.Refused, match="not a folder of your home"):
        harnesses.add_account("codex", "work", person)
    work = harnesses.add_account("codex", "work")
    with pytest.raises(harnesses.Refused, match="holds no account home"):
        harnesses.account(codex, "home")
    assert harnesses.remove_account("codex", "work") == work
    assert harnesses.accounts(codex) == () and work.folder.is_dir()


# A harness of a person's own that signs in by a way of ACP's: asked to, it writes where its own
# variable and its home say its login is.
SIGNING = """
import json, os, sys
from pathlib import Path

for line in sys.stdin:
    message = json.loads(line)
    if message["method"] == "initialize":
        result = {"authMethods": [{"id": "web", "name": "Browser"}]}
    else:
        print("open https://sign.in/", file=sys.stderr, flush=True)
        own = Path(os.environ["CODEX_HOME"])
        (own / "auth.json").write_text(os.environ["HOME"])
        temporary = [os.environ.get(name, "") for name in ("TMPDIR", "TMP", "TEMP")]
        (own / "temporary").write_text(" ".join(temporary))
        result = {}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""


def test_an_account_signs_in_with_its_folder_as_its_harnesses_home(person, tmp_path, monkeypatch):
    """Its harness signs an account in as it signs its person in, by one of its own ways, but with
    the account's folder its home and its own variable's folder there, so that it writes that login
    in the account's folder and never its person's."""
    program = tmp_path / "signing.py"
    program.write_text(SIGNING)
    _added("codex", CODEX, monkeypatch)
    codex = dataclasses.replace(harnesses.named_by("codex"), start=(sys.executable, str(program)))
    monkeypatch.setattr(harnesses, "named_by", lambda word: codex)
    work = harnesses.add_account("codex", "work")
    harnesses.sign_in("codex", "web", "work")
    assert (work.folder / ".codex/auth.json").read_text() == str(work.folder)
    assert (person / ".codex/auth.json").read_text() == "theirs"
    with pytest.raises(harnesses.Refused, match="holds no account home"):
        harnesses.sign_in("codex", "web", "home")


def test_a_harness_durin_signs_in_runs_on_a_folder_of_durins_own_whatever_its_files(
    person, tmp_path, monkeypatch, capfd
):
    """A harness Durin signs in, its person naming no account and declaring no login of theirs, is
    signed in in its own login's folder (``DEFAULT``), its home, whatever files it keeps its login
    in, and from then on is started, checked and fenced on that folder as its own login, never its
    person's home; a sign-in that fails leaves none. One its person declared a login of signs in in
    their home, and runs on it."""
    program = tmp_path / "signing.py"
    program.write_text(SIGNING)
    _added("codex", CODEX, monkeypatch)
    codex = dataclasses.replace(harnesses.named_by("codex"), start=(sys.executable, str(program)))
    monkeypatch.setattr(harnesses, "named_by", lambda word: codex)
    assert harnesses.account(codex, None) is None
    with pytest.raises(harnesses.Refused, match="signs in by web"):
        harnesses.sign_in("codex", "device")
    assert harnesses.account(codex, None) is None
    harnesses.sign_in("codex", "web")
    # What it prints as it signs in (a link to open, where no browser opens) is shown as it comes.
    assert "open https://sign.in/" in capfd.readouterr().err
    own = harnesses.account(codex, None)
    assert own == logins.Account(
        harnesses.DEFAULT, harnesses.FOLDERS.expanduser() / "codex/default"
    )
    assert (own.folder / ".codex/auth.json").read_text() == str(own.folder)
    assert (person / ".codex/auth.json").read_text() == "theirs"
    assert harnesses.reach(codex, own)[1] == (own.folder,)
    _, environment, _ = harnesses.start(codex, "gpt-6-luna", None, tmp_path / "a", own)
    assert (
        Path(environment["CODEX_HOME"]) / "auth.json"
    ).resolve() == own.folder / ".codex/auth.json"
    started = []
    monkeypatch.setattr(
        harnesses, "check", lambda harness, fence=None, account=None: started.append(account)
    )
    sandbox.checked(codex)
    assert started == [own]
    declared = dataclasses.replace(codex, login=(str(person / ".codex/auth.json"),))
    assert harnesses.account(declared, None) is None


def test_signing_in_an_account_runs_within_its_fence_and_its_persons_login_does_not(
    person, tmp_path, monkeypatch
):
    """Signing in a Durin-owned account (``default`` or a named ``--account``) runs inside the
    account's own fence—allowing the account folder and blocking the person's home and Keychain—so
    that credentials land in the account folder where its sandboxed agents reach them, and its
    temporary files in a folder it may write, as a Mac's fence refuses its person's own. Signing in
    on the person's own home login (``--login`` declared) stays unfenced."""
    from durin.session import isolation

    monkeypatch.setattr(sandbox, "MADE", (sys.platform,))
    monkeypatch.setattr(isolation, "landlock", lambda: isolation.LANDLOCK_LEAST)
    program = tmp_path / "signing.py"
    program.write_text(SIGNING)
    _added("codex", CODEX, monkeypatch)
    codex = dataclasses.replace(harnesses.named_by("codex"), start=(sys.executable, str(program)))
    monkeypatch.setattr(harnesses, "named_by", lambda word: codex)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    seen: list[isolation.Fence | None] = []
    real_fenced = isolation.fenced

    def spied(command, fence):
        seen.append(fence)
        return real_fenced(command, None)

    monkeypatch.setattr(isolation, "fenced", spied)
    work = harnesses.add_account("codex", "work")
    wrote = work.folder / ".codex/temporary"
    harnesses.sign_in("codex", "web", "work", fence=sandbox.fence)
    temporaries = [wrote.read_text().split(" ")]
    events: list[dict] = []
    harnesses.sign_in_headless("codex", "web", "work", emit=events.append, fence=sandbox.fence)
    temporaries.append(wrote.read_text().split(" "))
    assert events[-1] == {"event": "signed_in"}
    assert len(seen) == 2
    for fence, (temporary, *same) in zip(seen, temporaries, strict=True):
        assert fence is not None
        assert work.folder in fence.writable
        assert Path(temporary) in fence.writable and same == [temporary] * 2
        assert person / "Library/Keychains" not in fence.writable
    # A harness whose person declared --login signs into their home unfenced.
    declared = dataclasses.replace(codex, login=(str(person / ".codex/auth.json"),))
    monkeypatch.setattr(harnesses, "named_by", lambda word: declared)
    seen.clear()
    harnesses.sign_in("codex", "web", fence=sandbox.fence)
    assert seen == [None]


def _refused_once(tmp_path, monkeypatch, failover=None):
    """A lab on the harness ``mine``, whose model refuses its first turn with a 429, as a plan at
    its limit does and one asked too often, and answers its next: how it ended, what its model
    answered, why it rested each time, its session's folder and its harness's other account."""
    program = scripted_harness.install(tmp_path / "scripted")
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    (tmp_path / "person/.mine").mkdir(parents=True)
    (tmp_path / "person/.mine/auth.json").write_text("theirs")
    login = ["~/.mine/auth.json"]
    said = harnesses.Checked(None)
    monkeypatch.setattr(harnesses, "check", lambda harness, fence=None, account=None: said)
    mine, _ = harnesses.add("mine", (scripted_harness.COMMAND,), yes=True, login=login, fence=_bare)
    other = harnesses.add_account("mine", "other")
    (other.folder / ".mine").mkdir()
    (other.folder / ".mine/auth.json").write_text("other")
    directory = tmp_path / "session"
    for name in ("lab", "client"):
        (directory / name).mkdir(parents=True)
    monkeypatch.setattr(session_program, "_REFUSED_DELAY_SECONDS", 0)
    asked: list[int] = []

    def script(request, turn):
        asked.append(turn)
        return 429 if len(asked) == 1 else [messages.text("Rested.")]

    with messages.ScriptedMessagesServer(script) as server:
        held = {"SCRIPTED_URL": server.base_url, "SCRIPTED_API_KEY": "placeholder"}
        held[scripted_harness.VARIABLE] = str(tmp_path / "agent")
        monkeypatch.setattr(harnesses, "added", lambda: (dataclasses.replace(mine, env=held),))
        lab = session_program.Lab(
            session_program.Network.of("off"), (), {}, 100, 2**30, walled=False
        )
        session = session_program.Session(
            directory=directory,
            model="mine:one",
            effort=None,
            prompt="Improve the program.",
            lab=lab,
            harness=mine.program.command,
            one_launch=True,
            retry=session_program.Message("retry", (("words", "Go on."),)),
        )
        woken: list[str | None] = []

        async def wake(why):
            woken.append(why)
            return None

        session_program.write_texts(session)
        ended = asyncio.run(session_program.turns(session, wake=wake, failover=failover))
    return session_program.record(session, ended), server.requests, woken, directory, other


def test_a_lab_whose_turn_failover_takes_goes_on_at_once_on_another_account_from_its_thread(
    tmp_path, monkeypatch
):
    """A turn that failed in words its host's failover takes (a plan's limit, where another account
    can run it) goes on at once, with no rest and none of its person's hands, on the session the
    failover gives, from its thread, told to go on: its next turn's home shows that account's
    folder, and its thread is the one its first turn began. Its failover is asked first, of a
    429 too, which is otherwise asked again on the same login after a pause."""
    failed: list[str] = []

    def failover(now, words):
        failed.append(words)
        return dataclasses.replace(now, account="other") if len(failed) == 1 else None

    record, requests, woken, directory, other = _refused_once(tmp_path, monkeypatch, failover)
    assert (record.ended, record.exit_code, record.error) == ("exit", 0, None), record
    assert len(failed) == 1 and "429" in failed[0]
    assert woken == [None]
    # The one request its model answered holds its thread: what its first turn was sent, then
    # what it was told to go on with.
    (answered,) = requests
    assert [each["content"] for each in answered["messages"]] == ["Improve the program.", "Go on."]
    shown = directory / "tmp/home/.mine"
    assert shown.readlink() == other.folder / ".mine"
    assert (shown / "auth.json").read_text() == "other"
    assert len(adapter.at(directory).rollouts(directory)) == 1


@pytest.mark.parametrize("limit", [True, False], ids=["its plan's limit", "a burst"])
def test_a_429_that_is_a_plans_limit_rests_its_lab_and_any_other_is_asked_again(
    tmp_path, monkeypatch, limit
):
    """A plan at its limit refuses until it resets, hours on: its lab rests on its words, by which
    our end wakes it then, and does not ask every few minutes meanwhile."""
    monkeypatch.setattr(harnesses, "LIMITED", "HTTP 429" if limit else "usage limit")
    _, requests, woken, directory, _ = _refused_once(tmp_path, monkeypatch, lambda *_: None)
    assert [why is not None for why in woken] == [limit]
    assert len(requests) == (0 if limit else 1)
    assert (directory / "lab-retries.jsonl").exists() is not limit


ROWS = (
    setups.Setup("codex", "codex", None),
    setups.Setup("codex/work", "codex", Path("/w"), account="work"),
    setups.Setup("codex/home", "codex", Path("/h"), why="it is not signed in", account="home"),
    setups.Setup("claude", "claude", None),
)
LIMIT = "You've hit your usage limit. Upgrade to Pro, or try again in 1 hour."


def test_a_lab_that_meets_its_plans_limit_fails_over_to_a_ready_account_and_the_move_is_kept(
    tmp_path, monkeypatch
):
    """The host holds a setup whose lab's turn met its plan's limit, in its harness's words, until
    the reset they name, and moves the lab to the first other account of its harness that can run
    it and that no limit holds, keeping who moved where, until when, and how many labs shared the
    one it left; told to whoever listens. A turn that failed otherwise moves nothing, and where no
    account is left, the lab is not moved and rests on its words."""
    monkeypatch.setenv("HOME", str(tmp_path))
    limits, told = host._Limits(ROWS), []
    limits.told = told.append
    limits.seat("codex")
    limits.seat("codex")
    assert limits.failover(ROWS[0], "HTTP 403: forbidden", ROWS, now=1000.0) is None
    assert (
        limits.failover(ROWS[0], "HTTP 429: rate limit exceeded, retry in 2s", ROWS, now=1000.0)
        is None
    )
    assert limits.limited(1000.0) == {}
    assert limits.failover(ROWS[0], LIMIT, ROWS, now=1000.0) == ROWS[1]
    assert limits.limited(1000.0) == {"codex": 4600.0}
    move = {
        "from_setup": "codex",
        "to_setup": "codex/work",
        "harness": "codex",
        "back_at": 4600,
        "concurrent_labs": 2,
        "at": 1000,
    }
    assert list(limits.failovers) == told == [move]
    assert limits.held == {"codex": 1, "codex/work": 1}
    assert limits.asked.is_set()
    # The other account at its limit too, and the last not signed in: it rests.
    assert limits.failover(ROWS[1], LIMIT, ROWS, now=1100.0) is None
    assert set(limits.limited(1100.0)) == {"codex", "codex/work"}
    document = limits.document(1100.0)
    assert document["limited"] == {"codex": 4600, "codex/work": 4700}
    assert document["failovers"] == [move]
    assert document["quota"]["codex"] == quota.folded("codex", "codex", 4600.0, 1000.0)
    # A session opens on an account no limit holds; with none, on the one it names, where its
    # first turn rests on its limit's words; and once its limit resets, on it again, its reading
    # saying so.
    codex = adapter.harness("codex")
    assert setups.chosen(ROWS, "codex", codex, {"codex": 4600.0}, 2000.0) == ROWS[1]
    assert setups.chosen(ROWS, "codex", codex, limits.limited(2000.0), 2000.0) == ROWS[0]
    assert setups.chosen(ROWS, "codex", codex, limits.limited(5000.0), 5000.0) == ROWS[0]
    assert limits.quota(5000.0)["codex"]["limit_reached"] is False


def test_a_quota_reading_that_says_a_limit_is_reached_holds_its_setup_until_it_resets(
    tmp_path, monkeypatch
):
    """A setup whose quota reading says its plan's limit is reached is held until the window it
    used whole resets, or a while where it names no reset; one whose limit a lab met in words that
    named no reset says it reached for as long as the host holds it."""
    monkeypatch.setenv("HOME", str(tmp_path))
    limits = host._Limits(ROWS)
    window = {"seconds": 18000, "used": 100.0, "resets": 9000}
    reached = {**quota.folded("codex", "codex/work", None, 1000.0), "windows": [window]}
    open_ = {**quota.folded("codex", "codex", None, 1000.0), "limit_reached": False}
    limits.read({"codex/work": reached, "codex": open_}, now=1000.0)
    assert limits.limited(1000.0) == {"codex/work": 9000.0}
    limits.read({"claude": {**reached, "windows": []}}, now=1000.0)
    assert limits.limited(1000.0)["claude"] == 1000.0 + host.LIMITED_SECONDS
    assert limits.failover(ROWS[3], "You've hit your session limit", ROWS, now=1000.0) is None
    assert limits.quota(1000.0 + host.LIMITED_SECONDS - 1)["claude"]["limit_reached"] is True
    assert limits.quota(1000.0 + host.LIMITED_SECONDS + 1)["claude"]["limit_reached"] is False


def test_a_session_on_an_account_runs_on_it_and_a_machines_row_on_its_home():
    """A person's row of an account seats its session on that account and in no shared home; a run's
    machine's row with a folder seats it in that home, as before accounts were."""
    session = session_program.Session(
        directory=Path("/s"),
        model=None,
        effort=None,
        prompt="p",
        instructions="i",
    )
    on = host._seated(session, ROWS[1])
    assert (on.account, on.home) == ("work", None)
    machine = setups.Setup("luna", "codex", Path("/logins/codex"), "gpt-6-luna", "high")
    on = host._seated(on, machine)
    assert (on.account, on.home) == (None, Path("/logins/codex"))
    assert host._seated(on, None).home is None


def test_a_persons_command_adds_lists_and_removes_an_account(person, monkeypatch, capsys):
    """``durin harness add WORD --account NAME`` adds an account of an added harness in Durin's
    folder or the one named, starts it as its agents start, and says where its login is and how it
    stands; the list says each account as a row of its harness; remove takes it from Durin and
    leaves its login."""
    _added("codex", CODEX, monkeypatch)
    folder = person / "logins/work"
    with pytest.raises(SystemExit) as ended:
        cli.main(["harness", "add", "codex", "--account", "work", "--folder", str(folder)])
    assert ended.value.code == 0
    assert f"codex/work is added, its login in {folder}" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["harness", "--json"])
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(row["word"], row.get("account")) for row in rows] == [
        ("codex", None),
        ("codex", "work"),
    ]
    with pytest.raises(SystemExit) as ended:
        cli.main(["harness", "add", "codex", "--account", "work", "--yes"])
    assert "add the harness first" in str(ended.value.code)
    with pytest.raises(SystemExit) as ended:
        cli.main(["harness", "remove", "codex", "--account", "work"])
    assert ended.value.code == 0 and folder.is_dir()
    assert harnesses.accounts(harnesses.named_by("codex")) == ()
