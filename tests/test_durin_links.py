"""A file of a run's by the links its store signs (`durin.rosadelmar.links`), which a person's
computer relies on to hold what its run's labs read, whole and the file its SHA-256 names: each
part asked for by its range, an answer cut short asked again from where it was cut, a link that
has ended refused, and what lands checked by its SHA-256 before its cache keeps it
(`durin.computer.host.Cache`). The store is a server on this computer's loopback, as a store
answers a signed link."""

from __future__ import annotations

import hashlib
import http.server
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from durin.computer import host
from durin.rosadelmar import links

DATA = os.urandom(3 * 1024 * 1024 + 7)
PART = 2 * 1024 * 1024


class _Store(http.server.BaseHTTPRequestHandler):
    """One object, ``DATA``, by its range: ``cut`` ranges' answers stop halfway once each,
    ``ended`` answers 403, and ``other`` answers other bytes of its size."""

    cut: set[str] = set()
    ended = False
    other = False
    asked: list[str] = []

    def do_GET(self) -> None:
        asked = self.headers["Range"]
        self.asked.append(asked)
        if self.ended:
            self.send_error(403)
            return
        first, last = (int(each) for each in asked.removeprefix("bytes=").split("-"))
        body = (bytes(len(DATA)) if self.other else DATA)[first : last + 1]
        self.send_response(206)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if asked in self.cut:
            self.cut.discard(asked)
            self.wfile.write(body[: len(body) // 2])
            self.wfile.flush()
            self.connection.shutdown(2)
            return
        self.wfile.write(body)

    def log_message(self, *_) -> None:
        pass


@contextmanager
def _store(**behaviour) -> Iterator[tuple[dict, list[str]]]:
    """The store's link of ``DATA`` in two parts, as its record names them, and the ranges it was
    asked for."""
    handler = type("Store", (_Store,), {"asked": [], "cut": set(), **behaviour})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/object?X-Signature=signed"
    parts = [
        {"url": url, "method": "GET", "offset": offset, "headers": {}, "number": number + 1}
        | {"length": min(PART, len(DATA) - offset)}
        for number, offset in enumerate(range(0, len(DATA), PART))
    ]
    try:
        yield {"size": len(DATA), "parts": parts}, handler.asked
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch) -> None:
    monkeypatch.setattr(links, "WAIT", 0.0)


def test_a_file_comes_whole_by_its_parts_ranges(tmp_path: Path) -> None:
    with _store() as (file, asked):
        links.fetch({tmp_path / "file": file})
    assert (tmp_path / "file").read_bytes() == DATA
    assert asked == [f"bytes=0-{PART - 1}", f"bytes={PART}-{len(DATA) - 1}"]
    assert [path.name for path in tmp_path.iterdir()] == ["file"]


def test_an_answer_cut_short_is_asked_again_from_where_it_was_cut(tmp_path: Path) -> None:
    whole = f"bytes=0-{PART - 1}"
    with _store(cut={whole}) as (file, asked):
        links.fetch({tmp_path / "file": file})
    assert (tmp_path / "file").read_bytes() == DATA
    assert asked == [whole, f"bytes={PART // 2}-{PART - 1}", f"bytes={PART}-{len(DATA) - 1}"]


def test_a_file_that_is_not_the_one_its_sha256_names_is_refused(tmp_path: Path) -> None:
    sha = hashlib.sha256(DATA).hexdigest()
    cache = host.Cache(tmp_path / "cache")
    with _store(other=True) as (file, _), pytest.raises(ValueError, match="another file"):
        cache.fetch({sha: {"file": file}})
    assert not cache.path(sha).exists()
    with _store() as (file, _):
        cache.fetch({sha: {"file": file}})
    assert cache.path(sha).read_bytes() == DATA


def test_a_link_that_has_ended_is_refused_and_lays_nothing(tmp_path: Path) -> None:
    with _store(ended=True) as (file, asked), pytest.raises(ValueError, match="ended"):
        links.fetch({tmp_path / "file": file})
    assert asked == [f"bytes=0-{PART - 1}"]
    assert list(tmp_path.iterdir()) == []
