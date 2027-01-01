"""A session's files between its two ends (``durin.session.frames``): what our end lays on the
computer, and what comes up from it, written through a boundary that an agent's computer, which our
end does not trust, cannot make write anywhere else, or anything it was not to."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from durin import _json as json
from durin.computer.host import _Sender
from durin.session import frames
from durin.session.frames import Receiver, Refused, encoded
from durin.session.session_program import SCOPE, SENT, Lab, Message, Network, Session

WAKE = Message("wake", (("words", "Go on: "), ("data", "é")), ("new", None))
RETRY = Message("retry", (("words", "Again."),))


def _session(root: Path, *, walled: bool = False, **given) -> Session:
    (root / "ada/lab/.git/logs/refs/heads").mkdir(parents=True)
    lab = Lab(Network(()), given.pop("readable", ()), {}, 100, 2**30, walled=walled)
    return Session(root / "ada", "m", None, "Go.", lab=lab, harness="codex", retry=RETRY, **given)


@pytest.fixture
def ours(tmp_path) -> Session:
    return _session(tmp_path / "ours")


def _receiver(session: Session, budget: int = 2**20) -> Receiver:
    return Receiver(session, session.directory.parent, budget)


def _whole(path: str, data: bytes = b"x") -> dict:
    return {"path": path, "whole": encoded(data)}


def _line(message: Message) -> bytes:
    return json.dumps(message.document).encode() + b"\n"


def test_what_a_computer_sends_is_what_our_end_then_holds(tmp_path, ours):
    """As it grows, is written again and goes; and a computer that starts again, told what our end
    holds, sends on from there."""
    there = _session(tmp_path / "there")
    root, receiver = there.directory.parent, _receiver(ours)
    up = frames.taken(there)
    sender = _Sender(there, root, up=up)
    events, head = there.directory / "events.jsonl", there.directory / "lab/.git/logs/HEAD"
    sent = there.directory / SENT

    def same() -> bool:
        receiver.write(sender.changes(final=True))
        held = frames.held(ours, ours.directory.parent)
        assert receiver.held == sum(size for size, _digest in held.values())
        return held == frames.held(there, root)

    events.write_bytes(b"one\n")
    head.write_bytes(b"0 1 first\n")
    sent.write_bytes(_line(RETRY))
    (there.directory / "lab/.git/config").write_text("the computer's own")
    assert same()
    receiver.sent(WAKE)
    with events.open("ab") as file:
        file.write(b"two\n")
    with sent.open("ab") as file:
        file.write(_line(WAKE))
    assert same()
    assert (ours.directory / SENT).read_bytes() == _line(RETRY) + _line(WAKE)
    sender = _Sender(there, root, frames.held(ours, ours.directory.parent), up)
    assert sender.changes(final=True) == []
    with events.open("ab") as file:
        file.write(b"three\n")
    head.write_bytes(b"0 2 written again\n")
    (there.directory / "stderr.log").write_bytes(b"said")
    assert same()
    (there.directory / "stderr.log").unlink()
    assert same()
    assert not (ours.directory / "lab/.git/config").exists()


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "ada/../bob/events.jsonl",
        "bob/events.jsonl",
        "ada/lab/work.py/../../../out",
        "ada/prompt.txt",
        # Of an agent in no wall of ours, a process for our end to read.
        f"ada/{SCOPE}",
    ],
)
def test_a_path_our_end_does_not_take_is_refused(ours, path):
    with pytest.raises(Refused):
        _receiver(ours).write([_whole(path)])


def test_a_walled_sessions_scope_is_taken(tmp_path):
    session = _session(tmp_path / "ours", walled=True)
    _receiver(session).write([_whole(f"ada/{SCOPE}", b"{}")])
    assert (session.directory / SCOPE).read_bytes() == b"{}"


def test_a_file_our_end_has_no_name_for_is_kept_apart_and_gits_own_is_dropped(ours):
    receiver = _receiver(ours)
    receiver.write([_whole("ada/new/thing.json", b"{}"), _whole("ada/lab/.git/hooks/post-commit")])
    assert (ours.directory / "unknown/new/thing.json").read_bytes() == b"{}"
    assert not (ours.directory / "new").exists()
    assert not (ours.directory / "lab/.git/hooks").exists()
    assert receiver.held == 2


def test_nothing_is_written_through_a_link(ours, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (ours.directory / "events.jsonl").symlink_to(outside / "events.jsonl")
    (ours.directory / "unknown").symlink_to(outside)
    for path in ("ada/events.jsonl", "ada/thing"):
        with pytest.raises(Refused, match="link"):
            _receiver(ours).write([_whole(path)])
    assert list(outside.iterdir()) == []


def test_a_name_held_elsewhere_keeps_its_bytes_and_a_growing_file_its_place(ours, tmp_path):
    """An archive may hold a file by a hard link; and a page reads a file on as it grows."""
    receiver, path = _receiver(ours), ours.directory / "events.jsonl"
    receiver.write([_whole("ada/events.jsonl", b"one")])
    place = path.stat().st_ino
    receiver.write([{"path": "ada/events.jsonl", "offset": 3, "data": encoded(b"two")}])
    receiver.write([_whole("ada/events.jsonl", b"onetwothree")])
    assert (path.read_bytes(), path.stat().st_ino) == (b"onetwothree", place)
    kept = tmp_path / "kept"
    for change in (
        {"path": "ada/events.jsonl", "offset": 11, "data": encoded(b"four")},
        _whole("ada/events.jsonl", b"onetwothreefourfive"),
        _whole("ada/events.jsonl", b"other"),
    ):
        before = path.read_bytes()
        kept.unlink(missing_ok=True)
        os.link(path, kept)
        receiver.write([change])
        assert kept.read_bytes() == before != path.read_bytes()
    assert path.read_bytes() == b"other"
    assert receiver.held == 5
    assert not list(ours.directory.glob(".*.up"))


@pytest.mark.parametrize(
    "change",
    [
        {"offset": 2, "data": encoded(b"on")},
        {"offset": 3},
        {"offset": 3, "data": "not base64!"},
        {"whole": encoded(b"more than the ten")},
        {"offset": 3, "data": encoded(b"12345678")},
    ],
)
def test_a_change_that_does_not_go_on_or_goes_past_the_budget_writes_nothing(ours, change):
    receiver = _receiver(ours, budget=10)
    receiver.write([_whole("ada/events.jsonl", b"one")])
    with pytest.raises(Refused):
        receiver.write([{"path": "ada/events.jsonl", **change}])
    assert (ours.directory / "events.jsonl").read_bytes() == b"one"


@pytest.mark.parametrize(
    "line",
    [
        _line(WAKE),
        _line(Message(RETRY.kind, RETRY.parts, ("other", None))),
        b"[]\n",
        b"no message\n",
    ],
)
def test_what_an_agent_was_told_is_only_what_our_end_sent(ours, line):
    receiver, path = _receiver(ours), f"ada/{SENT}"
    receiver.write([_whole(path, _line(RETRY))])
    for change in (
        _whole(path, _line(RETRY) + line),
        {"path": path, "offset": len(_line(RETRY)), "data": encoded(line)},
        _whole(path, b""),
        {"path": path, "removed": True},
    ):
        with pytest.raises(Refused):
            receiver.write([change])
    assert (ours.directory / SENT).read_bytes() == _line(RETRY)


class _Store:
    def __init__(self) -> None:
        self.asked: dict[Path, str | None] = {}

    def large(self, paths):
        self.asked |= paths
        return {path: {"file": path.name} for path in paths}


def test_an_open_lists_a_sessions_folders_and_a_file_goes_by_its_size(tmp_path, monkeypatch):
    monkeypatch.setattr(frames, "INLINE", 4)
    root, outside = tmp_path / "ours", tmp_path / "data"
    board, here, inputs = root / "board", root / "island", root / "ada/lab/inputs"
    session = _session(root, readable=(board, board / "replies", here, tmp_path / "elsewhere"))
    for folder in (board / "replies", here, outside):
        folder.mkdir(parents=True)
    (here / "left").write_text("no")
    (outside / "a.bin").write_bytes(b"large one")
    (board / "small").write_bytes(b"1234")
    (board / "small").chmod(0o640)
    (board / "replies/large").write_bytes(b"12345")
    (board / "near").symlink_to(root / "ada")
    (board / "beside").symlink_to("small")
    (board / "far").symlink_to(outside)
    inputs.symlink_to(outside)
    views = {inputs: {"a.bin": {"size": 9, "sha256": "ab"}}}
    entries = frames.laid(session, root, (here,), views, (board / "replies",))
    assert len({entry["path"] for entry in entries}) == len(entries)
    found = {entry.pop("path"): entry for entry in map(dict, entries)}
    assert not any(path.startswith("island") for path in found)
    stamp = (board / "replies/large").stat().st_mtime_ns
    mode = (board / "replies/large").stat().st_mode & 0o777
    assert {path: entry for path, entry in found.items() if path.startswith("board")} == {
        "board": {"type": "folder"},
        "board/replies": {"type": "folder"},
        "board/small": {"type": "file", "mode": 0o640, "size": 4},
        "board/replies/large": {"type": "file", "mode": mode, "size": 5, "stamp": stamp},
        "board/near": {"type": "link", "target": "ada", "rooted": True},
        "board/beside": {"type": "link", "target": "small", "rooted": False},
    }
    assert found["ada/lab/inputs"] == {"type": "folder"}
    view = {"type": "file", "mode": 0o444, "size": 9, "sha256": "ab"}
    assert found["ada/lab/inputs/a.bin"] == view

    store = _Store()
    going = {entry["path"]: entry for entry in frames.going(entries, root, store)}
    assert store.asked == {inputs / "a.bin": "ab", board / "replies/large": None}
    assert going["board/small"]["data"] == encoded(b"1234")
    assert going["board/replies/large"]["file"] == "large"
    assert not any("size" in entry for entry in going.values())
    inline = {entry["path"]: entry for entry in frames.going(entries, root)}
    assert inline["ada/lab/inputs/a.bin"]["data"] == encoded(b"large one")


def test_a_walled_agents_links_out_of_the_run_are_laid(tmp_path):
    """Its host is the run's own machine, where they lead somewhere."""
    session = _session(tmp_path / "ours", walled=True)
    (session.directory / "out").symlink_to("/usr")
    link = {"path": "ada/out", "type": "link", "target": "/usr", "rooted": False}
    assert link in frames.laid(session, tmp_path / "ours")


