#!/usr/bin/env python3
"""Move Durin's verifier, which is written in rosadeImar/verifier and never here: its source,
src/verifier/, and its pin, release/verifier.toml.

    uv run python release/verifier_pin.py --commit REV [--repo URL_OR_PATH]
    uv run python release/verifier_pin.py --local PATH

Each lays src/verifier/ whole, staged, nothing of the earlier copy left, and writes the Git tree of
what it laid, the same id in any repository. Commit both. One that is refused leaves src/verifier/
and the pin as they were.

``--commit`` lays it as the commit REV of a repository holds it, the verifier's own unless
``--repo`` names another, and writes that commit, never where it was read from.

``--local`` lays the files of a checkout of the verifier at PATH as they lie there, committed or not
and none that it ignores, and writes ``local = true`` and no commit: for work on both at once. No
such pin is merged: ``tests/test_durin_walls.py`` refuses it.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

TREE = Path(__file__).resolve().parents[1]
# Where the verifier is written.
REPOSITORY = "https://github.com/rosadeImar/verifier"
PIN = TREE / "release/verifier.toml"
COPY = "src/verifier"
TABLE = "[verifier]\n"


def git(*arguments: str) -> str:
    done = subprocess.run(["git", *arguments], cwd=TREE, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"verifier_pin: {done.stderr.strip()}")
    return done.stdout.strip()


def cleared() -> None:
    """Nothing of the copy Durin holds, in its index or its folder."""
    git("rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", COPY)
    shutil.rmtree(TREE / COPY, ignore_errors=True)


def lay(repository: str, ref: str) -> dict[str, str]:
    """src/verifier/ as ``ref`` of ``repository`` holds it, staged: its commit, and its tree."""
    git("fetch", "--quiet", "--no-tags", repository, ref)
    commit = git("rev-parse", "FETCH_HEAD^{commit}")
    tree = git("rev-parse", f"{commit}:{COPY}")
    cleared()
    git("read-tree", f"--prefix={COPY}/", "-u", tree)
    return {"commit": commit, "tree": tree}


def lay_local(checkout: Path) -> dict[str, str | bool]:
    """src/verifier/ as the files of ``checkout`` lie there, but those it ignores, staged: its
    tree."""
    listed = ("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", COPY)
    names = git("-C", str(checkout), *listed).split("\0")
    # One it tracks may be deleted there.
    held = [name for name in names if (checkout / name).is_file()]
    if not held:
        raise SystemExit(f"verifier_pin: {checkout} holds no {COPY}")
    cleared()
    for name in held:
        (TREE / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(checkout / name, TREE / name, follow_symlinks=False)
    git("add", "--force", "--", COPY)
    return {"tree": git("write-tree", f"--prefix={COPY}/"), "local": True}


def write(pin: dict[str, str | bool]) -> None:
    """The pin's table, under the comment it opens with."""
    said = PIN.read_text()
    # A plain string and a boolean are written in TOML as in JSON.
    rows = "".join(f"{key} = {json.dumps(value)}\n" for key, value in pin.items())
    PIN.write_text(said[: said.index(f"\n{TABLE}") + 1] + TABLE + rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    to = parser.add_mutually_exclusive_group(required=True)
    to.add_argument("--commit", metavar="REV", help="a commit in full, or a branch or tag")
    to.add_argument("--local", type=Path, metavar="PATH", help="a checkout of the verifier")
    parser.add_argument("--repo", metavar="URL_OR_PATH", help=f"where REV is ({REPOSITORY})")
    given = parser.parse_args(argv)
    if given.repo and not given.commit:
        parser.error("--repo says where --commit's REV is")
    if given.local:
        pin = lay_local(given.local.resolve())
    else:
        # A path is this shell's, and Git runs at the tree's top.
        there = given.repo or REPOSITORY
        pin = lay(str(Path(there).resolve()) if Path(there).is_dir() else there, given.commit)
    write(pin)
    print(f"{COPY} {pin['tree']}, of {pin.get('commit', given.local)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
