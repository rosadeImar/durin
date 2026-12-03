"""Durin's release tools (`release/sign.py`, `install.sh`): the signing command signs each
release's statement with its holder's key, however it is given; and the install script lays the
release it is named by its SHA-256 and no other, by a setup code or a computer's key, and replaces a
rosadelmar of before 2.0.0 only once the release that replaces it is here."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import sign
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from durin.rosadelmar import release

# The one line's script, at the root of the tree the signer's folder is in.
INSTALL = Path(sign.__file__).resolve().parents[1] / "install.sh"
SHA = "a" * 64


def _signed(key_text: str, *entries: dict) -> list[dict]:
    """What the signing command prints of ``entries``, given the key at the start of stdin, as the
    release job gives its secret."""
    given = key_text + "".join(json.dumps(entry) + "\n" for entry in entries)
    stdin, stdout = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = io.StringIO(given), io.StringIO()
    try:
        sign.main(["--key", "-"])
        printed = sys.stdout.getvalue()
    finally:
        sys.stdin, sys.stdout = stdin, stdout
    return [json.loads(line) for line in printed.splitlines()]


@pytest.mark.parametrize("form", ["seed", "pem"])
def test_the_signing_command_signs_each_releases_statement_with_the_key_it_is_given(form):
    """Each entry comes back as it went, with the Ed25519 signature of its statement by the key
    given at the start of stdin, a seed's line or a PEM's block."""
    key = Ed25519PrivateKey.generate()
    if form == "seed":
        raw = key.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        text = base64.b64encode(raw).decode() + "\n"
    else:
        text = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
    entries = [
        {"platform": "mac", "file": "a.tar.gz", "version": "0.3.0", "bytes": 9, "sha256": SHA},
        {"platform": "linux-amd64", "file": "b.gz", "version": "0.3.0", "bytes": 9, "sha256": SHA},
    ]
    signed = _signed(text, *entries)
    assert [{name: one[name] for name in entry} for one, entry in zip(signed, entries)] == entries
    for one in signed:
        said = release.statement(one["version"], one["platform"], one["sha256"])
        key.public_key().verify(base64.b64decode(one["signature"]), said)


@pytest.mark.skipif(
    (os.uname().sysname, os.uname().machine) not in {("Linux", "x86_64"), ("Darwin", "arm64")},
    reason="the install script installs on a platform durin is built for",
)
def test_the_install_script_lays_the_release_named_by_its_sha256_and_no_other(tmp_path):
    """The script takes the release it is named, by its address and SHA-256: one that is not that
    release lays nothing and leaves nothing; the release named is extracted in a folder of its own
    inside the folder releases lie in and run on its own Python to lay itself
    (`durin.rosadelmar.release`)."""
    made = tmp_path / "made/durin/python/bin"
    made.mkdir(parents=True)
    (made / "python3").write_text('#!/bin/sh\necho "$0 $*" > "$HOME/laid"\n')
    (made / "python3").chmod(0o755)
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tmp_path / "made/durin", "durin")
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    home = tmp_path / "home"
    home.mkdir()

    def install(named: str) -> subprocess.CompletedProcess:
        argv = ["sh", str(INSTALL), "--url", f"file://{archive}", "--sha256", named]
        environment = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
        return subprocess.run(argv, env=environment, capture_output=True, text=True)

    refused = install("b" * 64)
    assert refused.returncode == 4 and "nothing is installed" in refused.stderr
    assert not (home / "laid").exists() and not list((home / ".local/share/durin").iterdir())
    assert install(sha).returncode == 0
    run = (home / "laid").read_text()
    assert re.fullmatch(
        rf"{home}/\.local/share/durin/\.incoming-\w+/durin/python/bin/python3"
        r" -I -m durin\.rosadelmar\.release --lay\n",
        run,
    )
    assert not list((home / ".local/share/durin").iterdir())


@pytest.mark.skipif(
    (os.uname().sysname, os.uname().machine) not in {("Linux", "x86_64"), ("Darwin", "arm64")},
    reason="the install script installs on a platform durin is built for",
)
def test_the_install_script_by_a_setup_code_lays_the_release_the_site_names_and_sets_up(tmp_path):
    """The one line, `--setup CODE`: the script asks the site it is named (`ROSADELMAR_SITE`) for
    the release this computer takes by the code, as a plain line, lays it, and runs the laid
    release's setup with the code, the same site and no stdin, `rosadelmar computer setup`; an
    unknown, spent or expired code lays nothing and says to copy a fresh line; a setup that fails
    says to run `rosadelmar computer setup` again, not the line."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    made = tmp_path / "made/durin/python/bin"
    made.mkdir(parents=True)
    # The release lays itself: here, under `current`, each launcher `LAUNCHERS` names, which says
    # how it was run.
    launcher = tmp_path / "launcher"
    launcher.write_text(
        '#!/bin/sh\necho "$(basename "$0") $ROSADELMAR_SITE $*" > "$HOME/setup"\n'
        'cat >> "$HOME/setup"\nexit $ENDS\n'
    )
    launcher.chmod(0o755)
    (made / "python3").write_text(
        '#!/bin/sh\nmkdir -p "$HOME/.local/share/durin/current/bin"\n'
        f"for name in $LAUNCHERS; do cp {launcher} "
        '"$HOME/.local/share/durin/current/bin/$name"; done\n'
    )
    (made / "python3").chmod(0o755)
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tmp_path / "made/durin", "durin")
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    platform = {"Darwin": "mac", "Linux": "linux-amd64"}[os.uname().sysname]
    asked = []
    # Codes of the website's shape, `rdms_` and 43 characters of base64url, `_` and `-` among them.
    GOOD, SPENT, NONE = (f"rdms_{word}_-{'x' * 36}" for word in ("good1", "spent", "none1"))

    class Site(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            code = self.path.split("/")[-1].split("?")[0]
            status = {GOOD: 200, SPENT: 410}.get(code, 404)
            body = f"0.9.9 file://{archive} {sha}\n".encode() if status == 200 else b"{}"
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_port}"
    home = tmp_path / "home"
    home.mkdir()

    def install(code: str, ends: int = 0) -> subprocess.CompletedProcess:
        shutil.rmtree(home / ".local/share/durin/current", ignore_errors=True)
        environment = {"HOME": str(home), "PATH": "/usr/bin:/bin", "ROSADELMAR_SITE": f"{site}/"}
        return subprocess.run(
            ["sh", str(INSTALL), "--setup", code],
            env={**environment, "ENDS": str(ends), "LAUNCHERS": "rosadelmar durin"},
            input="the rest of the script",
            capture_output=True,
            text=True,
        )

    try:
        for code, why in ((NONE, "knows no setup code"), (SPENT, "spent or has expired")):
            refused = install(code)
            assert refused.returncode == 6, refused.stderr
            assert why in refused.stderr and f"{site}/computer" in refused.stderr
            assert not (home / "setup").exists()
        assert install("bad code!").returncode == 2
        done = install(GOOD)
        assert done.returncode == 0, done.stderr
        assert asked[-1] == f"/api/v1/computers/setup/{GOOD}?platform={platform}&format=text"
        # Setup is given the site and the code, and reads nothing of stdin.
        said = f"rosadelmar {site} computer setup --code {GOOD}\n"
        assert (home / "setup").read_text() == said
        failed = install(GOOD, ends=3)
        assert failed.returncode == 3 and "run `rosadelmar computer setup` again" in failed.stderr
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(
    (os.uname().sysname, os.uname().machine) not in {("Linux", "x86_64"), ("Darwin", "arm64")},
    reason="the install script installs on a platform durin is built for",
)
def test_the_install_line_lays_the_release_the_site_names_and_sets_the_computer_up(tmp_path):
    """The one line, with no option: the script asks the site for the release this computer takes,
    as a plain line, bearing its key in a header (never in curl's arguments) where it keeps one and
    none where it keeps none, lays it, and runs the laid release's setup with no code, the same site
    and no stdin, which pairs a computer with no key and keeps the key of one that has it; a key the
    site does not take (401) is set aside beside itself, said, and the release asked for as by a
    computer with none, whose setup pairs it; `--update`, which older lines say, is the same line; a
    setup that fails says to run `rosadelmar computer setup` again, and of no code."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    made = tmp_path / "made/durin/python/bin"
    made.mkdir(parents=True)
    launcher = tmp_path / "launcher"
    launcher.write_text(
        '#!/bin/sh\necho "$(basename "$0") $ROSADELMAR_SITE $*" > "$HOME/setup"\n'
        'cat >> "$HOME/setup"\nexit $ENDS\n'
    )
    launcher.chmod(0o755)
    (made / "python3").write_text(
        '#!/bin/sh\nmkdir -p "$HOME/.local/share/durin/current/bin"\n'
        f"cp {launcher} "
        '"$HOME/.local/share/durin/current/bin/rosadelmar"\n'
    )
    (made / "python3").chmod(0o755)
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tmp_path / "made/durin", "durin")
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    platform = {"Darwin": "mac", "Linux": "linux-amd64"}[os.uname().sysname]
    key = f"rdmc_{'k' * 41}_-"
    asked = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            bearer = self.headers.get("Authorization")
            asked.append((self.path, bearer))
            taken = bearer in (None, f"Bearer {key}")
            body = f"0.9.9 file://{archive} {sha}\n".encode() if taken else b"{}"
            self.send_response(200 if taken else 401)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_port}"
    home = tmp_path / "home"
    home.mkdir()
    kept = home / ".config/durin/computer-key"

    def install(*words: str, ends: int = 0) -> subprocess.CompletedProcess:
        shutil.rmtree(home / ".local/share/durin/current", ignore_errors=True)
        environment = {"HOME": str(home), "PATH": "/usr/bin:/bin", "ROSADELMAR_SITE": f"{site}/"}
        return subprocess.run(
            ["sh", str(INSTALL), *words],
            env={**environment, "ENDS": str(ends)},
            input="the rest of the script",
            capture_output=True,
            text=True,
        )

    try:
        # A computer with no key asks as anyone may, and its setup, given no code, pairs it.
        unpaired = install()
        assert unpaired.returncode == 0, unpaired.stderr
        assert asked[-1] == (f"/api/v1/computers/releases?platform={platform}&format=text", None)
        assert (home / "setup").read_text() == f"rosadelmar {site} computer setup\n"
        (home / "setup").unlink()
        kept.parent.mkdir(parents=True, mode=0o700)
        stale = f"rdmc_{'x' * 43}"
        kept.write_text(f"{stale}\n")
        refused = install()
        assert refused.returncode == 0, refused.stderr
        route = f"/api/v1/computers/releases?platform={platform}&format=text"
        assert asked[-2:] == [(route, f"Bearer {stale}"), (route, None)]
        assert not kept.exists()
        assert kept.with_name(f"{kept.name}.refused").read_text() == f"{stale}\n"
        assert f"set aside as {kept}.refused" in refused.stderr
        assert (home / "setup").read_text() == f"rosadelmar {site} computer setup\n"
        (home / "setup").unlink()
        assert install("--setup", f"rdms_{'x' * 43}", "--url", "file:///x").returncode == 2
        kept.write_text(f"{key}\n")
        for words in ((), ("--update",)):
            done = install(*words)
            assert done.returncode == 0, done.stderr
            assert asked[-1] == (
                f"/api/v1/computers/releases?platform={platform}&format=text",
                f"Bearer {key}",
            )
            # Setup is given the site and no code, and reads nothing of stdin; the key stays.
            assert (home / "setup").read_text() == f"rosadelmar {site} computer setup\n"
            assert kept.read_text() == f"{key}\n"
        failed = install(ends=11)
        assert failed.returncode == 11 and "run `rosadelmar computer setup` again" in failed.stderr
        assert "code may be spent" not in failed.stderr
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(
    (os.uname().sysname, os.uname().machine) not in {("Linux", "x86_64"), ("Darwin", "arm64")},
    reason="the install script installs on a platform durin is built for",
)
def test_a_rosadelmar_of_before_2_0_0_stays_until_the_release_that_replaces_it_is_here(tmp_path):
    """A computer set up before 2.0.0 keeps its rosadelmar where the site names no release (503,
    404, 409 or 410), the download does not come whole, or what came is not the release named, and
    is told what to do; only once the release is here, checked and extracted, is the old one's own
    `uninstall` run, before the new one is laid and set up."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    made = tmp_path / "made/durin/python/bin"
    made.mkdir(parents=True)
    launcher = tmp_path / "launcher"
    launcher.write_text('#!/bin/sh\necho "setup $*" >> "$HOME/order"\n')
    launcher.chmod(0o755)
    (made / "python3").write_text(
        '#!/bin/sh\necho lay >> "$HOME/order"\nmkdir -p "$HOME/.local/share/durin/current/bin"\n'
        f'cp {launcher} "$HOME/.local/share/durin/current/bin/rosadelmar"\n'
    )
    (made / "python3").chmod(0o755)
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tmp_path / "made/durin", "durin")
    whole = archive.read_bytes()
    sha = hashlib.sha256(whole).hexdigest()
    answer = {"status": 200, "line": ""}

    class Site(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/cut.tar.gz":
                # Its length said, and half of it sent before the connection ends.
                self.send_response(200)
                self.send_header("Content-Length", str(len(whole)))
                self.end_headers()
                self.wfile.write(whole[: len(whole) // 2])
                return
            body = answer["line"].encode() if answer["status"] == 200 else b"{}"
            self.send_response(answer["status"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_port}"
    home = tmp_path / "home"
    old = home / ".local/share/rosa-local/current/bin/rosadelmar"
    old.parent.mkdir(parents=True)
    # The rosadelmar of 1.x, whose `uninstall` removes its own folder.
    old.write_text(
        '#!/bin/sh\necho "old $*" >> "$HOME/order"\nrm -rf "$HOME/.local/share/rosa-local"\n'
    )
    old.chmod(0o755)

    def install(status: int, line: str, *words: str) -> subprocess.CompletedProcess:
        answer.update(status=status, line=line)
        environment = {"HOME": str(home), "PATH": "/usr/bin:/bin", "ROSADELMAR_SITE": site}
        argv = ["sh", str(INSTALL), *words]
        return subprocess.run(argv, env=environment, capture_output=True, text=True)

    code = f"rdms_{'x' * 43}"
    named = f"0.9.9 file://{archive} {sha}\n"
    try:
        for status, words, said in (
            (503, (), "try the line again"),
            (404, (), "try the line again"),
            (409, (), "try the line again later"),
            (410, (), "try the line again"),
            (404, ("--setup", code), "copy a fresh line"),
            (410, ("--setup", code), "copy a fresh line"),
            (200, (), "try the line again"),
        ):
            # The last: the site names a download that is cut part-way.
            line = named if status != 200 else f"0.9.9 {site}/cut.tar.gz {sha}\n"
            kept = install(status, line, *words)
            assert kept.returncode != 0 and said in kept.stderr, (status, words, kept.stderr)
            assert old.is_file() and not (home / "order").exists(), (status, words)
        unnamed = install(200, f"0.9.9 file://{archive} {'b' * 64}\n")
        assert unnamed.returncode == 4 and "try the line again" in unnamed.stderr
        assert old.is_file() and not (home / "order").exists()
        done = install(200, named)
        assert done.returncode == 0, done.stderr
        assert (home / "order").read_text().splitlines() == [
            "old uninstall",
            "lay",
            "setup computer setup",
        ]
        assert not old.exists()
    finally:
        server.shutdown()
        server.server_close()
