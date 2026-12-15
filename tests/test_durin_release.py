"""A release of durin on a computer (`durin.rosadelmar.release`): a computer takes a signature
under the keys it carries and no other; releases lie side by side, the one the person's launchers
run linked as `current`; and the service's launcher serves a version on trial once."""

from __future__ import annotations

import base64
import os
import subprocess
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from durin.rosadelmar import release

SHA = "a" * 64


# RFC 8032, section 7.1, tests 1 to 3: a public key, a message and its signature, in hex.
VECTORS = [
    (
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e3970"
        "1cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613"
        "d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760"
        "984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
]


@pytest.mark.parametrize(("key", "message", "signature"), VECTORS)
def test_the_standards_signatures_verify_and_none_changed_does(key, message, signature):
    key, message, signature = bytes.fromhex(key), bytes.fromhex(message), bytes.fromhex(signature)
    # The library agrees the vector is the standard's, so a vector mistyped here cannot pass.
    Ed25519PublicKey.from_public_bytes(key).verify(signature, message)
    assert release._verified(key, message, signature)
    for changed in range(0, 64, 13):
        flipped = bytearray(signature)
        flipped[changed] ^= 1
        assert not release._verified(key, message, bytes(flipped))
    assert not release._verified(key, message + b"x", signature)


def _public(key: Ed25519PrivateKey) -> str:
    """``key``'s public half, raw and in base64, as ``release.KEYS`` holds one."""
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def test_a_release_its_holder_signed_verifies_under_its_key_alone():
    """A computer takes a release under the key that signed it and no other, and none a change of
    version, platform or SHA-256 made, nor one unsigned; and durin carries the release key's public
    half alone, which no key a test makes is."""
    holder, stranger = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    entry = {"platform": "mac", "file": "a.tar.gz", "version": "0.3.0", "bytes": 9, "sha256": SHA}
    said = holder.sign(release.statement(entry["version"], entry["platform"], entry["sha256"]))
    signed = {**entry, "signature": base64.b64encode(said).decode()}
    keys = [_public(holder)]
    assert release.signed(signed, "mac", keys)
    assert not release.signed(signed, "mac", [_public(stranger)])
    assert not release.signed(signed, "linux-amd64", keys)
    assert not release.signed({**signed, "version": "0.3.1"}, "mac", keys)
    assert not release.signed({**signed, "sha256": "b" * 64}, "mac", keys)
    assert not release.signed(entry, "mac", keys)
    # durin carries the release key's public half alone: a key no release job holds signs
    # nothing it takes.
    assert len(release.KEYS) == 1 and not release.signed(signed, "mac")


def test_a_statement_names_one_release_alone():
    """A field that is not a version, a platform or a SHA-256 is refused, so that no field can
    carry another's words into the line signed."""
    assert release.statement("0.3.0", "mac", SHA) == f"durin release 0.3.0 mac {SHA}\n".encode()
    for version, platform, sha in [
        ("0.3.0 mac", "linux-amd64", SHA),
        ("0.3.0", "mac " + SHA, SHA),
        ("0.3.0", "mac", SHA.upper()),
        ("0.3.0\n", "mac", SHA),
    ]:
        with pytest.raises(ValueError):
            release.statement(version, platform, sha)


# The launchers of a release before the one command, and of one after it.
BEFORE = ("durin-host", "durin-pair", "durin-sign-in")
AFTER = ("durin", "durin-sign-in", "rosadelmar")


def _tree(folder: Path, version: str, names: tuple[str, ...] = AFTER) -> Path:
    tree = folder / f".incoming-{version}" / "durin"
    (tree / "bin").mkdir(parents=True)
    for name in names:
        (tree / "bin" / name).write_text(f"#!/bin/sh\necho {version}\n")
    return tree


def test_releases_lie_side_by_side_and_current_names_the_one_used(tmp_path):
    """Each release lies in its version's folder; using one links `current` to it and each of its
    launchers through `current`, over a link of ours and around what is the person's own, but the
    one its service alone runs (`durin`), and removes a link of ours to a launcher it lacks; a
    release laid, run on itself again, stays where it lies."""
    root, bin = tmp_path / "share/durin", tmp_path / "bin"
    bin.mkdir()
    (bin / "durin-pair").write_text("mine")
    (bin / "durin-sign-in").symlink_to(tmp_path / "elsewhere")
    first = release.lay(_tree(root, "0.3.0", BEFORE), "0.3.0", root)
    assert release.use("0.3.0", root, bin) == ["durin-pair", "durin-sign-in"]
    assert (root / "current").resolve() == first
    assert (bin / "durin-host").resolve() == first / "bin/durin-host"
    assert (bin / "durin-pair").read_text() == "mine"
    assert os.readlink(bin / "durin-sign-in") == str(tmp_path / "elsewhere")
    second = release.lay(_tree(root, "0.3.1"), "0.3.1", root)
    release.use("0.3.1", root, bin)
    assert (bin / "rosadelmar").resolve() == second / "bin/rosadelmar" and first.is_dir()
    assert not os.path.lexists(bin / "durin")
    # The launcher the newer release dropped goes from the person's PATH; theirs stays.
    assert not os.path.lexists(bin / "durin-host") and (bin / "durin-pair").read_text() == "mine"
    # A version laid again is the tree given again, whole: one a file of which went is mended.
    (first / "bin/durin-pair").unlink()
    again = _tree(root, "0.3.0", BEFORE)
    assert release.lay(again, "0.3.0", root) == first and not again.exists()
    assert sorted(path.name for path in (first / "bin").iterdir()) == sorted(BEFORE)
    assert not list(root.glob(".removing-*"))
    # Run on itself, through `current`, a laid release stays.
    assert release.lay(root / "current", "0.3.1", root) == second and second.is_dir()


def test_a_lay_puts_the_persons_command_on_their_path_once_where_it_is_not(tmp_path):
    """Where ``~/.local/bin`` is not on the PATH the install ran with, the lay writes the line that
    puts it there at the end of the startup file of its person's shell, once, and says so; where
    it is on it, or the shell is one whose file it does not know, it writes nothing, and the latter
    is told to put it there themselves."""
    home, bin = tmp_path, tmp_path / ".local/bin"
    zshrc = home / ".zshrc"
    zshrc.write_text("alias ll='ls -l'")
    environ = {"HOME": str(home), "SHELL": "/bin/zsh", "PATH": "/usr/bin:/bin"}
    assert "is put on your PATH in" in release.pathed(environ, bin)
    assert release.pathed(environ, bin) is None
    assert zshrc.read_text() == f"alias ll='ls -l'\n{release.PATH_LINE}\n"
    assert release.pathed({**environ, "PATH": f"{bin}:/usr/bin"}, bin) is None
    told = release.pathed({**environ, "SHELL": "/usr/bin/fish"}, bin)
    assert told == f"rosadelmar: put {bin} on your PATH to run rosadelmar by name"


def test_the_service_launcher_serves_a_version_on_trial_once_and_one_kept_from_then_on(tmp_path):
    """The service runs the releases' launcher, which `--lay` alone writes: it serves the version in
    use, naming its releases' folder to it; a version on trial it serves once, and one that ended
    before it kept itself it sets aside, serving the one in use again; a version kept is the one in
    use."""
    root, bin, log = tmp_path / "share/durin", tmp_path / "bin", tmp_path / "served"
    for version in ("0.3.0", "0.3.1"):
        tree = _tree(root, version)
        (tree / "bin/durin").write_text(
            f'#!/bin/sh\necho "{version} $* $DURIN_RELEASES" >> {log}\n'
        )
        (tree / "bin/durin").chmod(0o755)
        release.lay(tree, version, root)
    release.use("0.3.0", root, bin)
    release.launcher(root)
    written = (root / release.LAUNCHER).read_text()

    def served() -> str:
        subprocess.run(
            [str(root / release.LAUNCHER), "ROOT"], check=True, env={"PATH": "/usr/bin:/bin"}
        )
        return log.read_text().splitlines()[-1]

    assert served() == f"0.3.0 service serve ROOT {root}"
    release.begin("0.3.1", 4, root)
    assert release.trial(root) == ("0.3.1", 4)
    assert served().startswith("0.3.1 service serve ROOT")
    # It ended without keeping itself: set aside, and the version in use serves again.
    assert served().startswith("0.3.0 ") and release.aside(root) == {"0.3.1"}
    assert release.trial(root) is None and served().startswith("0.3.0 ")
    release.begin("0.3.1", 4, root)
    assert served().startswith("0.3.1 ")
    release.keep("0.3.1", root, bin)
    assert release.trial(root) is None and (root / "current").resolve() == root / "0.3.1"
    assert served().startswith("0.3.1 ") and served().startswith("0.3.1 ")
    # No version writes the launcher as it keeps itself; a version set aside goes on trial again.
    assert (root / release.LAUNCHER).read_text() == written
    release.begin("0.3.1", 4, root)
    assert release.aside(root) == set()


def test_a_version_kept_leaves_its_own_and_the_one_before_and_one_waiting_alone(tmp_path):
    """Laying removes nothing; a version that keeps itself removes every version's folder but its
    own, the one in use before it and a newer one waiting to be tried, each moved out of the
    versions' names first, the marks of versions set aside that are not newer than it; a newer
    version set aside loses its folder and keeps its mark, so is not offered again."""
    root, bin = tmp_path / "share/durin", tmp_path / "bin"
    for version in ("0.2.9", "0.3.0", "0.3.1", "0.3.2", "0.3.3"):
        release.lay(_tree(root, version), version, root)
    bin.mkdir()
    (root / release.ASIDE).mkdir()
    for version in ("0.2.9", "0.3.3"):
        (root / release.ASIDE / version).touch()
    release.use("0.3.0", root, bin)
    release.begin("0.3.1", 4, root)
    # What a keep killed as it removed a version left goes at the next.
    (root / ".removing-0.2.8/bin").mkdir(parents=True)
    release.keep("0.3.1", root, bin)
    assert sorted(release.versions(root)) == ["0.3.0", "0.3.1", "0.3.2"]
    assert not list(root.glob(".removing-*"))
    assert release.aside(root) == {"0.3.3"} and release.trial(root) is None
    assert (bin / "rosadelmar").resolve().parent.parent == (root / "0.3.1")


def test_the_service_says_whether_it_serves_through_the_releases_launcher(tmp_path, monkeypatch):
    """`durin service status` says `launched` beside `on` and `active`: a unit a durin
    before 0.2.9 wrote under the same name runs its own `durin.computer.host`, which a release laid
    beside it does not replace until the service is turned on again (the website's `computer setup`
    reads it)."""
    from durin.computer import service

    monkeypatch.setattr(service, "MAC", False)
    monkeypatch.setattr(service, "UNITS", tmp_path / "units")
    monkeypatch.setattr(release, "ROOT", tmp_path / "releases")
    answers = {"is-enabled": "enabled\n", "is-active": "active\n"}
    monkeypatch.setattr(
        service,
        "_systemctl",
        lambda verb, *_, check=True: subprocess.CompletedProcess([], 0, stdout=answers[verb]),
    )
    (tmp_path / "units").mkdir()
    unit = tmp_path / "units" / service.UNIT
    unit.write_text(
        service.unit(["/opt/durin-0.2.8/python/bin/python3", "-m", "durin.computer.host"])
    )
    assert service.status() == {"on": True, "active": True, "launched": False}
    unit.write_text(service.unit([str(release.ROOT / release.LAUNCHER)]))
    assert service.status() == {"on": True, "active": True, "launched": True}


def _launched(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(root / release.LAUNCHER), "ROOT"],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},
    )


