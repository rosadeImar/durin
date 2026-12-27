"""This repository is public from its first commit, so no file of it names what is Rosadelmar's
alone: a study, a plan or a pull request of the private repository Durin was written in before
2.0.0, a host, bucket or login of ours, or a person's address."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

TREE = Path(__file__).resolve().parents[1]

# A study, by its folder (`LOGIN/NAME-YYYYMMDD`); a plan, by its file, its folder, its date or one
# of its steps or decisions; a pull request of the private repository (its numbers have four
# digits; this one's are counted afresh); a run, by its label; a host or a bucket, by the prefix
# every one of ours has but the public command of the verifier Durin carries, an account's name or a
# box's; a login, by the folders that name one (a runner's, Homebrew's or a test's `person`, is no
# one's); and a person's address (a test's, at a domain kept for examples, is no one's). A word is
# broken by `(?:)` where this file would otherwise name it.
SCRUBBED = re.compile(
    r"\b[a-z]+/[a-z0-9-]+-20\d{6}\b|evidence/(?:)studies"
    r"|\b20\d\d-\d\d-\d\d_[a-z]|exec-(?:)plans|\bplan (?:of )?\d|\bDecision (?:)log\b"
    r"|\bstep[\s#]+\d[a-z]\b"
    r"|\b(?:vliw|amm-run)-\d+\b"
    r"|#\d{4}\b"
    r"|\brmd-(?!verifier\b)[a-z0-9]|\baws-\d\b|\brosadelmar-(?:euw1|research|tasks)\b|s3:(?:)//"
    r"|\b(?:request|research) (?:)box\b|\bsite (?:)host\b"
    r"|/data/(?:)rosadelmar|/home/(?!runner/|linuxbrew/|person\b)\w|/Users/(?!runner/|Shared/|person\b)\w"
    r"|[\w.+-]+@(?!example\.(?:org|com)\b)[\w-]+\.[a-z][\w.-]*"
)


def _files() -> list[str]:
    """Every file of the tree that Git tracks or would: what a commit of it can hold."""
    listed = ["git", "-C", TREE, "ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    names = subprocess.run(listed, check=True, capture_output=True).stdout.decode().split("\0")
    return [name for name in names if name and (TREE / name).is_file()]


def test_no_file_names_what_is_ours_alone():
    named = {
        name: found.group()
        for name in _files()
        if (found := SCRUBBED.search((TREE / name).read_text(errors="replace")))
    }
    assert named == {}
