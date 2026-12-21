"""What a clean computer shows of a built tar: GitHub's runners, Linux and a Mac, where nothing
of Durin was ever laid. It runs after the one line laid Durin from the tar (``install.sh --url URL
--sha256 SHA256``), on that Durin's own interpreter, from a clone that holds the tar and its entry
where the build put them (``built/dist/`` and ``built/entry.json``):

    ~/.local/share/durin/current/python/bin/python3 -I release/clean_computer.py [--live]

It holds, and ends 1 where one fails, ``laid`` and ``uninstalled``, which reach nothing but
stand-ins on the runner's loopback; and with ``--live``, which a release's check gives and a pull
request's does not, between them the steps whose service, setup or doctor reaches the live relay
and site with a key no one paired (``serving``, ``doctor``, ``by_code`` and ``by_update``):

- the one line laid Durin into its person's home, as their own user: its version's folder under
  ``~/.local/share/durin``, ``current`` linking it, and ``~/.local/bin/rosadelmar`` through it,
  which says its version and, signed in by a computer's key (a stand-in it writes), lists the tools
  of a stand-in website on the runner's loopback, bearing that key; and no service exists
  (``laid``);
- ``rosadelmar computer service on`` turns this computer's service on, under launchd on a Mac and
  systemd on Linux, through the releases' launcher, and it serves: given a stand-in key that no
  one paired, its host reaches the relay, which refuses that key, and says so in the service's log
  as a refused key ends, which only this version's host, started by the service, can say
  (``serving``);
- ``rosadelmar computer doctor`` gets as far as the check that needs a key the relay holds
  (``doctor``);
- the one line by a setup code (``install.sh --setup CODE``), against a stand-in website on the
  runner's loopback named by ``ROSADELMAR_SITE``, piped to ``sh`` as ``curl`` pipes it and with no
  terminal, as an agent's shell runs it: it lays the tar the build made, which the stand-in names
  by the code, and its person's command's setup, ``rosadelmar computer setup --code``, redeems
  the code, keeps the key the stand-in gives, says each step as a line, turns the service on, and,
  the relay refusing that key, ends with the doctor's code and says to run ``rosadelmar computer
  setup`` again, not the line, having added rosadelmar to the one agent installed there, a
  stand-in ``codex`` that keeps what it was asked (``by_code``);
- the one line with no option (``install.sh``), on the computer ``by_code`` paired, piped to
  ``sh`` with no terminal against the same stand-in website: it asks for the release by the key the
  computer keeps, borne as its bearer, lays the tar the build made, and runs its person's command's
  setup with no code, which asks the relay of that key and, the relay refusing it, sets it aside
  and pairs again by its person's step, which the stand-in approves, keeps the key it is given,
  turns the service on and, the relay refusing that key too, ends with the doctor's code and says
  to run ``rosadelmar computer setup`` again (``by_update``);
- ``rosadelmar uninstall`` leaves no unit or agent, no link of ours in ``~/.local/bin`` and no
  release, and has the agent installed there, a stand-in ``codex``, remove rosadelmar
  (``uninstalled``), last, since it removes the interpreter the check runs on.

A Durin updating itself into a release is not shown here, since its host lays only what a key of
its own ``release.KEYS`` signed, which no runner holds: ``tests/test_durin_update.py`` tests that,
and a release's ``release/updated_computer.py`` lays the build by everyone's update, its entry
alone, and holds that it keeps itself.

Each step is a line of JSON on stdout and in the job's summary (``GITHUB_STEP_SUMMARY``).
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from durin import __version__
from durin.computer import service
from durin.rosadelmar import pair, release, site

MAC = sys.platform == "darwin"
REPO = Path(__file__).resolve().parents[1]
# How long the service's host has to be refused.
SERVING_SECONDS = 90.0
# The one tool the stand-in website lists, as the site's `/mcp` lists its own.
TOOL = {
    "name": "read",
    "description": "This team's runs",
    "inputSchema": {"required": ["view"], "properties": {"view": {}}},
}


def said(kind: str, **facts: Any) -> dict[str, Any]:
    """One reading, on stdout and in the job's summary."""
    line = json.dumps({"kind": kind, **facts}, sort_keys=True)
    print(line, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(f"- `{kind}`: `{line}`\n")
    return facts


def _built() -> tuple[dict[str, Any], Path]:
    """The entry and the tar the build made, where the job put them (``built/``)."""
    entry = json.loads((REPO / "built/entry.json").read_text())
    return entry, REPO / "built/dist" / entry["file"]


@contextmanager
def website(
    line: str = "", key: str = "", relay: str = site.RELAY
) -> Iterator[tuple[str, list[tuple[Any, ...]]]]:
    """A stand-in website on this runner's loopback, its address and what it was asked: its
    document, naming the relay; the ``line`` of the release a setup code names (``VERSION URL
    SHA256``), the same line of the release a computer's key takes (``/api/v1/computers/releases``,
    kept with the bearer it bore), ``key`` for its redeem, and for a pairing its person approves at
    once: a code, then ``key`` for its token; and ``/mcp``, which lists ``TOOL``, each asking kept
    with its method and the bearer it bore."""
    asked: list[tuple[Any, ...]] = []

    class Website(BaseHTTPRequestHandler):
        def _send(self, body: bytes) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            if self.path.startswith("/api/v1/computers/releases"):
                asked.append(("GET", self.path, self.headers.get("Authorization")))
            else:
                asked.append(("GET", self.path))
            if self.path == site.WELL_KNOWN:
                page = f"http://127.0.0.1:{self.server.server_port}"
                self._send(json.dumps({"site": page, "relay": relay}).encode())
            else:
                self._send(line.encode())

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/mcp":
                asked.append(("POST", self.path, body["method"], self.headers.get("Authorization")))
                result = {"tools": [TOOL]}
                if body["method"] == "tools/call":
                    result = {"content": [{"type": "text", "text": '{"email":"ada@example.org"}'}]}
                answer = {"jsonrpc": "2.0", "id": body["id"], "result": result}
                self._send(json.dumps(answer).encode())
                return
            asked.append(("POST", self.path, body))
            if self.path == "/api/v1/computers/pair":
                page = f"http://127.0.0.1:{self.server.server_port}/computer"
                code = {"device_code": "device", "user_code": "CODE", "verification_uri": page}
                self._send(json.dumps({**code, "interval": 0, "expires_in": 600}).encode())
                return
            whose = {"email": "ada@example.org", "org": {"id": "org_ci", "name": "CI"}}
            self._send(json.dumps({"key": key, "name": "runner", **whose}).encode())

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Website)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", asked
    finally:
        server.shutdown()
        server.server_close()


