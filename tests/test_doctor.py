"""Where a person's computer stands (``durin.computer.doctor``), whose promise an agent setting it
up relies on: the checks go in order, the first that fails stops the rest, and its exit code alone
says the one next step: 11 update (`durin update`), 12 pair, 13 pair again (with the relay's
reason), 15 turn serving on, 18 add a harness that works; and how each harness stands, and whether
the computer is kept awake while it holds a session, are said, but stop nothing and set no code. And
serving is the person's own
service (``durin.computer.service``), a systemd user unit on Linux and a LaunchAgent on a Mac, which
starts again after an end in error, an outdated durin's among them, but not after a refused key,
which asks the person to pair again. The website, the relay, the logins and the Keychain are
stand-ins."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from durin import _json as json
from durin.computer import awake, cli, doctor, host, service
from durin.harness import adapter, harnesses
from durin.rosadelmar import site, update
from durin.rosadelmar.relay import Unpaired

KEY = "rdmc_" + "k" * 43
# A setup code of the website's shape.
CODE_SHAPE = "rdms_" + "Ab_-" * 10 + "Ab_"
DAY = 86400.0
NOW = time.time()


@pytest.fixture
def computer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A computer with its key, one harness added that works, the website's document, a relay that
    holds the key and lists one run, and logind's sleep lock given; the key's path."""
    key = tmp_path / "config" / "durin" / "computer-key"
    key.parent.mkdir(parents=True)
    key.write_text(f"{KEY}\n")
    monkeypatch.setattr(harnesses, "added", lambda: (HERMES,))
    monkeypatch.setattr(harnesses, "check", lambda harness, fence=None, account=None: WORKS)
    monkeypatch.setattr(
        site, "fetch", lambda origin, **_: site.Document("https://app.test", "wss://relay.test")
    )
    run = {"id": "47888468-419a-4e20-9d02-59054e5af484", "label": "a-run"}
    monkeypatch.setattr(
        doctor,
        "runs",
        lambda relay, token: {"computer": {"name": "laptop"}, "runs": [run], "ended": []},
    )
    monkeypatch.setattr(cli, "runs", doctor.runs)
    monkeypatch.setattr(awake, "probe", lambda: ("sleeping", None))
    return key


HERMES = harnesses.Harness("hermes", "hermes-agent", "0.23.6", None, ("/bin/hermes", "acp"), "")
WORKS = harnesses.Checked(None, "hermes-agent", "0.23.6", models=("gemma4:12b", "llama"))


def test_a_computer_that_stands_ready_passes_every_check_and_lists_its_runs(computer):
    report = doctor.check(computer)
    assert report.code == 0 and report.failed is None
    assert [(each["check"], each["stops"]) for each in report.checks] == [
        ("addresses", True),
        ("key", True),
        ("held", True),
        ("harness hermes", False),
        ("sandbox hermes", False),
        ("awake", False),
    ]
    assert report.checks[-1]["ok"] and "from sleeping" in report.checks[-1]["detail"]
    assert report.runs[0]["label"] == "a-run"
    # As far as any version gets, so that a version on trial gets as far as the one before it.
    assert report.reach == 7


def test_each_harness_says_whether_it_works_and_its_models_on_lines_of_its_own(
    computer, monkeypatch, capsys
):
    """A newcomer team's doctor said ok while the models it could run stood inside a sentence
    (Tidebreak, 3 December): each harness is a line that says it works or is blocked and why, its
    models a list beneath it and in the JSON; and where none works, setup stops there."""
    report = doctor.check(computer)
    doctor.printed(report)
    said = "ok   harness hermes: works: hermes-agent 0.23.6\n     models: gemma4:12b, llama\n"
    assert said in capsys.readouterr().out
    assert report.as_json()["harnesses"] == [
        {
            "word": "hermes",
            "works": True,
            "why": None,
            "name": "hermes-agent",
            "version": "0.23.6",
            "models": ["gemma4:12b", "llama"],
        }
    ]
    out = harnesses.Checked("it is not signed in", sign_in=(("web", "Browser"),), signed_out=True)
    monkeypatch.setattr(harnesses, "check", lambda harness, fence=None, account=None: out)
    report = doctor.check(computer)
    assert report.code == doctor.UNRUNNABLE and report.reach == len(doctor.CHECKS) - 1
    assert report.failed["reason"] == "no agent can run here yet: hermes blocked"
    assert "choose another agent" in report.failed["action"]
    [line] = [each["detail"] for each in report.checks if each["check"] == "harness hermes"]
    assert line.startswith("blocked: it is not signed in")
    assert "rosadelmar computer harness add hermes --sign-in web (Browser)" in line
    monkeypatch.setattr(harnesses, "added", lambda: ())
    report = doctor.check(computer)
    assert report.code == doctor.UNRUNNABLE
    assert "`rosadelmar computer harness add`" in report.failed["action"]


