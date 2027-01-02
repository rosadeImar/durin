"""A computer's setups (``durin.computer.setups``), which its host says to the relay and runs its
agents on, and its doctor and ``durin status`` read: on a person's computer one row for each
harness its person added, naming no model, with what it says of each harness; a row offered where a
model it names is its harness's, and why another is not; of those, which it can run an agent on now,
and why not each other, said beside them with whether it holds its agents in a room of ours; a file
of the machine's rows that is no list of setups refused, saying why; and a session on the row it
names, else on its program's."""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from durin.computer import host, quota, setups
from durin.harness import adapter, harnesses, logins
from durin.rosadelmar import relay

CODEX = setups.Setup("luna", "codex", None, "gpt-6-luna", "high")


def test_a_row_is_offered_where_its_harness_runs_the_model_it_names_and_said_without_its_folder(
    tmp_path, monkeypatch
):
    """A row is offered where a model it names is its harness's; a row naming none is offered too.
    It goes to the relay as its name, harness, model and effort, never its login's folder."""
    file = tmp_path / setups.FILE
    file.write_text(
        '[[setup]]\nname = "luna"\nharness = "codex"\n'
        'model = "gpt-6-luna"\neffort = "high"\n\n'
        '[[setup]]\nname = "crossed"\nharness = "codex"\n'
        'model = "claude-haiku-5-5"\neffort = "high"\n\n'
        '[[setup]]\nname = "other"\nharness = "gemini"\nmodel = "gpt-6-luna"\neffort = "high"\n\n'
        '[[setup]]\nname = "own"\nharness = "claude"\n'
    )
    luna, crossed, other, own = setups.read(file)
    work = setups.Setup("codex/work", "codex", Path("/logins/codex"), account="work")
    assert luna == CODEX
    assert setups.offered((luna, crossed, other, own, work)) == (luna, own, work)
    assert setups.said((luna, crossed, other, own, work)) == [
        {"name": "luna", "harness": "codex", "model": "gpt-6-luna", "effort": "high"},
        {"name": "own", "harness": "claude", "model": None, "effort": None},
        {"name": "codex/work", "harness": "codex", "model": None, "effort": None},
    ]
    assert crossed.unoffered() == "claude-haiku-5-5 runs on claude, not codex"
    assert other.unoffered() == "gpt-6-luna runs on codex, not gemini"


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("[[setup]\n", "Expected"),
        ('setups = "codex"\n', "[[setup]] tables alone"),
        ('[[setup]]\nname = "a"\n', "names its name and its harness"),
        ('[[setup]]\nname = "a"\nharness = "codex"\nmodle = "m"\n', "says name, harness"),
        ('[[setup]]\nname = "a"\nharness = "codex"\neffort = 3\n', "are words"),
        ('[[setup]]\nname = "a"\nharness = "codex"\nfolder = "/logins"\n', "says name, harness"),
        (
            '[[setup]]\nname = "a"\nharness = "codex"\n[[setup]]\nname = "a"\nharness = "claude"\n',
            "two",
        ),
    ],
)
def test_a_file_that_is_no_list_of_setups_is_refused_saying_why(tmp_path, text, why):
    file = tmp_path / setups.FILE
    file.write_text(text)
    with pytest.raises(ValueError, match=f"{re.escape(str(file))}.*{re.escape(why)}"):
        setups.read(file)


def test_a_session_runs_on_the_setup_it_names_else_on_the_one_named_for_its_program(tmp_path):
    """A session our end opens on a setup runs on that row; one that names none, as an end before
    setups opens it, on the row named for the program that runs its model, else on none."""
    codex, claude = adapter.harness("codex"), adapter.harness("claude")
    rows = (setups.Setup("codex", "codex", None), CODEX)
    assert setups.chosen(rows, "luna", codex) == CODEX
    assert setups.chosen(rows, None, codex) == rows[0]
    assert setups.chosen(rows, "absent", codex) is None
    assert setups.chosen((CODEX,), None, claude) is None


def test_a_row_the_relay_would_refuse_is_not_offered_and_a_computer_says_the_most_it_takes(
    tmp_path, monkeypatch
):
    """A computer offers no row with an empty word or one longer than the relay takes, and says its
    first ``MOST`` rows at most: the relay refuses more, and would close its connection each time
    its host dials."""
    long = setups.Setup("x" * (setups.WORD + 1), "codex", tmp_path, "gpt-6-luna", "high")
    assert "longer than" in long.unoffered()
    many = [setups.Setup(f"luna-{n}", "codex", tmp_path, "gpt-6-luna", "high") for n in range(70)]
    assert len(setups.said(many)) == setups.MOST