def _served(root: Path, versions: tuple[str, ...]) -> None:
    for version in versions:
        tree = _tree(root, version)
        (tree / "bin/durin").write_text(f'#!/bin/sh\necho "{version} $*"\n')
        (tree / "bin/durin").chmod(0o755)
        release.lay(tree, version, root)
    release.launcher(root)


def test_the_service_launcher_serves_the_version_in_use_past_a_trial_it_cannot_read(tmp_path):
    """A `trying` that names no version, as a file emptied by a crash as it was written leaves
    it, is no trial: the launcher serves the version in use at that start and every start
    after, and sets nothing aside."""
    root, bin = tmp_path / "share/durin", tmp_path / "bin"
    _served(root, ("0.3.0", "0.3.1"))
    release.use("0.3.0", root, bin)
    (root / release.TRYING).write_text("")
    for _ in range(3):
        started = _launched(root)
        assert (started.returncode, started.stdout) == (0, "0.3.0 service serve ROOT\n")
    assert release.trial(root) is None and release.aside(root) == set()


def test_the_service_launcher_with_no_current_serves_the_version_last_used(tmp_path):
    """With no `current`, the launcher serves the version last used and names it `current` again,
    rather than ending at every start; never one laid that waits to be tried, which would serve
    untried with no version to fall back to; and where it knows none used, the oldest laid that
    was not set aside."""
    root, bin = tmp_path / "share/durin", tmp_path / "bin"
    _served(root, ("0.3.0", "0.3.1", "0.10.0", "0.11.0"))
    release.use("0.3.1", root, bin)
    (root / release.ASIDE).mkdir()
    (root / release.ASIDE / "0.11.0").touch()
    (root / release.CURRENT).unlink()
    for _ in range(2):
        started = _launched(root)
        assert (started.returncode, started.stdout) == (0, "0.3.1 service serve ROOT\n")
    assert (root / release.CURRENT).resolve() == root / "0.3.1"
    (root / release.CURRENT).unlink()
    (root / release.USED).unlink()
    (root / release.ASIDE / "0.3.0").touch()
    started = _launched(root)
    assert (started.returncode, started.stdout) == (0, "0.3.1 service serve ROOT\n")