def test_missing_git_explains_the_next_step_without_preventing_pairing(computer, monkeypatch):
    monkeypatch.setattr(doctor.host.git, "present", lambda path: False)
    report = doctor.check(computer)
    assert report.code == 0
    [notice] = [each for each in report.checks if each["check"] == "git"]
    assert not notice["ok"] and not notice["stops"]
    how = "xcode-select --install" if sys.platform == "darwin" else "Install Git"
    assert how in notice["detail"]
    assert "rosadelmar computer setup" in notice["detail"]


def test_a_fetched_harness_blocked_where_its_own_program_is_installed_names_that_one(monkeypatch):
    """Antigravity fetched from the registry stayed signed out on a Mac whose person had signed in
    the `agy` they installed, which only `add antigravity -- agy acp` ran on (15 December 2026): a
    harness fetched and blocked, where its own program is installed, says how to add that one."""
    monkeypatch.setattr(harnesses.adapter, "where", lambda command: f"/opt/my bin/{command}")
    start = ("/x/antigravity", "acp")
    fetched = harnesses.Harness(
        "antigravity", "Antigravity", "1.5.29", "antigravity-acp", start, ""
    )
    out = harnesses.Checked("it is not signed in", sign_in=(("google", "Google"),), signed_out=True)
    said = doctor.stood(fetched, out).splitlines()
    assert (
        said[1] == "sign in: rosadelmar computer harness add antigravity --sign-in google (Google)"
    )
    assert said[2].endswith("rosadelmar computer harness add antigravity -- '/opt/my bin/agy' acp")
    theirs = harnesses.Harness("antigravity", "Antigravity", "1.5.29", None, start, "")
    assert len(doctor.stood(theirs, out).splitlines()) == 2


@pytest.mark.parametrize(
    ("held", "refused"),
    [
        ("going idle", "sleeping (Failed to inhibit: Access denied)"),
        (None, "sleeping (No such file or directory)"),
    ],
)
def test_a_computer_kept_from_less_than_sleeping_is_told_what_to_do_unless_it_cannot_sleep(
    computer, monkeypatch, held, refused
):
    """Sleep held off is evidence, not a step: a computer whose logind gives no sleep lock serves
    all the same, so the doctor says what to do and exits 0; one that cannot sleep is ``ok``."""
    key = computer
    monkeypatch.setattr(awake, "probe", lambda: (held, refused))
    for can in (True, False):
        said = None if can else "this computer cannot sleep"
        monkeypatch.setattr(awake, "wakeful", lambda held, said=said: said)
        report = doctor.check(key)
        assert report.code == 0 and report.failed is None
        [check] = [each for each in report.checks if each["check"] == "awake"]
        assert check["ok"] is not can and refused not in check["detail"]
        assert (
            "may go to sleep while agents work; turn off automatic suspend"
            if can
            else "this computer cannot sleep"
        ) in check["detail"]


def test_an_outdated_durin_is_told_to_update_first(computer, monkeypatch):
    key = computer
    monkeypatch.setattr(
        site,
        "fetch",
        lambda origin, **_: site.Document("https://app.test", "wss://relay.test", "999.0.0"),
    )
    report = doctor.check(key)
    assert report.code == doctor.ADDRESSES and host.UPDATE in report.failed["action"]
    assert host.UPDATE == "run `rosadelmar update`"
    # Where that update cannot, as a newest release signed by a key this one lacks, the one line
    # that reinstalls it from the website the document names, keeping the key.
    line = "curl -fsSL https://app.test/install.sh | sh"
    assert site.reinstall("https://app.test/") == line and line in report.failed["action"]
    assert "pair" not in report.failed["action"]