def test_a_row_runs_the_model_it_names_else_the_one_its_run_gives_it():
    """A lab runs on a row at the model and effort the row names, and where it names none, at
    those its run gives it, else at its harness's own default; so a row that names a model offers
    that model alone, and one that names none every model its harness runs. A model at an effort
    runs on the row of its harness that names the most of the two, the first of those in its
    computer's order."""
    codex = {"name": "codex", "harness": "codex", "model": None, "effort": None}
    claude = {"name": "claude", "harness": "claude", "model": None, "effort": None}
    sol = {"name": "sol", "harness": "codex", "model": "gpt-6.2-sol", "effort": "high"}
    opus = {"name": "opus", "harness": "claude", "model": "claude-opus-5-5", "effort": None}
    assert setups.runs(codex, "gpt-6.2-sol", "high") == ("gpt-6.2-sol", "high")
    assert setups.runs(codex, None, "high") == (None, "high")
    assert setups.runs(sol, "gpt-6-luna", "xhigh") == ("gpt-6.2-sol", "high")
    assert setups.runs(opus, None, "max") == ("claude-opus-5-5", "max")
    rows = [codex, claude, sol, opus]
    assert setups.serving(rows, "gpt-6.2-sol", "high") is sol
    assert setups.serving(rows, "gpt-6.2-sol", "xhigh") is codex
    assert setups.serving(rows, "gpt-6-luna", "high") is codex
    assert setups.serving(rows, "claude-opus-5-5", "high") is opus
    assert setups.serving(rows, "claude-fable-5-2", "high") is claude
    assert setups.serving([sol, opus], "claude-fable-5-2", "high") is None
    assert setups.serving([sol, opus], "gpt-6-luna", "high") is None


def test_a_persons_computer_says_a_row_of_each_harness_and_what_each_says_of_itself():
    """A run reads from a computer's word which harnesses it has, which cannot run a lab now and
    why, and the models each lists, for a picker to show. One not started yet is a row and no
    more."""
    hermes = harnesses.Harness("hermes", "hermes", None, None, ("/bin/hermes", "acp"), "")
    claude = harnesses.Harness(
        "claude", "@agentclientprotocol/claude-agent-acp", None, "claude-acp", ("/c",), ""
    )
    goose = harnesses.Harness("goose", "goose", None, "goose", ("/g",), "")
    works = harnesses.Checked(None, "hermes-agent", "0.23.6", models=("gemma4:12b",))
    blocked = harnesses.Checked("it is not signed in", "Claude Agent", "1", models=())
    rows, said = setups.persons([(hermes, works), (claude, blocked), (goose, None)])
    word = setups.word(rows, False, said)
    assert word["setups"] == [
        {"name": name, "harness": name, "model": None, "effort": None}
        for name in ("hermes", "claude", "goose")
    ]
    assert word["unready"] == {"claude": "it is not signed in"}
    assert word["wire"] == [relay.LABS, relay.WIRE]
    assert word["harnesses"] == [
        {
            "harness": "hermes",
            "name": "hermes-agent",
            "version": "0.23.6",
            "models": ["gemma4:12b"],
        },
        {"harness": "claude", "name": "Claude Agent", "version": "1", "models": []},
    ]
    # Each runs what a run names by its word, and the default by the word alone.
    for model in ("hermes:gemma4:12b", "hermes:"):
        assert setups.serving(word["setups"], model, "high")["name"] == "hermes"
    assert setups.serving(word["setups"], "claude-haiku-5-5", "high")["name"] == "claude"


def test_a_persons_computer_says_a_row_of_each_account_and_never_its_folder():
    """Each account of a harness its person added is a row of its own, named for the harness's
    command and the account, which our end deals labs to as it does any row and its host runs on
    that account's login; what goes to the relay never names its folder. What the computer says of
    the harness is what the first of its logins that runs a lab said."""
    codex = harnesses.Harness("codex", "codex-acp", None, "codex-acp", ("/c",), "")
    work = logins.Account("work", Path("/home/person/.local/state/durin/accounts/codex/work"))
    home = logins.Account("home", Path("/home/person/codex-home"))
    out = harnesses.Checked("it is not signed in", "codex-acp", "1")
    works = harnesses.Checked(None, "codex-acp", "1", models=("gpt-6-luna",))
    rows, said = setups.persons([(codex, out)], {"codex": [(work, works), (home, None)]})
    assert [(row.name, row.folder, row.account, row.why) for row in rows] == [
        ("codex", None, None, "it is not signed in"),
        ("codex/work", work.folder, "work", None),
        ("codex/home", home.folder, "home", None),
    ]
    word = setups.word(rows, False, said)
    assert [row["name"] for row in word["setups"]] == ["codex", "codex/work", "codex/home"]
    assert "folder" not in str(word) and str(work.folder) not in str(word)
    assert word["unready"] == {"codex": "it is not signed in"}
    assert said == [
        {
            "harness": "codex",
            "name": "codex-acp",
            "version": "1",
            "models": ["gpt-6-luna"],
        }
    ]


