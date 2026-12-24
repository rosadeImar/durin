"""A computer's pairing (``durin.rosadelmar.pair``), whose promise its person relies on: the key the
website gives it once is written once, whole, readable by its user alone in a folder only its user
may enter, and never printed, and whose the computer became is printed; and a pairing its person
declines, or whose code expires, ends with why and writes nothing. The website is a stand-in on
loopback that answers as the plan's D3 says, and its key a stand-in of a key's shape."""

from __future__ import annotations

import contextlib
import json
import stat
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from durin.rosadelmar import pair

KEY = "rdmc_" + "k" * 43
CODE = "WDJB-MJHT"
# A setup code of the website's shape, `rdms_` and 43 characters of base64url.
SETUP = "rdms_" + "Ab_-" * 10 + "Ab_"
PENDING = (400, {"error": "authorization_pending"})
TOKEN = ("/api/v1/computers/token", {"device_code": "device"})


@contextlib.contextmanager
def _website(
    polls: list[tuple[int, dict[str, Any]]],
) -> Iterator[tuple[str, list[tuple[str, Any]]]]:
    """The website's address, which pairs a computer and answers its polls with ``polls`` in
    turn, and what it was asked."""
    asked: list[tuple[str, Any]] = []

    class Website(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append((self.path, body))
            if self.path == "/api/v1/computers/pair":
                page = f"http://127.0.0.1:{self.server.server_port}/computer"
                status, answer = (
                    200,
                    {
                        "device_code": "device",
                        "user_code": CODE,
                        "verification_uri": page,
                        "verification_uri_complete": f"{page}?code={CODE}",
                        "expires_in": 600,
                        "interval": 5,
                    },
                )
            else:
                status, answer = polls.pop(0)
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Website)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", asked
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The seconds the pairing waits before each poll, waited at once; and no browser."""
    waited: list[float] = []
    monkeypatch.setattr(pair, "time", SimpleNamespace(sleep=waited.append))
    monkeypatch.setattr(pair, "webbrowser", SimpleNamespace(open=lambda page: None))
    return waited


@pytest.mark.parametrize(
    ("platform", "variables", "opens"),
    [
        ("darwin", {}, True),
        ("darwin", {"SSH_CONNECTION": "192.0.2.1 50000 192.0.2.2 22"}, False),
        ("linux", {}, False),
        ("linux", {"DISPLAY": ":0"}, True),
        ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, True),
    ],
)
def test_a_pairing_opens_its_page_where_its_person_sees_this_computers_screen(
    tmp_path: Path, waits: list[float], monkeypatch: pytest.MonkeyPatch, platform, variables, opens
) -> None:
    """A Mac names no display, and a person who reached it over SSH sees none of its windows."""
    opened: list[str] = []
    monkeypatch.setattr(pair, "webbrowser", SimpleNamespace(open=opened.append))
    monkeypatch.setattr(pair, "sys", SimpleNamespace(platform=platform))
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "SSH_CONNECTION"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    with _website([(200, {"key": KEY, "name": "laptop"})]) as (site, _):
        pair.pair("laptop", site, tmp_path / "key")
    assert opened == ([f"{site}/computer"] if opens else [])


def test_an_approved_pairing_writes_its_key_once_for_its_user_alone_and_prints_no_key(
    tmp_path: Path, waits: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    """Approved after two pending polls and a ``slow_down``, which every later poll waits five
    seconds more from, as RFC 8628 asks."""
    whose = {"email": "ada@example.org", "org": {"id": "org_01", "name": "Acme"}}
    polls = [
        PENDING,
        (400, {"error": "slow_down"}),
        PENDING,
        (200, {"key": KEY, "name": "laptop", **whose}),
    ]
    path = tmp_path / "config" / "durin" / "computer-key"
    with _website(polls) as (site, asked):
        pair.main(["--name", "laptop", "--site", site, "--key-file", str(path)])
    assert waits == [5, 5, 10, 10]
    assert asked == [("/api/v1/computers/pair", {"name": "laptop"}), *[TOKEN] * 4]
    assert list(path.parent.iterdir()) == [path]
    assert path.read_text() == f"{KEY}\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    printed = capsys.readouterr()
    # The page takes no code from its address: the person types the one this computer shows.
    assert f"{site}/computer\n" in printed.out and CODE in printed.out
    assert "?code=" not in printed.out
    # Whose it became, on the last line, which the Mac's app shows as the pairing ends.
    last = printed.out.splitlines()[-1]
    assert "laptop" in last and "ada@example.org" in last and "Acme" in last
    assert KEY not in printed.out + printed.err


@pytest.mark.parametrize(
    ("error", "why"),
    [("access_denied", "laptop was declined"), ("expired_token", f"the code {CODE} expired")],
)
def test_a_declined_or_expired_pairing_ends_with_why_and_writes_nothing(
    tmp_path: Path, waits: list[float], error: str, why: str
) -> None:
    path = tmp_path / "config" / "durin" / "computer-key"
    with (
        _website([PENDING, (400, {"error": error})]) as (site, asked),
        pytest.raises(SystemExit) as ended,
    ):
        pair.main(["--name", "laptop", "--site", site, "--key-file", str(path)])
    assert why in str(ended.value.code)
    assert asked[1:] == [TOKEN] * 2
    assert not (tmp_path / "config").exists()


def test_a_pairing_for_an_agent_says_its_code_and_whose_it_became_as_json_lines(
    tmp_path: Path, waits: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    """With ``--json`` an agent reads the code to send to the website's ``computer`` tool, and
    then whose the computer became, from JSON lines, and still never the key."""
    whose = {"email": "ada@example.org", "org": {"id": "org_01", "name": "Acme"}}
    path = tmp_path / "config" / "durin" / "computer-key"
    with _website([PENDING, (200, {"key": KEY, "name": "laptop", **whose})]) as (site, _):
        pair.main(["--name", "laptop", "--site", site, "--key-file", str(path), "--json"])
    printed = capsys.readouterr()
    lines = [json.loads(line) for line in printed.out.splitlines()]
    assert lines[0]["event"] == "code" and lines[0]["user_code"] == CODE
    assert lines[0]["verification_uri"] == f"{site}/computer"
    assert lines[-1] == {
        "event": "paired",
        "name": "laptop",
        "email": "ada@example.org",
        "org": "Acme",
    }
    assert KEY not in printed.out + printed.err


def test_a_pairing_with_no_site_named_takes_the_page_its_document_names(
    tmp_path: Path, waits: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 23 November a Mac built with the old origin could not pair: the website had moved. With
    no ``--site``, the page is the one the website's document names, and that document is kept
    beside the key."""
    from durin.rosadelmar import site as documents

    path = tmp_path / "config" / "durin" / "computer-key"
    whose = {"email": "ada@example.org", "org": {"id": "org_01", "name": "Acme"}}
    with _website([(200, {"key": KEY, "name": "laptop", **whose})]) as (page, asked):
        monkeypatch.setattr(
            documents, "fetch", lambda origin, **_: documents.Document(page, "ws://127.0.0.1:9")
        )
        pair.main(["--name", "laptop", "--key-file", str(path)])
    assert asked[0] == ("/api/v1/computers/pair", {"name": "laptop"})
    assert documents.kept(path.parent / documents.KEPT.name).site == page


