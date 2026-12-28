"""What a session has used and done so far, told in one small file of its folder (``TELEMETRY``), so
that our end reads it without the transcripts it is folded from: ``SessionTelemetry``, which its
host updates before each time what changed goes up (``durin.computer.host``), for an end that takes
the file (``durin.session.frames``). It counts tokens and says what an agent said its session cost;
it holds no price of a model's. The file, whole at each writing:

    schema      ``SCHEMA``
    first_at    when its program first and last said anything, in nanoseconds since 1970
    last_at
    how         the most exact of what counted its use, the first of ``HOW`` that saw any. Each
                counts the same responses, so no two are ever added:
                requests    each request's usage: ``models``
                agent_cost  what its agent says it cost, in US dollars: ``agent_cost_usd``
                turns       each turn's usage, summed over its requests: ``turns``
                unpriced    none of them
    models      by model, its requests' tokens and how many they are
    agent_cost_usd  a decimal as a string, or None where its agent said none
    turns       its turns' tokens and how many said theirs
    points      [time, its tokens so far], at each request; or, where none is told apart, at each
                turn's end and, as one runs, at most every ``CHECKPOINT``, by what its context held
    context     its ``window``, the most a request held of it (``high_water``) and how many
                ``compactions`` it had
    lanes       [from, to, kind], seconds since 1970, to the tenth: what it did as its turns ran,
                each second once and none between turns: ``work``, a ``work`` command; ``tool``, any
                other call; ``model``, the rest. The stretch still going is said once it is over
    error       what stopped a reading, after which its counts may be short, or None

``points`` and ``lanes`` hold at most ``MOST`` each, the older thinned: what a point says stays
exact, and a stretch of older spans keeps where it starts and ends and its seconds of each kind. A
reader goes on from the last time it read, never from how many it had.
"""

from __future__ import annotations

import contextlib
import math
import os
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import batched
from operator import itemgetter
from pathlib import Path
from typing import Any

from durin import _json as json
from durin.session.session_program import EventCursor, Replaced, priced, rollouts

TELEMETRY = "lab-telemetry.json"
SCHEMA = 1
HOW = ("requests", "agent_cost", "turns", "unpriced")
# The counts of a usage it adds up.
COUNTED = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
CHECKPOINT = 60 * 10**9
# The file goes up whole each time it changes, so that with both full it is under 20 KB.
MOST = 256
# How many older spans are told as one stretch, once there are too many.
_STRETCH = 8
# The most of an error's words it keeps.
_SAID = 400
# What a fold reads of an event, and so all that is held of a transcript read whole.
_READ = frozenset(
    ("kind", "source", "response_id", "model", "usage", "summed", "used", "size", "cost")
    + ("currency", "context", "info", "call_id", "tool", "started_at_ms", "completed_at_ms")
)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TENTH = 10**8


