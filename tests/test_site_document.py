"""A computer's addresses come from the website's document (``durin.rosadelmar.site``), whose
promise is that a move of the website or the relay changes no computer: a read now names the new
place, a read that fails goes on with the last good copy, and no answer sends a computer to an
origin not ours. On 23 November a Mac built with the old ``.org`` addresses could not pair, its
pairing answered by a bare
308. The website is a stand-in on loopback."""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from durin.rosadelmar import site

DOCUMENT = {
    "site": "https://app.rosadelmar.com",
    "relay": "wss://relay.rosadelmar.com",
    "min_version": "0.0.0",
    "releases": {},
    "git": "https://git.rosadelmar.com",
}


@contextlib.contextmanager
def _website(answers: dict[str, tuple[int, dict[str, str], Any]]) -> Iterator[str]:
    """A website on loopback answering each path with its ``(status, headers, body)``."""

    class Website(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, headers, body = answers.get(self.path, (404, {}, {"error": "no"}))
            data = json.dumps(body).encode()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value.replace("ORIGIN", origin))
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Website)
    origin = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield origin
    finally:
        server.shutdown()
        server.server_close()


def test_a_read_names_the_websites_places_and_keeps_them(tmp_path):
    kept = tmp_path / "site.json"
    with _website({site.WELL_KNOWN: (200, {}, DOCUMENT)}) as origin:
        read = site.read(origin, kept)
    assert read.source == "site" and read.failed is None
    assert read.document.relay == "wss://relay.rosadelmar.com"
    assert read.document.git == "https://git.rosadelmar.com"
    assert site.kept(kept) == read.document


def test_a_redirect_is_followed_only_to_an_origin_of_ours(tmp_path):
    """The old origin answered with a redirect to the new one: followed within ours, never to an
    origin not ours."""
    moved = {
        "/old" + site.WELL_KNOWN: (308, {"Location": "ORIGIN" + site.WELL_KNOWN}, {}),
        site.WELL_KNOWN: (200, {}, DOCUMENT),
        "/away" + site.WELL_KNOWN: (
            302,
            {"Location": "https://relay.example.net/.well-known/durin.json"},
            {},
        ),
        "/git" + site.WELL_KNOWN: (200, {}, dict(DOCUMENT, git="https://git.example.net")),
    }
    with _website(moved) as origin:
        assert site.fetch(f"{origin}/old").site == "https://app.rosadelmar.com"
        with pytest.raises(site.NotOurs):
            site.fetch(f"{origin}/away")
        # Nor is the computer's key sent to a Git host not ours.
        with pytest.raises(site.NotOurs):
            site.fetch(f"{origin}/git")
    assert site.ours("https://staging.app.rosadelmar.com")
    assert not site.ours("https://app.rosadelmar.org")
    assert not site.ours("http://app.rosadelmar.com")
    assert not site.ours("https://rosadelmar.com.example.net")


def test_a_read_that_fails_goes_on_with_the_last_good_copy_then_the_built_places(tmp_path):
    kept = tmp_path / "site.json"
    with _website({}) as origin:
        built = site.read(origin, kept)
    assert built.source == "built" and built.failed
    assert built.document == site.Document(origin, site.RELAY)
    moved = dict(DOCUMENT, relay="wss://relay.moved.rosadelmar.com")
    site.keep(site.Document.of(moved), kept)
    with _website({site.WELL_KNOWN: (200, {}, {"site": "nowhere"})}) as origin:
        copy = site.read(origin, kept)
    assert copy.source == "kept" and "site" in copy.failed
    assert copy.document.relay == "wss://relay.moved.rosadelmar.com"


def test_any_answer_that_is_no_document_goes_on_with_the_copy(tmp_path, monkeypatch):
    """A release that is not an object, or an error that is no OSError (a connection cut off
    mid-answer), never stops a computer from starting: the copy stands."""
    kept = tmp_path / "site.json"
    site.keep(site.Document.of(DOCUMENT), kept)
    with _website({site.WELL_KNOWN: (200, {}, dict(DOCUMENT, releases={"mac": True}))}) as origin:
        assert site.read(origin, kept).source == "kept"

    def cut(origin, **_):
        import http.client

        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(site, "fetch", cut)
    assert site.read("https://app.rosadelmar.com", kept).source == "kept"


def test_an_origin_its_person_names_is_read_though_not_ours(tmp_path, monkeypatch):
    """A development website, named by ROSADELMAR_SITE, is read; one no one named is not."""
    document = dict(DOCUMENT, site="http://192.168.64.1:8787", relay="ws://192.168.64.1:8788")
    asked = []

    def fetched(origin, *, named=False):
        asked.append((origin, named))
        if not named and not site.ours(origin):
            raise site.NotOurs(origin)
        return site.Document.of(document)

    monkeypatch.setattr(site, "fetch", fetched)
    monkeypatch.setenv("ROSADELMAR_SITE", "http://192.168.64.1:8787")
    read = site.read(path=tmp_path / "site.json")
    assert read.source == "site" and read.document.relay == "ws://192.168.64.1:8788"
    assert asked == [("http://192.168.64.1:8787", True)]


def test_a_document_says_which_durin_is_outdated():
    document = site.Document.of(dict(DOCUMENT, min_version="0.2.0"))
    assert document.outdated("0.1.9")
    assert not document.outdated("0.2.0")
    assert not document.outdated("0.10.0")
    with pytest.raises(ValueError):
        site.Document.of(dict(DOCUMENT, releases={"mac": {"version": "0.2.0"}}))
    with pytest.raises(ValueError):
        site.Document.of(dict(DOCUMENT, relay="https://relay.rosadelmar.com"))


def test_a_document_names_the_relays_newest_wire_one_where_it_names_none(tmp_path):
    """The relay's newest way to be dialled, which a computer dials at most
    (``durin.rosadelmar.relay.DIAL``), is 1 where the document names none, as every relay serves,
    and is kept with the copy."""
    assert site.Document.of(DOCUMENT).relay_wire == 1
    kept = tmp_path / "site.json"
    site.keep(site.Document.of(dict(DOCUMENT, relay_wire=2)), kept)
    assert site.kept(kept).relay_wire == 2
    for wrong in (0, "2", None):
        with pytest.raises(ValueError):
            site.Document.of(dict(DOCUMENT, relay_wire=wrong))
