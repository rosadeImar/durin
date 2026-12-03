#!/usr/bin/env python3
"""The one command that signs durin's releases: each release's entry on stdin, one JSON object
a line as ``build.py`` prints it, out on stdout with its ``signature``, the Ed25519 signature of the
statement of its version, platform and SHA-256 (``durin.rosadelmar.release.statement``), in base64.

The key is its holder's, wherever they keep it: a file (``--key FILE``), or with ``--key -`` the
start of stdin, before the entries, as the release job passes its secret: its first line, or a PEM
block through its ``-----END`` line. A key is its 32-byte seed in base64, or a PEM private key.
Which public key signed goes to stderr, in base64, the form in which a computer will carry the keys
it takes; ``--public`` prints only that, for the key's holder to give.

    uv run python release/sign.py --key FILE < entries.jsonl > signed.jsonl
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from durin.rosadelmar.release import statement


def private(text: str) -> Ed25519PrivateKey:
    """The key ``text`` holds: a PEM private key of Ed25519, or a 32-byte seed in base64."""
    text = text.strip()
    if text.startswith("-----BEGIN"):
        key = serialization.load_pem_private_key(text.encode(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise SystemExit("sign: the key is not an Ed25519 key")
        return key
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(text, validate=True))


def given(stdin) -> str:
    """The key at the start of ``stdin``: its first line, or a PEM block through its end line."""
    text = line = stdin.readline()
    while text.startswith("-----BEGIN") and line and not line.startswith("-----END"):
        line = stdin.readline()
        text += line
    return text


def public(key: Ed25519PrivateKey) -> str:
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def signature(key: Ed25519PrivateKey, entry: dict) -> str:
    """The signature of ``entry``'s statement by ``key``, in base64."""
    said = statement(entry["version"], entry["platform"], entry["sha256"])
    return base64.b64encode(key.sign(said)).decode()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--key", required=True, help="the key's file, or - for stdin's first line")
    parser.add_argument("--public", action="store_true", help="print the key's public half alone")
    arguments = parser.parse_args(argv)
    text = given(sys.stdin) if arguments.key == "-" else Path(arguments.key).read_text()
    key = private(text)
    if arguments.public:
        print(public(key))
        return
    print(f"sign: signed by {public(key)}", file=sys.stderr)
    for line in sys.stdin:
        if line.strip():
            entry = json.loads(line)
            print(json.dumps({**entry, "signature": signature(key, entry)}))


if __name__ == "__main__":
    main()