# Our Git host as a test's website names it, and the person's launcher Git runs as its helper.
GIT_HOST = "https://git.example.com"
LAUNCHER = Path("/home/person/.local/bin/rosadelmar")


@pytest.fixture
def gitconfig(tmp_path, monkeypatch) -> Path:
    """The person's global Git configuration, in a home of the test's own."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return tmp_path / ".gitconfig"


def _helpers() -> list[str]:
    """Every credential helper of the global configuration, in the order Git reads them."""
    listed = subprocess.run(
        ["git", "config", "--global", "--get-regexp", r"^credential\..*helper$"],
        capture_output=True,
        text=True,
    )
    return listed.stdout.splitlines()


def test_each_lay_puts_our_two_lines_for_our_host_last(gitconfig):
    """`durin.rosadelmar.git.lay` writes an empty helper, which empties the list for our host so
    that no helper before it is asked to store the key, then ours by the launcher's whole path;
    a helper set after them, as a credential manager's setup writes one, comes before them again
    at the next lay, whose lines stay the file's last."""
    from durin.rosadelmar import git

    ours = [
        f"credential.{GIT_HOST}.helper ",
        f"credential.{GIT_HOST}.helper {LAUNCHER} git-credential {GIT_HOST}",
    ]
    gitconfig.write_text("[user]\n\tname = person\n")
    assert git.lay(GIT_HOST, LAUNCHER)
    assert _helpers() == ours
    subprocess.run(["git", "config", "--global", "credential.helper", "manager"], check=True)
    assert _helpers() == [*ours, "credential.helper manager"]
    assert git.lay(GIT_HOST, LAUNCHER)
    assert _helpers() == ["credential.helper manager", *ours]
    assert not git.lay(None, LAUNCHER)
    assert git.helper(GIT_HOST, Path("/Users/person name/.local/bin/rosadelmar")) == (
        f"!'/Users/person name/.local/bin/rosadelmar' git-credential {GIT_HOST}"
    )