class SessionTelemetry:
    """The telemetry of the session in ``directory``, folded from what its transcripts gained since
    the last ``update``. A usage that names no model is ``model``'s, the one it was opened at."""

    def __init__(self, directory: Path, model: str | None) -> None:
        self.directory, self.model = directory, model
        self._written = b""
        self._clear()

    def _clear(self) -> None:
        self._cursor = EventCursor()
        self.first_at: int | None = None
        self.last_at: int | None = None
        self.error: str | None = None
        self._responses: set[str] = set()
        self._models: dict[str, Counter[str]] = {}
        self._turns: Counter[str] = Counter()
        # What each record's agent said its session had cost: before each time its count started
        # again, and now.
        self._cost: dict[str, tuple[Decimal, Decimal]] = {}
        self._window: int | None = None
        self._high_water: int | None = None
        self._compactions = 0
        self._requested: list[tuple[int, int]] = []
        # Where no request is told apart: the turns' tokens so far; of the turn under way, what the
        # context held at each request a tool has answered, and at the one after them; and what the
        # agent last said it held, which it says again as a turn starts.
        self._estimated: list[tuple[int, int]] = []
        self._ended = self._answered = self._asked = 0
        self._used: int | None = None
        self._lanes = _Lanes()

    def update(self, final: bool = False) -> None:
        """Fold what its transcripts gained, and write the file where that changes it; ``final``
        where its turn is over. What cannot be read is ``error``'s, and ends no session."""
        try:
            for at, event in self._gained():
                self._take(at, event)
            begun = None if self._cursor.begun is None else _nanos(self._cursor.begun)
        except Exception as error:  # noqa: BLE001 - whatever a harness wrote, its session goes on
            self.error, begun = f"{type(error).__name__}: {error}"[:_SAID], None
        if final:
            self._rest(begun)
        self._lanes.close(begun)
        if self.last_at is None and self.error is None:
            return
        data = json.dumps_bytes(self.document())
        if data == self._written:
            return
        path = self.directory / TELEMETRY
        temporary = path.with_name(f".{path.name}.{os.getpid()}")
        with contextlib.suppress(OSError):  # a full disk's, tried again at the next update
            temporary.write_bytes(data)
            os.replace(temporary, path)
            self._written = data

    def document(self) -> dict[str, Any]:
        saw = {"requests": self._models, "agent_cost": self._cost, "turns": self._turns}
        cost = sum((before + now for before, now in self._cost.values()), Decimal(0))
        return {
            "schema": SCHEMA,
            "first_at": self.first_at,
            "last_at": self.last_at,
            "how": next((how for how in HOW if saw.get(how)), "unpriced"),
            "agent_cost_usd": f"{cost:f}" if self._cost else None,
            "points": self._requested or self._estimated,
            "models": {
                model: {key: counts[key] for key in (*COUNTED, "requests")}
                for model, counts in self._models.items()
            },
            "turns": {key: self._turns[key] for key in (*COUNTED, "turns")},
            "context": {
                "window": self._window,
                "high_water": self._high_water,
                "compactions": self._compactions,
            },
            "lanes": [(begun / 10, ended / 10, kind) for begun, ended, kind in self._lanes.closed],
            "error": self.error,
        }

    def _gained(self) -> list[tuple[int, dict[str, Any]]]:
        """The events its session's files gained, by time: its transcript's, and its harness's own
        thread's, where that is kept and prices it (``priced``). Where one was replaced, all are
        read again."""
        threads = rollouts(self.directory)
        paths = dict.fromkeys((*threads, *priced(self.directory)))
        named = [(str(path.relative_to(self.directory)), path) for path in paths]
        transcripts = {name for name, _ in named[: len(threads)]}
        try:
            events = list(self._read(named, transcripts))
        except Replaced:
            self._clear()
            events = list(self._read(named, transcripts))
        return sorted(events, key=itemgetter(0))

    def _read(
        self, named: Sequence[tuple[str, Path]], transcripts: set[str]
    ) -> Iterator[tuple[int, dict[str, Any]]]:
        for event in self._cursor.events(named, active=True):
            if (timestamp := event.get("timestamp")) is None:
                continue  # a line that is no record of its program's
            if event["kind"] == "session" and event["source"] not in transcripts:
                continue  # a harness's own thread names itself within a turn too
            yield _nanos(timestamp), {key: event[key] for key in _READ & event.keys()}

    def _take(self, at: int, event: Mapping[str, Any]) -> None:
        kind = event["kind"]
        if kind == "session":
            self._rest()  # a turn starts, so the one before it is over
        self.first_at = at if self.first_at is None else min(self.first_at, at)
        self.last_at = at if self.last_at is None else max(self.last_at, at)
        if kind == "usage":
            self._use(at, event)
        elif kind == "window":
            self._window = event.get("size") or self._window
            self._spent(event)
            self._hold(at, event.get("used"))
        elif kind == "reply":
            self._answered, self._asked, self._used = self._answered + self._asked, 0, None
        elif kind == "compacted":
            self._compactions += 1
        elif kind in ("context", "token_count"):
            said = event.get("context" if kind == "context" else "info") or {}
            self._window = said.get("model_context_window") or self._window
        self._lanes.take(at, event)

    def _use(self, at: int, event: Mapping[str, Any]) -> None:
        """A request's usage, or a turn's, summed over its requests; each response's once."""
        response, usage = event.get("response_id"), event.get("usage") or {}
        if not response or response in self._responses:
            return
        self._responses.add(response)
        counts = Counter({key: int(usage.get(key) or 0) for key in COUNTED})
        tokens = counts["input_tokens"] + counts["output_tokens"]
        if event.get("summed"):
            self._turns.update(counts, turns=1)
            self._ended, self._answered, self._asked = self._ended + tokens, 0, 0
            _point(self._estimated, at, self._ended)
            return
        model = event.get("model") or self.model or ""
        self._models.setdefault(model, Counter()).update(counts, requests=1)
        self._high_water = max(self._high_water or 0, counts["input_tokens"])
        _point(self._requested, at, tokens + (self._requested[-1][1] if self._requested else 0))

    def _spent(self, event: Mapping[str, Any]) -> None:
        """What an agent says its session has cost, a count of the whole. One lower than the last is
        a process that took up the session and not its count: what was said before stays spent."""
        amount = event.get("cost")
        if event.get("currency") != "USD" or type(amount) not in (int, float):
            return
        if not 0 <= amount < math.inf:
            return
        now = Decimal(str(amount))
        before, last = self._cost.get(event["source"], (Decimal(0), Decimal(0)))
        self._cost[event["source"]] = (before + last if now < last else before, now)

    def _hold(self, at: int, used: Any) -> None:
        """What its agent says its context holds: the last it says before a tool answers is what
        that request held, its input and its output."""
        if type(used) is not int or used == self._used:
            return
        self._used = self._asked = used
        self._high_water = max(self._high_water or 0, used)
        if not self._estimated or at - self._estimated[-1][0] >= CHECKPOINT:
            _point(self._estimated, at, self._ended + self._answered + self._asked)

    def _rest(self, begun: int | None = None) -> None:
        """The turn under way is over, whatever call of it had ``begun``: one that said no sum, as
        one cut, used what its context held at each of its requests."""
        if self.last_at is not None and (self._answered or self._asked):
            self._ended += self._answered + self._asked
            self._answered = self._asked = 0
            _point(self._estimated, self.last_at, self._ended)
        self._lanes.close(begun, over=True)


