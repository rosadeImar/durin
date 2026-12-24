"""The limits of the plan each of a person's computer's setups runs on, as this computer reads them
(``read``) and as its labs meet them (``folded``), each one reading, which its host says to the
relay beside its setups (``durin.computer.setups.word``'s ``quota``) and keeps in its
``.serving.json``, so that a run deals its labs to rows whose plans can take them and our end can
see what several plans of one person's carry.

A reading (``reading``) is the setup's harness and name, its plan's kind where its program says
one (``plan``: ``plus``, ``pro``, a word and no more), whether its limit is reached
(``limit_reached``), each window its plan counts in (``windows``: its length in seconds, the
percent of it used, and when it resets, in seconds since 1970, each None where unsaid) and when it
was read (``at``). Nothing else of what a program answers is kept: no token, address, account's id
or name leaves the computer, whatever the answer holds, since a reading is built from those numbers
and that one word alone.

A harness whose own program says its plan's limits with no model call names it in its facts
(``durin.harness.harnesses.Facts.quota``, Codex's app server and its
``account/rateLimits/read``), and ``read`` asks it, by JSON-RPC on its stdin and stdout, a line a
message, on a folder of its own that shows its agents' copy of its login alone
(``harnesses.quota_program``): the program refreshes that login as it would for an agent, and
nothing of it passes through Durin, which reads no login's file. Every other harness says its
limit only as a lab's turn fails on it, in its program's words (``harnesses.limited``), which
``reset`` reads the reset of, whatever harness wrote them, and ``folded`` makes the same reading
of: reached, until then.
"""

from __future__ import annotations

import math
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from durin import __version__
from durin import _json as json
from durin.harness import harnesses, logins
from durin.session import isolation

# The longest a program that says its plan's limits is waited on, whole, and given to end once
# asked; the longest line of its it reads.
READ_SECONDS = 30.0
GRACE_SECONDS = 2.0
LINE = 1 << 20
# A plan's kind as a reading says it: one short word, else none.
_PLAN = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# When a limit resets, in a program's words: an instant, by a name a program gives it (Claude
# Code's ``"resetsAt": 1796623800``, a reading's ``back_at``), in seconds, milliseconds,
# microseconds or nanoseconds since 1970.
_INSTANT = re.compile(r"(?i)\b(?:resets?_?at|back_?at)\"?\s*[:=]\s*\"?(\d{9,19})\b")
# A time from now ("try again in 2 days 3 hours 5 minutes", "resets in 3h 20m", or as Go writes one,
# "reset after 3h20m0s").
_IN = re.compile(
    r"(?i)\b(?:try again|resets?|available again|back)\s+(?:in|after)\s+"
    r"((?:\d+(?:\.\d+)?\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z])"
    r"[\s,]*(?:and\s+)?)+)"
)
_UNIT = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*(d|h|m|s)")
_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
# A time of day, on a day it names or the next such time, in the zone it names or this computer's
# own ("resets 1:10am (America/Toronto)", "resets Dec 7 at 7pm (UTC)", "try again at 3:05 PM").
_UTC = ("UTC", "GMT")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_SPOKEN = re.compile(
    r"(?i)\b(?:resets|resets? at|try again at|available again at)\s+"
    r"(?:(?P<month>" + "|".join(_MONTHS) + r")[a-z]*\.? (?P<day>\d{1,2})(?:st|nd|rd|th)?,? "
    r"(?:at )?)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<half>[ap]\.?m\b\.?)?"
    r"(?:\s*\((?P<zone>[A-Za-z_]+(?:/[\w+-]+)*)\)|\s*(?P<utc>UTC|GMT)\b)?"
)


def reset(words: str, now: float) -> float | None:
    """When the limit a failed turn's ``words`` name lets its agent go on, in seconds since 1970,
    whatever harness wrote them: the instant they name, else the time from now they name, else the
    time of day they name, in the zone they name or this computer's, the next one after ``now``
    where they name no day. None where they name none after ``now``."""
    if (instant := _INSTANT.search(words)) is not None:
        at = _since(int(instant.group(1)))
        return at if at > now else None
    if (within := _IN.search(words)) is not None:
        span = sum(
            float(number) * _SECONDS[unit.lower()] for number, unit in _UNIT.findall(within[1])
        )
        return now + span if span > 0 else None
    for spoken in _SPOKEN.finditer(words):
        if spoken["minute"] is None and spoken["half"] is None:
            continue
        return _spoken(spoken, now)
    return None


