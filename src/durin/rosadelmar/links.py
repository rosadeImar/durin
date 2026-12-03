"""A file of a run's by the links its store signs: how a computer fetches what a frame does not
carry (``durin.computer.host``'s cache), by the standard library alone.

A file's links are its store's own record of them (compute's ``FILE``): ``{"size", "parts"}``,
each part ``{"url", "offset", "length", "headers"}``, an ``https://`` link, or a ``file://`` one
where the run's store is a folder of the computer's own, as a test's is. Each part is asked for by
its range, and one whose answer is cut, or that the store answers 409 or 5xx, is asked again for
the range it still lacks, ``TRIES`` times in all, the wait between doubling from ``WAIT`` seconds.
A file is written under a temporary name beside its path and renamed there once it is at its size,
so its path holds a whole file or none, and one there at its size already is left. A link that has
ended (403), any other refusal and a file not at its size end the fetch with ``ValueError``, and a
store that does not answer with ``OSError``. A link names no digest: what lands is its caller's to
check by its SHA-256 (``digest``), as a run names every file.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit

# How many times a part is asked for, and the seconds of the first wait before it is asked again.
TRIES = 5
WAIT = 1.0
# The bytes read at a time, and how long a store may take to answer one read.
_BLOCK = 1 << 20
_SECONDS = 60


class _Cut(Exception):
    """An answer cut short, or a refusal that may pass (409, 5xx)."""


def fetch(files: Mapping[Path, Mapping[str, Any]]) -> None:
    """Each file of ``files``, ``{PATH: FILE}``, fetched by its links to its path."""
    for path, file in files.items():
        _fetched(Path(path), file)


def digest(path: Path) -> str:
    """The SHA-256 of the file at ``path``."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _fetched(path: Path, file: Mapping[str, Any]) -> None:
    if path.is_file() and path.stat().st_size == file["size"]:
        return
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
    try:
        with temporary.open("wb") as stream:
            for part in file["parts"]:
                _part(stream, part)
        if temporary.stat().st_size != file["size"]:
            raise ValueError(f"{path.name}: what arrived is not at its size")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _part(stream: BinaryIO, part: Mapping[str, Any]) -> None:
    """One part, written at its offset of ``stream``: what an answer cut short left asked for
    again, from where it was cut."""
    offset, end, tries = part["offset"], part["offset"] + part["length"], 0
    while offset < end:
        try:
            for block in _blocks(part, offset, end):
                stream.seek(offset)
                stream.write(block)
                offset += len(block)
        except _Cut as cut:
            tries += 1
            if tries == TRIES:
                raise OSError(f"{urlsplit(part['url']).netloc}: {cut}") from None
            time.sleep(WAIT * 2 ** (tries - 1))


def _blocks(part: Mapping[str, Any], offset: int, end: int) -> Iterator[bytes]:
    """The bytes of ``part``'s link from ``offset`` to ``end``, a block at a time."""
    url = part["url"]
    if url.startswith("file:"):
        with Path(urllib.request.url2pathname(urlsplit(url).path)).open("rb") as source:
            source.seek(offset)
            while offset < end and (block := source.read(min(_BLOCK, end - offset))):
                offset += len(block)
                yield block
        if offset < end:
            raise ValueError(f"{url}: the file is shorter than its link says")
        return
    asked = urllib.request.Request(
        url, headers={**part["headers"], "Range": f"bytes={offset}-{end - 1}"}
    )
    try:
        answer = urllib.request.urlopen(asked, timeout=_SECONDS)
    except urllib.error.HTTPError as refused:
        if refused.code == 409 or refused.code >= 500:
            raise _Cut(f"HTTP {refused.code}") from None
        if refused.code == 403:
            raise ValueError(f"{urlsplit(url).netloc}: its link has ended") from None
        raise ValueError(f"{urlsplit(url).netloc}: HTTP {refused.code}") from None
    except (urllib.error.URLError, OSError) as failed:
        raise _Cut(str(failed)) from None
    with answer:
        if int(answer.headers.get("Content-Length", -1)) != end - offset:
            raise ValueError(f"{urlsplit(url).netloc}: what it answers is not the range asked")
        while offset < end:
            try:
                block = answer.read(min(_BLOCK, end - offset))
            except (OSError, http.client.HTTPException) as cut:
                raise _Cut(str(cut)) from None
            if not block:
                raise _Cut("its answer was cut")
            offset += len(block)
            yield block


__all__ = ["digest", "fetch"]
