"""A computer's setups: what its agents run on, each a row (``Setup``), whose readers are
``durin.computer.host``, ``durin doctor`` and ``durin status``.

A row is a ``name``; a ``harness``, the command of the program it runs (``codex``, ``claude``,
``hermes``); and, where it names them, a ``model`` and an ``effort``; and the ``folder`` its login
is in: on a run's machine, the home its program shares, and on a person's computer, the folder of
the ``account`` it runs on. A row that names no folder runs, on a run's machine, its harness on the
model its service's environment names, and on a person's computer on its person's own login.

A person's computer has one row for each harness its person added (``durin.harness.harnesses``),
named for its program's command, on their own login, and one for each account of it, named
``COMMAND/ACCOUNT`` (``persons``), each naming no model and no effort: the run sets every
agent's, which its host passes on as given, and none where it gives none, so that its harness runs
at its own default. Beside its rows it says of each harness its name, its version and the models it
lists (``persons``), for the model picker. On the computer's own connection it also says how to
sign in or add a login. Where it has read them it includes the limits of each row's plan (``quota``,
``durin.computer.quota``), none of its login.

A session runs on the row it names (``chosen``), but where that row cannot run a lab now, or its
plan's limit holds it until a time to come (``limited``), on another of its harness's that runs
what it runs and can (``failover``), which a lab whose turn met its limit goes on on too
(``durin.computer.host``); so a run's end, which reads the limits it says, deals its labs first to
rows that can (``serving``).

A computer offers a row (``offered``), which its host says to the relay as its name, harness, model
and effort and never its folder (``said``), where a model it names is one its harness runs
(``adapter.of``). A row that names a model and an effort, the machine's, offers that model at that
effort alone, and one that names none, a person's, every model its harness runs (``runs``), which
its run deals among (``serving``). Of the rows it offers, it can run an agent on one now where its
harness opened a session as it was last started (``Setup.why``), and it says why not for each other
(``Setup.unready``), in words its person acts on, with whether it holds its agents in a room of
ours (``word``): the run's machine's does, a person's computer none; and the wires whose labs its
host serves, oldest and newest (``durin.rosadelmar.relay.LABS``, ``WIRE``), so that our end opens
each lab at a number its computer serves.

A run's own machine is a computer too: our end writes its rows for the host it starts there
(``durin.computer.carriage.Ours``), one for each model and effort the run's credential serves, each
named by its model and effort and naming no folder, in a file of this form (``write``), which that
host reads (``read``).
"""

from __future__ import annotations

import os
import re
import time
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from durin import _json as json
from durin.computer.resources import gpus
from durin.harness import adapter, harnesses, logins
from durin.rosadelmar.relay import LABS, WIRE
from durin.session import isolation, mask

# The name of the file of rows our end writes for its run's machine.
FILE = "setups.toml"
# What a row may say.
_KEYS = ("name", "harness", "folder", "model", "effort")
# The most rows a computer says it offers, and the longest word of one, as the relay takes them:
# a word it refuses would close the connection each time the host dials.
MOST = 64
WORD = 256
_WAY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")


@dataclass(frozen=True, slots=True)
class Setup:
    """One row of a computer's setups."""

    name: str
    harness: str
    folder: Path | None
    model: str | None = None
    effort: str | None = None
    # Why its computer cannot run a lab on it now, in words its person acts on, or None.
    why: str | None = None
    # On a person's computer, the account of its harness it runs on (``harnesses.accounts``), by
    # its name, which ``folder`` holds; None for its person's own login.
    account: str | None = None
    # Ways to sign in here or add another login. Empty when signed out with no offered method.
    sign_in: tuple[tuple[str, str], ...] | None = None

    @property
    def said(self) -> dict[str, str | None]:
        """The row as its computer says it to the relay: never its folder, which is its person's."""
        return {
            "name": self.name,
            "harness": self.harness,
            "model": self.model,
            "effort": self.effort,
        }

    @property
    def program(self) -> adapter.Adapter:
        """The program its harness names (``adapter.harness``)."""
        return adapter.harness(self.harness)

    def unoffered(self) -> str | None:
        """Why its computer does not offer this row, in words its person acts on, or None."""
        words = (self.name, self.harness, self.model, self.effort)
        if any(word is not None and not 0 < len(word) <= WORD for word in words):
            return f"a word of it is empty or longer than {WORD} characters"
        if self.model is not None and (runs := adapter.of(self.model)) is not self.program:
            return f"{self.model} runs on {runs.command}, not {self.harness}"
        return None

    def unready(self) -> str | None:
        """Why its computer cannot run a lab on this row it offers now, or None where it can."""
        return self.why


def _login(
    command: str, checked: harnesses.Checked | None, account: logins.Account | None = None
) -> Setup:
    return Setup(
        command if account is None else f"{command}/{account.name}",
        command,
        None if account is None else account.folder,
        why=None if checked is None else checked.why,
        account=None if account is None else account.name,
        sign_in=checked.sign_in if checked and (checked.signed_out or checked.sign_in) else None,
    )


