"""A harness's login as its agents on this computer hold it.

Its person's own login, in their home, is held as a copy: each file of it a copy in a folder of
Durin's own for that harness (``ROOT/WORD``), at its place in its person's home, shared by every
agent of the harness here, so that they refresh it under the harness's own locks. A lab's home
shows the copy's folder where its person's would be, and its own folder links the copy
(``durin.harness.harnesses``), so that a harness that saves its login by renaming a new file over it
does so in the copy's folder, which its sandbox lets it write whole (``durin.computer.sandbox``),
and nothing else of its person's folder, their settings, servers or rules, is shown or written.
A login that is a folder, named ending in ``/``, is its person's own, which the sandbox lets it
reach whole.

Any other login is an ``Account``: a name, and a folder of its own that holds that login where its
person's home holds theirs (``~/.codex/auth.json`` at ``FOLDER/.codex/auth.json``), as the
harness's own program writes it when it signs in with that folder as its home. Its labs run on that
folder itself: a lab's home shows its entries where its person's home would show theirs
(``shown``) and its sandbox lets it write the folder whole, so that the one program signs in,
refreshes its token and runs there, whatever files it keeps its login in, nothing of the login
passing through Durin and no copy of it made.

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
# The folders of a home that every program keeps its own in: an account's are shown entry by entry
# beside its person's (``shown``), not in place of theirs.
SHARED = frozenset(
    {
        ".cache",
        ".config",
        ".local",
        ".local/share",
        ".local/state",
        "Library",
        "Library/Application Support",
        "Library/Caches",
        "Library/Preferences",
    }
)


@dataclass(frozen=True, slots=True)
class Account:
    """A login of a harness in a folder of its own: its ``name``, and the ``folder`` that holds it
    where its person's home holds theirs."""

    name: str
    folder: Path


def home(account: Account | None = None) -> Path:
    """Where a login's files are: its person's home, or ``account``'s folder."""
    return Path.home() if account is None else account.folder


def rooted(path: Path, account: Account | None = None) -> Path:
    """``path``, a place of its person's home, where ``account`` holds it; itself for theirs."""
    return path if account is None else account.folder / path.relative_to(Path.home())


def shown(account: Account) -> dict[Path, Path]:
    """Each place of its person's home where a lab's home shows ``account``'s folder, and what it
    shows: each entry of the folder at its place, whatever it is, but a folder every program keeps
    its own in (``SHARED``), whose entries are shown so in turn."""
    found: dict[Path, Path] = {}

    def entries(folder: Path) -> None:
        for entry in sorted(folder.iterdir()) if folder.is_dir() else ():
            relative = entry.relative_to(account.folder)
            if relative.as_posix() in SHARED and entry.is_dir() and not entry.is_symlink():
                entries(entry)
            else:
                found[Path.home() / relative] = entry

    entries(account.folder)
    return found


def folder(word: str) -> Path:
    """The folder of the copies of the harness ``word``'s login, its person's own."""
    return ROOT.expanduser() / word


def folders(login: Sequence[str]) -> tuple[Path, ...]:
    """The folders of ``login``, each named ending in ``/``."""
    return tuple(Path(entry).expanduser() for entry in login if entry.endswith("/"))


def copies(word: str, login: Sequence[str]) -> dict[Path, Path]:
    """Each file of ``login`` whose folder its person's home holds, and its copy."""
    held = folder(word)
    files = (Path(entry).expanduser() for entry in login if not entry.endswith("/"))
    return {path: held / path.relative_to(Path.home()) for path in files if path.parent.is_dir()}


def places(word: str, login: Sequence[str]) -> dict[Path, Path]:
    """Each place of its person's home that a lab's home shows a copy at, and what it shows: the
    folder of a file of ``login`` as the copy's folder; and a file at the home's top, or in a
    folder that holds another file's folder, as its copy alone, so that the rest of that folder
    is not the copies' (Antigravity's ``~/.gemini/antigravity-unified-session`` beside its
    ``~/.gemini/antigravity-cli``)."""
    found, person, held = {}, Path.home(), copies(word, login)
    folders = {theirs.parent for theirs in held}
    for theirs, ours in held.items():
        alone = theirs.parent == person or any(
            folder != theirs.parent and folder.is_relative_to(theirs.parent) for folder in folders
        )
        found[theirs if alone else theirs.parent] = ours if alone else ours.parent
    return found


def keep(word: str, login: Sequence[str]) -> None:
    """Each copy of the harness ``word``'s ``login`` in step with its file, once."""
    held = folder(word)
    held.mkdir(mode=0o700, parents=True, exist_ok=True)
    for theirs, ours in copies(word, login).items():
        ours.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Its agents write its folder: a copy they lead elsewhere by a link is not read.
        if ours.resolve().is_relative_to(held.resolve()):
            _kept(theirs.resolve(), ours)


def returned(here: Path, source: Path) -> None:
    """``here``, a file of a login that a harness saved by a rename over the link to ``source`` laid
    there, back at ``source`` where it is the newer of the two, and the link laid again."""
    at = here.stat().st_mtime_ns
    if not os.path.lexists(source) or at >= source.lstat().st_mtime_ns:
        _written(source, here.read_bytes(), at)
    link = here.with_name(f".{here.name}.{os.getpid()}")
    link.symlink_to(source)
    os.replace(link, here)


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
        _written(ours, mine, at)
    else:
        _written(theirs, copy, copied)


def _written(path: Path, data: bytes, at: int) -> None:
    """``data``, last changed ``at``, at ``path``, by a file of its person's alone renamed over it:
    a token stays as old as it is, so that one renewed since elsewhere is still the newer."""
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
        os.utime(temporary, ns=(at, at))
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


__all__ = [
    "ROOT",
    "SECONDS",
    "SHARED",
    "Account",
    "copies",
    "folder",
    "folders",
    "home",
    "keep",
    "places",
    "returned",
    "rooted",
    "shown",
]
