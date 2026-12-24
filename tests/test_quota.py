"""The limits of a setup's plan as a person's computer reads them (``durin.computer.quota``), whose
promises our end and its person rely on: a harness whose own program says them is asked by the
method its facts name, on its agents' copy of the login of the setup's account and nothing else of
its person's, and what it answers is kept as numbers and one short word alone, so that no token,
address or account's id leaves the computer, whatever it answered; a program that does not answer
in time is killed with all it started; and every other harness's limit, met in a failed turn's
words, is read for when it resets in any harness's words and folded into the same reading."""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from durin import _json as json
from durin.computer import quota
from durin.harness import harnesses, logins

# What a Codex app server answers `account/rateLimits/read` with, a secret in each field a reading
# has no place for.
SECRETS = ("ada@example.org", "acct-0f3e9b2c", "eyJ0b2tlbi1zZWNyZXQ", "work-token-7d1a")
ANSWER = {
    "rateLimits": {
        "limitId": "codex",
        "limitName": SECRETS[0],
        "primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1796623800},
        "secondary": {"usedPercent": 41.5, "windowDurationMins": 10080, "resetsAt": 1797000000},
        "credits": {"hasCredits": False, "unlimited": False, "balance": SECRETS[2]},
        "planType": "pro",
        "accountId": SECRETS[1],
        "email": SECRETS[0],
    },
    "account": {"email": SECRETS[0], "accessToken": SECRETS[2]},
}

# A Codex of a person's own: its app server, as JSON-RPC on its stdin and stdout, a line a message,
# which answers ``FAKE_ANSWER``, writes what it was started with and asked, in order, to
# ``FAKE_SEEN``, and, told ``FAKE_SILENT``, never answers.
APP_SERVER = """
import json, os, sys, time
from pathlib import Path

ANSWER = json.loads(os.environ["FAKE_ANSWER"])
seen = {"argv": sys.argv[1:], "pid": os.getpid(), "asked": []}
seen["leaked"] = "UNRELATED_SECRET" in os.environ
home = Path(os.environ["CODEX_HOME"])
seen["home"] = os.environ["HOME"]
seen["login"] = (home / "auth.json").read_text()
seen["login_at"] = str((home / "auth.json").resolve())
seen["entries"] = sorted(path.name for path in home.iterdir())
Path(os.environ["FAKE_SEEN"]).write_text(json.dumps(seen))
if os.environ.get("FAKE_SILENT"):
    time.sleep(600)
for line in sys.stdin:
    message = json.loads(line)
    seen["asked"].append({key: message[key] for key in ("method", "id") if key in message})
    Path(os.environ["FAKE_SEEN"]).write_text(json.dumps(seen))
    if message["method"] == "initialize":
        assert message["params"]["clientInfo"]["name"] == "durin"
        print(json.dumps({"id": message["id"], "result": {"userAgent": "codex/0.172"}}), flush=True)
    elif message["method"] == "account/rateLimits/read":
        print("not a message", flush=True)
        print(json.dumps({"method": "account/updated", "params": {"email": "x"}}), flush=True)
        print(json.dumps({"id": message["id"], "result": ANSWER}), flush=True)
"""


@pytest.fixture
def codex(tmp_path, monkeypatch):
    """A person's computer whose Codex is on the PATH its harness was added with, its person signed
    in, and an account of it, ``work``, signed in in a folder of its own."""
    person = tmp_path / "person"
    (person / ".codex").mkdir(parents=True)
    (person / ".codex/auth.json").write_text("theirs\n")
    (person / ".codex/config.toml").write_text("theirs\n")
    monkeypatch.setenv("HOME", str(person))
    programs = tmp_path / "bin"
    programs.mkdir()
    program = programs / "codex"
    program.write_text(f"#!{sys.executable}\n{APP_SERVER}")
    program.chmod(0o755)
    monkeypatch.setenv("UNRELATED_SECRET", "do-not-leak")
    work = logins.Account("work", person / "accounts/work")
    (work.folder / ".codex").mkdir(parents=True)
    (work.folder / ".codex/auth.json").write_text(SECRETS[3])
    added = harnesses.Harness(
        "codex",
        "@agentclientprotocol/codex-acp",
        "1",
        "codex-acp",
        ("/x",),
        str(programs),
        env={"FAKE_ANSWER": json.dumps(ANSWER), "FAKE_SEEN": str(tmp_path / "seen.json")},
    )
    return added, work, tmp_path / "seen.json"


