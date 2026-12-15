"""Dataclass <-> CSV serialization — the single home for record I/O.

`read_records_csv` loads a CSV into a list of dataclass instances; `write_records_csv`
writes a list of dataclass instances to a CSV. The two round-trip: a value written
here reads back to the same Python value (``date`` -> ISO -> ``date``; Optional
``None`` -> empty field -> ``None``; non-Optional ``str`` blank -> ``""``;
``int`` empty -> ``0``). One exception: a record whose every field writes blank
is a blank line, which the reader skips (ADR-0140).

No arcpy dependency.
"""
from __future__ import annotations

import csv
import dataclasses as _dc
import io
import types
import typing
from datetime import date as _date
from pathlib import Path
from typing import List, Optional, Sequence, Type, TypeVar

from .qa import QACollector
from .tabular import InputError, parse_finite_float, read_rows, read_text

T = TypeVar("T")


def _split_hint(hint):
    """Return ``(inner_type, is_optional)`` for a possibly-Optional hint.

    For ``Optional[X]`` / ``X | None`` returns ``(X, True)``; for a plain
    ``X`` returns ``(X, False)``. Recognizes both ``typing.Optional``/``Union``
    and PEP 604 ``X | None``.
    """
    origin = typing.get_origin(hint)
    if origin is typing.Union or origin is getattr(types, "UnionType", ()):
        args = typing.get_args(hint)
        non_none = [a for a in args if a is not type(None)]
        return (non_none[0] if non_none else str), (type(None) in args)
    return hint, False


def _coerce(value: str, hint):
    """Coerce a CSV string to the field's resolved type hint.

    A blank field deserializes to ``None`` only for Optional fields; for a
    non-Optional ``str`` it stays ``""`` (and a literal ``"None"`` string is
    preserved as-is) so the round-trip honors the field's annotation.
    """
    inner, optional = _split_hint(hint)
    # str fields carry their text verbatim: only a truly-empty field is special-
    # cased (to None when Optional, else ""). The literal "None" is a valid value.
    if inner is str:
        if value == "":
            return None if optional else ""
        return value
    # bool before the generic blank/int/float handling: bool is a subclass of
    # int, and a written "False" must not survive as a truthy non-empty string
    # (#73). Blank -> None when Optional, else False.
    if inner is bool:
        s = value.strip()
        if s in ("", "None"):     # strip first: " " / " None " are blanks too
            return None if optional else False
        return s.lower() in ("true", "1", "yes")
    if value.strip() in ("", "None"):
        if optional:
            return None
        if inner is int:
            return 0
        if inner is float:
            return 0.0
        return None
    # A non-blank number that does not parse (text, nan, inf) is an InputError
    # (ADR-0140, D2): a garbled IsNonDetect must not read as 0 = detected (#694).
    if inner is int:
        number = parse_finite_float(value)   # handles "0.0" written by asdict
        if not number.is_integer():
            # 0.9 must not truncate to 0 (IsNonDetect would read as detected).
            raise InputError(f"{value.strip()!r} is not a whole number")
        return int(number)
    if inner is float:
        return parse_finite_float(value)
    if inner is _date:
        try:
            return _date.fromisoformat(value.strip())
        except (ValueError, TypeError):
            return None
    return value


def read_records_csv(path: Path, record_class: Type[T], *,
                     qa: Optional[QACollector] = None) -> List[T]:
    """Load a CSV into a list of dataclass instances.

    Reads through ``tabular.read_rows`` (ADR-0140): UTF-8, else Windows-1252
    with an ``input_encoding`` WARNING on ``qa``; an unterminated quote, a
    blank or repeated header name, or filled cells past the header are an
    ``InputError``. Uses typing.get_type_hints() to resolve annotations
    (handles ``from __future__ import annotations``). Unknown columns are
    ignored. ClassVar fields (e.g. table_name on schema dataclasses) are
    excluded so they are not passed to __init__.

    A header that names none of the record's fields is an ``InputError``: that
    is the wrong file, not a file of blank records. A header with at least one
    known column is accepted, and missing columns keep their blank defaults
    (D2). A non-blank int or float cell that is not a finite number (or, for
    an int, not a whole number) is an ``InputError`` naming the file line and
    column. A line where every cell is blank is skipped.
    """
    _instance_fields = {f.name for f in _dc.fields(record_class)}
    hints = {k: v for k, v in typing.get_type_hints(record_class).items()
             if k in _instance_fields}
    path = Path(path)
    lines: List[int] = []
    data = read_rows(path, qa=qa, lines=lines)
    header = list(data[0]) if data else _header(path)
    # An empty file has no header and stays an empty list.
    if header is not None and not _instance_fields.intersection(header):
        raise InputError(
            f"header has none of the {record_class.__name__} columns "
            f"(got {', '.join(header) or 'a blank header'})", path=path, row=1)
    rows = []
    for line, row in zip(lines, data):
        kwargs = {}
        for fname, hint in hints.items():
            try:
                kwargs[fname] = _coerce(row.get(fname, ""), hint)
            except InputError as exc:
                raise InputError(exc.reason, path=path, row=line,
                                 column=fname) from None
        rows.append(record_class(**kwargs))
    return rows


def _header(path: Path) -> Optional[List[str]]:
    """The stripped header names of a file with no data rows, or None for an
    empty file (read_rows has already accepted the file)."""
    first = next(csv.reader(io.StringIO(read_text(path), newline="")), None)
    return None if first is None else [h.strip() for h in first]


def write_records_csv(
    records: Sequence,
    path: Path,
    *,
    record_class: Optional[type] = None,
) -> Path:
    """Write a list of dataclass instances to a CSV.

    Column order follows the dataclass field order (ClassVar fields excluded by
    ``dataclasses.fields``). ``record_class`` is required only when ``records`` is
    empty; otherwise it is inferred from the first record. Round-trips with
    ``read_records_csv``.
    """
    cls = record_class or (type(records[0]) if records else None)
    if cls is None:
        raise ValueError(
            "write_records_csv: pass record_class when records is empty.")
    cols = [f.name for f in _dc.fields(cls)]
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols)
        writer.writeheader()
        for rec in records:
            writer.writerow(_dc.asdict(rec))
    return out
