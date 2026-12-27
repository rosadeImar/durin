"""Durin's walls, as the package's first lines say them: what each of its parts may import of the
others, and of the rest of this repository. Every module's imports are read as Python runs them,
those inside a function and under ``TYPE_CHECKING`` too, so the test needs nothing installed."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import tomllib
import warnings
from importlib.util import resolve_name
from pathlib import Path

import pytest

import durin

# The folder that holds Durin and what it carries.
SRC = Path(durin.__file__).resolve().parents[1]
# Each part of Durin and the parts of it that it may import besides itself. The package itself,
# ``durin``, holds only its sentence and its version, and its JSON (``durin._json``), and every part
# may import them.
SHARED = ("durin", "durin._json")
WALLS = {
    "durin.rosadelmar": (),
    "durin.harness": ("durin.session",),
    "durin.session": ("durin.harness.adapter", "durin.harness.harnesses"),
    "durin.computer": ("durin.rosadelmar", "durin.harness", "durin.session"),
    # The command dispatches pull, which uses its paired site client to read the source.
    "durin.cli": ("durin.rosadelmar", "durin.computer", "durin.play", "durin.pull"),
    "durin.pull": ("durin.cli",),
    # The play launcher runs none of a task's code: the verifier Durin carries does, on the task's
    # own Python with the standard library alone.
    "durin.play": ("durin.cli", "durin.session.isolation"),
}
# The harnesses' rows, which no part but the harness's names.
ROWS = ("durin.harness.acp", "durin.harness.codex", "durin.harness.claude_code")
# What Durin carries of this repository and does not own: the verifier, which is written in a
# repository of its own, and its pin, which `release/verifier_pin.py` alone writes.
CARRIED = ("verifier",)
TREE = Path(__file__).resolve().parents[1]
PIN = TREE / "release/verifier.toml"


def _modules() -> dict[str, Path]:
    """Every module under ``SRC``, by its name."""
    found = {}
    for path in SRC.rglob("*.py"):
        name = ".".join(path.relative_to(SRC).with_suffix("").parts).removesuffix(".__init__")
        found[name] = path
    return found


MODULES = _modules()


def _targets(source: str, package: str):
    """Include relative imports, resolving ``from A import B`` to A.B where that is a module."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                whole = f"{module}.{alias.name}"
                yield node.lineno, whole if whole in MODULES else module


def _imports(path: Path) -> list[str]:
    package = ".".join(path.relative_to(SRC).parent.parts)
    return [name for _, name in _targets(path.read_text(encoding="utf-8"), package)]


def _within(name: str, *places: str) -> bool:
    return any(name == place or name.startswith(f"{place}.") for place in places)


def _part(name: str) -> str | None:
    return next((part for part in WALLS if _within(name, part)), None)


DURIN = {name: path for name, path in MODULES.items() if _within(name, "durin")}


def test_every_module_of_durin_is_in_one_part():
    assert [name for name in DURIN if name not in SHARED and _part(name) is None] == []


def test_each_part_imports_of_durin_only_itself_and_what_its_row_names():
    crossed = [
        f"{name} imports {target}"
        for name, path in DURIN.items()
        if name not in SHARED
        for target in _imports(path)
        if _within(target, "durin") and target not in SHARED
        if not _within(target, _part(name), *WALLS[_part(name)])
    ]
    assert crossed == []


def test_no_module_outside_the_harness_names_a_harness():
    named = [
        f"{name} imports {target}"
        for name, path in DURIN.items()
        if not _within(name, "durin.harness")
        for target in _imports(path)
        if _within(target, *ROWS)
    ]
    assert named == []


def test_durin_imports_of_this_repository_only_what_it_carries():
    """Durin imports of the rest of ``SRC`` only what it carries, and so nothing of what only our
    machines run (``durin_ours``) or of research."""
    ours = {name.split(".")[0] for name in MODULES} - {"durin"}
    reached = [
        f"{name} imports {target}"
        for name, path in DURIN.items()
        for target in _imports(path)
        if target.split(".")[0] in ours
        and not _within(target, *CARRIED)
        and target not in {carried.split(".")[0] for carried in CARRIED}
    ]
    assert reached == []