def test_a_session_opens_on_a_row_that_can_run_it():
    """Where the row a session names cannot run a lab now, or its plan's limit holds it, it opens
    on the first other row of its harness at its model and effort that can and that no limit holds
    (``failover``), else on the one it names; a limit holds no more once its time has come."""
    codex = adapter.harness("codex")
    out = setups.Setup("codex", "codex", None, why="it is not signed in")
    work = setups.Setup("codex/work", "codex", Path("/w"), account="work")
    home = setups.Setup("codex/home", "codex", Path("/h"), account="home")
    luna = setups.Setup("luna", "codex", None, "gpt-6-luna", "high")
    rows = (out, luna, work, home)
    assert setups.chosen(rows, "codex", codex) == out
    assert setups.chosen(rows, "codex", codex, {}) == work
    assert setups.chosen(rows, None, codex, {"codex/work": 20.0}, 10.0) == home
    assert setups.chosen(rows, None, codex, {"codex/work": 20.0}, 30.0) == work
    assert setups.chosen(rows, "codex/home", codex, {"codex/work": 9.0, "codex/home": 9.0}, 0) == (
        home
    )
    assert setups.failover(rows, luna, {}) is None
    said = setups.said(rows)
    assert setups.serving(said, "gpt-6.2-sol", "high")["name"] == "codex"


def test_only_the_computers_own_connection_reports_how_each_login_can_sign_in():
    harness = harnesses.Harness("mine", "Agent", None, None, ("/local/agent",), "")
    account = logins.Account("work", Path("/private/login"))
    token = "rdmc_" + "k" * 43
    out = harnesses.Checked(
        "unauthenticated",
        sign_in=(
            ("web", "Browser"),
            ("web", "Again"),
            ("invalid id", "Broken"),
            ("device", f"Code {token}"),
            (token, "Secret"),
        ),
        signed_out=True,
    )
    local = harnesses.Checked("use the app", signed_out=True)
    rows, said = setups.persons([(harness, local)], {"mine": [(account, out)]})
    report = setups.word(rows, False, said, private=True)
    assert report["sign_in"] == {
        "mine": [],
        "mine/work": [
            {"way": "web", "label": "Browser"},
            {"way": "device", "label": "Code " + "*" * len(token)},
        ],
    }
    for secret in (token, str(account.folder), harness.start[0]):
        assert secret not in str(report)
    assert "sign_in" not in setups.word(rows, False, said)
    assert "sign_in" not in setups.word(rows, True)
    assert "checking" not in setups.word([], False, [], private=True)


def test_the_website_is_offered_no_way_that_needs_a_browser_where_its_device_code_will_do():
    """It signs a harness in from afar, where no page returns to the computer; a way with no such
    other is offered as it is."""
    harness = harnesses.Harness("mine", "Agent", None, None, ("/local/agent",), "")
    ways = (("key", "API key"), ("web", "Browser"), ("web-device-code", "Browser (code)"))
    out = harnesses.Checked("it is not signed in", sign_in=ways, signed_out=True)
    rows, said = setups.persons([(harness, out)])
    assert setups.word(rows, False, said, private=True)["sign_in"]["mine"] == [
        {"way": "key", "label": "API key"},
        {"way": "web-device-code", "label": "Browser (code)"},
    ]


def test_a_computer_says_each_offered_rows_quota_and_nothing_where_it_read_none():
    """A computer says the quota it read of each row it offers beside its setups, and says no
    ``quota`` at all where it read none, so that what an older relay reads stays as it was."""
    rows = (setups.Setup("codex", "codex", None), setups.Setup("codex/work", "codex", Path("/w")))
    reading = quota.folded("codex", "codex/work", 2000.0, 1000.0)
    assert "quota" not in setups.word(rows, False, [], {})
    word = setups.word(rows, False, [], {"codex/work": reading, "gone": reading})
    assert word["quota"] == {"codex/work": reading}


