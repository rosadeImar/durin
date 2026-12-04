"""A task's toolchains on a person's computer (`durin.computer.host`), which an agent's shell there
relies on to build what its task builds: each laid once in the computer's cache from the files its
run names for the computer's platform, by the standard library alone and with nothing of it run,
and put on the agent's PATH; on a computer of the platform the task's image holds programs for,
the image's own. A toolchain the computer cannot have is left out with why, never its session. No
test reaches a network: each file a row names comes from the test's vendor (``vendor``)."""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
import threading
from pathlib import Path

import pytest

from durin.computer import host
from durin.session.session_program import Lab, Network


class _Vendor:
    """The files a toolchain's vendor serves, by their URLs, and each URL it was asked for."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.asked: list[str] = []

    def row(self, name: str, data: bytes, **where: str) -> dict:
        """A row of ``data``, served at a URL of ``name``, laid as ``where`` says."""
        url = f"https://vendor.example/{name}"
        self.files[url] = data
        digest = hashlib.sha256(data).hexdigest()
        return {"path": name, "sha256": digest, "bytes": len(data), "url": url, **where}

    def fetch(self, files: dict[Path, dict]) -> None:
        """Each file fetched as the cache's fetcher would, by its one part's URL."""
        for path, file in files.items():
            (part,) = file["parts"]
            self.asked.append(part["url"])
            path.write_bytes(self.files[part["url"]])


@pytest.fixture
def vendor(monkeypatch) -> _Vendor:
    served = _Vendor()
    monkeypatch.setattr(host.links, "fetch", served.fetch)
    return served


def _archive(members: dict[str, bytes], mode: str = "w:xz") -> bytes:
    """A tar of ``members``, each a file by its name, executable where it is in a ``bin``."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode=mode) as archive:
        for name, content in members.items():
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(content), 0o755 if "/bin/" in name else 0o644
            archive.addfile(member, io.BytesIO(content))
    return data.getvalue()


def _tree(root: Path) -> list[str]:
    """The files under ``root``, by their paths from it."""
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def test_an_archive_lays_the_members_under_its_folder_as_the_toolchains_root(tmp_path, vendor):
    archive = _archive({"rustc-1/rustc/bin/rustc": b"rustc", "rustc-1/install.sh": b"#!/bin/sh"})
    row = vendor.row("rustc.tar.xz", archive, folder="rustc-1/rustc")

    (folder,), _ = host.Cache(tmp_path).toolchain({"path": ["bin"], "rows": [row]})

    assert _tree(folder.parent) == ["bin/rustc"]
    assert (folder / "rustc").read_bytes() == b"rustc" and os.access(folder / "rustc", os.X_OK)


def test_two_archives_lay_one_root(tmp_path, vendor):
    rustc = _archive({"rustc-1/rustc/bin/rustc": b"rustc", "rustc-1/rustc/lib/a.so": b"a"})
    cargo = _archive({"cargo-1/cargo/bin/cargo": b"cargo"}, "w:gz")
    rows = [
        vendor.row("rustc.tar.xz", rustc, folder="rustc-1/rustc"),
        vendor.row("cargo.tar.gz", cargo, folder="cargo-1/cargo"),
    ]

    (folder,), _ = host.Cache(tmp_path).toolchain({"path": ["bin"], "rows": rows})

    assert _tree(folder.parent) == ["bin/cargo", "bin/rustc", "lib/a.so"]


def test_a_plain_file_is_laid_at_its_path_executable(tmp_path, vendor):
    row = vendor.row("solc-macos", b"solc", file="bin/solc")

    (folder,), _ = host.Cache(tmp_path).toolchain({"path": ["bin"], "rows": [row]})

    assert (folder / "solc").read_bytes() == b"solc" and os.access(folder / "solc", os.X_OK)


