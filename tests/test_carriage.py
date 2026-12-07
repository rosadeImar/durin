"""The carriage between our end and the run's machine's own host (``durin.computer.carriage``)."""

from __future__ import annotations

import asyncio
import os
import signal
import time
from pathlib import Path

import pytest

from durin.computer import carriage, setups
from durin.rosadelmar import relay


def test_a_frame_reaches_a_host_that_starts_again_until_its_session_has_acted_on_it():
    """What our end sent of a session goes to a host that starts again holding it, from the first
    frame the host's last process had not acted on; what that host sends comes to our end, its
    `hello` too, which it says before it has dialled."""

    async def check(ours: carriage.Ours) -> None:
        session = ours.session("ada")
        for count in (1, 2, 3):
            await session.send({"kind": "open" if count == 1 else "woken", "count": count})
        first = carriage.Theirs(ours.path)
        running = asyncio.ensure_future(first.run())
        frames = await anext(first.sessions())
        # Asking for the second acts on the first.
        assert [(await frames.receive())["count"] for _ in range(2)] == [1, 2]
        running.cancel()
        while ours.connected:
            await asyncio.sleep(0.01)
        second = carriage.Theirs(ours.path)
        held = second.session("ada")
        # A host that starts again says hello of what it held before it has dialled.
        hello = asyncio.ensure_future(held.send({"kind": "hello"}))
        running = asyncio.ensure_future(second.run())
        await hello
        assert await session.receive() == {"kind": "hello"}
        assert [(await held.receive())["count"] for _ in range(2)] == [2, 3]
        running.cancel()

    # A host in this process: the carriage starts none.
    ours = carriage.Ours(hosted=False)
    ours.start()
    try:
        asyncio.run(check(ours))
    finally:
        ours.stop()
    assert not ours.path.parent.exists()


def _connected(ours: carriage.Ours, seconds: float = 60.0) -> int:
    """The process id of the host connected to ``ours``, once one is."""
    deadline = time.monotonic() + seconds
    while not (ours.connected and ours._host is not None):
        assert time.monotonic() < deadline, "no host connected"
        time.sleep(0.05)
    return ours._host.pid


def test_a_carriage_starts_its_own_host_again_after_it_alone_ends_and_ends_it_as_it_closes(
    monkeypatch,
):
    """Our end's carriage starts `durin host --carriage` as its child, under a root of its own;
    one that ends by itself is started again on the same root, which holds what it held; closing the
    carriage ends the host and removes its socket's folder and its root. Another carriage, as a
    process started again in its place has, has a root of its own."""
    monkeypatch.setattr(carriage, "AGAIN_SECONDS", 0.1)
    ours = carriage.Ours()
    ours.start()
    try:
        root = ours.root
        assert root is not None and root.is_dir()
        first = _connected(ours)
        (root / "held").write_text("what it held")
        os.kill(first, signal.SIGKILL)
        while ours._host.pid == first:
            time.sleep(0.05)
        second = _connected(ours)
        assert second != first and ours.root == root
        assert (root / "held").read_text() == "what it held"
        other = carriage.Ours()
        other.start()
        try:
            _connected(other)
            assert other.root != root and other.path != ours.path
        finally:
            other.stop()
    finally:
        ours.stop()
    # The host ended as the carriage closed, by itself.
    assert ours._host.returncode == 0
    assert not root.exists() and not ours.path.parent.exists()


def test_a_carriage_on_a_machine_with_no_durin_on_its_path_fails_at_once_saying_what_lays_it(
    tmp_path, monkeypatch
):
    """A machine whose PATH holds no `durin` says so as its carriage starts, rather than leave every
    lab there waiting for a host that never starts."""
    monkeypatch.setenv("PATH", str(tmp_path))
    ours = carriage.Ours()
    with pytest.raises(FileNotFoundError, match="its run's input, which the run job puts first"):
        ours.start()
    assert ours.path is None and ours._hosting is None


def test_a_carriage_given_the_machines_setups_has_its_host_say_them_as_it_connects(
    tmp_path, monkeypatch
):
    """The machine is a computer as a person's is: its carriage's host, started with the rows our
    end gives it, says them as it connects, as a person's computer says its own up the relay, with
    those it cannot run now (none, its harnesses on its path and its rows naming no folder) and
    that it holds its labs in a room of ours and the wires whose labs it serves, and our end keeps
    what it said; a carriage given none
    has its host say none."""
    # Each harness and its ACP adapter is on the host's path, as a run's machine is given them.
    for command in ("codex", "codex-acp", "claude", "claude-agent-acp"):
        (tmp_path / command).write_text("#!/bin/sh\n")
        (tmp_path / command).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    rows = (
        setups.Setup("gpt-6-luna-high", "codex", None, "gpt-6-luna", "high"),
        setups.Setup("claude-haiku-5-5-low", "claude", None, "claude-haiku-5-5", "low"),
    )
    for given in (rows, ()):
        ours = carriage.Ours(setups=given)
        ours.start()
        try:
            _connected(ours)
            deadline = time.monotonic() + 60
            while ours.offered is None:
                assert time.monotonic() < deadline, "the host said no setups"
                time.sleep(0.05)
            assert ours.offered == setups.said(given)
            assert (ours.unready, ours.room) == ({}, True)
            assert ours.wire == [relay.LABS, relay.WIRE]
        finally:
            ours.stop()
    assert [row["name"] for row in setups.said(rows)] == [row.name for row in rows]


def test_a_host_whose_end_has_gone_ends_at_once_and_a_carriage_closed_at_once_ends_its_host():
    """Our end listens before it starts its host, so a dial it refuses is of an end that has gone:
    the host ends (`Closed`) rather than dial for good. A carriage stopped as soon as it started
    ends its host within moments, never waiting out its kill."""
    # A socket's path holds 108 characters at most: one in a short folder that no end serves.
    try:
        asyncio.run(carriage.Theirs(Path("/tmp/durin-carriage-gone-socket")).run())
    except carriage.Closed:
        pass
    else:
        raise AssertionError("a host dialled an end that had gone")
    ours = carriage.Ours()
    began = time.monotonic()
    ours.start()
    ours.stop()
    assert time.monotonic() - began < carriage.ENDING_SECONDS / 2
    assert ours._host is None or ours._host.returncode == 0
