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

In each folder it works in, an agent finds the names by which a checkout would set a harness up
(``harnesses.WORKSPACE_CONTROL_MASK``) empty, and its Git's hooks as they were laid.

Its commands run in a room of their own, without its login or this computer's network, where its
facts say how (``room``) and this computer makes one: elsewhere ``unsandboxed`` says why not, and it
runs all the same.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from durin.harness import harnesses, logins
from durin.rosadelmar.pair import KEY
from durin.session import isolation, session_program

OFF, READS = "sandbox-off", "sandbox-reads"
ON = "rosadelmar computer sandbox on"
# The computers whose sandbox Durin makes.
MADE = ("darwin", "linux")
# Why a harness's commands have no sandbox of their own, as its person reads it: Durin holds none of
# this harness's; or this computer makes none yet, and what its person pastes to have it made.
UNHELD = "No sandbox yet, so it can't join."
UNMADE = "Its commands do not run in a sandbox of their own yet"
# The line stands alone, for a button to copy.
PASTE = "To turn on its sandbox, paste this in Terminal:\n{}"
# How a Linux gets its bubblewrap, by the program that installs what it runs. Ubuntu lets it make a
# room only by a profile, which 25.04 and later have and 24.04 keeps beside.
INSTALLS = {
    "apt": "sudo apt install bubblewrap",
    "dnf": "sudo dnf install bubblewrap",
    "pacman": "sudo pacman -S bubblewrap",
    "zypper": "sudo zypper install bubblewrap",
}
RESTRICTED = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
PROFILE = Path("/etc/apparmor.d/bwrap-userns-restrict")
ALLOWS = (
    "sudo apt install bubblewrap apparmor-profiles && "
    f"sudo cp /usr/share/apparmor/extra-profiles/{PROFILE.name} {PROFILE} && "
    f"sudo apparmor_parser -r {PROFILE}"
)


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
    scratch: Path | None = None,
    agent: bool = False,
    sandbox_required: bool = False,
) -> isolation.Fence | None:
    """The fence an agent of ``harness`` runs in here, on its person's login or its ``account``,
    writing ``writable`` and reading ``readable`` beside what every agent of it reaches on that
    login; or, for its ``agent``'s commands, beside what serves them, with no network of this
    computer's (``durin.session.doors``). An agent of a run whose ``sandbox_required``, as a public
    board's, reads none of what its person added for their own (``reads``). None where it runs in
    none."""
    reached = harnesses.reach(harness, account)
    if not on() or reached is None or _unmade() is not None:
        return None
    reaches, login = reached
    room = harness.facts and harness.facts.room or {}
    # In each folder it works in; and, for the harness, in the home its session gives it.
    works = [path for path in writable if path != scratch]
    lab_home = () if agent or scratch is None else (scratch.parent / "tmp/home",)
    shut = tuple(
        path / name.removeprefix("~/")
        for name in dict.fromkeys((*harnesses.WORKSPACE_CONTROL_MASK, *room.get("empty", ())))
        for path in (lab_home if name.startswith("~/") else works)
    )
    # Git runs what lies there, the harness's too. One there is none of is as shut as one there is.
    clones = [work / ".git" for work in works]
    hooks = tuple(git / "hooks" for git in clones if git.is_dir() and not git.is_symlink())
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
        reaches, login = harnesses.serves(harness), ()
    # An installation, a PATH entry or a personal grant above a run or the cache must not
    # reopen either. Only the host names paths inside them.
    roots = {path.resolve() for path in private}
    added = () if sandbox_required else reads()
    common = (*session_program.installed(), *reaches, *added)
    return isolation.Fence(
        home=Path.home(),
        readable=tuple(
            dict.fromkeys((*readable, *(p for p in common if isolation.apart(p, roots))))
        ),
        writable=(*writable, *(p for p in login if isolation.apart(p, roots))),
        private=private,
        scratch=scratch,
        empty=() if agent else shut,
        kept=(*shut, *hooks) if agent else hooks,
        isolated_network=agent,
    )


def filled(fence: isolation.Fence) -> list[Path]:
    """Each link that lies where ``fence`` lays what its room finds there, which would lead past
    it."""
    return [path for path in (*fence.empty, *fence.kept) if path.is_symlink()]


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


def unsandboxed(harness: harnesses.Harness) -> str | None:
    """Why the commands of an agent of ``harness`` have no room of their own here, in one line, or,
    where a line its person pastes makes one from the next turn on, that line on a second; None
    where they have one."""
    if harness.facts is None or harness.facts.room is None:
        return UNHELD
    if (unmade := _unmade()) is not None:
        return f"{UNMADE}: {unmade}."
    if not on():
        return PASTE.format(ON)
    if (why := isolation.unsandboxed()) is None:
        return None
    if RESTRICTED.is_file() and RESTRICTED.read_text().strip() != "0" and not PROFILE.exists():
        return PASTE.format(ALLOWS)
    if shutil.which("bwrap", path=isolation.BWRAP_PATH) is None:
        for name, installs in INSTALLS.items():
            if shutil.which(name):
                return PASTE.format(installs)
    return f"{UNMADE}: {why.splitlines()[0]}."


def said(harness: harnesses.Harness) -> str:
    """What the doctor says of where an agent of ``harness`` runs here."""
    if (unmade := _unmade()) is not None:
        return f"outside any sandbox: {unmade}"
    if not on():
        return f"outside any sandbox, which is off here: `{ON}`"
    if harnesses.reach(harness, harnesses.account(harness, None)) is None:
        return (
            "outside any sandbox: Durin does not know where its login is, which "
            f"`rosadelmar computer harness add {harness.word} --login PATH` says, a file or a "
            "folder ending in / for each"
        )
    said = "in the sandbox: it reads its own session and shared files of the run"
    if (why := unsandboxed(harness)) in (None, UNHELD):
        return said
    return why if "\n" in why else f"{said}\n{why}"


__all__ = ["MADE", "OFF", "READS", "checked", "fence", "on", "reads", "said", "turn", "unsandboxed"]