def test_an_outdated_durin_whose_updates_are_off_is_told_its_service_waits_for_its_person(
    computer, monkeypatch
):
    """A floor raised over a computer whose updates are off ended its host for good, and nothing
    said why it stayed down."""
    key = computer
    monkeypatch.setattr(
        site,
        "fetch",
        lambda origin, **_: site.Document("https://app.test", "wss://relay.test", "999.0.0"),
    )
    assert "updates are off" not in doctor.check(key).failed["action"]
    update.turn(key, False)
    report = doctor.check(key)
    assert report.code == doctor.ADDRESSES and host.UPDATE in report.failed["action"]
    assert "updates are off (`rosadelmar update on`)" in report.failed["action"]


def test_a_computer_with_no_key_is_told_to_pair(computer):
    key = computer
    key.unlink()
    report = doctor.check(key)
    assert report.code == doctor.KEY_MISSING and "pair" in report.failed["action"]


def test_a_refused_key_is_told_to_pair_again_with_the_relays_reason(computer, monkeypatch):
    """On 23 November a Mac's key was refused with no reason: the website had dropped it."""
    key = computer

    def refused(relay, token):
        raise Unpaired('{"error": "unknown_key"}')

    monkeypatch.setattr(doctor, "runs", refused)
    report = doctor.check(key)
    assert report.code == doctor.REFUSED
    assert report.failed["reason"] == host.REASONS["unknown_key"]


def test_a_durin_the_relay_refuses_as_outdated_is_told_to_update_never_to_pair(
    computer, monkeypatch
):
    """The floor rose after the document this computer read: the relay's refusal says so, and the
    code is the update's, never the one that has an agent pair the computer again."""
    key = computer

    def refused(relay, token):
        raise Unpaired('{"error": "outdated"}')

    monkeypatch.setattr(doctor, "runs", refused)
    report = doctor.check(key)
    assert report.code == doctor.ADDRESSES != doctor.REFUSED
    assert host.UPDATE in report.failed["action"] and "pair" not in report.failed["action"]
    assert "install.sh | sh" in report.failed["action"]
    assert report.failed["reason"] == host.REASONS["outdated"]


@pytest.mark.parametrize("error", [OSError("Connection refused"), RuntimeError("502")])
def test_a_relay_out_of_reach_is_told_to_try_later_never_to_pair_again(
    computer, monkeypatch, error
):
    """An agent acts on the code alone: a relay out of reach, or answering an error of its own,
    must not read as a refused key, which would have it pair the computer again."""
    key = computer

    def unreached(relay, token):
        raise error

    monkeypatch.setattr(doctor, "runs", unreached)
    report = doctor.check(key)
    assert report.code == doctor.UNREACHED != doctor.REFUSED
    assert "pair" not in report.failed["action"].replace("no new pairing", "")


def test_on_linux_a_computer_whose_serving_is_no_service_is_told_to_turn_it_on(
    computer, monkeypatch
):
    key = computer
    monkeypatch.setattr(service, "status", lambda: {"on": False, "active": False})
    report = doctor.check(key, service=True)
    assert report.code == doctor.SERVICE_OFF and "service on" in report.failed["action"]
    # On but not running, as after a refused key it does not restart on: nothing serves.
    monkeypatch.setattr(service, "status", lambda: {"on": True, "active": False})
    report = doctor.check(key, service=True)
    assert report.code == doctor.SERVICE_OFF and "not running" in report.failed["reason"]
    monkeypatch.setattr(service, "status", lambda: {"on": True, "active": True})
    assert doctor.check(key, service=True).code == 0


def test_the_unit_runs_this_durins_host_and_does_not_restart_on_a_refused_key(
    monkeypatch,
):
    """A durin laid among the releases serves through their launcher, which serves a version on
    trial once; any other durin runs its own host."""
    monkeypatch.setattr(service, "MAC", False)
    monkeypatch.setattr(service.release, "laid", lambda: False)
    text = service.unit(service.program())
    assert f"ExecStart={sys.executable} -m durin.computer.host $DURIN_ARGUMENTS" in text
    assert f"RestartPreventExitStatus={host.UNPAIRED}\n" in text
    assert "Restart=on-failure" in text and "WantedBy=default.target" in text
    monkeypatch.setattr(service.release, "laid", lambda: True)
    launcher = service.release.ROOT / service.release.LAUNCHER
    assert f"ExecStart={launcher} $DURIN_ARGUMENTS" in service.unit(service.program())
    said = service.arguments(Path("/runs"), Path("/cache"), Path("/key"))
    assert said == ["/runs", "--token-file", "/key", "--cache", "/cache"]


