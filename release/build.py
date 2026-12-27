#!/usr/bin/env python3
"""Durin as a person installs it: one gzipped tar for each platform, named and released by its
SHA-256, built from a clone of this repository on a computer of that platform (``linux-amd64`` on
Linux x86-64, ``linux-arm64`` on Linux ARM64, ``mac`` on a Mac on Apple silicon), and beside it the
tree's wheel, which is the same file on every platform.

Its one folder, ``durin/``, laid anywhere (the install script lays it at
``~/.local/share/durin/VERSION``, ``durin.rosadelmar.release``), holds:
- ``python/``: the tree's Python (``.python-version``) for the platform as the pinned uv installs it
  (python-build-standalone's CPython), holding in its own site-packages the tree's wheel, which
  ``uv build`` makes from its project file (``pyproject.toml``) with its backend at the hashes of
  ``release/build-constraints.txt``, and the libraries it imports at
  the versions and hashes of the tree's lock (``uv.lock``), all compiled;
- ``bin/``: a launcher for each of the project's scripts, ``rosadelmar`` (``durin.cli``, the
  command a person types) and ``durin`` (``durin.computer.cli``, the service's own, which the
  releases' launcher runs), each finding its interpreter beside it, through any link to it.
A person's computer runs an agent's harness as its person's own process, with no container of ours
(``durin.session.session_program.Lab.walled``), so the tar holds no Bubblewrap and asks for no
right; and it runs the harness its person has, so the tar holds none. It needs the computer's own
Git and, to serve as a service, its user manager (``durin.computer.service``).

Its version is Durin's (``durin.__version__``), read from the built tar's own Durin.

Run it in a clone, with the network: ``uv run --no-project python release/build.py --out DIR``.
It checks that every launcher starts with no tree on the path and that every module of Durin and of
the verifier it carries imports there, then prints the tar's entry of the website's document but its
URL and signature: its platform, file, version, size and SHA-256 (``release/sign.py`` adds the
signature). Its date, the tar's and the wheel's, is ``SOURCE_DATE_EPOCH`` where that is set, else
the tree's last commit's, so the same commit makes the same bytes.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import platform as machine
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

# The tree this file lies in.
TREE = Path(__file__).resolve().parents[1]
# It runs on any Python of the tree's version with nothing installed: what it reads of the tree is
# the standard library's.
sys.path.insert(0, str(TREE / "src"))
from durin.rosadelmar.release import PLATFORMS as NAMES  # noqa: E402

# The interpreter's own name for the folder it was built for, and its modules' names when compiled:
# the package's as it once lay at a fixed place. Where the tar lies does not depend on it.
PACKAGE = Path("/durin/host")
# The tar's one folder.
TOP = "durin"
# Each platform a release is built for, by the name the website's document gives it
# (`durin.rosadelmar.release.PLATFORMS`): its tar's name, and python-build-standalone's platform.
PLATFORMS = {
    "linux-amd64": ("durin-linux-amd64", "linux-x86_64-gnu"),
    "linux-arm64": ("durin-linux-arm64", "linux-aarch64-gnu"),
    "mac": ("durin-macos-arm64", "macos-aarch64-none"),
}
# What an installer writes beside a library it installed from a file of this build, of where and
# when it was: no part of the release.
INSTALLERS = ("direct_url.json", "uv_cache.json")
# Every module of Durin the package holds imported, and of the verifier it carries but its
# `__main__`, which runs its command, and the file of every module that then is.
IMPORTS = """
import durin, importlib, json, pkgutil, sys, verifier
for root, prefix in ((durin, "durin."), (verifier, "verifier.")):
    for each in pkgutil.walk_packages(root.__path__, prefix):
        if not each.name.endswith(".__main__"):
            importlib.import_module(each.name)