def persons(
    checked: Iterable[tuple[harnesses.Harness, harnesses.Checked | None]],
    accounts: Mapping[str, Sequence[tuple[logins.Account, harnesses.Checked | None]]] | None = None,
) -> tuple[tuple[Setup, ...], list[dict[str, Any]]]:
    """A person's computer's rows, one for each harness its person added, named for its program's
    command, then one for each of its ``accounts`` (by the harness's word), named
    ``COMMAND/ACCOUNT``, its folder the account's; each with why it cannot run a lab now as it said
    when it was last started (``harnesses.check``; None before it was). And what the computer says
    of each it has started, as the first of its logins that can run a lab said it, else its
    person's own: its program's command, the name and version it says of itself, the models it
    lists, as a run names them after its word."""
    rows, said = [], []
    for harness, held in checked:
        command = harness.program.command
        rows.append(_login(command, held))
        more = tuple((accounts or {}).get(harness.word, ()))
        rows.extend(_login(command, its, account) for account, its in more)
        started = [each for each in (held, *(its for _, its in more)) if each is not None]
        if started:
            listing = next((each for each in started if each.why is None), started[0])
            said.append(
                {
                    "harness": command,
                    "name": listing.name or harness.name,
                    "version": listing.version,
                    "models": list(listing.models),
                }
            )
    return tuple(rows), said


def read(path: Path) -> tuple[Setup, ...]:
    """The rows the file at ``path`` holds, as our end writes them for its run's machine
    (``write``). A file that is no list of rows raises ``ValueError``, saying why."""
    text = path.read_text(encoding="utf-8")
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"{path}: {error}") from None
    tables = document.pop("setup", [])
    if document or not isinstance(tables, list):
        raise ValueError(f"{path}: it holds [[setup]] tables alone")
    rows: list[Setup] = []
    for table in tables:
        if not isinstance(table, dict) or set(table) - set(_KEYS):
            raise ValueError(f"{path}: a [[setup]] says {', '.join(_KEYS)} alone")
        words = {key: table.get(key) for key in _KEYS}
        if not all(isinstance(words[key], str) and words[key] for key in ("name", "harness")):
            raise ValueError(f"{path}: each [[setup]] names its name and its harness")
        if not all(
            isinstance(value, str) and value for value in words.values() if value is not None
        ):
            raise ValueError(f"{path}: {words['name']}'s folder, model and effort are words")
        folder = None if words["folder"] is None else Path(words["folder"]).expanduser()
        if folder is not None and not folder.is_absolute():
            raise ValueError(f"{path}: {words['name']}'s folder is absolute, or starts with ~")
        if any(row.name == words["name"] for row in rows):
            raise ValueError(f"{path}: two setups are named {words['name']}")
        rows.append(Setup(words["name"], words["harness"], folder, words["model"], words["effort"]))
    return tuple(rows)


def offered(rows: Iterable[Setup]) -> tuple[Setup, ...]:
    """The rows a computer offers now: of those its launch can run, the first ``MOST``."""
    return tuple(row for row in rows if row.unoffered() is None)[:MOST]


def said(rows: Iterable[Setup]) -> list[dict[str, str | None]]:
    """What a computer says of its setups: each row it offers, as it says it."""
    return [row.said for row in offered(rows)]


def _ways(methods: tuple[tuple[str, str], ...]) -> list[dict[str, str]]:
    """Only the method id and its display name, within the relay's limits, of the ways that sign in
    from afar: none that returns to a browser here where the harness has one that does not
    (``harnesses.unattended``)."""
    ways = {}
    offered = dict(methods)
    for way, label in methods:
        if way in ways or not _WAY.fullmatch(way) or harnesses.unattended(way, offered) != way:
            continue
        if mask.masked(way.encode(), mask.SHAPES) != way.encode():
            continue
        ways[way] = mask.masked(label.encode(), mask.SHAPES).decode()[:128]
        if len(ways) == 8:
            break
    return [{"way": way, "label": label} for way, label in ways.items()]


def word(
    rows: Iterable[Setup],
    room: bool,
    harnesses: Sequence[Mapping[str, Any]] | None = (),
    quota: Mapping[str, Mapping[str, Any]] | None = None,
    resources: Mapping[str, Any] | None = None,
    unsandboxed: Mapping[str, str] | None = None,
    *,
    private: bool = False,
) -> dict[str, Any]:
    """What a computer says beside its presence, one message: each row it offers, as it says it
    (``setups``); of those, each it cannot run a lab on now, by its name, with why (``unready``);
    of a person's computer, each whose agents' commands have no room of their own, with why
    (``unsandboxed``, ``durin.computer.sandbox``), which are run all the same;
    whether it holds its labs in a ``room`` of ours; and, where it holds them in none, as a
    person's does, its logical CPUs, memory and graphics cards (``size``), which its labs share with
    its person and are told of, since no room of ours divides it among them, and what it says of
    each harness its person added (``harnesses``, ``persons``); the oldest and newest wire whose
    labs its host serves (``wire``); and, where it has read any, the limits of the plan of each row
    it offers, by its name (``quota``, ``durin.computer.quota.reading``): said only then, so that
    what an older relay reads stays as it was. On the computer's own connection (``private``) the
    page gets the sign-in methods by setup and can tell a first check in progress (``harnesses``
    None) from a check that found no programs."""
    offering = offered(rows)
    names = {row.name for row in offering}
    readings = {name: dict(each) for name, each in (quota or {}).items() if name in names}
    methods = {
        row.name: _ways(row.sign_in) for row in offering if private and row.sign_in is not None
    }
    return {
        "setups": [row.said for row in offering],
        "unready": {row.name: why for row in offering if (why := row.unready()) is not None},
        "room": room,
        "wire": [LABS, WIRE],
        **({"grader": True} if not room and isolation.can_grade() else {}),
        **({} if room else {"size": size(), "harnesses": list(harnesses or ())}),
        **(
            {}
            if room
            else {"unsandboxed": {n: why for n, why in (unsandboxed or {}).items() if n in names}}
        ),
        **({"checking": True} if private and harnesses is None else {}),
        **({"sign_in": methods} if methods else {}),
        **({"quota": readings} if readings else {}),
        **({"resources": dict(resources)} if not room and resources else {}),
    }


