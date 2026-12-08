"""A harness's login as its agents on this computer hold it: each file of it a copy in a folder of
Durin's own for that harness (``ROOT/WORD``), at its place in its person's home, shared by every
agent of the harness here, so that they refresh it under the harness's own locks.

A lab's home shows the copy's folder where its person's would be, and its own folder links the copy
(``durin.harness.harnesses``), so that a harness that saves its login by renaming a new file over it
does so in the copy's folder, which its sandbox lets it write whole (``durin.computer.sandbox``),
and nothing else of its person's folder, their settings, servers or rules, is shown or written.
A login that is a folder, named ending in ``/``, is its person's own, which the sandbox lets it
reach whole.

``keep`` holds each copy in step with its person's file: the newer of the two, where they differ,
written over the other, never removing either and never making their person's, so a token their
own harness refreshes reaches the agents and one an agent refreshes reaches them. The host keeps
every added harness's each ``SECONDS``, and each start of a harness keeps its own first."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

ROOT = Path("~/.local/state/durin/logins")
SECONDS = 1.0


def folder(word: str) -> Path:
    """The folder of the copies of the harness ``word``'s login."""
    return ROOT.expanduser() / word


def folders(login: Sequence[str]) -> tuple[Path, ...]:
    """The folders of ``login``, each named ending in ``/``."""
    return tuple(Path(entry).expanduser() for entry in login if entry.endswith("/"))


def copies(word: str, login: Sequence[str]) -> dict[Path, Path]:
    """Each file of ``login`` whose folder its person's home holds, and its copy."""
    home, held = Path.home(), folder(word)
    files = (Path(entry).expanduser() for entry in login if not entry.endswith("/"))
    return {path: held / path.relative_to(home) for path in files if path.parent.is_dir()}


def places(word: str, login: Sequence[str]) -> dict[Path, Path]:
    """Each place of its person's home that a lab's home shows a copy at, and what it shows: the
    folder of a file of ``login`` as the copy's folder, or a file at the home's top as its copy."""
    found, home = {}, Path.home()
    for theirs, ours in copies(word, login).items():
        top = theirs.parent == home
        found[theirs if top else theirs.parent] = ours if top else ours.parent
    return found


def keep(word: str, login: Sequence[str]) -> None:
    """Each copy of the harness ``word``'s ``login`` in step with its person's file, once."""
    held = folder(word)
    held.mkdir(mode=0o700, parents=True, exist_ok=True)
    for theirs, ours in copies(word, login).items():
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


__all__ = ["ROOT", "SECONDS", "copies", "folder", "folders", "keep", "places"]
