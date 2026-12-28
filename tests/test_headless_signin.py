"""A harness signed in with no person at its computer's screen (``harnesses.sign_in_headless``,
``durin harness sign-in WORD WAY --headless``), whose promises a person signing in from afar relies
on: a link the harness opens is said and opened nowhere; what it prints is said a line at a time,
cleaned of its terminal and masked, a line it leaves waiting said as a prompt, and a device's code
it prints, or says as it asks its person to open a link, said beside the link it is entered at; a
way of its terminal's runs the harness's own
command alone, with no terminal, given the lines its person pastes; a harness, way or account it
does not have is refused with why; a sign-in that is cancelled, or not done in time, stops its
harness and leaves no login folder of Durin's; and the command says each event as one JSON line. A
scripted program stands for every harness: no network, no browser."""

from __future__ import annotations

import dataclasses
import io
import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from durin.computer import cli
from durin.harness import harnesses

# A harness of a person's own that signs in by a way of ACP's (`web`), which opens a link and
# prints where a device's code is entered, and by a way of its terminal's (`device`), its own
# command with the arguments the way names, which prints a link and a code and asks for what its
# person pastes. With `FAKE_ASKS`, it offers them as Codex's adapter does: `web` only where a
# browser can return to it, and a third, `web-device-code`, only where its client can show its
# person a link: it asks its client that, and signs in once its client says they have it. Each start
# writes its process's id and its arguments, a line each.
SIGNING = r"""
import json, os, subprocess, sys, time
from pathlib import Path

with open(os.environ["FAKE_STARTS"], "a") as starts:
    starts.write(json.dumps([os.getpid(), sys.argv[1:]]) + "\n")
home = Path(os.environ["HOME"])


def signed():
    (home / ".fake").mkdir(parents=True, exist_ok=True)
    (home / ".fake/auth.json").write_text(str(home))


def said(message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


if sys.argv[1:2] == ["login"]:
    print("Visit https://fake.example/login/device", flush=True)
    print("and enter the code ABCD-EFGH there", file=sys.stderr, flush=True)
    if os.environ.get("FAKE_HANG"):
        time.sleep(600)
    sys.stdout.write("Paste the code you were given: ")
    sys.stdout.flush()
    pasted = sys.stdin.readline().strip()
    if pasted == "123456":
        signed()
        print("Signed in.", flush=True)
        sys.exit(0)
    print(f"that is not the code: {pasted}", flush=True)
    sys.exit(3)

for line in sys.stdin:
    message = json.loads(line)
    if "method" not in message:
        continue
    if message["method"] == "initialize":
        result = {
            "protocolVersion": 1,
            "agentCapabilities": {"loadSession": True},
            "authMethods": [
                {"id": "web", "name": "Browser"},
                {"id": "device", "name": "Device code", "type": "terminal",
                 "args": ["login", "--device"]},
            ],
        }
        shows = message["params"]["clientCapabilities"].get("elicitation") or {}
        if "FAKE_ASKS" in os.environ and "url" in shows:
            result["authMethods"].append({"id": "web-device-code", "name": "Browser (code)"})
        if "FAKE_ASKS" in os.environ and os.environ.get("NO_BROWSER"):
            del result["authMethods"][0]
    elif message["method"] == "session/new":
        said({"id": message["id"], "error": {"code": -32000, "message": "sign in first"}})
        continue
    elif message["method"] == "authenticate" and message["params"]["methodId"] != "web":
        asks = json.loads(os.environ["FAKE_ASKS"])
        said({"id": "ask", "method": "elicitation/create", "params": asks})
        answer = json.loads(sys.stdin.readline())
        if answer != {"jsonrpc": "2.0", "id": "ask", "result": {"action": "accept"}}:
            error = {"code": -32000, "message": "its person was not asked"}
            said({"id": message["id"], "error": error})
            continue
        signed()
        result = {}
    elif message["method"] == "authenticate":
        subprocess.run(["xdg-open", "https://fake.example/oauth?state=abc"], check=True)
        print("\x1b[1mOr go to https://fake.example/activate and enter WDJB-MJHT\x1b[0m",
              file=sys.stderr, flush=True)
        print("its key: " + os.environ.get("FAKE_PRINTS", ""), file=sys.stderr, flush=True)
        if os.environ.get("FAKE_HANG"):
            time.sleep(600)
        if os.environ.get("FAKE_REFUSE"):
            error = {"code": -32000, "message": "the browser said no"}
            said({"id": message["id"], "error": error})
            continue
        signed()
        result = {}
    else:
        result = {}
    said({"id": message["id"], "result": result})
"""
# What says whether this computer has a browser a harness can return from.
BROWSERS = ("BROWSER", "DISPLAY", "WAYLAND_DISPLAY", "NO_BROWSER")
# What a harness asks its client to show its person as they sign in, as ACP has it.
ASKS = {
    "mode": "url",
    "elicitationId": "one",
    "url": "https://fake.example/device",
    "message": "Sign in and enter this code: ABCD-1234",
}


