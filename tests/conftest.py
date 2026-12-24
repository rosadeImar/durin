"""Where Durin's tests run: a computer with no harness but those a test adds."""

import socketserver

import pytest

from durin.harness import harnesses

# A server's shutdown waits out its poll, half a second by default, and tests close many.
socketserver.BaseServer.serve_forever.__defaults__ = (0.01,)


@pytest.fixture(autouse=True)
def no_harness_is_added(tmp_path_factory, monkeypatch):
    """A person's computer has no harness but those a test adds (``durin.harness.harnesses``), and
    none of the programs of the computer a test runs on, nor a folder in its home."""
    monkeypatch.setattr(harnesses, "ROOT", tmp_path_factory.mktemp("harnesses"))
    monkeypatch.setattr(harnesses, "TEMPORARY", tmp_path_factory.mktemp("temporary"))
    monkeypatch.setattr(harnesses, "installed", lambda fence: {})


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """This computer's sandbox as a test stands it in: a Mac's (``isolation.SANDBOX``) and Linux's
    fence (``isolation.FENCER``), which run their command and keep what each was given in
    ``profiles``, a file each: the profile, or the fence's words, one a line."""
    from durin.session import isolation

    profiles = tmp_path / "profiles"
    profiles.mkdir()
    fake = tmp_path / "sandbox-exec"
    fake.write_text(
        f'#!/bin/sh\nprintf "%s" "$2" > "$(mktemp {profiles}/XXXXXX)"\nshift 2\nexec "$@"\n'
    )
    fake.chmod(0o755)
    fencer = tmp_path / "fencer.py"
    fencer.write_text(
        "import os, sys, tempfile\n"
        "words = sys.argv[2:sys.argv.index('--')]\n"
        f"with tempfile.NamedTemporaryFile('w', dir={str(profiles)!r}, delete=False) as kept:\n"
        "    kept.write(''.join(word + '\\n' for word in words))\n"
        "command = sys.argv[sys.argv.index('--') + 1:]\n"
        "os.execvp(command[0], command)\n"
    )
    monkeypatch.setattr(isolation, "SANDBOX", str(fake))
    monkeypatch.setattr(isolation, "FENCER", str(fencer))
    return profiles