def test_an_update_writes_the_unit_an_older_durin_wrote_as_it_is_now(tmp_path, monkeypatch):
    """A computer takes what its unit says from its next update, with no setup run again, and its
    unit is left alone once it is as this durin writes it."""
    monkeypatch.setattr(service, "MAC", False)
    monkeypatch.setattr(service, "UNITS", tmp_path)
    monkeypatch.setattr(service.release, "laid", lambda: True)
    monkeypatch.setattr(host, "main", lambda argv: None)
    asked = []
    monkeypatch.setattr(service, "_systemctl", lambda *words, check=True: asked.append(words))
    now = service.unit(service.program())
    (tmp_path / service.UNIT).write_text(now.replace("OOMPolicy=continue\n", ""))
    service.serve([])
    service.serve([])
    assert (tmp_path / service.UNIT).read_text() == now
    assert asked == [
        ("daemon-reload",),
        (
            *("set-property", "--runtime", service.UNIT),
            *(f"MemoryMax={service.MEMORY}", f"TasksMax={service.TASKS}"),
        ),
    ]
    # Each limit a running service is held to is one its unit starts with.
    assert all(f"\n{limit}\n" in now for limit in asked[1][3:])


@pytest.mark.parametrize(
    ("ended", "agent_ended"), [(0, 0), (1, 1), (host.UNPAIRED, 0), (host.OUTDATED, host.OUTDATED)]
)
def test_a_macs_agent_ends_in_error_only_where_its_host_did_not_ask_its_person(
    monkeypatch, ended, agent_ended
):
    """launchd starts a Mac's agent again after any end in error and cannot be told which: so it
    serves through ``durin service serve``, which ends with 0 where the host ended asking its
    person to pair again (a refused key), and otherwise as the host ended: an outdated durin, which
    a floor ended with its updates off, is started again, to read the floor again.
    Its program is the package's ``durin``, the name macOS lists it by in Login Items."""
    monkeypatch.setattr(service, "MAC", True)
    monkeypatch.setattr(service.release, "laid", lambda: False)
    monkeypatch.setattr(service, "launcher", lambda: Path("/durin/bin/durin"))
    said = service.agent(["ROOT"], service.program())
    assert said["ProgramArguments"] == ["/durin/bin/durin", "service", "serve", "ROOT"]
    assert said["KeepAlive"] == {"SuccessfulExit": False} and said["RunAtLoad"] is True
    monkeypatch.undo()
    assert service.launcher("/durin/python/bin/python3") == Path("/durin/bin/durin")

    def host_main(argv):
        assert argv == ["ROOT"]
        sys.exit(ended)

    monkeypatch.setattr(host, "main", host_main)
    with pytest.raises(SystemExit) as end:
        service.main(["serve", "ROOT"])
    assert (end.value.code or 0) == agent_ended


def test_a_macs_service_turned_on_while_it_runs_is_loaded_once_launchd_let_it_go(
    monkeypatch, tmp_path
):
    """`launchctl bootout` returns before launchd lets a running service go, and a `bootstrap`
    before then ends 5: so turning the service on again, as setup run again does, waits for it to
    go, and is not refused every other time."""
    durin = tmp_path / "durin"
    durin.touch()
    monkeypatch.setattr(service, "MAC", True)
    monkeypatch.setattr(service, "program", lambda: [str(durin)])
    monkeypatch.setattr(service, "AGENT", tmp_path / "agent.plist")
    monkeypatch.setattr(service, "LOG", tmp_path / "durin.log")
    monkeypatch.setattr(service.time, "sleep", lambda seconds: None)
    held = {"loaded": True, "going": 0}

    def launchctl(verb, *words):
        if verb == "bootout":
            held["going"] = 3
        elif verb == "print":
            held["going"] -= 1
            held["loaded"] = held["going"] > 0
            return 0 if held["loaded"] else 113
        elif verb == "bootstrap":
            if held["loaded"]:
                return 5
            held["loaded"] = True
        return 0

    monkeypatch.setattr(service, "_launchctl", launchctl)
    service.on(["ROOT"])
    service.on(["ROOT"])
    assert held["loaded"] and (tmp_path / "agent.plist").is_file()