def test_a_file_that_is_not_the_one_its_sha256_names_lays_nothing(tmp_path, vendor):
    row = vendor.row("solc-macos", b"solc", file="bin/solc")
    vendor.files[row["url"]] = b"another"
    cache = host.Cache(tmp_path)

    with pytest.raises(ValueError, match="another file"):
        cache.toolchain({"path": ["bin"], "rows": [row]})

    assert {path.name for path in tmp_path.iterdir()} == {"files", "toolchains"}
    assert list(cache.files.iterdir()) == []
    assert not any(path.is_dir() for path in (tmp_path / "toolchains").iterdir())


def test_a_member_that_would_leave_the_root_is_refused_and_lays_nothing(tmp_path, vendor):
    members = {"pkg/rustc/bin/rustc": b"rustc", "pkg/rustc/../../../escaped": b"out"}
    row = vendor.row("rustc.tar.xz", _archive(members), folder="pkg/rustc")

    with pytest.raises(tarfile.OutsideDestinationError):
        host.Cache(tmp_path / "cache").toolchain({"path": ["bin"], "rows": [row]})

    assert not (tmp_path / "escaped").exists() and not (tmp_path / "cache" / "escaped").exists()
    assert not any(path.is_dir() for path in (tmp_path / "cache" / "toolchains").iterdir())


def test_sessions_that_lay_one_toolchain_at_once_download_it_once(tmp_path, vendor, monkeypatch):
    """Every session of a run opens at once: the second to ask waits for the first, and finds its
    toolchain laid."""
    document = {"path": ["bin"], "rows": [vendor.row("solc-macos", b"solc", file="bin/solc")]}
    cache = host.Cache(tmp_path)
    second = threading.Thread(target=cache.toolchain, args=(document,))

    def fetch(files):
        vendor.fetch(files)
        if len(vendor.asked) == 1:
            # Long enough for the second to fetch it too, were it not waiting.
            second.start()
            second.join(0.2)

    monkeypatch.setattr(host.links, "fetch", fetch)
    cache.toolchain(document)
    second.join()

    assert vendor.asked == [document["rows"][0]["url"]]


def test_a_toolchain_that_could_not_be_made_is_not_asked_for_again_at_once(
    tmp_path, vendor, monkeypatch
):
    """Every session of a run waits for the one that lays its toolchain: where its vendor does not
    answer, each is told why at once, and none asks the vendor in its turn. A document that asks
    for its rows elsewhere is tried, and so is the same one once a while has passed."""
    row = vendor.row("solc-macos", b"solc", file="bin/solc")
    document, cache = {"path": ["bin"], "rows": [row]}, host.Cache(tmp_path)
    served = vendor.files.pop(row["url"])

    for _session in range(2):
        with pytest.raises(KeyError):
            cache.toolchain(document)
    assert vendor.asked == [row["url"]]

    mirror = {**row, "url": "https://mirror.example/solc-macos"}
    vendor.files[mirror["url"]] = served
    (folder,), _ = cache.toolchain({"path": ["bin"], "rows": [mirror]})
    assert (folder / "solc").read_bytes() == b"solc"


def test_a_toolchain_that_could_not_be_made_is_asked_for_again_after_a_while(
    tmp_path, vendor, monkeypatch
):
    row = vendor.row("solc-macos", b"solc", file="bin/solc")
    document, cache = {"path": ["bin"], "rows": [row]}, host.Cache(tmp_path)
    served = vendor.files.pop(row["url"])
    with pytest.raises(KeyError):
        cache.toolchain(document)

    vendor.files[row["url"]] = served
    monkeypatch.setattr(host, "_AGAIN_SECONDS", 0)
    (folder,), _ = cache.toolchain(document)

    assert (folder / "solc").read_bytes() == b"solc" and len(vendor.asked) == 2


def test_documents_whose_rows_lay_the_same_files_share_one_root(tmp_path, vendor):
    row = vendor.row("solc-macos", b"solc", file="bin/solc")
    cache = host.Cache(tmp_path)

    (one,), _ = cache.toolchain({"path": ["bin"], "rows": [row]})
    (other,), given = cache.toolchain({"rows": [row], "variables": {"CC": "cc"}, "path": ["bin"]})

    assert one == other and given == {"CC": "cc"} and vendor.asked == [row["url"]]


