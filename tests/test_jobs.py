"""A lab's work on its own computer (`durin.session.jobs`): a job's large files, whose bytes the
computer lays by their SHA-256 for the job body to check its commit out with."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

from durin.session import mask
from durin.session.jobs import Runs

POINTER = b"version https://git-lfs.github.com/spec/v1\noid sha256:{}\nsize {}\n"


async def _nothing_sent(frame) -> None:
    raise AssertionError(frame)


def _runs(tmp_path: Path, held: Path) -> tuple[Runs, dict, Path]:
    """A session's jobs on this computer, a job's frame naming ``model.onnx`` among its large
    files, and the folder the job is laid in."""
    directory = tmp_path / "session"
    (directory / "helpers").mkdir(parents=True)
    (directory / "helpers" / "body.py").write_text("")
    subprocess.run(["git", "init", "-q", str(directory / "lab")], check=True)
    session = SimpleNamespace(directory=directory, lab=SimpleNamespace(python=()))
    runs = Runs(session, tmp_path / "run", _nothing_sent, mask.Mask(directory), held)
    data = b"a network\n" * 1000
    sha = hashlib.sha256(data).hexdigest()
    pointer = POINTER.replace(b"{}", sha.encode(), 1).replace(b"{}", str(len(data)).encode())
    (directory / "lab" / "model.onnx").write_bytes(pointer)
    (held / sha).write_bytes(data)
    folder = tmp_path / "job"
    folder.mkdir()
    return runs, {"job": "job", "source": "helpers", "large": {"model.onnx": sha}}, folder


def test_a_committed_pointer_runs_on_the_bytes_its_cache_holds(tmp_path):
    """A lab's every `work` job on a Mac ended at once: its folder held its task's starter
    network's pointer, which the run committed, and the job looked for its bytes there alone,
    though the computer's cache held them as the run's data (4 December 2026)."""
    held = tmp_path / "cache" / "files"
    held.mkdir(parents=True)
    runs, frame, folder = _runs(tmp_path, held)
    assert runs._prepared(frame, folder) is None
    sha = frame["large"]["model.onnx"]
    assert (folder / "source" / "large" / sha).read_bytes() == (held / sha).read_bytes()