def test_nothing_is_written_where_git_is_absent(gitconfig, tmp_path, monkeypatch):
    """With no Git, nothing is laid; on a Mac with no Command Line Tools, whose `git` is a shim
    that opens Apple's install dialog, `xcode-select -p` is asked and `git` never run."""
    from durin.rosadelmar import git

    bin = tmp_path / "bin"
    bin.mkdir()
    monkeypatch.setenv("PATH", str(bin))
    assert not git.lay(GIT_HOST, LAUNCHER)
    ran = tmp_path / "git-ran"
    for name, script in (("xcode-select", "exit 2"), ("git", f": > {ran}")):
        (bin / name).write_text(f"#!/bin/sh\n{script}\n")
        (bin / name).chmod(0o755)
    monkeypatch.setattr(git.sys, "platform", "darwin")
    assert not git.lay(GIT_HOST, LAUNCHER)
    assert not ran.exists() and not gitconfig.exists()


def test_a_versions_first_command_lays_the_lines_from_the_document_once(
    gitconfig, tmp_path, monkeypatch
):
    """A version an update laid never runs its own setup, so its first command lays the lines from
    the website's document's `git` and marks its folder: the next command lays nothing, and a
    version from a checkout, or a document that names no Git host, lays none."""
    from durin.rosadelmar import git, site

    root = tmp_path / "share/durin"
    (root / git.__version__).mkdir(parents=True)
    named = [GIT_HOST]
    monkeypatch.setattr(
        git.site,
        "read",
        lambda path: site.Read(site.Document(site.ORIGIN, site.RELAY, git=named[0]), "site"),
    )
    monkeypatch.setattr(release, "laid", lambda: False)
    assert git.first(root) is None and not gitconfig.exists()
    monkeypatch.setattr(release, "laid", lambda: True)
    assert GIT_HOST in git.first(root)
    assert (root / git.__version__ / git.MARK).exists()
    assert len(_helpers()) == 2
    gitconfig.unlink()
    assert git.first(root) is None and not gitconfig.exists()
    (root / git.__version__ / git.MARK).unlink()
    named[0] = None
    assert git.first(root) is None and not gitconfig.exists()
    assert (root / git.__version__ / git.MARK).exists()
