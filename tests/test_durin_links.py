"""A file of a run's by the links its store signs (`durin.rosadelmar.links`), which a person's
computer relies on to hold what its run's labs read, whole and the file its SHA-256 names: each
part asked for by its range, an answer cut short asked again from where it was cut, a link that
has ended refused, and what lands checked by its SHA-256 before its cache keeps it
(`durin.computer.host.Cache`); and by which its run's store takes, whole, what its labs' jobs
made. The store is a server on this computer's loopback, as a store answers a signed link."""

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


class _Taking(http.server.BaseHTTPRequestHandler):
    """A store that takes each part put at its path, answering each request with the next of its
    ``codes``, and 200 once none is left."""

    codes: list[int] = []
    came: list[tuple[str, str, str | None, bytes]] = []

    def do_PUT(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.came.append((self.command, self.path, self.headers["If-None-Match"], body))
        self.send_response(self.codes.pop(0) if self.codes else 200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_PUT

    def log_message(self, *_) -> None:
        pass


@contextmanager
def _taking(*codes: int) -> Iterator[tuple[str, list]]:
    handler = type("Taking", (_Taking,), {"codes": list(codes), "came": []})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", handler.came
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def made(tmp_path: Path) -> Path:
    path = tmp_path / "made"
    path.write_bytes(DATA)
    return path


def test_a_file_goes_up_by_its_parts_or_whole_by_a_link_that_names_none(made: Path) -> None:
    with _taking() as (url, came):
        rest = {"offset": PART, "length": len(DATA) - PART, "headers": {}, "method": "POST"}
        parts = [{"url": f"{url}/1", "length": PART}, {"url": f"{url}/2", **rest}]
        links.put({made: {"size": len(DATA), "parts": parts}})
        whole = {"url": f"{url}/whole", "headers": {"If-None-Match": "*"}}
        links.put({made: {"size": len(DATA), "parts": [whole]}})
    assert came == [
        ("PUT", "/1", None, DATA[:PART]),
        ("POST", "/2", None, DATA[PART:]),
        ("PUT", "/whole", "*", DATA),
    ]


def test_a_part_that_may_pass_is_sent_again_whole_and_one_there_already_is_done(made: Path) -> None:
    with _taking(503, 409, 412) as (url, came):
        links.put({made: {"size": len(DATA), "parts": [{"url": url}]}})
    assert [body == DATA for *_, body in came] == [True] * 3
    with _taking(*[500] * links.TRIES) as (url, came), pytest.raises(OSError, match="HTTP 500"):
        links.put({made: {"size": len(DATA), "parts": [{"url": url}]}})
    assert len(came) == links.TRIES
    with _taking(403) as (url, came), pytest.raises(ValueError, match="ended"):
        links.put({made: {"size": len(DATA), "parts": [{"url": url}]}})
    assert len(came) == 1


def test_a_store_that_is_a_folder_gives_back_what_it_was_put(made: Path, tmp_path: Path) -> None:
    url = (tmp_path / "store" / "object").as_uri()
    parts = [
        {"url": url, "offset": offset, "length": min(PART, len(DATA) - offset), "headers": {}}
        for offset in range(0, len(DATA), PART)
    ]
    file = {"size": len(DATA), "parts": parts}
    links.put({made: file})
    links.fetch({tmp_path / "back": file})
    assert (tmp_path / "back").read_bytes() == DATA


def test_what_goes_to_a_store_is_the_file_its_sha256_names_and_stays_here(
    made: Path, tmp_path: Path
) -> None:
    """A lab may write its job's output again before it has gone up."""
    sha = hashlib.sha256(DATA).hexdigest()
    cache = host.Cache(tmp_path / "cache")
    with _taking() as (url, came):
        wanted = {sha: {"file": {"size": len(DATA), "parts": [{"url": url}]}}}
        other = tmp_path / "other"
        other.write_bytes(bytes(len(DATA)))
        with pytest.raises(ValueError, match="another file"):
            cache.put(wanted, {sha: other})
        assert came == [] and not cache.path(sha).exists()
        cache.put(wanted, {sha: made})
    made.write_bytes(b"written again")
    assert [body for *_, body in came] == [DATA] and cache.path(sha).read_bytes() == DATA
