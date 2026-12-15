"""One input boundary for tabular (CSV) files.

``read_rows`` reads a CSV into a list of ``{column: text}`` dicts and turns every
way a hand-written ``csv.DictReader`` loop goes wrong (BOM, a non-UTF-8 export,
ragged rows, a missing column, a repeated header, a repeated key) into one
``InputError`` that names the file, line and column. ``parse_finite_float`` is
the matching number rule: nan/inf and blanks are errors, not values.
``optional_finite_float`` is the same rule for a cell that may hold no number
(a result value such as ``ND`` or ``<0.5``): None instead of an error.

Defaults follow ADR-0139 / ADR-0084: a repeated key with identical rows is kept
once (WARNING when a ``QACollector`` is given); with different rows it is an
error. Callers move onto this module slice by slice (S3-S6 of the slice plan).

No arcpy dependency.
"""
from __future__ import annotations

import codecs
import csv
import io
import math
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .qa import QACollector, SEV_WARNING

DUP_POLICIES = ("warn", "error")
# A whole UTF-8 multi-byte sequence; a lead+continuation pair alone also occurs
# in cp1252 text such as "José’s".
_UTF8_SEQ = re.compile(
    rb"[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}")


class InputError(ValueError):
    """Bad tabular input, located to the file, line and column where known.

    A ``ValueError`` so existing ``except ValueError`` handlers still catch it.
    """

    def __init__(self, message: str, *, path=None, row: Optional[int] = None,
                 column: Optional[str] = None):
        self.path = path
        self.row = row
        self.column = column
        self.reason = message
        where = [str(path)] if path is not None else []
        if row is not None:
            where.append(f"line {row}")
        if column is not None:
            where.append(f"column {column!r}")
        super().__init__(f"{', '.join(where)}: {message}" if where else message)


def parse_finite_float(value, *, path=None, row: Optional[int] = None,
                       column: Optional[str] = None) -> float:
    """``float(value)`` for a finite number; InputError for blank, text, nan or inf."""
    if isinstance(value, (bool, bytes, bytearray, memoryview)) \
            or getattr(getattr(value, "dtype", None), "kind", None) == "b":   # numpy bool
        raise InputError(f"{value!r} is not a number", path=path, row=row, column=column)
    text = value.strip() if isinstance(value, str) else value
    if text is None or text == "":
        raise InputError("blank value, expected a number",
                         path=path, row=row, column=column)
    try:
        if isinstance(text, str) and "_" in text:   # float() takes "1_000"
            raise ValueError
        x = float(text)
    except (TypeError, ValueError, OverflowError):
        raise InputError(f"{value!r} is not a number",
                         path=path, row=row, column=column) from None
    if not math.isfinite(x):
        raise InputError(f"{value!r} is not a finite number",
                         path=path, row=row, column=column)
    return x


def optional_finite_float(value) -> Optional[float]:
    """``parse_finite_float(value)``, or None where that raises (blank, text, nan, inf)."""
    try:
        return parse_finite_float(value)
    except InputError:
        return None


def _line_at(data: bytes, i: int) -> int:
    """1-based line of byte ``i``, splitting on CRLF, CR or LF as csv does."""
    head = data[:i]
    return head.count(b"\n") + head.count(b"\r") - head.count(b"\r\n") + 1