def _bare(harness: harnesses.Harness, **given) -> None:
    """No fence: what a harness is added as, not where its agents run."""


@pytest.fixture
def signing(tmp_path, monkeypatch) -> Path:
    """The harness ``fake`` added, started as the scripted program above, in a person's home that
    holds a login of their own; the file each of its starts writes a line to."""
    home = tmp_path / "person"
    (home / ".fake").mkdir(parents=True)
    (home / ".fake/auth.json").write_text("theirs")
    monkeypatch.setenv("HOME", str(home))
    starts = tmp_path / "starts"
    monkeypatch.setenv("FAKE_STARTS", str(starts))
    for name in ("FAKE_ASKS", "FAKE_HANG", "FAKE_REFUSE", "FAKE_PRINTS", *BROWSERS):
        monkeypatch.delenv(name, raising=False)
    program = tmp_path / "signing.py"
    program.write_text(SIGNING)
    said = harnesses.Checked(None, name="fake")
    monkeypatch.setattr(harnesses, "check", lambda harness, fence=None, account=None: said)
    harnesses.add("fake", (sys.executable,), yes=True, fence=_bare)
    fake = dataclasses.replace(harnesses.named_by("fake"), start=(sys.executable, str(program)))
    monkeypatch.setattr(harnesses, "named_by", lambda word: fake if word == "fake" else None)
    return starts


def _signed(word: str, way: str, name: str | None = None, **given) -> list[dict]:
    """Each event a headless sign-in says."""
    events: list[dict] = []
    harnesses.sign_in_headless(word, way, name, emit=events.append, **given)
    return events


def _pasting(*lines: str) -> tuple[list[dict], dict]:
    """What a person pastes, each line once the harness has asked (a ``prompt``), as a person
    pastes only once they read what it asks: the events said, and what to sign in with."""
    events: list[dict] = []
    asked = threading.Event()
    given = iter(lines)

    def said(event: dict) -> None:
        events.append(event)
        if event["event"] == "prompt":
            asked.set()

    def pasted() -> str | None:
        asked.wait(30)
        asked.clear()
        return next(given, None)

    return events, {"emit": said, "read_input": pasted}


def _kinds(events: list[dict]) -> list[str]:
    return [event["event"] for event in events]


def _own() -> Path:
    return harnesses.FOLDERS.expanduser() / "fake" / harnesses.DEFAULT


def test_a_way_of_acp_says_the_link_it_opens_and_its_device_code_and_opens_no_browser(signing):
    """Asked to sign in by a way of ACP's, the harness opens a link, which a program first on its
    PATH and its BROWSER say instead of opening; what it prints comes a line at a time, its
    terminal's escapes out, and the device's code it prints comes beside the link it is entered
    at. Signed in, it wrote its login in Durin's own folder for it, its home, never its person's."""
    events = _signed("fake", "web")
    assert {"event": "open_url", "url": "https://fake.example/oauth?state=abc"} in events
    assert {
        "event": "output",
        "text": "Or go to https://fake.example/activate and enter WDJB-MJHT",
    } in events
    assert {
        "event": "device_code",
        "url": "https://fake.example/activate",
        "code": "WDJB-MJHT",
    } in events
    assert events[-1] == {"event": "signed_in"}
    assert (_own() / ".fake/auth.json").read_text() == str(_own())
    assert (Path.home() / ".fake/auth.json").read_text() == "theirs"