def size() -> dict[str, int]:
    """This computer's logical CPUs, those its job queue shares out (``durin.session.jobs``), its
    memory, in bytes, and its graphics cards (``durin.computer.resources.gpus``)."""
    return {
        "cores": os.cpu_count() or 1,
        "memory_bytes": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"),
        "gpus": gpus(),
    }


def runs(
    row: Mapping[str, str | None], model: str | None, effort: str | None
) -> tuple[str | None, str | None]:
    """The model and effort ``row`` offers a lab given ``model`` and ``effort``, as its computer
    says it (``said``): those the row names, the machine's, and where it names none, a person's,
    those the lab is given, its run's choice; None where neither names one, its harness's own
    default."""
    return row["model"] or model, row["effort"] or effort


def serving(
    rows: Iterable[Mapping[str, str | None]],
    model: str,
    effort: str,
) -> Mapping[str, str | None] | None:
    """The row of ``rows``, as a computer says them (``said``), that a lab of ``model`` at
    ``effort`` runs on: of the rows of the program that runs ``model`` (``adapter.of``) that run it
    at both (``runs``), the one that names the most of the two, the first in the computer's order
    among those; None where none does. A row that names another model serves none of it."""
    harness = adapter.of(model).command
    fits = [
        row
        for row in rows
        if row["harness"] == harness and runs(row, model, effort) == (model, effort)
    ]
    return min(
        fits,
        key=lambda row: (row["model"] is None, row["effort"] is None),
        default=None,
    )


def chosen(
    rows: Sequence[Setup],
    named: str | None,
    program: adapter.Adapter,
    limited: Mapping[str, float] | None = None,
    now: float | None = None,
) -> Setup | None:
    """The row a session runs on: the one it names; where it names none (an older end's, or a
    run's own session), the one named for its program that runs it; else None. Given ``limited``,
    until when each row's plan's limit holds it (seconds since 1970), where that row cannot run a
    lab now (``Setup.why``) or its limit holds it past ``now``, another that can (``failover``),
    where there is one."""
    if named is not None:
        row = next((row for row in rows if row.name == named), None)
    else:
        row = next(
            (
                row
                for row in rows
                if row.name == row.harness and program in (row.program, row.program.acp)
            ),
            None,
        )
    if row is None or limited is None:
        return row
    now = time.time() if now is None else now
    if row.why is None and limited.get(row.name, 0.0) <= now:
        return row
    return failover(rows, row, limited, now) or row


def failover(
    rows: Iterable[Setup], row: Setup, limited: Mapping[str, float], now: float | None = None
) -> Setup | None:
    """The row a lab on ``row`` goes on on while ``row`` cannot run it: the first other of
    ``rows`` of its harness at its model and effort that its computer offers, that can run a lab
    now (``Setup.why``) and that no limit holds past ``now`` (``limited``, until when, in seconds
    since 1970), which a limit that has passed holds no more; None where none is."""
    now = time.time() if now is None else now
    return next(
        (
            each
            for each in rows
            if each.name != row.name
            and each.harness == row.harness
            and (each.model, each.effort) == (row.model, row.effort)
            and each.why is None
            and each.unoffered() is None
            and limited.get(each.name, 0.0) <= now
        ),
        None,
    )


def write(path: Path, rows: Sequence[Setup], written: str) -> None:
    """``rows`` as the file at ``path``, in its place whole, its first lines saying what it is and
    ``written``, how it was written."""
    lines = [
        "# This computer's setups, which its labs run on. Each",
        "# [[setup]] is a name, a harness (codex, claude), the folder its login is in, and a model",
        f"# and an effort. {written}",
    ]
    for row in rows:
        lines += ["", "[[setup]]"]
        for key in _KEYS:
            value = getattr(row, key)
            if value is not None:
                lines.append(f"{key} = {json.dumps(str(value))}")
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(temporary, path)


__all__ = [
    "FILE",
    "Setup",
    "chosen",
    "failover",
    "offered",
    "persons",
    "read",
    "runs",
    "said",
    "serving",
    "size",
    "word",
    "write",
]
