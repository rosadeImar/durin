"""A computer's durin updating itself.

The release the relay names to its key for its platform (``durin.rosadelmar.relay.release``) is
taken only where a key durin carries signed it (``durin.rosadelmar.release.signed``), it is newer
than this durin and it was not tried here and set aside (``offered``), but one whose trial ended as
the relay stayed out of reach, a day after (``aside``). It is downloaded by its URL
and laid beside the others once it is the file its SHA-256 names (``lay``), and not used yet: it
goes on trial (``durin.rosadelmar.release.begin``), and the service's launcher serves it once. It
keeps itself only once it has connected and its doctor passes no worse than the one before it, which
``durin.computer.host`` checks as it starts (``TRIAL_SECONDS``); else the launcher sets it aside and
serves the version before. One whose serving lists no runs within ``TRIAL_SECONDS`` of its doctor
passing ends so too.

A version laid here, newer than this durin and not set aside, waits to be tried (``waiting``),
whoever laid it: the host itself, at its start, every ``SECONDS``, as its person asks from the
website and as the relay refuses it as outdated, or its person's ``durin update``
(``durin.computer.cli``). The host begins its trial only while no session it holds is mid-turn, and
once one waits it starts no new turn for ``HOLD_SECONDS``, so that a busy computer's turns end and
it updates; where a lab is still mid-turn then, it starts them again and tries the version at the
next moment none is, the run's end at the latest (``durin.computer.host``). A host refused as
outdated holds none and begins it at once, as ``durin update --now`` does. Only a durin the
releases' launcher started updates by itself (``releases``), so that a durin run from a checkout
never lays one it would not serve; and its person can turn that off (``durin update off``: a file
beside the key, ``OFF``).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import tempfile
import time
import urllib.request
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from durin import __version__
from durin.rosadelmar import relay, release, site

# How often a host asks for a newer release, and how long a version on trial has to connect.
SECONDS = 6 * 3600.0
TRIAL_SECONDS = 600.0
# The longest a host holds its labs' new turns for a newer release, so that one lab's long turn
# does not keep its resting groupmates' wakes waiting for it.
HOLD_SECONDS = 180.0
# How long after it was set aside a version whose trial never reached the relay is taken again.
AGAIN_SECONDS = 24 * 3600.0
# The file beside the computer's key that turns its host's own updates off, and the most a
# release's file may be.
OFF = "updates-off"
LARGEST = 2**30
_DOWNLOAD_SECONDS = 120


def releases() -> Path | None:
    """The folder of releases this durin's launcher serves from, where the launcher started
    it."""
    named = os.environ.get(release.RELEASES)
    return None if not named else Path(named)


def off(key: Path) -> bool:
    """Whether the person turned the host's own updates off, beside its ``key``."""
    return (key.parent / OFF).exists()


def turn(key: Path, on: bool) -> None:
    """The host's own updates turned on or off, beside its ``key``."""
    switch = key.parent / OFF
    if on:
        switch.unlink(missing_ok=True)
    else:
        switch.touch()


def offered(
    url: str, token: str, root: Path, keys: Collection[str] = release.KEYS, again: bool = False
) -> tuple[dict[str, Any] | None, str]:
    """The release the relay at ``url`` names to the key ``token`` that this computer takes, and
    its words; else None, and why not. One tried here and set aside is taken ``again`` alone, as its
    person asks, by hand or from the website."""
    if release.PLATFORM is None:
        return None, "no release of rosadelmar is built for this computer's platform"
    entry = relay.release(url, token, release.PLATFORM)
    if not isinstance(entry, dict):
        return None, "the relay names no release to this computer"
    version = entry.get("version")
    if not release.signed(entry, release.PLATFORM, keys):
        return (
            None,
            f"rosadelmar {version}, which the relay names, is signed by no key this computer takes",
        )
    if not site.newer(version):
        return (
            None,
            f"rosadelmar {version}, which the relay names, is not newer than {__version__}",
        )
    if not again and version in aside(root):
        return (
            None,
            f"rosadelmar {version} was tried here and set aside: rosadelmar update tries it again",
        )
    return dict(entry), f"rosadelmar {version}"