def test_durin_gives_each_of_its_modules_verbs_its_own_words(monkeypatch):
    """`durin service …`, `durin doctor …` and `durin pair …` are each its module's,
    as a Mac's agent runs `durin service serve`."""
    called = []
    for name in ("service", "doctor", "pair"):
        monkeypatch.setitem(cli.VERBS, name, lambda argv, name=name: called.append((name, argv)))
    cli.main(["service", "serve", "ROOT"])
    cli.main(["doctor", "--json"])
    cli.main(["pair", "--name", "ada"])
    assert called == [
        ("service", ["serve", "ROOT"]),
        ("doctor", ["--json"]),
        ("pair", ["--name", "ada"]),
    ]


@pytest.mark.parametrize(
    ("keyed", "failing", "code", "reads"),
    [
        (True, doctor.SERVICE_OFF, 0, 2),
        (False, doctor.SERVICE_OFF, 0, 2),
        (True, doctor.UNRUNNABLE, doctor.UNRUNNABLE, 1),
    ],
)
def test_setup_pairs_a_computer_with_no_key_serves_and_waits_only_for_what_passes_by_itself(
    computer, monkeypatch, tmp_path, keyed, failing, code, reads
):
    """`durin setup` pairs the computer only where it keeps no key, adds the harness whose chat
    runs it (`cli._added`), turns its service on from its folders, and reads the doctor again while
    it fails on what passes by itself (a service starting, a relay out of reach), exiting with its
    code; a check that asks the person, no harness that works, ends it at once."""
    key = computer
    if not keyed:
        key.unlink()
    monkeypatch.setattr(cli.pair, "KEY", key)
    monkeypatch.setattr(cli, "POLL_SECONDS", 0.0)
    paired, served, read = [], [], []

    def pairing(name, page, path, lines=False):
        paired.append((name, page, path))
        return {"name": name, "email": "ada@example.com", "org": {"id": "o", "name": "Team"}}

    monkeypatch.setattr(cli.pair, "pair", pairing)
    monkeypatch.setattr(cli.service, "on", served.append)

    def check(found, service_):
        read.append(found)
        report = doctor.Report()
        if len(read) == 1 or failing != doctor.SERVICE_OFF:
            report.fail("check", failing, "what to do")
        return report

    monkeypatch.setattr(cli.doctor, "check", check)
    added = []
    monkeypatch.setattr(harnesses, "add", lambda word, fence: added.append(word))
    monkeypatch.delenv("ANTIGRAVITY_AGENT", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    folders = [tmp_path / name for name in ("runs", "cache")]
    monkeypatch.setattr(cli.service, "ROOT", folders[0])
    monkeypatch.setattr(cli.service, "CACHE", folders[1])
    with pytest.raises(SystemExit) as end:
        cli.main(["setup", "--name", "ada", "--wait", "60"])
    assert end.value.code == code
    assert paired == ([] if keyed else [("ada", "https://app.test", key)])
    assert added == ["claude"]
    assert served == [service.arguments(*folders, key)]
    assert read == [key] * reads and all(folder.is_dir() for folder in folders)


@pytest.fixture(autouse=True)
def programs(monkeypatch):
    here = {}
    monkeypatch.setattr(adapter, "where", here.get)
    return here


def test_setup_fetches_only_missing_harnesses_for_programs_here(programs, monkeypatch, capsys):
    """Outside a chat, setup fetches nothing on an empty computer. A refusal for one program
    leaves the next to be added, and only the refused one is tried again."""
    monkeypatch.setattr(harnesses, "chat", lambda environ: None)
    added = set()
    tried = []

    def add(word, *, fence):
        tried.append(word)
        if word == "claude":
            raise harnesses.Refused("it did not start")
        added.add(word)

    monkeypatch.setattr(harnesses, "add", add)
    monkeypatch.setattr(harnesses, "named_by", lambda word: word if word in added else None)
    cli._added(False)
    assert not tried
    programs.update(claude="/bin/claude", codex="/bin/codex")
    cli._added(False)
    assert tried == ["claude", "codex"]
    said = capsys.readouterr().out
    assert "claude is not added: it did not start" in said
    assert "adding codex" in said
    cli._added(False)
    assert tried == ["claude", "codex", "claude"]


@pytest.mark.parametrize("held", [False, True], ids=["not added", "added already"])
def test_setup_adds_the_harness_whose_chat_runs_it_whatever_else_is_installed(
    monkeypatch, held, capsys
):
    """A person setting up from Claude Code's chat with OpenCode installed, which speaks ACP itself
    and is added on its own (`harnesses.installed`), has Claude Code added too, so that their agents
    can work where they set up; one added already is not fetched again."""
    done = []

    def installed(fence):
        done.append("opencode")
        return {"other": "it did not start"}

    monkeypatch.setattr(harnesses, "installed", installed)
    monkeypatch.setattr(harnesses, "named_by", lambda word: held or None)
    monkeypatch.setattr(harnesses, "add", lambda word, fence: done.append(word))
    monkeypatch.delenv("ANTIGRAVITY_AGENT", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    cli._added(False)
    assert done == ["opencode"] + ([] if held else ["claude"])
    assert "other is not added: it did not start" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("keyed", "redeemed", "paired_by"),
    [
        ("missing", True, ["redeem"]),
        ("missing", False, ["redeem", "pair"]),
        ("refused", True, ["redeem"]),
        ("held", True, []),
        ("outdated", True, []),
        ("unreached", True, []),
    ],
)
def test_setup_pairs_by_its_code_or_approval_only_where_the_key_is_missing_or_refused(
    computer, monkeypatch, tmp_path, capsys, keyed, redeemed, paired_by
):
    """Setup asks once about a key it holds. Only a refusal of the key sets it aside, never
    a refusal of this version or a relay out of reach."""
    key = computer
    if keyed == "missing":
        key.unlink()
    monkeypatch.setattr(cli.pair, "KEY", key)
    asked = []

    def runs(relay, token):
        asked.append((relay, token))
        if keyed == "unreached":
            raise OSError()
        if keyed in ("refused", "outdated"):
            raise Unpaired(json.dumps({"error": keyed}))
        return {}

    monkeypatch.setattr(cli, "runs", runs)
    monkeypatch.setattr(harnesses, "chat", lambda environ: None)
    whose = {"name": "ada", "email": "ada@example.com", "org": {"id": "o", "name": "Team"}}
    used = []

    def redeem(code, name, page, path):
        used.append("redeem")
        assert (code, name, page, path) == (CODE_SHAPE, "ada", "https://app.test", key)
        return whose if redeemed else None

    def pairing(name, page, path, lines=False):
        used.append("pair")
        return whose

    monkeypatch.setattr(cli.pair, "redeem", redeem)
    monkeypatch.setattr(cli.pair, "pair", pairing)
    monkeypatch.setattr(cli.service, "on", lambda argv: None)
    monkeypatch.setattr(cli.doctor, "check", lambda key, service_: doctor.Report())
    monkeypatch.setattr(cli.service, "ROOT", tmp_path / "runs")
    monkeypatch.setattr(cli.service, "CACHE", tmp_path / "cache")
    monkeypatch.setattr("sys.stdin", None)
    with pytest.raises(SystemExit) as end:
        cli.main(["setup", "--name", "ada", "--code", CODE_SHAPE, "--wait", "0", "--json"])
    assert end.value.code == 0 and used == paired_by
    assert asked == ([] if keyed == "missing" else [("wss://relay.test", KEY)])
    if keyed != "missing":
        kept = key.with_suffix(".refused") if keyed == "refused" else key
        assert kept.read_text() == f"{KEY}\n"
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    steps = [line["step"] for line in lines if line.get("event") == "step"]
    assert steps[-2:] == ["service", "doctor"] and steps[0] == "pair"
    assert any(line.get("event") == "paired" for line in lines) == bool(paired_by)


def test_a_setup_that_fails_part_way_says_to_run_setup_again(
    computer, monkeypatch, tmp_path, capsys
):
    """A step that fails after the code is spent says so, and that `durin setup` run again goes
    on from there, not the website's line."""
    monkeypatch.setattr(cli.pair, "KEY", computer)
    monkeypatch.setattr(harnesses, "chat", lambda environ: None)
    monkeypatch.setattr(cli.service, "ROOT", tmp_path / "runs")
    monkeypatch.setattr(cli.service, "CACHE", tmp_path / "cache")

    def refused(argv):
        raise OSError("launchctl bootstrap ended 5")

    monkeypatch.setattr(cli.service, "on", refused)
    with pytest.raises(SystemExit) as end:
        cli.main(["setup", "--name", "ada"])
    assert "launchctl bootstrap ended 5" in end.value.code
    assert "`durin setup` run again goes on" in end.value.code


def test_update_by_hand_tries_the_release_the_computer_takes_or_says_how_else_to_update(
    computer, monkeypatch, tmp_path, capsys
):
    """`durin update`, as the words of an outdated durin name it: where the service serves
    through the releases' launcher and the relay names a release this computer takes, that one is
    laid, one set aside here no more, and left to the running host, which tries it once no lab is
    mid-turn; with `--now`, or where the service is not running, as an outdated host's is not, it is
    on trial at once, with how far the doctor got, and the service started again to try it, first
    saying how many labs it cuts; where none is taken, it says why and the website's one line that
    reinstalls the newest, keeping the key, for a durin too old for the relay; where it is no
    release laid here, the one line; `on` and `off` turn the host's own updates on and off."""
    key = computer
    root, runs = tmp_path / "share/durin", tmp_path / "runs"
    root.mkdir(parents=True)
    runs.mkdir()
    (runs / host.SERVING).write_text(
        json.dumps({"runs": [{"sessions": [{"state": "working"}, {"state": "resting"}]}]})
    )
    monkeypatch.setattr(cli.pair, "KEY", key)
    monkeypatch.setattr(cli.release, "ROOT", root)
    active = [True]
    monkeypatch.setattr(service, "status", lambda: {"on": True, "active": active[-1]})
    monkeypatch.setattr(service, "served", lambda: runs)
    laid, again = [], []
    monkeypatch.setattr(
        cli.update,
        "lay",
        lambda entry, root: (laid.append(entry), (root / "99.0.0").mkdir(exist_ok=True)),
    )
    monkeypatch.setattr(cli.service, "again", lambda: again.append(True))
    offered: list = [(None, "the relay names no release to this computer")]
    monkeypatch.setattr(cli.update, "offered", lambda url, token, root, again: offered[-1])
    launched = [False]
    monkeypatch.setattr(cli.service, "launched", lambda: launched[-1])

    def update(*words: str) -> int:
        with pytest.raises(SystemExit) as end:
            cli.main(["update", *words])
        return end.value.code

    # A durin that is no release laid here, as a checkout's, updates nothing.
    monkeypatch.setattr(cli.release, "laid", lambda: False)
    assert update() == 1 and "the one line" in capsys.readouterr().err
    monkeypatch.setattr(cli.release, "laid", lambda: True)
    launched.append(True)
    said = capsys.readouterr().err if update() == 1 else None
    assert said is not None and "the relay names no release to this computer" in said
    assert cli.site.reinstall("https://app.test") in said and "computer setup" not in said
    offered.append(({"version": "99.0.0"}, "durin 99.0.0"))
    (root / cli.release.ASIDE).mkdir()
    (root / cli.release.ASIDE / "99.0.0").touch()
    assert update() == 0 and "once no agent is mid-turn" in capsys.readouterr().out
    assert laid == [{"version": "99.0.0"}] and again == []
    assert cli.release.trial(root) is None and cli.update.waiting(root) == "99.0.0"
    assert update("--now") == 0 and "1 agent(s) mid-turn" in capsys.readouterr().out
    assert again == [True] and cli.release.trial(root) == ("99.0.0", len(doctor.CHECKS))
    (root / cli.release.TRYING).unlink()
    active.append(False)
    assert update() == 0 and "mid-turn here" not in capsys.readouterr().out
    assert again == [True, True] and cli.release.trial(root)[0] == "99.0.0"
    # A host the floor rose over that still serves holds its turns, as any running host does: the
    # website's document says nothing of whether it serves.
    (root / cli.release.TRYING).unlink()
    active.append(True)
    monkeypatch.setattr(
        site,
        "fetch",
        lambda origin, **_: site.Document("https://app.test", "wss://relay.test", "999.0.0"),
    )
    assert update() == 0 and "once no agent is mid-turn" in capsys.readouterr().out
    assert again == [True, True] and cli.release.trial(root) is None
    # A host the floor ended waits for its service to start it again, active and holding nothing,
    # and says so: the release is tried at once, and no turn is said cut.
    (runs / host.FLOORED).touch()
    assert host.floored(runs)
    assert update() == 0 and "mid-turn" not in capsys.readouterr().out
    assert again == [True, True, True] and cli.release.trial(root) == ("99.0.0", 0)
    # The relay out of reach: nothing is put on trial against a reading of it.
    monkeypatch.setattr(cli.doctor, "measured", lambda key: None)
    (root / cli.release.TRYING).unlink()
    assert update() == 1 and "could not read this computer" in capsys.readouterr().err
    assert cli.release.trial(root) is None
    assert update("off") == 0 and cli.update.off(key)
    assert update("on") == 0 and not cli.update.off(key)