def _since(number: int) -> float:
    """An instant a program names, in seconds since 1970, however finely it counts."""
    if number >= 10**17:
        return number / 1e9
    if number >= 10**14:
        return number / 1e6
    if number >= 10**11:
        return number / 1e3
    return float(number)


def _spoken(spoken: re.Match[str], now: float) -> float | None:
    """The time of day ``spoken`` names after ``now``, in its zone or this computer's."""
    named = spoken["zone"] or spoken["utc"]
    try:
        zone = None if named is None else UTC if named.upper() in _UTC else ZoneInfo(named)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        if "/" in named:
            return None
        zone = None  # a word beside the time that names no zone, "(local)" say
    hour, minute = int(spoken["hour"]), int(spoken["minute"] or 0)
    if spoken["half"]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if spoken["half"].lower().startswith("p") else 0)
    if hour > 23 or minute > 59:
        return None
    today = datetime.fromtimestamp(now, zone).astimezone(zone)
    if spoken["month"] is None:
        at = today.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if at.timestamp() <= now:
            at = (at + timedelta(days=1)).replace(hour=hour, minute=minute)
        return at.timestamp()
    month = _MONTHS.index(spoken["month"][:3].lower()) + 1
    # A day in a month before this one is next year's: a reset is never past.
    year = today.year + (1 if month < today.month else 0)
    try:
        at = today.replace(year=year, month=month, day=int(spoken["day"]), hour=hour, minute=minute)
    except ValueError:
        return None
    at = at.replace(second=0, microsecond=0)
    return at.timestamp() if at.timestamp() > now else None


def reading(harness: str, setup: str, answer: Mapping[str, Any], at: float) -> dict[str, Any]:
    """The reading of the plan of ``setup``, a row of ``harness``, that a program's ``answer``
    says, read ``at``: of its limits (its ``rateLimits``, else the answer itself), each window
    (``primary`` and ``secondary``, or a list of ``windows``), its kind (``planType``, one short
    word) and whether its limit is reached (a window used whole, or its own word for that); its
    numbers and that word alone, nothing else of what it answered."""
    limits = answer.get("rateLimits")
    if not isinstance(limits, Mapping):
        limits = answer
    given = limits.get("windows")
    listed = (
        list(given) if isinstance(given, list) else [limits.get("primary"), limits.get("secondary")]
    )
    windows = [window for each in listed if (window := _window(each)) is not None]
    plan = limits.get("planType", answer.get("planType"))
    plan = plan.lower() if isinstance(plan, str) else None
    said = limits.get("limitReached", limits.get("rateLimitReachedType"))
    reached = any(window["used"] is not None and window["used"] >= 100 for window in windows)
    return {
        "harness": harness,
        "setup": setup,
        "plan": plan if plan is not None and _PLAN.fullmatch(plan) else None,
        "limit_reached": bool(reached or (said is not None and said is not False)),
        "windows": windows,
        "at": int(at),
    }


def _window(given: Any) -> dict[str, Any] | None:
    """One window of a plan's limits, as a program says it (``usedPercent``,
    ``windowDurationMins``, ``resetsAt``) or as a reading does; None where it says none of them."""
    if not isinstance(given, Mapping):
        return None
    used = _number(given.get("usedPercent", given.get("used")))
    minutes = _number(given.get("windowDurationMins"))
    seconds = minutes * 60 if minutes is not None else _number(given.get("seconds"))
    resets = _number(given.get("resetsAt", given.get("resets")))
    if used is None and seconds is None and resets is None:
        return None
    return {
        "seconds": None if seconds is None else int(seconds),
        "used": None if used is None else round(min(max(used, 0.0), 1000.0), 2),
        "resets": None if resets is None else int(_since(int(resets))),
    }