files = (getattr(module, "__file__", None) for module in sys.modules.values())
print(json.dumps(sorted(filter(None, files))))
"""


def run(*argv, **kwargs) -> str:
    return subprocess.run(argv, check=True, text=True, stdout=subprocess.PIPE, **kwargs).stdout


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def project() -> dict:
    return tomllib.loads((TREE / "pyproject.toml").read_text())


def interpreter(work: Path, prefix: Path, platform: str) -> None:
    """The tree's Python at ``prefix``, for python-build-standalone's ``platform``, as the pinned uv
    installs it. uv writes the folder it installed it in into the interpreter's sysconfig, which is
    made to name the package's."""
    version, wanted = run("uv", "--version").split()[1], project()["tool"]["uv"]["required-version"]
    if f"=={version}" != wanted:
        raise SystemExit(f"durin: uv {version}, not the pinned {wanted}")
    key = f"cpython-{(TREE / '.python-version').read_text().strip()}-{platform}"
    installs = work / "pythons"
    run("uv", "--no-config", "python", "install", "--no-bin", "--install-dir", installs, key)
    (installs / key).rename(prefix)
    [sysconfig] = prefix.glob("lib/python3.*/_sysconfigdata_*.py")
    text = sysconfig.read_text()
    assert str(installs / key) in text
    sysconfig.write_text(text.replace(str(installs / key), str(PACKAGE / "python")))


def wheel(work: Path, stamp: int) -> Path:
    """The tree's wheel, as ``uv build`` makes it from the project file, dated ``stamp``, its
    backend and what that needs each at the hash ``build-constraints.txt`` holds."""
    wheels = work / "wheel"
    dated = {**os.environ, "SOURCE_DATE_EPOCH": str(stamp)}
    pinned = ["--build-constraints", TREE / "release/build-constraints.txt", "--require-hashes"]
    run("uv", "build", "--wheel", *pinned, "--out-dir", wheels, TREE, env=dated)
    [built] = wheels.glob("durin-*.whl")
    return built


def installed(work: Path, prefix: Path, built: Path) -> None:
    """The wheel ``built`` and the libraries the tree's lock holds for it (hashes required) in the
    interpreter at ``prefix``'s own site-packages. What an installer writes of where it was run,
    the libraries' commands, whose first lines name the folder built in, and the wheel's record of
    the file it came from and when (``INSTALLERS``), goes, with its line in each record."""
    python = prefix / "bin/python3"
    purelib = "import sysconfig; print(sysconfig.get_path('purelib'))"
    site = Path(run(python, "-I", "-c", purelib).strip())
    requirements = work / "requirements.txt"
    export = ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-header"]
    export += ["--format", "requirements-txt", "--output-file", requirements]
    run(*export, cwd=TREE)
    pip = ["uv", "--no-config", "pip", "install", "--python", python, "--target", site]
    pip += ["--no-deps", "--only-binary", ":all:", "--link-mode", "copy"]
    run(*pip, "--require-hashes", "--index-url", "https://pypi.org/simple", "-r", requirements)
    run(*pip, built)
    shutil.rmtree(site / "bin")
    for record in site.glob("*.dist-info/RECORD"):
        for name in INSTALLERS:
            (record.parent / name).unlink(missing_ok=True)
        lines = record.read_text().splitlines(keepends=True)
        kept = [
            line
            for line in lines
            if not line.startswith("bin/") and Path(line.split(",")[0]).name not in INSTALLERS
        ]
        record.write_text("".join(kept))


def launchers(package: Path) -> dict[str, str]:
    """Each script of the project a launcher in the package's ``bin``, on its interpreter, isolated
    from any of the computer's Python and wherever the package lies, through any link to it: its
    module run as a program, whose ``__main__`` calls the function the script names."""
    made = {}
    for name, target in project()["project"]["scripts"].items():
        module = target.partition(":")[0]
        launcher = package / "bin" / name
        launcher.write_text(
            "#!/bin/sh\n"
            f'exec "$(dirname "$(readlink -f "$0")")/../python/bin/python3" -I -m {module} "$@"\n'
        )
        launcher.chmod(0o755)
        made[name] = module
    return made


def check(work: Path, package: Path, names: list[str]) -> None:
    """The launchers start, from a folder with no tree, on nothing but the package; and every
    module of Durin and of the verifier it holds imports there."""
    python = package / "python/bin/python3"
    environment = {"PATH": "/usr/bin:/bin", "HOME": str(work)}
    for name in names:
        run(package / "bin" / name, "--help", cwd=work, env=environment)
    imported = run(python, "-I", "-c", IMPORTS, cwd=work, env=environment)
    outside = [path for path in json.loads(imported) if not path.startswith(str(package))]
    if outside:
        raise SystemExit(f"durin: Durin imported files outside its package: {outside}")