def read_text(path, qa: Optional[QACollector] = None) -> str:
    """The text of a CSV-like file: UTF-8 (BOM optional), else Windows-1252 with
    an ``input_encoding`` WARNING on ``qa``. NUL bytes or text that is neither
    is an ``InputError``. For readers that cannot use ``read_rows`` (a file with
    no header row)."""
    path = Path(path)
    data = path.read_bytes()
    if b"\x00" in data and not data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        raise InputError("holds NUL bytes (UTF-16 or binary?); save it as 'CSV UTF-8'",
                         path=path, row=_line_at(data, data.index(b"\x00")))
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # utf-8-sig counts exc.start after a stripped BOM.
        bad = exc.start + (len(codecs.BOM_UTF8) if data.startswith(codecs.BOM_UTF8) else 0)
    # A BOM or a valid UTF-8 multi-byte sequence means the file says it is not
    # cp1252, so decoding it as cp1252 would only garble it.
    if data.startswith((codecs.BOM_UTF8, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) \
            or _UTF8_SEQ.search(data):
        raise InputError("not valid UTF-8; save it as 'CSV UTF-8'",
                         path=path, row=_line_at(data, bad))
    # Excel's "CSV (Comma delimited)" on Windows writes cp1252 (e.g. "µg/L").
    try:
        text = data.decode("cp1252")
    except UnicodeDecodeError as exc:
        raise InputError("not UTF-8 or Windows-1252 text; save it as 'CSV UTF-8'",
                         path=path, row=_line_at(data, exc.start)) from None
    if qa is not None:
        qa.add(SEV_WARNING, "input_encoding",
               f"{path} is not UTF-8; read it as Windows-1252.")
    return text


def read_rows(
    path,
    required: Sequence[str] = (),
    key: Optional[str] = None,
    dup_policy: str = "warn",
    *,
    qa: Optional[QACollector] = None,
    lines: Optional[List[int]] = None,
) -> List[Dict[str, str]]:
    """Read a CSV into ``[{column: text}, ...]`` in file order.

    - Line numbers are physical file lines (a quoted multi-line record reports
      its first line). An unterminated quote is an error.
    - Header names are stripped; a blank or repeated header name is an error.
    - Every name in ``required`` must be in the header.
    - A short row is padded with ``""``; a row with extra non-blank cells is an
      error (its values have shifted). Trailing blank cells are dropped.
    - ``key`` names the column that identifies a row. A blank key is an error.
      The key is returned stripped.
      A repeated key: ``dup_policy="warn"`` keeps the first row when the repeat
      is identical cell for cell (ignoring surrounding spaces) (WARNING ``duplicate_key`` when ``qa`` is given) and raises
      when it differs; ``"error"`` raises on any repeat.
    - Cell text is returned as read; callers parse it (``parse_finite_float``).
    - When ``lines`` is a list, the first physical line of each returned row is
      appended to it, so a caller can name the line of a bad value.

    An empty file reads as ``[]`` when nothing is required.
    """
    if isinstance(required, str):
        raise TypeError("required must be a sequence of column names, not a str")
    required = tuple(required)
    if dup_policy not in DUP_POLICIES:
        raise ValueError(f"dup_policy must be one of {DUP_POLICIES}, got {dup_policy!r}")
    path = Path(path)
    if key is not None and key not in required:
        required = (*required, key)
    # strict: an unterminated quote is an error, not the rest of the file in one cell.
    reader = csv.reader(io.StringIO(read_text(path, qa), newline=""), strict=True)
    end = 0   # last physical line consumed
    try:
        header = next(reader, None)
        if header is None:
            if required:
                raise InputError(f"empty file; expected columns {', '.join(required)}",
                                 path=path)
            return []
        header = [h.strip() for h in header]
        while header and header[-1] == "":
            header.pop()
        if not header or "" in header:
            raise InputError("header has a blank column name", path=path, row=1)
        repeated = sorted({h for h in header if header.count(h) > 1})
        if repeated:
            raise InputError(f"header repeats {', '.join(repeated)}", path=path, row=1)
        missing = [c for c in required if c not in header]
        if missing:
            raise InputError(
                f"missing required column(s) {', '.join(missing)} "
                f"(header: {', '.join(header)})", path=path, row=1)

        rows: List[Dict[str, str]] = []
        seen: Dict[str, tuple] = {}   # key value -> (line, stripped row)
        end = reader.line_num
        for cells in reader:
            line, end = end + 1, reader.line_num   # first line of a multi-line record
            if not any(c.strip() for c in cells):
                continue   # blank line
            extra = cells[len(header):]
            if any(c.strip() for c in extra):
                raise InputError(
                    f"{len(cells)} cells but the header has {len(header)} columns",
                    path=path, row=line)
            cells = cells[:len(header)] + [""] * (len(header) - len(cells))
            row = dict(zip(header, cells))
            if key is not None:
                k = row[key].strip()
                if not k:
                    raise InputError("blank key", path=path, row=line, column=key)
                same = {c: v.strip() for c, v in row.items()}
                if k in seen:
                    first_line, first = seen[k]
                    if dup_policy == "error" or first != same:
                        raise InputError(
                            f"{key} {k!r} repeats line {first_line}"
                            + ("" if dup_policy == "error" else " with different values"),
                            path=path, row=line, column=key)
                    if qa is not None:
                        qa.add(SEV_WARNING, "duplicate_key",
                               f"{path}, line {line}: {key} {k!r} repeats line "
                               f"{first_line} with the same values; kept once.")
                    continue
                seen[k] = (line, same)
                row[key] = k
            rows.append(row)
            if lines is not None:
                lines.append(line)
    except csv.Error as exc:
        raise InputError(f"unreadable CSV: {exc}", path=path, row=end + 1) from None
    return rows