def test_a_codex_plan_is_read_by_its_own_app_server_on_its_accounts_login_and_kept_as_numbers(
    codex,
):
    """Codex's own app server is asked ``initialize``, then told ``initialized``, then asked
    ``account/rateLimits/read``, on a folder of its own that links the account's login alone, in
    its account's folder, in a home that is not its person's; its answer, past what else it
    prints, is kept as each window's length, use and reset, its plan's kind, and whether its limit
    is reached, and nothing of the secrets beside them."""
    harness, work, seen = codex
    said = quota.read(harness, work, "codex/work")
    asked = json.loads(seen.read_text())
    assert asked["argv"] == ["app-server"]
    assert [each["method"] for each in asked["asked"]] == [
        "initialize",
        "initialized",
        "account/rateLimits/read",
    ]
    assert "id" not in asked["asked"][1]
    assert asked["login"] == SECRETS[3] and asked["entries"] == ["auth.json"]
    assert asked["login_at"] == str((work.folder / ".codex/auth.json").resolve())
    assert asked["home"] != os.environ["HOME"]
    assert asked["leaked"] is False
    assert said is not None and said.pop("at") == pytest.approx(time.time(), abs=60)
    assert said == {
        "harness": "codex",
        "setup": "codex/work",
        "plan": "pro",
        "limit_reached": True,
        "windows": [
            {"seconds": 18000, "used": 100.0, "resets": 1796623800},
            {"seconds": 604800, "used": 41.5, "resets": 1797000000},
        ],
    }
    assert not any(secret in json.dumps(said) for secret in SECRETS)
    # Its person's own login is read as its own setup.
    assert quota.read(harness, None, "codex")["setup"] == "codex"
    assert json.loads(seen.read_text())["login"] == "theirs\n"


def test_a_reading_keeps_no_word_but_a_short_plan_kind_and_no_number_that_is_none():
    """Whatever a program answers, a reading holds its windows' numbers and a plan's kind that is
    one short word; its own word for a reached limit counts, and a window that says no number is
    none."""
    answer = {
        "rateLimits": {
            "primary": {"usedPercent": True, "windowDurationMins": "300", "resetsAt": None},
            "secondary": {"usedPercent": 12, "resetsAt": 1796623800123},
            "planType": "Pro <b>ada@example.org</b>",
            "rateLimitReachedType": "workspace_credits",
        }
    }
    said = quota.reading("codex", "codex", answer, 1000.9)
    assert said == {
        "harness": "codex",
        "setup": "codex",
        "plan": None,
        "limit_reached": True,
        "windows": [{"seconds": None, "used": 12.0, "resets": 1796623800}],
        "at": 1000,
    }


def test_a_program_that_does_not_answer_in_time_is_killed_with_all_it_started(codex, monkeypatch):
    """A quota is read in bounded time: a program that never answers is killed once its seconds
    have passed, and is gone, with its folder, once the read returns."""
    harness, work, seen = codex
    silent = harnesses.Harness(
        harness.word,
        harness.name,
        harness.version,
        harness.id,
        harness.start,
        harness.path,
        env={**harness.env, "FAKE_SILENT": "1"},
    )
    began = time.monotonic()
    assert quota.read(silent, work, "codex/work", seconds=1.0) is None
    assert time.monotonic() - began < 15
    with pytest.raises(ProcessLookupError):
        os.kill(json.loads(seen.read_text())["pid"], 0)