@pytest.mark.parametrize(
    ("message", "event"),
    [
        (ASKS["message"], {"event": "device_code", "url": ASKS["url"], "code": "ABCD-1234"}),
        ("Sign in on this page", {"event": "open_url", "url": ASKS["url"]}),
    ],
)
def test_a_link_a_harness_asks_its_person_to_open_is_said_with_its_code(
    signing, monkeypatch, message, event
):
    """Told that its client can show its person a link, a harness offers a way that needs no browser
    here: the link it asks them to open is said, with the code entered there as it wrote it where it
    says one, and accepted, so that it signs in."""
    monkeypatch.setenv("FAKE_ASKS", json.dumps({**ASKS, "message": message}))
    assert _signed("fake", "web-device-code") == [event, {"event": "signed_in"}]


def test_a_way_that_needs_a_browser_here_is_signed_in_by_its_device_code(signing, monkeypatch):
    """A page that listed it before, or a person who types it, signs in all the same."""
    monkeypatch.setenv("FAKE_ASKS", json.dumps(ASKS))
    coded = {"event": "device_code", "url": ASKS["url"], "code": "ABCD-1234"}
    assert _signed("fake", "web") == [coded, {"event": "signed_in"}]


@pytest.mark.parametrize(
    ("platform", "variables", "kernel", "browser"),
    [
        ("linux", {}, "Linux version 6.12.115-cloud-amd64", False),
        ("linux", {"DISPLAY": ":0"}, "Linux version 6.12.115-amd64", True),
        ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, "Linux version 6.12.115-amd64", True),
        ("linux", {"BROWSER": "/opt/remote/browser"}, "Linux version 6.12.115-amd64", True),
        ("linux", {}, "Linux version 6.6.87.2-microsoft-standard-WSL2", True),
        ("darwin", {}, None, True),
    ],
)
def test_a_person_is_offered_a_way_by_a_browser_only_where_one_can_return_to_it(
    signing, monkeypatch, tmp_path, platform, variables, kernel, browser
):
    """At their terminal, by the check that lists its ways and by the sign-in itself: not on a Linux
    computer with no display, unless its person names a browser or Windows' opens its links."""
    monkeypatch.setattr(harnesses, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(harnesses, "KERNEL", tmp_path / "version")
    if kernel is not None:
        (tmp_path / "version").write_text(kernel)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("FAKE_ASKS", json.dumps(ASKS))
    fake = harnesses.named_by("fake")
    ways = [*(["web"] if browser else []), "device", "web-device-code"]
    assert [way for way, _ in harnesses._started(fake).sign_in] == ways
    with pytest.raises(harnesses.Refused, match=f"^fake signs in by {', '.join(ways)}$"):
        harnesses.sign_in("fake", "magic")


@pytest.mark.parametrize(
    "asks",
    [
        {**ASKS, "url": "file:///etc/passwd"},
        {"mode": "form", "message": "Your name?", "requestedSchema": {"type": "object"}},
    ],
)
def test_what_a_harness_asks_its_person_that_is_no_web_link_is_said_nowhere(
    signing, monkeypatch, asks
):
    monkeypatch.setenv("FAKE_ASKS", json.dumps(asks))
    why = "fake is not signed in: its person was not asked"
    assert _signed("fake", "web-device-code") == [{"event": "error", "why": why}]


def test_a_person_at_their_terminal_is_shown_the_link_and_code_a_harness_asks_them_to_open(
    signing, monkeypatch, capfd
):
    """``--sign-in`` on a server with no browser: the harness's own words and its link, as is."""
    monkeypatch.setenv("FAKE_ASKS", json.dumps(ASKS))
    harnesses.sign_in("fake", "web-device-code")
    assert capfd.readouterr().out == f"{ASKS['message']} {ASKS['url']}\n"
    assert (_own() / ".fake/auth.json").read_text() == str(_own())


def test_a_terminal_way_runs_its_own_command_alone_and_is_given_what_its_person_pastes(signing):
    """A way of its terminal's runs the harness's own command with the arguments that way names and
    nothing else: no shell and no terminal. What it prints on stdout and stderr comes a line at a
    time, the code it prints beside its link, a line it leaves waiting as a prompt, and the line its
    person pastes goes to its stdin."""
    events, given = _pasting("123456\n")
    harnesses.sign_in_headless("fake", "device", **given)
    assert {"event": "output", "text": "Visit https://fake.example/login/device"} in events
    assert {
        "event": "device_code",
        "url": "https://fake.example/login/device",
        "code": "ABCD-EFGH",
    } in events
    assert {"event": "prompt", "text": "Paste the code you were given:"} in events
    assert events[-1] == {"event": "signed_in"}
    started = [json.loads(line)[1] for line in signing.read_text().splitlines()]
    assert started == [[], ["login", "--device"]]
    assert (_own() / ".fake/auth.json").read_text() == str(_own())


def test_a_refusal_or_a_failed_way_says_why_and_leaves_no_folder_of_durins(signing, monkeypatch):
    """A harness that refuses its way, or a terminal's way that ends failing, as on a wrong code,
    says why in its own words; the folder Durin made for its login is gone again, and its person's
    login is as it was."""
    events, given = _pasting("999999")
    harnesses.sign_in_headless("fake", "device", **given)
    assert events[-1] == {
        "event": "error",
        "why": "fake is not signed in: it ended with 3: that is not the code: 999999",
    }
    assert not _own().exists()
    monkeypatch.setenv("FAKE_REFUSE", "1")
    events = _signed("fake", "web")
    assert events[-1] == {"event": "error", "why": "fake is not signed in: the browser said no"}
    assert not _own().exists()
    assert (Path.home() / ".fake/auth.json").read_text() == "theirs"


def test_a_harness_way_or_account_it_does_not_have_is_refused_saying_what_it_has(signing):
    """A harness not added here, a way it does not offer and an account it does not hold are each
    refused with why, nothing started for the first and last, and no folder of Durin's left."""
    assert _signed("hermes", "web") == [
        {"event": "error", "why": "no harness hermes is added here: add it first"}
    ]
    assert _signed("fake", "magic") == [{"event": "error", "why": "fake signs in by web, device"}]
    assert _signed("fake", "web", "work") == [
        {"event": "error", "why": "fake holds no account work here"}
    ]
    assert len(signing.read_text().splitlines()) == 1
    assert not _own().exists()


def test_adding_a_login_publishes_only_a_success_and_never_overwrites_a_retained_login(signing):
    harness = harnesses.named_by("fake")
    work = _own().with_name("work")
    for name in (None, "default", "../bad"):
        assert _kinds(_signed("fake", "web", name, adding=True)) == ["error"]
    assert not signing.exists()
    assert _kinds(_signed("fake", "unknown", "work", adding=True)) == ["error"]
    assert not work.exists() and not harnesses.accounts(harness)
    assert _signed("fake", "web", "work", adding=True)[-1] == {"event": "signed_in"}
    assert harnesses.account(harness, "work").folder == work
    assert (work / ".fake/auth.json").read_text() == str(work)
    assert not _own().exists()
    (work / ".fake/auth.json").write_text("keep")
    assert _kinds(_signed("fake", "web", "work", adding=True)) == ["error"]
    harnesses.remove_account("fake", "work")
    assert _kinds(_signed("fake", "web", "work", adding=True)) == ["error"]
    assert (work / ".fake/auth.json").read_text() == "keep"


def test_a_concurrent_add_cannot_displace_an_account_or_erase_its_login(signing, monkeypatch):
    harness = harnesses.named_by("fake")
    existing = Path.home() / "other"

    def during(*args):
        assert not harnesses.accounts(harness)
        assert _kinds(_signed("fake", "web", "work", adding=True)) == ["error"]
        harnesses.add_account("fake", "work", existing)
        (existing / "auth").write_text("keep")

    monkeypatch.setattr(harnesses, "_headless", during)
    assert _kinds(_signed("fake", "web", "work", adding=True)) == ["error"]
    assert harnesses.account(harness, "work").folder == existing
    assert (existing / "auth").read_text() == "keep"
    assert not _own().with_name("work").exists()


@pytest.mark.parametrize("way", ["web", "device"])
def test_a_sign_in_cancelled_or_out_of_time_stops_its_harness(signing, monkeypatch, way):
    """A sign-in its person cancels, or that is not done within its time, stops its harness and all
    it started, says why, and leaves no folder of Durin's."""
    monkeypatch.setenv("FAKE_HANG", "1")
    cancel = threading.Event()

    def said(event: dict) -> None:
        events.append(event)
        if event["event"] == "device_code":
            cancel.set()

    events: list[dict] = []
    harnesses.sign_in_headless(
        "fake", way, "work", adding=True, emit=said, cancel=cancel, timeout=60
    )
    assert events[-1] == {"event": "error", "why": "its sign-in was cancelled"}
    assert not _own().with_name("work").exists()
    assert not harnesses.accounts(harnesses.named_by("fake"))
    events = _signed("fake", way, timeout=1.5)
    assert events[-1] == {"event": "error", "why": "it did not sign in within 1.5 seconds"}
    for line in signing.read_text().splitlines():
        with pytest.raises(ProcessLookupError):
            os.kill(json.loads(line)[0], 0)
    assert not _own().exists()


def test_what_a_sign_in_prints_is_masked_as_what_leaves_the_computer(signing, monkeypatch):
    """A token of a shape Durin knows that the harness prints as it signs in is masked to its
    length in what is said, as what leaves the computer is."""
    token = "sk-ant-api03-" + "Q" * 40
    monkeypatch.setenv("FAKE_PRINTS", token)
    events = _signed("fake", "web")
    printed = [event["text"] for event in events if event["event"] == "output"]
    assert f"its key: {'*' * len(token)}" in printed
    assert token not in json.dumps(events)


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("First copy your one-time code: 1F2E-3D4C", "1F2E-3D4C"),
        ("2. Enter this one-time code (expires in 15 minutes)  ABCD-EFGHI", "ABCD-EFGHI"),
        ("To sign in, enter the code FQK5FJBHK to authenticate.", "FQK5FJBHK"),
        ("Sign in to ChatGPT and enter this code: ABCD-1234", "ABCD-1234"),
        ("Open https://example.com/device?user_code=WXYZ-1234 now", None),
        ("Waiting for the browser to finish signing in...", None),
        ("Use your code wisely", None),
    ],
)
def test_a_devices_code_is_read_as_its_vendors_print_it(line, code):
    assert harnesses._code(line) == code


