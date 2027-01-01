"""What the two ends of a session's frames, our end's session and the computer's
(``durin.computer.host``), agree on: the carriage of frames between them (``Frames``), how a frame
carries bytes (``encoded``, ``decoded``), and which of a session's files come up from the computer
(``up_files``: those of its folder that ``comes_up`` names, and its lab's reflogs).

Our end's side of the files is here too, so that it goes by the same names: what it lays on the
computer (``laid``, then ``going`` for each file the computer lacks, and ``sent_back`` for what a
work command's job made), what it says it holds as a computer starts again (``held``), and the
boundary that what comes up is written through (``Receiver``)."""

from __future__ import annotations

import base64
import hashlib
import os
from collections.abc import Collection, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from durin import _json as json
from durin.harness import adapter
from durin.session import lab_cli, mask
from durin.session.session_program import ROOMS, SCOPE, SENT, Message, Session, program_of
from durin.session.telemetry import TELEMETRY

# The texts our side sends a session, which our end writes and the computer never sends back.
OURS = ("prompt.txt", "charter.txt", "task-brief.txt", "instructions.txt")
# What an end took of a session's folder before its ``open`` said which it takes (``up``) beside its
# program's inputs and what its seal keeps of its home: its program's stream and errors, its
# retries, its rooms and what they used, its command, and each message sent after the first, which
# our end checks is one it sent. A host sends that end no other, since its boundary refuses one it
# does not know and ends the session.
BEFORE_UP = (
    "events.jsonl",
    "stderr.log",
    "lab-retries.jsonl",
    ROOMS,
    "lab-resources.json",
    "command.json",
    SENT,
)
# What comes up of it to our end: those, of a walled lab alone, its room's holder as the turn runs,
# which our end reads the room's memory by, what its computer masked (`durin.session.mask`), and
# what it has used and done so far (`durin.session.telemetry`).
UP = (*BEFORE_UP, SCOPE, mask.MASKED, TELEMETRY)
# The largest file our end lays on a computer in a frame; a larger one goes by its link.
INLINE = 2**20
# The folder of a session's, at our end, of what came up that our end has no name for.
UNKNOWN = "unknown"


class Frames(Protocol):
    """One carriage of frames between our end and a computer, each frame a JSON document."""

    @property
    def there(self) -> bool:
        """Whether the computer is connected now, as the relay last said to our end."""

    async def send(self, frame: Mapping[str, Any]) -> None: ...

    async def receive(self) -> dict[str, Any]: ...

    async def close(self) -> None:
        """No more frames of the session: what it took is had (``durin.rosadelmar.relay``)."""