def _number(value: Any) -> float | None:
    """``value`` where it is a finite number that is no truth value, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def folded(harness: str, setup: str, until: float | None, at: float) -> dict[str, Any]:
    """The reading of the plan of ``setup``, a row of ``harness``, whose limit a lab's turn met
    ``at``, as any harness says it: reached, its one window resetting ``until`` where its words
    said when."""
    return {
        "harness": harness,
        "setup": setup,
        "plan": None,
        "limit_reached": True,
        "windows": [
            {"seconds": None, "used": 100.0, "resets": None if until is None else int(until)}
        ],
        "at": int(at),
    }


def until(said: Mapping[str, Any]) -> float | None:
    """When the limit a reading says is reached lets its plan go on: the latest reset of a window
    it used whole, else of any it says; None where its limit is not reached or it names none."""
    if not said.get("limit_reached"):
        return None
    windows = said.get("windows") or ()
    whole = [each for each in windows if (each.get("used") or 0) >= 100]
    resets = [each["resets"] for each in (whole or windows) if each.get("resets") is not None]
    return float(max(resets)) if resets else None


def read(
    harness: harnesses.Harness,
    account: logins.Account | None,
    setup: str,
    seconds: float = READ_SECONDS,
) -> dict[str, Any] | None:
    """The reading of the plan ``harness`` runs on here, on its person's own login or its
    ``account``, for its row ``setup``, as its own program says it (``harnesses.quota_program``),
    asked in a folder of its own that is gone once it has answered or ``seconds`` have passed; None
    where its facts name no such program, it is not on this computer, or it did not answer."""
    with harnesses.temporary("durin-quota-") as folder:
        program = harnesses.quota_program(harness, account, Path(folder))
        if program is None:
            return None
        command, environment, method = program
        answer = asked(command, environment, method, Path(folder), seconds)
    if answer is None:
        return None
    return reading(harness.program.command, setup, answer, time.time())


def asked(
    command: Sequence[str],
    environment: Mapping[str, str],
    method: str,
    folder: Path,
    seconds: float = READ_SECONDS,
) -> Mapping[str, Any] | None:
    """What the program ``command`` starts answers ``method``, asked with no parameters by JSON-RPC
    on its stdin and stdout, a line a message, once it is initialized (``initialize``, then
    ``initialized``), in ``folder`` with ``environment``; None where it does not start, refuses,
    or has not answered within ``seconds``, after which it is killed. However it went, it and all
    it started are gone once this returns."""
    try:
        process = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=folder,
            env=dict(environment),
            start_new_session=True,
        )
    except OSError:
        return None
    late = threading.Timer(seconds, _killed, (process,))
    late.start()
    try:
        client = {"name": "durin", "title": "Durin", "version": __version__}
        _sent(process, {"method": "initialize", "id": 0, "params": {"clientInfo": client}})
        if _answer(process, 0) is None:
            return None
        _sent(process, {"method": "initialized"})
        _sent(process, {"method": method, "id": 1})
        return _answer(process, 1)
    except (OSError, ValueError):
        return None
    finally:
        late.cancel()
        _ended(process)


def _sent(process: subprocess.Popen[bytes], message: Mapping[str, Any]) -> None:
    assert process.stdin is not None
    process.stdin.write(json.dumps(message).encode() + b"\n")
    process.stdin.flush()


def _answer(process: subprocess.Popen[bytes], identity: int) -> Mapping[str, Any] | None:
    """The result of the request ``identity``, past every other line; None where it refuses it or
    ends first."""
    assert process.stdout is not None
    while line := process.stdout.readline(LINE):
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, Mapping) or message.get("id") != identity:
            continue
        if "method" in message:
            continue
        result = message.get("result")
        return result if isinstance(result, Mapping) else None
    return None


def _killed(process: subprocess.Popen[bytes]) -> None:
    """``process``'s session killed, as one that has not answered in time is."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _ended(process: subprocess.Popen[bytes]) -> None:
    """``process`` ended as a client that has gone ends it, its stdin closed, then stopped, and all
    it started gone (``isolation.end_group``)."""
    try:
        if process.stdin is not None:
            process.stdin.close()
    except OSError:
        pass
    try:
        process.wait(timeout=GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    isolation.end_group(process.pid, GRACE_SECONDS)


__all__ = ["READ_SECONDS", "asked", "folded", "read", "reading", "reset", "until"]