def test_the_command_says_each_event_as_a_json_line_and_gives_its_stdin_to_the_harness(
    signing, monkeypatch, capsys, sandbox
):
    """``durin harness sign-in WORD WAY --headless`` says each event as one JSON line on stdout,
    gives each line of its stdin to a terminal's way, and exits 0 once signed in, else 1."""
    monkeypatch.setattr(sys, "stdin", io.StringIO("123456\n"))
    with pytest.raises(SystemExit) as ended:
        cli.main(["harness", "sign-in", "fake", "device", "--headless"])
    assert ended.value.code == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[-1] == {"event": "signed_in"}
    assert {"event": "output", "text": "Visit https://fake.example/login/device"} in lines
    with pytest.raises(SystemExit) as ended:
        cli.main(["harness", "sign-in", "fake", "magic", "--headless"])
    assert ended.value.code == 1
    assert [json.loads(line) for line in capsys.readouterr().out.splitlines()] == [
        {"event": "error", "why": "fake signs in by web, device"}
    ]
    with pytest.raises(SystemExit) as ended:
        cli.main(["harness", "sign-in", "fake", "--headless"])
    assert ended.value.code == 1
    said = json.loads(capsys.readouterr().out)
    assert said["event"] == "error" and "sign-in WORD WAY" in said["why"]