def test_an_archive_that_holds_nothing_under_its_folder_lays_nothing(tmp_path, vendor):
    """A folder that names no member of its archive would lay an empty toolchain, which an agent
    would be told it has."""
    archive = _archive({"rustc-1/rustc/bin/rustc": b"rustc"})
    row = vendor.row("rustc.tar.xz", archive, folder="rustc-1/rust")

    with pytest.raises(ValueError, match="holds nothing under rustc-1/rust"):
        host.Cache(tmp_path).toolchain({"path": ["bin"], "rows": [row]})

    assert not any(path.is_dir() for path in (tmp_path / "toolchains").iterdir())


def test_a_toolchain_that_lacks_a_folder_of_its_path_is_refused(tmp_path, vendor):
    row = vendor.row("solc-macos", b"solc", file="bin/solc")

    with pytest.raises(ValueError, match="lay no sbin"):
        host.Cache(tmp_path).toolchain({"path": ["bin", "sbin"], "rows": [row]})


def test_a_row_is_fetched_as_the_whole_of_its_bytes_and_no_more(tmp_path, monkeypatch):
    """A row is asked of its vendor as the cache asks a run's store for a file: by the range of the
    bytes it is said to hold, so that another file fills no disk before its SHA-256 says it is
    another, and an answer cut short is asked for again from where it was cut."""
    asked = []
    monkeypatch.setattr(host.links, "fetch", lambda files: asked.extend(files.values()))
    row = {"path": "solc", "sha256": "0" * 64, "bytes": 4, "url": "https://vendor.example/solc"}

    with pytest.raises(FileNotFoundError):
        host.Cache(tmp_path).toolchain({"path": ["bin"], "rows": [{**row, "file": "bin/solc"}]})

    part = {"url": "https://vendor.example/solc", "offset": 0, "length": 4, "headers": {}}
    assert asked == [{"size": 4, "parts": [part]}]


@pytest.mark.parametrize(
    "wrong",
    [{"bytes": -5}, {"url": "http://vendor.example/solc"}, {"url": "file:///etc/passwd"}],
)
def test_a_row_that_names_no_count_of_bytes_or_no_https_address_is_refused_as_it_is_read(
    tmp_path, vendor, wrong
):
    row = {**vendor.row("solc-macos", b"solc", file="bin/solc"), **wrong}

    with pytest.raises(ValueError):
        host.Cache(tmp_path).toolchain({"path": ["bin"], "rows": [row]})

    assert vendor.asked == []