def _service() -> Path:
    """Where this computer's service is written: a Mac's agent, Linux's unit."""
    return service.AGENT.expanduser() if MAC else service.UNITS.expanduser() / service.UNIT


def _managed() -> bool:
    """Whether launchd or systemd holds this computer's service."""
    if MAC:
        shown = ["/bin/launchctl", "print", f"gui/{os.getuid()}/{service.LABEL}"]
        return subprocess.run(shown, capture_output=True).returncode == 0
    shown = ["systemctl", "--user", "show", "--property=LoadState", "--value", service.UNIT]
    return subprocess.run(shown, capture_output=True).stdout.strip() != b"not-found"


def laid() -> None:
    """The one line with no code laid this release, its version's, with no root and no service, and
    its command, signed in by a computer's key, lists a stand-in website's tools."""
    current = release.ROOT / release.CURRENT
    assert current.is_symlink() and current.resolve() == release.ROOT / __version__, current
    command = release.BIN / "rosadelmar"
    assert command.resolve().is_relative_to(release.ROOT / __version__), command.resolve()
    # durin is its service's alone, run through the releases' launcher, and on no one's PATH.
    assert not os.path.lexists(release.BIN / "durin"), "durin is the service's alone"
    assert Path(sys.executable).resolve().is_relative_to(release.ROOT / __version__)
    assert (release.ROOT / release.LAUNCHER).is_file(), "the releases' launcher"
    shown = subprocess.run([command, "--help"], capture_output=True, text=True, check=True)
    assert "computer setup" in shown.stdout, shown.stdout
    # An agent's shell without a terminal must give the program's name. Never read its stdin.
    add = subprocess.run(
        [command, "computer", "harness", "add"], input="", capture_output=True, text=True
    )
    assert add.returncode == 2 and "give an agent name" in add.stderr, add
    # In a terminal that very command offers a choice. Enter must leave this computer alone.
    master, terminal = os.openpty()
    try:
        os.write(master, b"\n")
        menu = subprocess.run(
            [command, "computer", "harness", "add"],
            stdin=terminal,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    finally:
        os.close(terminal)
        os.close(master)
    assert "Custom ACP command" in menu.stdout and "Cancelled." in menu.stdout, menu
    version = subprocess.run([command, "--version"], capture_output=True, text=True, check=True)
    assert version.stdout.strip() == __version__, version.stdout
    assert not _service().exists() and not _managed(), "the one line with no code serves nothing"
    token = "rdmc_" + secrets.token_urlsafe(32)[:43]
    key = pair.KEY.expanduser()
    key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    key.write_text(f"{token}\n")
    try:
        # Its document names a relay on this runner's loopback where nothing listens, so that the
        # command's own question of a newer release reaches no live relay here.
        with website(relay="ws://127.0.0.1:9") as (address, asked):
            listed = subprocess.run(
                [command, "tools"],
                capture_output=True,
                text=True,
                env={**os.environ, "ROSADELMAR_SITE": address},
                timeout=120,
            )
            connected = subprocess.run(
                [command, "connect", "--agent", "none"],
                check=True,
                capture_output=True,
                text=True,
                env={**os.environ, "ROSADELMAR_SITE": address},
                timeout=120,
            )
            launcher = str(current / "bin/rosadelmar")
            assert shlex.join([launcher, "read", "--help"]) in connected.stdout, connected.stdout
            help_text = subprocess.run(
                [launcher, "read", "--help"],
                check=True,
                capture_output=True,
                text=True,
                env={**os.environ, "ROSADELMAR_SITE": address},
                timeout=120,
            )
            assert TOOL["description"] in help_text.stdout, help_text.stdout
    finally:
        key.unlink()
    assert listed.returncode == 0, listed.stderr
    tools = [json.loads(line)["name"] for line in listed.stdout.splitlines()]
    assert tools == [TOOL["name"]], listed.stdout
    assert ("POST", "/mcp", "tools/list", f"Bearer {token}") in asked, asked
    said("laid", version=__version__, command=str(command), tools=tools, service=False)


def _refused() -> bool:
    """Whether the service's host ended as a refused key ends, in its own words: in its log on a
    Mac, in its unit's journal on Linux. The releases' launcher serves through ``durin service
    serve``, which ends 0 there on either, so its exit says nothing of it."""
    if MAC:
        log = service.LOG.expanduser()
        words = log.read_text(errors="replace") if log.is_file() else ""
    else:
        words = subprocess.run(
            ["journalctl", "--user", "-u", service.UNIT, "--no-pager", "-o", "cat"],
            capture_output=True,
            text=True,
        ).stdout
    return "pair it again" in words


def serving() -> None:
    """``durin service on`` turns the service on, through the releases' launcher, and it
    serves: its host, given a stand-in key, reaches the relay and ends refused."""
    key = pair.KEY.expanduser()
    key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    key.write_text("rdmc_" + secrets.token_urlsafe(32)[:43] + "\n")
    key.chmod(0o600)
    command = release.BIN / "rosadelmar"
    stands = subprocess.run(
        [command, "computer", "service", "on"], check=True, capture_output=True, text=True
    ).stdout
    # As `durin service` says it to whoever set it up (the website's `computer setup` reads
    # it).
    assert json.loads(stands)["launched"], f"it serves through the releases' launcher: {stands}"
    deadline = time.monotonic() + SERVING_SECONDS
    while not _refused():
        assert time.monotonic() < deadline, "the service's host was not refused as unpaired"
        time.sleep(1)
    said("service", manager="launchd" if MAC else "systemd", refused=True)


def doctor() -> None:
    """``durin doctor`` gets as far as the key the relay holds, the stand-in being none it
    does."""
    done = subprocess.run(
        [release.BIN / "rosadelmar", "computer", "doctor", "--json"],
        capture_output=True,
        text=True,
    )
    report = json.loads(done.stdout)
    passed = [each["check"] for each in report["checks"] if each["ok"]]
    assert report["failed"] is not None and report["failed"]["check"] == "held", report
    assert passed[:2] == ["addresses", "key"], report
    said("doctor", passed=passed, failed=report["failed"]["check"], code=done.returncode)


def _stand_in_codex() -> Path:
    """A folder holding a stand-in Codex, to put first on a PATH: the one agent installed there,
    which keeps in ``asked`` what it was last asked."""
    agents = Path(tempfile.mkdtemp())
    (agents / "codex").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {agents}/asked\n')
    (agents / "codex").chmod(0o755)
    return agents


def by_code() -> None:
    """The one line by a setup code, piped to ``sh`` with no terminal, against a stand-in website
    that names the tar the build made (``built/entry.json``, where the job put it) by the code and
    redeems it for a stand-in key."""
    entry, tar = _built()
    # A code of the website's shape, `rdms_` and 43 characters of base64url, `_` and `-` among them.
    code = "rdms_" + ("_-" + secrets.token_urlsafe(32))[:43]
    key = "rdmc_" + secrets.token_urlsafe(32)[:43]
    pair.KEY.expanduser().unlink(missing_ok=True)
    agents = _stand_in_codex()
    with website(f"{entry['version']} file://{tar} {entry['sha256']}\n", key) as (address, asked):
        done = subprocess.run(
            ["sh", "-s", "--", "--setup", code],
            input=(REPO / "install.sh").read_text(),
            env={
                **{name: value for name, value in os.environ.items() if name != "PYTHONPATH"},
                "ROSADELMAR_SITE": address,
                "PATH": f"{agents}{os.pathsep}{os.environ['PATH']}",
            },
            capture_output=True,
            text=True,
            start_new_session=True,
            timeout=300,
        )
    platform = release.PLATFORM
    assert ("GET", f"/api/v1/computers/setup/{code}?platform={platform}&format=text") in asked
    assert (
        "POST",
        "/api/v1/computers/redeem",
        {"code": code, "name": socket.gethostname().split(".")[0]},
    ) in asked, asked
    assert pair.KEY.expanduser().read_text() == f"{key}\n", done.stderr
    steps = [line for line in done.stdout.splitlines() if line.startswith("rosadelmar: ")]
    assert any("service on" in line for line in steps), done.stdout
    assert done.returncode != 0 and "run `rosadelmar computer setup` again" in done.stderr, (
        done.stderr
    )
    # On the computer it paired, setup added rosadelmar, on the website it was named, to the agent
    # installed here, though the doctor failed, and so said nothing of what to do next.
    launcher = str(release.ROOT / release.CURRENT / "bin/rosadelmar")
    added = (agents / "asked").read_text().splitlines()
    site = ["--env", f"ROSADELMAR_SITE={address}"]
    assert added == ["mcp", "add", "rosadelmar", *site, "--", launcher, "mcp"], added
    connected = [line for line in done.stdout.splitlines() if "Codex: ran `codex mcp add" in line]
    assert connected, done.stdout
    assert "Choose this computer on" not in done.stdout, done.stdout
    said(
        "by_code", code=done.returncode, steps=steps, connected=connected, stderr=done.stderr[-400:]
    )


def by_update() -> None:
    """The one line with no option, piped to ``sh`` with no terminal, on the
    computer ``by_code`` paired, against a stand-in website that names the tar the build made to
    the key it keeps: the release is asked for by that key, and setup runs with no code. The live
    relay holds no key a stand-in gave, so setup sets that key aside and pairs again by its
    person's step, which the stand-in approves at once with another key."""
    entry, tar = _built()
    kept = pair.KEY.expanduser()
    refused = kept.read_text().strip()
    key = "rdmc_" + secrets.token_urlsafe(32)[:43]
    with website(f"{entry['version']} file://{tar} {entry['sha256']}\n", key) as (address, asked):
        done = subprocess.run(
            ["sh", "-s"],
            input=(REPO / "install.sh").read_text(),
            env={
                **{name: value for name, value in os.environ.items() if name != "PYTHONPATH"},
                "ROSADELMAR_SITE": address,
            },
            capture_output=True,
            text=True,
            start_new_session=True,
            timeout=300,
        )
    platform = release.PLATFORM
    route = f"/api/v1/computers/releases?platform={platform}&format=text"
    assert ("GET", route, f"Bearer {refused}") in asked, asked
    posted = [one[1] for one in asked if one[0] == "POST" and one[1] != "/mcp"]
    assert posted == ["/api/v1/computers/pair", "/api/v1/computers/token"], (asked, done.stderr)
    assert kept.read_text() == f"{key}\n", "the key the pairing gave is kept"
    aside = kept.with_name(f"{kept.name}.refused")
    assert aside.read_text().strip() == refused, "the key the relay refused is set aside"
    steps = [line for line in done.stdout.splitlines() if line.startswith("rosadelmar: ")]
    assert any("set aside" in line for line in steps), done.stdout
    assert any("service on" in line for line in steps), done.stdout
    assert done.returncode != 0 and "run `rosadelmar computer setup` again" in done.stderr, (
        done.stderr
    )
    assert "code may be spent" not in done.stderr, done.stderr
    said("by_update", code=done.returncode, steps=steps, stderr=done.stderr[-400:])


def uninstalled() -> None:
    """``rosadelmar uninstall`` leaves nothing of ours here: no service, its unit or agent neither
    written nor held by systemd or launchd, no link of ours in ``~/.local/bin``, no release, and
    rosadelmar removed from the agent installed here, a stand-in Codex. How it ended is said: the
    key's revocation at the site rides the site's sign-in, which this computer holds none of, so
    that step is said not done."""
    agents = _stand_in_codex()
    done = subprocess.run(
        [release.BIN / "rosadelmar", "uninstall"],
        env={**os.environ, "PATH": f"{agents}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    steps = done.stdout.splitlines()
    removed = (agents / "asked").read_text().splitlines()
    assert removed == ["mcp", "remove", "rosadelmar"], f"removed from Codex: {removed} {steps}"
    assert not _service().exists() and not _managed(), f"the service is gone: {steps}"
    assert release.links() == [], f"no link of ours: {release.links()}"
    assert not release.ROOT.exists(), f"no release: {steps}"
    said("uninstalled", code=done.returncode, steps=steps)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--live", action="store_true", help="also the steps that reach the live relay and site"
    )
    live = parser.parse_args().live
    laid()
    if live:
        serving()
        doctor()
        by_code()
        by_update()
    # Last: it removes the release whose interpreter this check runs on.
    uninstalled()


if __name__ == "__main__":
    main()