def _nanos(timestamp: str) -> int:
    return (datetime.fromisoformat(timestamp) - _EPOCH) // timedelta(microseconds=1) * 1000


def _point(points: list[tuple[int, int]], at: int, total: int) -> None:
    """``total`` tokens at ``at``, neither ever before the last point's; of the older half of more
    than ``MOST``, every other goes."""
    if points:
        at, total = max(at, points[-1][0]), max(total, points[-1][1])
    points.append((at, total))
    if len(points) > MOST:
        points[: MOST // 2] = points[: MOST // 2 : 2]


class _Lanes:
    """What a session did as its turns ran, in tenths of a second since 1970: each stretch once it
    is over (``closed``), which nothing read later moves."""

    def __init__(self) -> None:
        self.closed: list[tuple[int, int, str]] = []
        # Where what is not closed yet starts, None between turns, and the last event in it.
        self._since: int | None = None
        self._last = 0
        # When each call not yet answered began, and the stretches the others took.
        self._open: dict[tuple[str, Any], int] = {}
        self._took: list[tuple[int, int, str]] = []

    def take(self, at: int, event: Mapping[str, Any]) -> None:
        kind, tenth = event["kind"], at // _TENTH
        if self._since is None:
            self._since = max(tenth, self.closed[-1][1] if self.closed else 0)
        self._last = max(self._last, tenth)
        if kind == "call":
            self._open[event["source"], event["call_id"]] = tenth
        elif kind == "reply":
            begun = self._open.pop((event["source"], event["call_id"]), tenth)
            self._took.append((begun, tenth, "tool"))
        elif kind == "operation" and event["tool"] == "work":
            times = event.get("started_at_ms"), event.get("completed_at_ms")
            if None not in times:
                self._took.append((*(int(each // 100) for each in times), "work"))

    def close(self, begun: int | None, over: bool = False) -> None:
        """Close each stretch another has followed, up to the first call not yet answered, among
        them one that has ``begun`` and is given once it ends; all of them where the turn is
        ``over``, when nothing is left to answer a call."""
        if self._since is None:
            return
        waiting = [*self._open.values(), *(() if begun is None else (begun // _TENTH,))]
        if over:
            self._took += [(each, self._last, "tool") for each in waiting]
            self._open.clear()
            waiting = []
        found = _spans(self._took, self._since, min((self._last, *waiting)))
        if found and found[-1][2] == "model" and not over:
            found.pop()
        for span in found:
            self.closed.append(span)
            if len(self.closed) > MOST:
                older = batched(self.closed[: MOST // 2], _STRETCH)
                self.closed[: MOST // 2] = [each for spans in older for each in _stretch(spans)]
        self._since = None if over else found[-1][1] if found else self._since
        self._took = [each for each in self._took if self._since and each[1] > self._since]


def _spans(took: Sequence[tuple[int, int, str]], since: int, until: int) -> list[tuple]:
    """The time from ``since`` to ``until``, each tenth in one span: ``work`` where any of ``took``
    is, else ``tool``, else ``model``."""
    moves = []
    for begun, ended, kind in took:
        begun, ended = max(begun, since), min(ended, until)
        if begun < ended:
            moves += [(begun, 1, kind), (ended, -1, kind)]
    found: list[tuple[int, int, str]] = []
    under: Counter[str] = Counter()
    at = since
    for time, step, kind in (*sorted(moves), (until, 0, "model")):
        if time > at:
            now = next((each for each in ("work", "tool") if under[each]), "model")
            if found and found[-1][2] == now:
                found[-1] = (found[-1][0], time, now)
            else:
                found.append((at, time, now))
            at = time
        under[kind] += step
    return found


def _stretch(spans: Sequence[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    """Older ``spans`` told as fewer: the last as it is, and before it the seconds of each kind, one
    after another from where the first starts."""
    held: Counter[str] = Counter()
    for begun, ended, kind in spans[:-1]:
        held[kind] += ended - begun
    found, at = [], spans[0][0]
    for kind, tenths in held.items():
        found.append((at, at + tenths, kind))
        at += tenths
    return [*found, spans[-1]]


__all__ = ["TELEMETRY", "SessionTelemetry"]