def test_the_verifier_imports_the_standard_library_alone():
    """A task's own Python runs it from where it lies, with nothing of Durin's installed."""
    sources = sorted((TREE / "src/verifier").rglob("*.py"))
    reached = []
    for path in sources:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = ["." * node.level + (node.module or "")]
            else:
                continue
            reached += [
                f"{path.name}:{node.lineno} imports {name}"
                for name in names
                if name.split(".")[0] not in sys.stdlib_module_names | {"verifier"}
            ]
    assert sources and reached == []


def test_the_verifier_is_of_a_commit_and_no_checkouts_own():
    pin = tomllib.loads(PIN.read_text())["verifier"]
    assert pin.keys() == {"commit", "tree"}
    assert re.fullmatch(r"[0-9a-f]{40}", pin["commit"])


@pytest.mark.skipif(not (TREE / ".git").exists(), reason="this tree is no Git checkout")
def test_the_verifier_is_the_bytes_its_pin_names():
    """No file of it is edited here: it changes in its own repository, and the pin moves."""

    def git(*words: str) -> str:
        done = subprocess.run(["git", "-C", TREE, *words], check=True, capture_output=True)
        return done.stdout.decode().strip()

    pin = tomllib.loads(PIN.read_text())["verifier"]
    assert git("rev-parse", "HEAD:src/verifier") == pin["tree"]
    assert git("status", "--porcelain", "--", "src/verifier") == ""


def test_only_a_launcher_imports_the_command():
    """Nothing of ``SRC`` imports the command but the command's own modules."""
    command = ("durin.cli", "durin.play", "durin.pull")
    importers = [
        f"{name} imports {target}"
        for name, path in MODULES.items()
        if not _within(name, *command)
        for target in _imports(path)
        if _within(target, *command)
    ]
    assert importers == []


def _external_imports(path, source):
    package = ".".join(path.parent.parts)
    for line, name in _targets(source, package):
        if _within(name, "research", "durin_ours"):
            yield f"{path}:{line} imports {name}"


def test_report_server_imports_even_when_those_packages_are_absent():
    for path in DURIN.values():
        for finding in _external_imports(path.relative_to(SRC), path.read_text(encoding="utf-8")):
            warnings.warn(finding, stacklevel=1)


def test_relative_launchers_and_type_only_server_imports_are_visible():
    path = Path("durin/session/example.py")
    source = (
        "from .. import cli\nfrom .. import _json\n"
        "if TYPE_CHECKING:\n    import research.site\n    from durin_ours import wall\n"
    )
    assert list(_targets(source, "durin.session"))[:2] == [(1, "durin.cli"), (2, "durin._json")]
    assert list(_external_imports(path, source)) == [
        f"{path}:4 imports research.site",
        f"{path}:5 imports durin_ours",
    ]


# What a remote shell is made of: the modules that make a terminal and the calls that open one.
# Durin serves its person's agents and never a terminal, whoever asks; ``termios`` stays, which
# Durin asks only how much of a socket's writing has left the computer
# (``durin.rosadelmar.relay._queued``).
TERMINALS = ("pty", "tty")
OPENED = ("openpty", "forkpty", "login_tty")


def test_durin_serves_no_terminal():
    """No module of Durin imports what makes a terminal or calls what opens one, so that what runs
    on a person's computer holds no remote shell."""
    served = [
        f"{name} imports {target}"
        for name, path in DURIN.items()
        for target in _imports(path)
        if target.split(".")[0] in TERMINALS
    ] + [
        f"{name} calls {node.attr}"
        for name, path in DURIN.items()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Attribute) and node.attr in OPENED
    ]
    assert served == []
