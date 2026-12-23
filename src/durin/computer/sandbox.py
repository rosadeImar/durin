"""This computer's sandbox (``isolation.Fence``): what an agent of a harness its person added
reaches of their home, at each of its turns, each of its jobs, and the doctor's start of its
harness.

It is on unless its person turned it off (``durin sandbox off``: a file beside the computer's key,
``OFF``). Within it an agent writes its own session, and reads its task's tools, Durin's own
installation, its harness's programs, the entries its folder links and the folders of its PATH
(``harnesses.reach``), and each folder its person adds in ``READS``; it reads and writes its
login's copies (``durin.harness.logins``) and each folder of its login. A harness whose facts do
not say what its login is, and whose person did not either, runs in none, as does every agent on a
computer whose sandbox Durin does not make (``MADE``: a Mac's, and Linux's where its kernel takes
Landlock, ``isolation.LANDLOCK_LEAST`` or later).
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from durin.harness import harnesses, logins
from durin.rosadelmar.pair import KEY
from durin.session import isolation, session_program

OFF, READS = "sandbox-off", "sandbox-reads"
# The computers whose sandbox Durin makes.
MADE = ("darwin", "linux")


def on() -> bool:
    """Whether this computer's agents run in its sandbox: its person has not turned it off."""
    return not (KEY.expanduser().parent / OFF).exists()


def turn(on: bool) -> None:
    """This computer's sandbox turned on or off, beside its key."""
    switch = KEY.expanduser().parent / OFF
    if on:
        switch.unlink(missing_ok=True)
    else:
        switch.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        switch.touch()


def reads() -> tuple[Path, ...]:
    """The folders its person adds to what every agent reads, one a line beside the key; a line
    that begins with ``#`` says nothing."""
    path = KEY.expanduser().parent / READS
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else ()
    return tuple(
        Path(line.strip()).expanduser()
        for line in lines
        if line.strip() and not line.lstrip().startswith("#")
    )


def fence(
    harness: harnesses.Harness,
    writable: Sequence[Path] = (),
    readable: Sequence[Path] = (),
    account: logins.Account | None = None,
    private: tuple[Path, ...] = (),
    agent: bool = False,
) -> isolation.Fence | None:
    """The fence an agent of ``harness`` runs in here, on its person's login or its ``account``,
    writing ``writable`` and reading ``readable`` beside what every agent of it reaches on that
    login; None where it runs in none."""
    reached = harnesses.reach(harness, account)
    if not on() or reached is None or _unmade() is not None:
        return None
    reaches, login = reached
    if agent:
        # Even an explicit read grant cannot reopen a login or an account outside the home.
        protected = (
            logins.ROOT.expanduser(),
            harnesses.FOLDERS.expanduser(),
            *(Path(path).expanduser() for path in harnesses.login(harness) or ()),
            *(a.folder for a in harnesses.accounts(harness)),
        )
        roots = {path.resolve() for path in protected}
        writable = tuple(p for p in writable if isolation.apart(p, roots))
        private += protected
        login = ()
    # An installation, a PATH entry or a personal grant above a run or the cache must not
    # reopen either. Only the host names paths inside them.
    roots = {path.resolve() for path in private}
    common = (*session_program.installed(), *reaches, *reads())
    return isolation.Fence(
        home=Path.home(),
        readable=tuple(
            dict.fromkeys((*readable, *(p for p in common if isolation.apart(p, roots))))
        ),
        writable=(*writable, *(p for p in login if isolation.apart(p, roots))),
        private=private,
    )


def checked(
    harness: harnesses.Harness, name: str | None = None, **settings: str | None
) -> harnesses.Checked:
    """How ``harness`` stands on its account ``name``, or its own login (``harnesses.account``),
    started as its agents start there, within the fence they run in (``harnesses.check``)."""
    account = harnesses.account(harness, name)
    return harnesses.check(harness, fence(harness, account=account), account, **settings)


def _unmade() -> str | None:
    """Why Durin makes no sandbox on this computer, or None where it makes one."""
    if sys.platform not in MADE:
        return "Durin makes one on a Mac and on Linux alone"
    if sys.platform == "linux" and (version := isolation.landlock()) < isolation.LANDLOCK_LEAST:
        took = f"Landlock {version}" if version else "no Landlock"
        least = isolation.LANDLOCK_LEAST
        return f"this computer's kernel takes {took}, and Durin's needs Landlock {least} or later"
    return None


def said(harness: harnesses.Harness) -> str:
    """What the doctor says of where an agent of ``harness`` runs here."""
    if (unmade := _unmade()) is not None:
        return f"outside any sandbox: {unmade}"
    if not on():
        return "outside any sandbox, which is off here: `rosadelmar computer sandbox on`"
    if harnesses.reach(harness, harnesses.account(harness, None)) is None:
        return (
            "outside any sandbox: Durin does not know where its login is, which "
            f"`rosadelmar computer harness add {harness.word} --login PATH` says, a file or a "
            "folder ending in / for each"
        )
    return "in the sandbox: it reads its own session and shared files of the run"


__all__ = ["MADE", "OFF", "READS", "checked", "fence", "on", "reads", "said", "turn"]