def test_a_hard_link_under_the_folder_is_laid_to_its_target_there(tmp_path, vendor):
    """A hard link names its target from the archive's root, which the toolchain's root is not."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:xz") as archive:
        tool = tarfile.TarInfo("pkg/bin/tool")
        tool.size, tool.mode = 4, 0o755
        archive.addfile(tool, io.BytesIO(b"tool"))
        link = tarfile.TarInfo("pkg/bin/also")
        link.type, link.linkname = tarfile.LNKTYPE, "pkg/bin/tool"
        archive.addfile(link)
    row = vendor.row("pkg.tar.xz", data.getvalue(), folder="pkg")

    (folder,), _ = host.Cache(tmp_path).toolchain({"path": ["bin"], "rows": [row]})

    assert (folder / "also").read_bytes() == b"tool"
    assert (folder / "also").samefile(folder / "tool")


# A task's image holds Rust and its own programs, as its lab's document names them.
LAB = Lab(
    network=Network.of("off"),
    readable=(),
    environment={"CC": "gcc", "CARGO_HOME": "/task/cargo"},
    cpu_percent=100,
    memory_bytes=2**30,
    task=Path("/task"),
    path=("/task/toolchains/rust/bin", "/task/bin"),
    walled=False,
)


def _world(vendor: _Vendor) -> dict:
    """What a run's open names of its task beside its folders, Rust's files for a Mac among it."""
    rustc = _archive({"rustc-1/rustc/bin/rustc": b"rustc"})
    document = {
        "path": ["bin"],
        "variables": {"CC": "cc"},
        "rows": [vendor.row("rustc.tar.xz", rustc, folder="rustc-1/rustc")],
    }
    toolchains = [{"name": "rust@1.99.1", "platforms": {"macos-arm64": document}}]
    return {"task": {}, "platform": "linux-x86_64", "toolchains": toolchains}


def test_an_agent_on_the_images_platform_takes_the_trees_own_programs(
    tmp_path, vendor, monkeypatch
):
    monkeypatch.setattr(host, "PLATFORM", "linux-x86_64")
    tree = tmp_path / "tree"

    laid, left_out = host._toolchains(_world(vendor), host.Cache(tmp_path / "cache"))
    lab = host._unwalled(LAB, tree, laid)

    assert lab.path == (f"{tree}/toolchains/rust/bin", f"{tree}/bin")
    assert lab.environment["CC"] == "gcc" and vendor.asked == [] and left_out == []


def test_an_agent_elsewhere_takes_the_toolchains_laid_for_its_platform(
    tmp_path, vendor, monkeypatch
):
    monkeypatch.setattr(host, "PLATFORM", "macos-arm64")
    cache = tmp_path / "cache"

    laid, left_out = host._toolchains(_world(vendor), host.Cache(cache))
    lab = host._unwalled(LAB, tmp_path / "tree", laid)

    (rust,) = (cache / "toolchains").glob("*/")
    assert lab.path == (str(rust / "bin"),) and lab.environment["CC"] == "cc" and left_out == []


def test_a_toolchain_this_computer_cannot_have_is_left_out_with_why(tmp_path, vendor, monkeypatch):
    monkeypatch.setattr(host, "PLATFORM", "linux-aarch64")
    world = _world(vendor)
    solc = {"path": ["bin"], "rows": [vendor.row("solc-arm", b"solc", file="bin/solc")]}
    world["toolchains"] += [
        {"name": "lean@4.28.0", "platforms": {"linux-aarch64": {"path": "bin", "rows": []}}},
        {"name": "solc@0.8.24", "platforms": {"linux-aarch64": solc}},
    ]

    (path, _), left_out = host._toolchains(world, host.Cache(tmp_path))

    assert [Path(folder).joinpath("solc").read_bytes() for folder in path] == [b"solc"]
    (rust, why), (lean, invalid) = left_out
    assert (rust, why) == ("rust@1.99.1", "its run names no files of it for linux-aarch64")
    assert lean == "lean@4.28.0" and invalid.startswith("ValidationError")


@pytest.mark.parametrize(
    ("path", "variables"),
    [(["bin:/tmp/anywhere"], {}), (["bin"], {"CC=cc": "1"}), (["bin"], {"CC": "c\0c"})],
)
def test_a_document_a_process_would_refuse_leaves_its_toolchain_out(
    tmp_path, vendor, monkeypatch, path, variables
):
    """A session's turn is started with its toolchains' folders and variables: one a process does
    not take would end the session, or put another folder on its PATH, where its toolchain is only
    to be left out. It is refused as it is read, before its vendor is asked for anything."""
    monkeypatch.setattr(host, "PLATFORM", "macos-arm64")
    members = {"pkg/bin/tool": b"tool", "pkg/bin:/tmp/anywhere/tool": b"tool"}
    row = vendor.row("pkg.tar.xz", _archive(members), folder="pkg")
    document = {"path": path, "variables": variables, "rows": [row]}
    world = {"toolchains": [{"name": "rust@1.99.1", "platforms": {"macos-arm64": document}}]}

    (laid, given), [(name, _why)] = host._toolchains(world, host.Cache(tmp_path))

    assert (laid, given, name) == ([], {}, "rust@1.99.1") and vendor.asked == []


@pytest.mark.parametrize(("platform", "laid"), [("linux-x86_64", None), ("macos-arm64", ([], {}))])
def test_an_older_ends_open_holds_programs_for_linux_x86_64_and_no_toolchains(
    tmp_path, monkeypatch, platform, laid
):
    """An end before toolchains were laid here names neither the image's platform nor its
    toolchains."""
    monkeypatch.setattr(host, "PLATFORM", platform)

    assert host._toolchains({"task": {}}, host.Cache(tmp_path)) == (laid, [])