def test_a_setup_code_pairs_with_no_approval_and_keeps_its_key_as_the_device_flow_does(
    tmp_path: Path,
) -> None:
    """A code the website made for its signed-in person pairs the computer at once: its key kept
    as an approved pairing keeps it, whose the computer became returned, the key never."""
    whose = {"email": "ada@example.org", "org": {"id": "org_01", "name": "Acme"}}
    path = tmp_path / "config" / "durin" / "computer-key"
    with _website([(200, {"key": KEY, "name": "laptop", **whose})]) as (site, asked):
        paired = pair.redeem(SETUP, "laptop", site, path)
    assert asked == [("/api/v1/computers/redeem", {"code": SETUP, "name": "laptop"})]
    assert paired == {"name": "laptop", **whose}
    assert path.read_text() == f"{KEY}\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


@pytest.mark.parametrize(
    ("status", "why"),
    [(403, None), (404, "knows no setup code"), (410, "is spent or has expired")],
)
def test_a_setup_code_that_cannot_pair_leaves_the_device_flow_and_writes_nothing(
    tmp_path: Path, status: int, why: str | None
) -> None:
    """A code with no right to pair (403) leaves the pairing to its person's approval; an unknown,
    spent or expired one ends with why and how the computer pairs without it."""
    path = tmp_path / "config" / "durin" / "computer-key"
    with _website([(status, {"error": "no"})]) as (site, _):
        if why is None:
            assert pair.redeem(SETUP, "laptop", site, path) is None
        else:
            with pytest.raises(pair.Ended) as ended:
                pair.redeem(SETUP, "laptop", site, path)
            assert why in str(ended.value) and f"{site}/computer" in str(ended.value)
    assert not (tmp_path / "config").exists()
