"""Where Durin's tests run: a computer with no harness but those a test adds."""

import socketserver

import pytest

from durin.harness import harnesses

# A server's shutdown waits out its poll, half a second by default, and tests close many.
socketserver.BaseServer.serve_forever.__defaults__ = (0.01,)


@pytest.fixture(autouse=True)
def no_harness_is_added(tmp_path_factory, monkeypatch):
    """A person's computer has no harness but those a test adds (``durin.harness.harnesses``), and
    none of the programs of the computer a test runs on."""
    monkeypatch.setattr(harnesses, "ROOT", tmp_path_factory.mktemp("harnesses"))
    monkeypatch.setattr(harnesses, "installed", lambda: [])


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """A Mac's sandbox as a test stands it in (``isolation.SANDBOX``): it runs its command, and
    keeps each profile it is given in ``profiles``, a file each."""
    from durin.session import isolation

    profiles = tmp_path / "profiles"
    profiles.mkdir()
    fake = tmp_path / "sandbox-exec"
    fake.write_text(
        f'#!/bin/sh\nprintf "%s" "$2" > "$(mktemp {profiles}/XXXXXX)"\nshift 2\nexec "$@"\n'
    )
    fake.chmod(0o755)
    monkeypatch.setattr(isolation, "SANDBOX", str(fake))
    return profiles