def test_a_harness_whose_facts_name_no_such_program_has_no_reading(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    hermes = harnesses.Harness("hermes", "hermes-agent", "1", None, ("/h", "acp"), "/bin")
    assert quota.read(hermes, None, "hermes") is None
    # Codex's, where its program is not on this computer.
    codex = harnesses.Harness("codex", "@agentclientprotocol/codex-acp", "1", None, ("/x",), "/")
    monkeypatch.setattr(harnesses, "_path", lambda harness: str(tmp_path))
    assert quota.read(codex, None, "codex") is None


NOW = 1796600000.0


@pytest.mark.parametrize(
    ("words", "back"),
    [
        ('API Error: 429 {"errorKind": "rate_limit", "resetsAt": 1796623800}', 1796623800.0),
        ('{"resets_at": 1796623800000, "type": "usage_limit_reached"}', 1796623800.0),
        ("You've hit your usage limit. Try again in 2 days 3 hours 5 minutes.", NOW + 183_900),
        ("Usage limit reached; resets in 3h 20m", NOW + 12_000),
        ("Your quota will reset after 3h20m0s.", NOW + 12_000),
        ("Your quota will reset after 1m30.5s.", NOW + 90.5),
        ("Your quota will reset after 500ms.", None),
        # 23:33:20 UTC.
        ("resets 11:30pm (UTC)", 1796599800.0 + 86400),
        ("Your quota will reset at 23:45 UTC", 1796600700.0),
        ("resets 1am (Nowhere/Else)", None),
        ('{"resetsAt": 1796500000}', None),
        ("You've hit your usage limit.", None),
        ("It resets 3 windows when it can.", None),
    ],
)
def test_when_a_limit_resets_is_read_from_any_harness_words(words, back):
    assert quota.reset(words, NOW) == back


def test_a_reset_said_as_a_time_of_day_is_the_next_one_in_the_zone_it_names_or_this_computers():
    """Claude Code says a reset as a time of day in its person's zone, on a day it names or the next
    such time; another harness, as one of this computer's own zone."""
    toronto = ZoneInfo("America/Toronto")
    at = quota.reset("You've hit your session limit · resets 1:10am (America/Toronto)", NOW)
    there = datetime.fromtimestamp(at, toronto)
    assert (there.hour, there.minute) == (1, 10) and 0 < at - NOW <= 86400
    at = quota.reset("You've hit your weekly limit · resets Dec 7 at 7pm (America/Toronto)", NOW)
    there = datetime.fromtimestamp(at, toronto)
    assert (there.month, there.day, there.hour) == (12, 7, 19) and at > NOW
    at = quota.reset("You've hit your usage limit. Try again at 3:05 PM.", NOW)
    here = datetime.fromtimestamp(at)
    assert (here.hour, here.minute) == (15, 5) and 0 < at - NOW <= 86400
    # A word that names no zone leaves it this computer's.
    assert quota.reset("resets 3:05pm (local)", NOW) == at


def test_antigravitys_limit_is_known_by_its_words_and_no_other_failure_is():
    agy = harnesses.Harness("antigravity", "agy", "1", "antigravity-acp", ("/x",), "")
    for words in (
        "You have exhausted your capacity on this model. Your quota will reset after 3h20m0s.",
        "You have exhausted your quota for today.",
        "⚠ agent executor error: HTTP 429: RESOURCE_EXHAUSTED",
    ):
        assert harnesses.limited(agy, words), words
    for words in ("⚠ agent executor error: HTTP 503: UNAVAILABLE", "HTTP 429: slow down"):
        assert not harnesses.limited(agy, words), words


def test_a_limit_a_turn_met_is_the_same_reading_reached_until_it_resets():
    """A limit any harness's turn met is a reading as a program's is: reached, its one window
    resetting when its words said, which is when it lets its plan go on (``until``)."""
    said = quota.folded("mine", "mine/b", 2000.0, 1000.0)
    assert said == {
        "harness": "mine",
        "setup": "mine/b",
        "plan": None,
        "limit_reached": True,
        "windows": [{"seconds": None, "used": 100.0, "resets": 2000}],
        "at": 1000,
    }
    assert quota.until(said) == 2000.0
    assert quota.until(quota.folded("mine", "mine/b", None, 1000.0)) is None
    read = quota.reading("codex", "codex", ANSWER, 1000.0)
    assert quota.until(read) == 1796623800.0
    assert quota.until({**read, "limit_reached": False}) is None
