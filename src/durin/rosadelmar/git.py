"""Git's credential helper for the Git host the website's document names (``site.Document.git``),
which takes this computer's key as its person's bearer, as the site does: so a person, or their
agent, clones and pushes their team's repositories there with nothing else to set up.

``lay`` writes two lines to the person's global Git configuration, for that host alone: an empty
helper, which empties the list of helpers Git asks for it, so that no other (a Mac's
``osxkeychain``) is asked to store the key, then ``rosadelmar git-credential ADDRESS`` by its
launcher's whole path (``LAUNCHER``), since an agent's Git may run with a PATH that lacks it. Each
lay removes the section and adds the two lines again, so that they are the file's last: Git reads
the list in file order and empties only what came before. A helper set after them, in the same
file, in a repository's own configuration or by ``git -c``, is still sent the key to store, which
nothing of Git's that the Gits people have can read prevents; the key's revoking ends any copy.

It is laid at ``rosadelmar login`` and ``computer setup`` (``durin.computer.cli.paired``), and once
at the first command a new version runs (``first``, a mark in that version's folder), since a
version an update laid never runs its own setup. It writes nothing where Git is absent: on a Mac
with no Command Line Tools, ``git`` is a shim that opens Apple's install dialog, so it asks
``xcode-select -p`` first. ``rosadelmar uninstall`` removes the lines (``remove``).

``answer`` is the helper itself: its ``get`` gives Git the computer's key
(``durin.rosadelmar.pair.KEY``) as the password, with a user name, which Git asks for where it
lacks one, for the one host its line names and nothing for any other; its ``store`` and ``erase``
do nothing.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import TextIO

from durin import __version__
from durin.rosadelmar import pair, release, site

# The person's launcher of the command, which Git runs as the helper.
LAUNCHER = release.BIN / "rosadelmar"
# The user name the helper gives Git beside the key: the host reads the password alone.
USER = "rosadelmar"
# The mark, in a version's folder, that its first command laid the lines.
MARK = "git-laid"


def present(path: str | None = None) -> bool:
    """Whether Git is on this computer: on a Mac, only where the Command Line Tools are, whose
    ``git`` is otherwise a shim that opens Apple's install dialog, so ``xcode-select -p`` is asked
    there and ``git`` never run."""
    if shutil.which("git", path=path) is None:
        return False
    return (
        sys.platform != "darwin"
        or subprocess.run(["xcode-select", "-p"], capture_output=True).returncode == 0
    )


def helper(address: str, launcher: Path = LAUNCHER) -> str:
    """The helper's line for ``address``: the launcher's whole path, which Git runs through the
    shell, quoted where it needs it (then as a line of the shell's own, ``!``)."""
    line = shlex.join([str(launcher), "git-credential", address])
    return line if line.startswith("/") else f"!{line}"


def _config(*words: str, check: bool = True) -> None:
    subprocess.run(
        ["git", "config", "--global", *words], check=check, capture_output=True, text=True
    )


def remove(address: str) -> None:
    """The section of ``address`` gone from the person's global Git configuration, where it is."""
    _config("--remove-section", f"credential.{address}", check=False)


def lay(address: str | None, launcher: Path = LAUNCHER) -> bool:
    """The two lines of ``address`` written again, last, to the person's global Git configuration,
    and whether they were: not where no address is named or Git is absent.
    ``subprocess.CalledProcessError`` where Git would not write them."""
    if address is None or not present():
        return False
    remove(address)
    for value in ("", helper(address, launcher)):
        _config("--add", f"credential.{address}.helper", value)
    return True


def configure() -> str | None:
    """The lines laid from the website's document now, where this is a release laid as durin's
    are, whose launcher Git runs: what to say of it, or None where nothing was laid."""
    if not release.laid():
        return None
    address = site.read(path=pair.KEY.expanduser().parent / site.KEPT.name).document.git
    try:
        if not lay(address):
            return None
    except (OSError, subprocess.CalledProcessError) as error:
        failed = getattr(error, "stderr", None) or error
        return f"Git's credential helper for {address} is not set: {failed!s}".strip()
    return f"Git takes this computer's key for {address}, by `rosadelmar git-credential`"


def first(root: Path = release.ROOT) -> str | None:
    """At the first command of this version, laid as durin's are, the lines laid (``configure``)
    and its mark set, whatever came of it: the next version, or a ``login``, lays them again."""
    mark = root / __version__ / MARK
    if not release.laid() or mark.exists():
        return None
    said = configure()
    mark.touch()
    return said


def answer(address: str, verb: str, asked: TextIO, key: Path | None = None) -> str:
    """What the helper says to Git: for ``get`` of ``address``'s host, the user name and this
    computer's key (``key``, ``pair.KEY`` unless named), where it keeps one; nothing for any other
    host or verb."""
    if verb != "get":
        return ""
    said = {}
    for line in asked:
        if not line.strip():
            break
        name, _, value = line.rstrip("\n").partition("=")
        said[name] = value
    ours = urllib.parse.urlsplit(address)
    if (said.get("protocol"), said.get("host")) != (ours.scheme, ours.netloc):
        return ""
    try:
        secret = (key or pair.KEY).expanduser().read_text().strip()
    except FileNotFoundError:
        return ""
    return f"username={USER}\npassword={secret}\n"


__all__ = [
    "LAUNCHER",
    "MARK",
    "USER",
    "answer",
    "configure",
    "first",
    "helper",
    "lay",
    "present",
    "remove",
]
