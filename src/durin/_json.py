"""Durin's JSON: msgspec's decoder, and the standard library's output.

Every part of Durin reads and writes JSON through this module, which it may import as it imports
the package (``from durin import _json as json``). ``loads`` is msgspec's decoder, which reads a
long session's records faster than the standard library's, and raises the standard library's
``JSONDecodeError`` (a ``ValueError``). ``dumps`` is the standard library's. ``dumps_bytes`` is
compact UTF-8, msgspec's where its bytes are the standard library's and the standard library's
where they would differ, so a digest of it is the same whichever wrote it.
"""

from __future__ import annotations

import json as _stdlib_json
import math
from json import JSONDecodeError
from typing import Any, Callable

import msgspec
import msgspec.json as _msgspec_json

__all__ = ["dumps", "dumps_bytes", "loads"]


def _type_error(obj: object) -> TypeError:
    return TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _refused(obj: object) -> None:
    raise _type_error(obj)


_ENCODER = _msgspec_json.Encoder(enc_hook=_refused)


def _document(s: str | bytes | bytearray | memoryview) -> str:
    if isinstance(s, str):
        return s
    if isinstance(s, memoryview):
        s = s.tobytes()
    return bytes(s).decode("utf-8", errors="replace")


def loads(s: str | bytes | bytearray | memoryview) -> Any:
    try:
        return _msgspec_json.decode(s)
    except msgspec.DecodeError as exc:
        raise JSONDecodeError(str(exc), _document(s), 0) from exc


def dumps(
    obj: Any,
    *,
    sort_keys: bool = False,
    indent: int | None = None,
    separators: tuple[str, str] | None = None,
    default: Callable[[Any], Any] | None = None,
    ensure_ascii: bool = True,
) -> str:
    """``obj`` as a JSON ``str``, the standard library's."""
    options: dict[str, Any] = {
        "sort_keys": sort_keys,
        "ensure_ascii": ensure_ascii,
        "allow_nan": False,
    }
    if indent is not None:
        options["indent"] = indent
    if separators is not None:
        options["separators"] = separators
    if default is not None:
        options["default"] = default
    return _stdlib_json.dumps(obj, **options)


def dumps_bytes(
    obj: Any,
    *,
    sort_keys: bool = False,
    default: Callable[[Any], Any] | None = None,
) -> bytes:
    """``obj`` as compact UTF-8 JSON bytes, the standard library's: msgspec's where they are the
    same, which they are unsorted and with no float."""
    if not sort_keys and default is None and _same(obj):
        return _ENCODER.encode(obj)
    options: dict[str, Any] = {
        "sort_keys": sort_keys,
        "separators": (",", ":"),
        "ensure_ascii": False,
        "allow_nan": False,
    }
    if default is not None:
        options["default"] = default
    return _stdlib_json.dumps(obj, **options).encode("utf-8")


def _same(obj: object) -> bool:
    """Whether msgspec's bytes of ``obj`` are the standard library's; an error where neither may
    write it."""
    stack, same = [obj], True
    while stack:
        item = stack.pop()
        if item is None or isinstance(item, (str, bool, int)):
            continue
        if isinstance(item, float):
            if not math.isfinite(item):
                raise ValueError("Out of range float values are not JSON compliant")
            same = False
            continue
        if isinstance(item, (list, tuple)):
            stack.extend(item)
            continue
        if isinstance(item, dict):
            for key, value in item.items():
                if not _same_key(key):
                    same = False
                stack.append(value)
            continue
        raise _type_error(item)
    return same


def _same_key(key: object) -> bool:
    if isinstance(key, str):
        return True
    if isinstance(key, bool) or key is None:
        raise TypeError("msgspec fast JSON path requires str, int, or finite float keys")
    if isinstance(key, int):
        return True
    if isinstance(key, float):
        if math.isfinite(key):
            return False
        raise ValueError("Out of range float keys are not JSON compliant")
    raise TypeError(f"keys must be str, int, float, bool or None, not {type(key).__name__}")
