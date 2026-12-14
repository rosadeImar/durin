"""A harness's login as its agents on this computer hold it: each file of it a copy in a folder of
Durin's own for that harness (``ROOT/WORD``), at its place in its person's home, shared by every
agent of the harness here, so that they refresh it under the harness's own locks.

A lab's home shows the copy's folder where its person's would be, and its own folder links the copy
(``durin.harness.harnesses``), so that a harness that saves its login by renaming a new file over it
does so in the copy's folder, which its sandbox lets it write whole (``durin.computer.sandbox``),
and nothing else of its person's folder, their settings, servers or rules, is shown or written.
A login that is a folder, named ending in ``/``, is its person's own, which the sandbox lets it
reach whole.

A harness may hold more logins than its person's own, each an ``Account``: a name, and a folder of
its own that holds that login where its person's home holds theirs (``~/.codex/auth.json`` at
``FOLDER/.codex/auth.json``), as the harness's own program writes it when it signs in with that
folder as its home. Its copies are a folder of their own (``ROOT/WORD@NAME``), and a lab on it is
shown them where its person's home would show theirs, so that the one program signs in, refreshes
its token and runs as it does on its person's own, nothing of the login passing through Durin.

``keep`` holds each copy in step with its person's file: the newer of the two, where they differ,
written over the other, never removing either and never making their person's, so a token their
own harness refreshes reaches the agents and one an agent refreshes reaches them. The host keeps
every added harness's each ``SECONDS``, and each start of a harness keeps its own first."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path("~/.local/state/durin/logins")
SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class Account:
    """A login of a harness beside its person's own: its ``name``, and the ``folder`` that holds it
    where its person's home holds theirs."""

    name: str
    folder: Path


def home(account: Account | None = None) -> Path:
    """Where a login's files are: its person's home, or ``account``'s folder."""
    return Path.home() if account is None else account.folder


def rooted(path: Path, account: Account | None = None) -> Path:
    """``path``, a place of its person's home, where ``account`` holds it; itself for theirs."""
    return path if account is None else account.folder / path.relative_to(Path.home())


def folder(word: str, account: Account | None = None) -> Path:
    """The folder of the copies of the harness ``word``'s login, or of its ``account``'s."""
    return ROOT.expanduser() / (word if account is None else f"{word}@{account.name}")


def folders(login: Sequence[str], account: Account | None = None) -> tuple[Path, ...]:
    """The folders of ``login``, each named ending in ``/``, where ``account`` holds them."""
    return tuple(
        rooted(Path(entry).expanduser(), account) for entry in login if entry.endswith("/")
    )


def copies(word: str, login: Sequence[str], account: Account | None = None) -> dict[Path, Path]:
    """Each file of ``login`` whose folder its person's home (or ``account``'s folder) holds, and
    its copy."""
    base, held = home(account), folder(word, account)
    files = (
        rooted(Path(entry).expanduser(), account) for entry in login if not entry.endswith("/")
    )
    return {path: held / path.relative_to(base) for path in files if path.parent.is_dir()}


def places(word: str, login: Sequence[str], account: Account | None = None) -> dict[Path, Path]:
    """Each place of its person's home that a lab's home shows a copy at, and what it shows: the
    folder of a file of ``login`` as the copy's folder, or a file at the home's top as its copy;
    of ``account``'s login where given, at the place its person's own would be."""
    found, base, person = {}, home(account), Path.home()
    for theirs, ours in copies(word, login, account).items():
        mine = person / theirs.relative_to(base)
        top = mine.parent == person
        found[mine if top else mine.parent] = ours if top else ours.parent
    return found


def keep(word: str, login: Sequence[str], account: Account | None = None) -> None:
    """Each copy of the harness ``word``'s ``login`` (``account``'s, where given) in step with its
    file, once."""
    held = folder(word, account)
    held.mkdir(mode=0o700, parents=True, exist_ok=True)
    for theirs, ours in copies(word, login, account).items():
        ours.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Its agents write its folder: a copy they lead elsewhere by a link is not read.
        if ours.resolve().is_relative_to(held.resolve()):
            _kept(theirs.resolve(), ours)


def _kept(theirs: Path, ours: Path) -> None:
    """The newer of ``theirs`` and ``ours`` written over the other where they differ; nothing
    where ``theirs`` is not there."""
    try:
        mine, at = theirs.read_bytes(), theirs.stat().st_mtime_ns
    except FileNotFoundError:
        return
    try:
        copy, copied = ours.read_bytes(), ours.stat().st_mtime_ns
    except FileNotFoundError:
        copy, copied = None, 0
    if copy == mine:
        return
    if copy is None or at >= copied:
        _written(ours, mine)
    else:
        _written(theirs, copy)


def _written(path: Path, data: bytes) -> None:
    """``data`` at ``path``, by a file of its person's alone renamed over it."""
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


__all__ = [
    "ROOT",
    "SECONDS",
    "Account",
    "copies",
    "folder",
    "folders",
    "home",
    "keep",
    "places",
    "rooted",
]