def encoded(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decoded(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def comes_up(name: str, program: adapter.Adapter, up: Collection[str] = UP) -> bool:
    """Whether a file of a session's folder, by its path in it, comes up from the computer: a name
    of ``up``, the names of ``UP`` its end takes, or of its program's inputs, or what its seal keeps
    of its home, and never one of ``OURS``."""
    if name in OURS:
        return False
    return (
        name in up
        or name in program.inputs
        or any(
            name.startswith(entry) if entry.endswith("/") else name == entry
            for entry in program.kept
        )
    )


def lab_git(session: Session) -> Path | None:
    """The ``.git`` of a lab's folder, of which its reflogs come up (``reflog``), or None for a
    single-shot session."""
    return None if session.lab is None else (session.directory / "lab").resolve() / ".git"


def reflog(name: str) -> bool:
    """Whether a file of a lab's ``.git``, by its path in it, comes up from its computer: its
    ``HEAD``'s reflog and each branch's, which our end's trace, its run's repository and its archive
    read. The rest stays there: its commits reach the island's repository by its pushes."""
    return name == "logs/HEAD" or name.startswith("logs/refs/heads/")


def up_files(session: Session, root: Path, up: Collection[str] = UP) -> Iterator[tuple[str, Path]]:
    """The files of a session that come up from its computer, as an end holds them under its
    ``root``, each by its path under it: those of the session's folder that come up to an end that
    takes ``up`` (``comes_up``), but its helpers' threads (``Adapter.helpers``), and its lab's
    reflogs (``reflog``)."""
    program = program_of(session)
    directory = session.directory
    for path in _files(directory):
        name = path.relative_to(directory)
        if comes_up(name.as_posix(), program, up) and program.helpers not in name.parts:
            yield path.relative_to(root).as_posix(), path
    git = lab_git(session)
    if git is not None and (git / "logs").is_dir():
        for path in _files(git / "logs"):
            if reflog(path.relative_to(git).as_posix()):
                yield path.relative_to(root).as_posix(), path


def _files(top: Path) -> Iterator[Path]:
    """The regular files under ``top``, no link followed."""
    for folder, _names, files in os.walk(top):
        for name in files:
            path = Path(folder) / name
            if not path.is_symlink() and path.is_file():
                yield path


class LargeStore(Protocol):
    """Where our end's large files go for a computer to fetch: its run's store."""

    def large(self, paths: Mapping[Path, str | None]) -> dict[Path, dict[str, Any]]:
        """Each of ``paths`` as it goes down in place of its bytes, its link, given the SHA-256 its
        view names it by, or None where nothing named it yet."""


class Refused(Exception):
    """A frame from the computer that the boundary refuses, with why."""


def taken(session: Session) -> tuple[str, ...]:
    """The names this end takes of ``session``, those of ``UP`` and ``TELEMETRY``: its room's
    holder of a walled lab's alone, since a computer whose lab runs in no room of ours would name a
    process here for this end to read."""
    walled = session.lab is not None and session.lab.walled
    return tuple(name for name in dict.fromkeys((*UP, TELEMETRY)) if walled or name != SCOPE)


def held(session: Session, root: Path) -> dict[str, list[Any]]:
    """What this end holds of the files that come up of a session: each one's size and digest."""
    found = {}
    for name, path in up_files(session, root, taken(session)):
        data = path.read_bytes()
        found[name] = [len(data), hashlib.sha256(data).hexdigest()]
    return found


def laid(
    session: Session,
    root: Path,
    here: Collection[Path] = (),
    views: Mapping[Path, Mapping[str, Mapping[str, Any]]] | None = None,
    written: Collection[Path] = (),
) -> list[dict[str, Any]]:
    """The folders a session works in, under ``root``, as ``open`` lists them for the computer:
    its own, its lab's, and every folder its lab is granted, less the folders ``here`` names, which
    nothing on the computer reads; and each of the ``views`` its lab reads through a link of this
    end's at a place under ``root``, laid in the link's place: its files, read through the link,
    named by their rows, ``{"size", "sha256"}`` by each one's path below the place, as the view's
    producer named them, and never hashed here. Each entry is a folder, a file with its mode and
    size, a view's read-only and with its SHA-256, one of the folders ``written`` names, which this
    end writes, with its time here (``stamp``, in nanoseconds), or a link, whose target under
    ``root`` is given relative to it. For an unwalled lab, on its person's computer, a link to a
    place of this machine outside ``root`` names nothing there and is left out: a groupmate's
    ``inputs/`` links, which its own open lays there as folders, and a link laid first would be in
    their way; the run machine's own host reads them where they lead. No byte of a file is read
    here: one goes once the computer lacks it (``going``)."""
    views = views or {}
    folders = [session.directory]
    if session.lab is not None:
        folders += [(session.directory / "lab").resolve(), *session.lab.readable]
        folders += session.lab.writable
    folders = [path for path in dict.fromkeys(folders) if path.is_relative_to(root)]
    tops = [
        path for path in folders if not any(path.is_relative_to(o) and path != o for o in folders)
    ]
    away = session.lab is not None and not session.lab.walled
    entries = [entry for top in tops for entry in _walk(top, root, (*here, *views), written, away)]
    for place, rows in views.items():
        below = place.relative_to(root)
        entries.append({"path": str(below), "type": "folder"})
        entries += [
            {"path": str(below / name), "type": "file", "mode": 0o444, **row}
            for name, row in sorted(rows.items())
        ]
    return entries


def going(
    entries: list[dict[str, Any]], root: Path, store: LargeStore | None = None
) -> list[dict[str, Any]]:
    """Each file of ``entries`` as it goes down, by its path under ``root``: its bytes, or with a
    ``store`` a file over ``INLINE`` bytes as its link (``LargeStore.large``), by its view's SHA-256
    where its entry gives one."""
    large = {
        root / entry["path"]: entry.get("sha256")
        for entry in entries
        if entry["type"] == "file" and store is not None and entry["size"] > INLINE
    }
    linked = store.large(large) if store is not None and large else {}
    return [entry if entry["type"] != "file" else _down(entry, root, linked) for entry in entries]


def _down(entry: Mapping[str, Any], root: Path, linked: Mapping[Path, Any]) -> dict[str, Any]:
    path = root / entry["path"]
    kept = {key: value for key, value in entry.items() if key != "size"}
    return {**kept, **(linked.get(path) or {"data": encoded(path.read_bytes())})}


def _walk(
    top: Path,
    root: Path,
    left: Collection[Path] = (),
    stamped: Collection[Path] = (),
    away: bool = False,
) -> Iterator[dict[str, Any]]:
    """What ``laid`` lays of the folder ``top``, but for the folders it ``left``, each file of the
    folders ``stamped`` names with its time, and, ``away`` on another computer, no link to a place
    of this machine outside ``root``."""
    if top.is_symlink() or not top.exists() or top in left:
        return
    for folder, names, found in os.walk(top):
        here = Path(folder)
        names[:] = [name for name in names if here / name not in left]
        yield {"path": str(here.relative_to(root)), "type": "folder"}
        for name in sorted([*names, *found]):
            path = here / name
            if path.is_symlink():
                target = Path(os.readlink(path))
                rooted = target.is_absolute() and target.is_relative_to(root)
                if away and target.is_absolute() and not rooted:
                    continue
                yield {
                    "path": str(path.relative_to(root)),
                    "type": "link",
                    "target": str(target.relative_to(root) if rooted else target),
                    "rooted": rooted,
                }
            elif path.is_file():
                status = path.stat()
                yield {
                    "path": str(path.relative_to(root)),
                    "type": "file",
                    "mode": status.st_mode & 0o777,
                    "size": status.st_size,
                    **(
                        {"stamp": status.st_mtime_ns}
                        if any(path.is_relative_to(folder) for folder in stamped)
                        else {}
                    ),
                }


def sent_back(
    line: bytes, folder: Path | None, root: Path, store: LargeStore | None = None
) -> tuple[list[dict[str, Any]], bytes]:
    """What a line lays on the computer, a line of a work command's call or of a reply, and the
    line as the computer's client or its lab reads it: each file the line names of what a job made
    (``lab_cli.sent_back``), laid at its place under ``root`` and never one outside it, and each
    place given from the lab's ``folder``, which the client joins to its own and from which the lab
    works. A file gone since the line was written, as a push's copy goes when the next replaces it,
    is not laid, and its client says so or lays it from a later line. A place given already from
    the lab's folder, a relative one, is the computer's own, where a job its computer ran left what
    it made (``durin.session.jobs``): nothing of it goes down."""
    try:
        said = json.loads(line)
    except ValueError:
        return [], line
    places = [
        (document, place, names)
        for document, place, names in lab_cli.sent_back(said)
        if isinstance(document[place], str) and os.path.isabs(document[place])
    ]
    if folder is None or not places:
        return [], line
    entries, root = [], root.resolve()
    for document, place, names in places:
        kept = Path(document[place]).resolve()
        for name in names:
            path = kept / name
            inside = path.parent.resolve().is_relative_to(root)
            if inside and path.is_file() and not path.is_symlink():
                status = path.stat()
                below = str((path.parent.resolve() / path.name).relative_to(root))
                mode = status.st_mode & 0o777
                entries.append(
                    {"path": below, "type": "file", "mode": mode, "size": status.st_size}
                )
        document[place] = os.path.relpath(kept, folder)
    try:
        lay = going(entries, root, store)
    except OSError:
        lay = []
    ending = b"\n" if line.endswith(b"\n") else b""
    return lay, json.dumps(said, ensure_ascii=False).encode() + ending


class Receiver:
    """What comes up from the computer, written through a boundary: a file of the session's folder
    that comes up (``comes_up``) or a reflog of its lab's (``reflog``), never through a link; an
    append that continues what this end holds; each message sent after the first one this end
    sent, or the session's ``retry`` or ``restart``; and at most ``budget_bytes`` held in all, the
    budget of a lab's evidence on the run machine. A change it refuses raises ``Refused``. Any other
    file of a lab's ``.git`` is dropped and never written."""

    def __init__(self, session: Session, root: Path, budget_bytes: int) -> None:
        self.root, self.budget_bytes = root, budget_bytes
        self.program, self.up = program_of(session), taken(session)
        self.directory = session.directory.relative_to(root)
        git = lab_git(session)
        self.git = None if git is None or not git.is_relative_to(root) else git.relative_to(root)
        self.held = 0
        # The messages this end sent after the first, as ``SENT`` holds them, each by its digest: a
        # lab that is woken for weeks is sent thousands.
        given = (session.retry, session.restart)
        self.messages = {_said(message) for message in given if message is not None}

    def sent(self, message: Message) -> None:
        self.messages.add(_said(message))

    def write(self, changes: list[Mapping[str, Any]]) -> None:
        for change in changes:
            path = self._path(change["path"])
            if path is None:
                continue
            if "offset" in change and not change.get("removed"):
                self._append(change, path)
                continue
            old = path.read_bytes() if path.is_file() else b""
            new = b"" if change.get("removed") else _given(change, "whole")
            if path.name == SENT and path.parent == self.root / self.directory:
                self._said(old, new)
            self._hold(len(new) - len(old))
            if change.get("removed"):
                path.unlink(missing_ok=True)
            elif new == old and path.is_file():
                continue
            elif path.is_file() and new.startswith(old) and path.stat().st_nlink == 1:
                # What only goes on is appended where it lies, so a reader of a file as it grows,
                # a page's, reads on: an empty file's first bytes too, as a turn's events come up
                # empty before its program says its first line.
                with path.open("ab") as file:
                    file.write(new[len(old) :])
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                # Anything else is a new file in its place, never written through a hard link
                # another name holds, and a reader reads the file whole as it was or as it is.
                written = path.with_name(f".{path.name}.up")
                written.write_bytes(new)
                written.replace(path)

    def _append(self, change: Mapping[str, Any], path: Path) -> None:
        """What was added to a file this end holds, where its size is the offset it goes on at,
        appended with no byte of the file read, since a long session's is large and grows often,
        but where another name holds it or it is the messages it checks."""
        held = path.stat().st_size if path.is_file() else 0
        if change["offset"] != held:
            raise Refused(f"{change['path']} goes on at {change['offset']}, not {held}")
        added = _given(change, "data")
        checked = path.name == SENT and path.parent == self.root / self.directory
        if checked:
            self._said(b"", added)
        self._hold(len(added))
        if not added:
            return
        if path.is_file() and path.stat().st_nlink == 1:
            # What only goes on is appended where it lies, so a reader of a file as it grows,
            # a page's, reads on, from an empty file too.
            with path.open("ab") as file:
                file.write(added)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        # A new file in its place, never written through a hard link another name holds.
        written = path.with_name(f".{path.name}.up")
        written.write_bytes((path.read_bytes() if held else b"") + added)
        written.replace(path)

    def _hold(self, count: int) -> None:
        """``count`` bytes more held, within the session's budget."""
        self.held += count
        if self.held > self.budget_bytes:
            raise Refused(f"the session holds more than its {self.budget_bytes} bytes")

    def _path(self, name: str) -> Path | None:
        """Where the file ``name`` is written, or None for a file of a lab's ``.git`` that is no
        reflog, which is dropped; a file of the session's folder our end has no name for is written
        under ``UNKNOWN``."""
        relative = PurePosixPath(name)
        if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
            raise Refused(f"{name} is not a path under the run's sessions")
        # Its lab's .git first: a session's folder may hold its lab's.
        if self.git is not None and relative.is_relative_to(self.git):
            if not reflog(relative.relative_to(self.git).as_posix()):
                return None
        elif relative.is_relative_to(self.directory):
            inside = str(relative.relative_to(self.directory))
            if inside in OURS:
                raise Refused(f"{name} is a file of ours, which never comes up")
            if inside in UP and inside not in self.up:
                raise Refused(f"{name} is no file this session's end takes")
            if not comes_up(inside, self.program, self.up):
                # A file a newer computer sends: kept as unknown, which the trace counts.
                relative = self.directory / UNKNOWN / inside
        else:
            raise Refused(f"{name} is in neither the session's folder nor its lab's .git")
        path = self.root
        for part in relative.parts:
            path = path / part
            if path.is_symlink():
                raise Refused(f"{name} goes through a link")
        return path

    def _said(self, old: bytes, new: bytes) -> None:
        if not new.startswith(old):
            raise Refused(f"{SENT} is rewritten")
        for line in filter(None, new[len(old) :].split(b"\n")):
            try:
                row = json.loads(line)
                parts, switch = _parts(row.get("parts")), _switch(row.get("switch"))
                said = _digest(row.get("kind"), parts, switch)
            except (AttributeError, TypeError, ValueError):
                raise Refused(f"{SENT} holds a line that is no message") from None
            if said not in self.messages:
                raise Refused(f"{SENT} holds a message our end did not send")


def _given(change: Mapping[str, Any], key: str) -> bytes:
    """The bytes a change that came up holds at ``key``."""
    try:
        return decoded(change[key])
    except (KeyError, TypeError, ValueError):
        raise Refused(f"{change['path']} came with no bytes to write") from None


def _said(message: Message) -> bytes:
    return _digest(message.kind, message.parts, message.switch)


def _digest(*said: Any) -> bytes:
    return hashlib.sha256(repr(said).encode()).digest()


def _parts(parts: Any) -> tuple[tuple[str, str], ...]:
    return tuple(tuple(part) for part in parts or ())


def _switch(switch: Any) -> tuple[Any, Any] | None:
    """A sent line's switch as ``Message.switch`` holds it, so that a switch our end did not send
    is a message it did not send."""
    return None if not isinstance(switch, dict) else (switch.get("model"), switch.get("effort"))


__all__ = [
    "BEFORE_UP",
    "INLINE",
    "OURS",
    "UNKNOWN",
    "UP",
    "Frames",
    "LargeStore",
    "Receiver",
    "Refused",
    "comes_up",
    "decoded",
    "encoded",
    "going",
    "held",
    "lab_git",
    "laid",
    "reflog",
    "sent_back",
    "taken",
    "up_files",
]