def aside(root: Path) -> set[str]:
    """The versions set aside under ``root`` that this computer does not take again: each but one
    whose trial ended as the relay stayed out of reach (``durin.rosadelmar.release.unreached``),
    set aside over ``AGAIN_SECONDS`` ago, which says nothing of the version."""
    unreached, now = root / release.UNREACHED, time.time()
    return {
        version
        for version in release.aside(root)
        if not (unreached / version).exists()
        or now - (root / release.ASIDE / version).stat().st_mtime <= AGAIN_SECONDS
    }


def retried(root: Path) -> bool:
    """Whether a host may itself take again a release set aside under ``root``, which the relay's
    floor demands of one that is outdated: none was set aside there in the last ``SECONDS``. So a
    release that fails its trial is fetched and tried once in that time, not at each start of its
    service, which starts again seconds after it ends."""
    folder = root / release.ASIDE
    marks = [mark.stat().st_mtime for mark in folder.iterdir()] if folder.is_dir() else []
    return not marks or time.time() - max(marks) > SECONDS


def waiting(root: Path) -> str | None:
    """The newest version laid under ``root`` that is newer than this durin and was not set
    aside, which waits to be tried; else None. Only what checked a release's signature and SHA-256
    lays a newer one there (``lay``), and a person who goes back to an older one by hand sets the
    newer aside (``durin.rosadelmar.release.main``)."""
    set_aside, newest = aside(root), None
    for version in release.versions(root):
        if site.newer(version) and version not in set_aside:
            if newest is None or site.newer(version, newest):
                newest = version
    return newest


def _asked(url: str) -> urllib.request.Request:
    """The download of ``url``, named as durin, as every request of its to our domain is: our
    domain's edge refuses Python's own name (403)."""
    return urllib.request.Request(url, headers={"User-Agent": site.USER_AGENT})


def lay(entry: Mapping[str, Any], root: Path) -> Path:
    """The release ``entry`` names, laid under ``root``: downloaded by its URL beside the others,
    at most ``LARGEST`` bytes, and laid once it is the file its SHA-256 names, in place of a folder
    of its version there already (``durin.rosadelmar.release.lay``), ``ValueError`` where it is
    another. A download a process left as it was killed, an hour old, goes first."""
    root.mkdir(parents=True, exist_ok=True)
    for left in root.glob(".incoming-*"):
        if time.time() - left.stat().st_mtime > 3600:
            shutil.rmtree(left, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix=".incoming-", dir=root) as incoming:
        tar = Path(incoming) / "release.tar.gz"
        with (
            urllib.request.urlopen(_asked(entry["url"]), timeout=_DOWNLOAD_SECONDS) as response,
            tar.open("wb") as file,
        ):
            while chunk := response.read(1 << 20):
                if file.tell() + len(chunk) > LARGEST:
                    raise ValueError(f"what came from {entry['url']} is over {LARGEST} bytes")
                file.write(chunk)
        with tar.open("rb") as file:
            got = hashlib.file_digest(file, "sha256").hexdigest()
        if got != entry["sha256"]:
            raise ValueError(f"what came from {entry['url']} is {got}, not {entry['sha256']}")
        with tarfile.open(tar) as archive:
            archive.extractall(incoming, filter="data")
        return release.lay(Path(incoming) / "durin", entry["version"], root)


__all__ = [
    "AGAIN_SECONDS",
    "HOLD_SECONDS",
    "LARGEST",
    "OFF",
    "SECONDS",
    "TRIAL_SECONDS",
    "aside",
    "lay",
    "off",
    "offered",
    "releases",
    "turn",
    "waiting",
]
