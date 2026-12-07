"""What a computer shows as it updates itself from everyone's release into a built tar: a clean
Linux runner, where the one line laid the release the website names to everyone (its own
``install.sh --url URL --sha256 SHA256``), which then lays the tar the build made through its own
update (``durin.rosadelmar.update.lay``) and puts it on trial, as ``durin update --now`` does,
for its service's launcher to serve. It runs on that release's interpreter, from a clone that
holds the build's tar and its entry (``built/dist/`` and ``built/entry.json``):

    ~/.local/share/durin/current/python/bin/python3 -I release/updated_computer.py

So the code that lays and starts the new release is everyone's, as on a person's computer, and
this file uses only what every release since 2.3.0 holds. The website and the relay are stand-ins
on the runner's loopback, which the service is named (``ROSADELMAR_SITE``): the relay lists no
runs for a key no one paired and names no release, so the only update is this one. A runner holds
no key of ``durin.rosadelmar.release.KEYS``, so the release is laid by its entry alone, which is the
part a signature does not decide (``tests/test_durin_update.py`` holds that).

It holds, and ends 1 where it does not, that the built release keeps itself: its trial's doctor
gets as far as everyone's did, its own host lists its runs, and the launcher makes it ``current``
within ``durin.rosadelmar.update.TRIAL_SECONDS``. Each step is a line of JSON on stdout and in the
job's summary (``GITHUB_STEP_SUMMARY``).
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from durin import __version__
from durin.computer import doctor, service
from durin.rosadelmar import pair, release, site, update

REPO = Path(__file__).resolve().parents[1]
# How long the built release has to keep itself beyond its trial's own bound.
MARGIN_SECONDS = 120.0
# The relay's routes a computer asks, as `durin.rosadelmar.relay` names them.
RUNS, RELEASE = "/v1/computer/runs", "/v1/computer/release"


def said(kind: str, **facts: Any) -> dict[str, Any]:
    """One reading, on stdout and in the job's summary."""
    line = json.dumps({"kind": kind, **facts}, sort_keys=True)
    print(line, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(f"- `{kind}`: `{line}`\n")
    return facts


@contextmanager
def stand_ins() -> Iterator[tuple[str, list[str]]]:
    """A stand-in website and relay at one address on this runner's loopback, and the durin of each
    list of runs it was asked for, by its name: its document names the relay at the same address,
    on the first wire, which lists no runs and names no release."""
    listed: list[str] = []

    class Stand(BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            here = f"127.0.0.1:{self.server.server_port}"
            if self.path == site.WELL_KNOWN:
                self._send(200, {"site": f"http://{here}", "relay": f"ws://{here}"})
            elif self.path == RUNS:
                listed.append(self.headers.get("User-Agent", ""))
                computer = {"id": "c", "name": "runner"}
                self._send(200, {"computer": computer, "login": "l", "runs": [], "ended": []})
            else:
                self._send(404, {"error": "not_found"})

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Stand)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", listed
    finally:
        server.shutdown()
        server.server_close()


def main() -> None:
    entry = json.loads((REPO / "built/entry.json").read_text())
    built = entry["version"]
    if not site.newer(built):
        said("updated", everyones=__version__, built=built, tried=False)
        return
    key = pair.KEY.expanduser()
    key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    key.write_text("rdmc_" + secrets.token_urlsafe(32)[:43] + "\n")
    key.chmod(0o600)
    with stand_ins() as (address, listed):
        # The service's host and this process read the same stand-ins.
        os.environ["ROSADELMAR_SITE"] = address
        named = f"ROSADELMAR_SITE={address}"
        subprocess.run(["systemctl", "--user", "set-environment", named], check=True)
        command = release.BIN / "rosadelmar"
        subprocess.run([command, "computer", "service", "on"], check=True, capture_output=True)
        deadline = time.monotonic() + update.TRIAL_SECONDS
        while site.USER_AGENT not in listed:
            assert time.monotonic() < deadline, "everyone's release never listed its runs"
            time.sleep(1)
        reach = doctor.measured(key)
        assert reach is not None and reach >= doctor.CONNECTED, reach
        said("serving", version=__version__, reach=reach)
        # As `durin update --now` does once the relay names a release its key signed.
        tar = REPO / "built/dist" / entry["file"]
        update.lay({**entry, "url": tar.as_uri()}, release.ROOT)
        release.begin(built, reach, release.ROOT)
        service.again()
        current = release.ROOT / release.CURRENT
        deadline = time.monotonic() + update.TRIAL_SECONDS + MARGIN_SECONDS
        while release.trial(release.ROOT) is not None or current.resolve().name != built:
            if release.trial(release.ROOT) is None:
                raise AssertionError(f"{built} was set aside: current is {current.resolve().name}")
            assert time.monotonic() < deadline, f"{built} did not keep itself in time"
            time.sleep(1)
        assert f"durin/{built}" in listed, listed
    said("updated", everyones=__version__, built=built, tried=True, kept=True)


if __name__ == "__main__":
    main()