def test_what_a_job_made_is_laid_and_named_from_the_agents_folder(ours):
    root, folder = ours.directory.parent, ours.directory / "lab"
    made = ours.directory / "jobs/1"
    made.mkdir(parents=True)
    (made / "out.txt").write_bytes(b"made")
    (made / "link").symlink_to("/etc/passwd")
    (root.parent / "secret").write_bytes(b"no")
    said = {"pushed": {frames.lab_cli.PUSHED[0]: str(made)}}
    said["pushed"][frames.lab_cli.PUSHED[1]] = ["out.txt", "gone.txt", "link", "../../../../secret"]
    line = json.dumps(said).encode() + b"\n"
    lay, back = frames.sent_back(line, folder, root)
    assert [(entry["path"], entry["data"]) for entry in lay] == [
        ("ada/jobs/1/out.txt", encoded(b"made"))
    ]
    assert back.endswith(b"\n")
    assert json.loads(back)["pushed"][frames.lab_cli.PUSHED[0]] == "../jobs/1"
    # A place given from its folder is its computer's own; and another line goes as it is.
    for other in (back, b"no json\n", b'{"status": "done"}'):
        assert frames.sent_back(other, folder, root) == ([], other)
    assert frames.sent_back(line, None, root) == ([], line)


def test_what_our_end_holds_is_each_files_size_and_digest(ours):
    (ours.directory / "events.jsonl").write_bytes(b"one")
    (ours.directory / "prompt.txt").write_bytes(b"ours")
    digest = hashlib.sha256(b"one").hexdigest()
    assert frames.held(ours, ours.directory.parent) == {"ada/events.jsonl": [3, digest]}
