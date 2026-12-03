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