def test_terminal_edits_wake_the_open_connection_without_restarting_other_programs(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(host, "HARNESS_SECONDS", 0.01)
    monkeypatch.setattr(harnesses, "check", lambda *args: harnesses.Checked(None))
    monkeypatch.setattr(harnesses, "_signing_in", lambda *args: None)
    checked = []

    def add(word):
        harnesses.add(word, [sys.executable], yes=True, fence=lambda *args, **kwargs: None)

    def check(harness, name):
        checked.append((harness.word, name))
        if harness.word == "gone":
            harnesses.remove("gone")
            raise harnesses.Refused("removed during its first check")
        return harnesses.Checked(None, harness.word)

    async def watching():
        args = SimpleNamespace()
        socket = SimpleNamespace(changed=asyncio.Event())
        connection = asyncio.get_running_loop().create_future()
        listing = asyncio.create_task(host._listing(args, socket.changed))

        async def report():
            await asyncio.wait_for(host._woken(None, socket, connection), 3)
            assert args.harnesses is not None
            return [row.name for row in args.setups]

        assert await report() == []
        add("mine")
        assert await report() == ["mine"]
        add("other")
        assert await report() == ["mine", "other"]
        harnesses.sign_in("mine", "web")
        assert await report() == ["mine", "other"]
        harnesses.add_account("other", "work")
        assert await report() == ["mine", "other", "other/work"]
        add("gone")
        assert await report() == ["mine", "other", "other/work"]
        harnesses.remove("mine")
        assert await report() == ["other", "other/work"]
        listing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listing

    monkeypatch.setattr(host.sandbox, "checked", check)
    asyncio.run(watching())
    assert checked == [
        ("mine", None),
        ("other", None),
        ("mine", None),
        ("other", None),
        ("other", "work"),
        ("gone", None),
    ]


def test_a_disk_that_fails_for_a_while_ends_no_watch_of_the_harnesses(monkeypatch, capsys):
    """Nothing starts the watch again, so a folder swept or a disk that refuses for a moment is
    tried again, each time later, and said once; what was checked before it stays checked."""
    one, two = (harnesses.Harness(word, word, None, None, ("/x",), "") for word in ("one", "two"))
    monkeypatch.setattr(harnesses, "added", lambda: [one, two])
    now, calls = 0, []
    args = SimpleNamespace(setups=())

    def check(each, name):
        calls.append((now, each.word))
        if each is two and now < 90:
            raise FileNotFoundError("no temporary folder") if now else PermissionError("no home")
        return harnesses.Checked(None, "Agent")

    def registrations():
        if now == 2:
            raise PermissionError("no home")
        return {}

    async def tick(seconds):
        nonlocal now
        if args.setups:
            raise asyncio.CancelledError
        now += seconds

    monkeypatch.setattr(host.sandbox, "checked", check)
    monkeypatch.setattr(host, "_registrations", registrations)
    monkeypatch.setattr(host, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(asyncio, "sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(host._listing(args))
    assert calls[:2] == [(0, "one"), (0, "two")] and {word for _, word in calls[2:]} == {"two"}
    waits = [later - before for (before, _), (later, _) in zip(calls[1:], calls[2:])]
    assert waits == sorted(waits) and waits[0] >= 30
    assert [row.name for row in args.setups] == ["one", "two"]
    assert [line.rpartition(": ")[2] for line in capsys.readouterr().err.splitlines()] == [
        "no home",
        "no temporary folder",
    ]


def test_only_a_failed_login_is_retried_until_it_recovers(monkeypatch, tmp_path):
    harness = harnesses.Harness("hermes", "hermes", None, None, ("/bin/hermes", "acp"), "")
    monkeypatch.setattr(harnesses, "ROOT", tmp_path)
    monkeypatch.setattr(harnesses, "added", lambda: [harness])
    monkeypatch.setattr(harnesses, "accounts", lambda _: [logins.Account("work", tmp_path)])
    now = 0
    calls = []
    args = SimpleNamespace()

    def check(each, name):
        calls.append((now, name))
        return harnesses.Checked("failed" if name and now < 90 else None, "Agent")

    async def tick(seconds):
        nonlocal now
        if now == 600:
            raise asyncio.CancelledError
        now += seconds

    monkeypatch.setattr(host.sandbox, "checked", check)
    monkeypatch.setattr(host, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(asyncio, "sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(host._listing(args))
    assert calls == [(0, None), (0, "work"), (30, "work"), (90, "work"), (600, None), (600, "work")]
    assert not setups.word(args.setups, False)["unready"]