def compiled(work: Path, prefix: Path) -> None:
    """Every module compiled again, over what the check's imports compiled: by its hash and not
    its date, named as though the package lay at ``PACKAGE`` (a module loaded elsewhere is named
    where it lies), by a process that compiles nothing as it imports and whose hashes have a fixed
    seed, which -I would ignore (-P and -s keep the rest of what it does). So the same sources make
    the same bytes."""
    compile_ = [prefix / "bin/python3", "-B", "-P", "-s", "-m", "compileall", "-q", "-f"]
    compile_ += ["--invalidation-mode", "unchecked-hash", "-s", prefix, "-p", PACKAGE / "python"]
    run(*compile_, prefix / "lib", cwd=work, env={"PYTHONHASHSEED": "0"})


def _member(info: tarfile.TarInfo) -> tarfile.TarInfo:
    """A member as every build writes it: owned by no one of the builder's."""
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def tarred(package: Path, built: Path, stamp: int) -> None:
    """``package``'s folder at ``built``, a gzipped tar whose one folder is ``TOP``: in name order,
    gzip's own date the tree's too, so the same tree makes the same bytes."""
    with built.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=stamp) as zipped:
        with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for path in sorted([package, *package.rglob("*")]):
                name = Path(TOP) / path.relative_to(package)
                archive.add(path, name, recursive=False, filter=_member)


def entry(platform: str, named: Path, version: str) -> str:
    """A built file as its entry of the website's document's releases but its URL, by the platform
    the document names it under, with its file's name."""
    return json.dumps(
        {
            "platform": platform,
            "file": named.name,
            "version": version,
            "bytes": named.stat().st_size,
            "sha256": digest(named),
        }
    )


def stamped(root: Path, stamp: int) -> None:
    """Every file readable by all, each the tree's date, whatever this user's umask."""
    for path in [root, *root.rglob("*")]:
        if not path.is_symlink():
            executable = path.is_dir() or path.stat().st_mode & 0o111
            path.chmod(0o755 if executable else 0o644)
        os.utime(path, (stamp, stamp), follow_symlinks=False)


def dated() -> int:
    """The tree's date: ``SOURCE_DATE_EPOCH``, else its last commit's."""
    given = os.environ.get("SOURCE_DATE_EPOCH")
    if given:
        return int(given)
    return int(run("git", "-C", TREE, "log", "-1", "--format=%ct").strip())


def build(out: Path) -> tuple[str, Path, str]:
    """This computer's platform, its tar, built in a folder of ``out`` and named there by its
    digest, and the version of Durin it holds; the tree's wheel beside it in ``out``."""
    here = (sys.platform, machine.machine())
    if here not in NAMES:
        raise SystemExit(f"durin: no release is built on {' '.join(here)}")
    name = NAMES[here]
    tar, standalone = PLATFORMS[name]
    stamp = dated()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix=".build-") as temporary:
        work = Path(temporary)
        package = work / "root" / TOP
        (package / "bin").mkdir(parents=True)
        prefix = package / "python"
        interpreter(work, prefix, standalone)
        if sys.platform == "darwin":
            # uv names its library by the folder it installed it in, which no executable reads:
            # named as it lies beside them, and signed again, ad hoc, as uv signed it.
            [library] = (prefix / "lib").glob("libpython3.*.dylib")
            run("install_name_tool", "-id", f"@rpath/{library.name}", library)
            run("codesign", "--force", "--sign", "-", library)
        made = wheel(work, stamp)
        installed(work, prefix, made)
        check(work, package, list(launchers(package)))
        said = "from durin import __version__; print(__version__)"
        version = run(prefix / "bin/python3", "-I", "-c", said, cwd=work).strip()
        compiled(work, prefix)
        stamped(package, stamp)
        made.rename(out / made.name)
        built = work / f"{tar}.tar.gz"
        tarred(package, built, stamp)
        named = out / f"{tar}-{digest(built)}.tar.gz"
        built.rename(named)
    return name, named, version


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="the folder it is built in")
    print(entry(*build(parser.parse_args().out.resolve())))


if __name__ == "__main__":
    main()
