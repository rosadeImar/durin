"""Save a graded program locally, printing only a summary of the files saved."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from durin import _json as json
from durin import cli

PULL = """\
rosadelmar pull RUN [--request REQUEST] [--into FOLDER]

Save the run's best valid program, or the one graded under REQUEST, in FOLDER (default: program).
Print one JSON line naming the request, the program, the files saved and their total bytes.
"""

V1, V2 = "#%tree v1\n", "#%tree v2\n"


def _text(at: int, size: int, run: str | None = None) -> str:
    """The pointer is in the team's request log, or in a live run's log when `run` is given."""
    given: dict[str, int | str] = {"at": at, "size": size, **({"run": run} if run else {})}
    parts = []
    while True:
        part, failed = cli.call({"name": "text"}, given)
        if failed and "log" not in given and re.search(r"\blog\b", part, re.I):
            target = given.pop("run", "yours")
            given = {**given, "log": target}
            continue
        if failed:
            raise cli.Refused(part)
        last = cli.last_line(part)
        if "cut" not in last or "after" not in last:
            return "".join([*parts, part])
        body = part.rpartition("\n")[0]
        # A line-aligned cut consumes the newline. A cut inside a long line consumes none.
        taken = int(last["after"]) - int(given.get("after", 0))
        if taken <= 0:
            raise cli.Refused("program.source: text did not advance")
        parts.append(body)
        if taken > len(body):
            parts.append("\n")
        given = {**given, "after": last["after"]}


def _source(run: str, **params: str) -> tuple[dict, str]:
    given = {"verb": "program.source", "on": run}
    if params:
        given["params"] = params
    line, raw = cli.settled({"name": "ask"}, given)
    source_row = line.get("source") if isinstance(line.get("source"), dict) else {}
    if not raw and isinstance(line.get("text"), list):
        raw = _text(*line["text"])
    elif not raw and isinstance(source_row.get("text"), list):
        raw = _text(*source_row["text"], run=run)
    # Older sites returned the JSON string enclosing the source. A Python module may
    # also begin with a quote, for instance the first quote of its docstring.
    if raw.startswith('"'):
        try:
            unwrapped = json.loads(raw)
        except ValueError:
            pass
        else:
            if isinstance(unwrapped, str):
                raw = unwrapped
    return line, raw


def _tree(raw: str) -> dict[str, bytes]:
    """In v1 a marker starts a line. In v2 the length in bytes alone bounds the file."""
    data = raw.encode()
    framed = raw.startswith(V2)
    start = len(V2 if framed else V1)
    files = {}
    while start < len(data):
        end = data.find(b"\n", start)
        if end < 0 or not data.startswith(b"#%file ", start):
            raise cli.Refused("program.source: invalid tree header")
        header = data[start + len(b"#%file ") : end]
        body = end + 1
        if framed:
            size, _, name = header.partition(b" ")
            if not size.isdigit():
                raise cli.Refused("program.source: invalid file length")
            stop = body + int(size)
            if data[stop : stop + 1] != b"\n":
                raise cli.Refused("program.source: invalid file boundary")
            start = stop + 1
        else:
            name = header
            marker = data.find(b"\n#%file ", end)
            start = stop = marker + 1 if marker >= 0 else len(data)
        files[name.decode()] = data[body:stop]
    return files


def _listing(raw: str) -> dict:
    """A manifest names the program and each file that must be asked for separately."""
    if raw.startswith("{"):
        try:
            value = json.loads(raw)
        except ValueError:
            return {}
        if "program" in value and isinstance(value.get("files"), list):
            return value
    return {}


def _omitted(detail: str) -> list[str]:
    """An older tree can leave out UTF-8 files that would break its line framing."""
    omitted = detail.partition(", leaving out ")[2]
    paths = []
    for item in re.split(r"[,;] ", omitted):
        name, sep, why = item.partition(" (")
        if not sep:
            name, sep, why = item.partition(": ")
        if sep and not any(
            reason in why.lower()
            for reason in ("the task's card", "the run's measure", "not utf-8", "non-utf-8")
        ):
            paths.append(name)
    return paths


def _path(into: Path, name: str) -> Path:
    path = into / name
    if (
        any(part in {"", ".", ".."} for part in name.split("/"))
        or "\0" in name
        or not path.resolve().is_relative_to(into.resolve())
    ):
        raise cli.Refused(f"program.source: unsafe file path {name!r}")
    return path


def main(argv: list[str]) -> int:
    if "-h" in argv or "--help" in argv:
        print(PULL)
        return 0
    parser = argparse.ArgumentParser(prog="rosadelmar pull", add_help=False)
    parser.add_argument("run")
    parser.add_argument("--request")
    parser.add_argument("--into", type=Path, default=Path("program"))
    options = parser.parse_args(argv)
    run, into = options.run, options.into
    line, raw = _source(run, **({"request": options.request} if options.request else {}))
    source_row = line.get("source") if isinstance(line.get("source"), dict) else {}
    detail = line.get("detail") or ""
    listing = _listing(raw)
    request = (
        options.request
        or listing.get("request")
        or source_row.get("request")
        or line.get("request")
        or (line.get("params") or {}).get("request")
    )
    program = listing.get("program") or source_row.get("program") or line.get("program")
    if not request and (match := re.search(r"\brequest(?:_id)?[ :=]+([\w.:-]+)", detail)):
        request = match[1]
    if not program and (match := re.search(r"\bprogram[ :=]+([\w.:-]+)", detail)):
        program = match[1]

    paths = _omitted(detail)
    if not paths and isinstance(source_row.get("left_out"), dict):
        paths = [
            name
            for name, why in source_row["left_out"].items()
            if not any(
                r in str(why).lower()
                for r in ("the task's card", "the run's measure", "not utf-8", "non-utf-8")
            )
        ]
    if raw.startswith((V1, V2)):
        files = _tree(raw)
    elif listing:
        files = {}
        paths = [row["path"] for row in listing["files"]]
    else:
        name = detail.partition(", its file ")[2].partition(", ")[0] or "program.py"
        files = {name: raw.encode()}
    if paths and not request:
        raise cli.Refused("program.source did not name the grade. Supply --request REQUEST.")
    try:
        destinations = {name: _path(into, name) for name in [*files, *paths]}
        for name in paths:
            _, source = _source(run, request=request, path=name)
            files[name] = source.encode()
        for name, path in destinations.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(files[name])
    except OSError as exc:
        raise cli.Refused(f"rosadelmar pull: {exc}") from None
    summary = {
        "run": run,
        "request": request,
        "program": program,
        "into": str(into),
        "files": sorted(files),
        "bytes": sum(map(len, files.values())),
    }
    print(json.dumps(summary, separators=(",", ":")))
    return 0
