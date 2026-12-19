"""import_rtk_survey.py — parse RTK survey CSV → SurveyPoints_Raw/QA GDB tables."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..common.qa import QACollector, SEV_WARNING
from ..common.tabular import InputError, optional_finite_float, parse_finite_float, read_rows, read_text


class RTKSurveyQA(QACollector):
    """An incomplete survey cannot be marked PASS, even when warnings allow exit 0."""

    def status(self, allow_warnings: bool = True, allow_errors: bool = False) -> str:
        status = super().status(allow_warnings, allow_errors)
        if status == "PASS" and (SEV_WARNING, "invalid_rtk_coordinate") in self.counts_by_category():
            return SEV_WARNING
        return status


@dataclass
class RTKColumnMap:
    point_id: str = "PointID"
    northing: str = "Northing"
    easting: str = "Easting"
    elevation_ft: str = "Elevation_ft"
    feature_code: str = "FeatureCode"
    description: str = "Description"
    hrms_ft: str = "HRMS_ft"
    vrms_ft: str = "VRMS_ft"
    fix_type: str = "FixType"
    collected_at: str = "CollectedAt"
    operator: str = "Operator"

    RTK_FIX_TYPES = frozenset({"RTK_FIXED", "RTK_FLOAT", "NETWORK_RTK"})

    @property
    def required(self) -> tuple[str, ...]:
        return self.point_id, self.northing, self.easting, self.elevation_ft


@dataclass
class RTKPoint:
    point_id: str
    northing: float
    easting: float
    elevation_ft: float
    feature_code: str = ""
    description: str = ""
    hrms_ft: Optional[float] = None
    vrms_ft: Optional[float] = None
    pdop: Optional[float] = None
    satellites: Optional[int] = None
    fix_type: str = ""
    collected_at: str = ""
    operator: str = ""


# --------------------------------------------------------------------------
# Headerless PNEZD/PENZD detection (2026-07-03 design)
# --------------------------------------------------------------------------

# Columns 6+ vocabulary for the headerless extended layout / --extra-columns.
_EXTRA_COLUMN_VOCAB = (
    "hrms_ft", "vrms_ft", "pdop", "satellites", "fix_type", "collected_at",
    "operator", "feature_code",
)
# Built-in 11-column layout (columns 6-11), used when --extra-columns is absent.
_DEFAULT_11COL_EXTRA = ("hrms_ft", "vrms_ft", "pdop", "satellites", "fix_type", "collected_at")

_FIX_TYPE_SYNONYMS = {
    "FIXED": "RTK_FIXED",
    "FLOAT": "RTK_FLOAT",
    "NETWORK RTK": "NETWORK_RTK",
    "NRTK": "NETWORK_RTK",
}


def _normalize_fix_type(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return raw
    return _FIX_TYPE_SYNONYMS.get(raw.upper(), raw)


def _to_int(v: str) -> Optional[int]:
    f = optional_finite_float(v)
    return None if f is None else int(f)


def _csv_rows(path: Path, text: str):
    """Yield each CSV record with its starting physical line."""
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    line = 1
    try:
        for row in reader:
            yield line, row
            line = reader.line_num + 1
    except csv.Error as exc:
        raise InputError(f"unreadable CSV: {exc}", path=path, row=line) from None


def _digit_count(avg_magnitude: float) -> int:
    return len(str(int(abs(avg_magnitude))))


def _resolve_coord_order(coord1_vals: list[float], coord2_vals: list[float], fmt: str):
    """Returns (northing_vals, easting_vals, warning_message_or_None)."""
    if fmt == "pnezd":
        return coord1_vals, coord2_vals, None
    if fmt == "penzd":
        return coord2_vals, coord1_vals, None

    avg1 = sum(coord1_vals) / len(coord1_vals)
    avg2 = sum(coord2_vals) / len(coord2_vals)
    d1, d2 = _digit_count(avg1), _digit_count(avg2)
    if d1 == d2:
        raise ValueError(
            "cannot auto-detect Northing/Easting column order: both columns "
            f"have the same magnitude (~{d1} digits average) — pass "
            "--format pnezd or --format penzd explicitly."
        )
    if d2 > d1:
        msg = (f"guessed_coord_order: column 2 = Easting (avg magnitude "
               f"~{avg1:,.0f}, {d1} digits), column 3 = Northing (avg "
               f"magnitude ~{avg2:,.0f}, {d2} digits) — pass --format "
               "pnezd|penzd to override if wrong.")
        return coord2_vals, coord1_vals, msg
    msg = (f"guessed_coord_order: column 2 = Northing (avg magnitude "
           f"~{avg1:,.0f}, {d1} digits), column 3 = Easting (avg "
           f"magnitude ~{avg2:,.0f}, {d2} digits) — pass --format "
           "pnezd|penzd to override if wrong.")
    return coord1_vals, coord2_vals, msg


def _parse_headered_csv(path: Path, cm: RTKColumnMap, qa: Optional[QACollector]) -> list[RTKPoint]:
    lines: list[int] = []
    # The format probe already reported any encoding fallback.
    rows = read_rows(path, required=cm.required, lines=lines)
    out: list[RTKPoint] = []
    rejected = []
    for row, line in zip(rows, lines):
        point_id = row[cm.point_id].strip()
        try:
            n, e, z = (parse_finite_float(row[col], path=path, row=line, column=col)
                       for col in (cm.northing, cm.easting, cm.elevation_ft))
        except InputError as exc:
            point = f"{cm.point_id} {point_id!r}"
            if qa is None:
                raise InputError(f"{point}: {exc.reason}", path=path, row=line,
                                 column=exc.column) from None
            qa.add(SEV_WARNING, "invalid_rtk_coordinate", f"Skipped {point}: {exc}",
                   source_row=line, source_column=exc.column)
            rejected.append((line, exc.column, f"{point}: {exc.reason}"))
            continue
        out.append(RTKPoint(
            point_id=point_id,
            northing=n, easting=e, elevation_ft=z,
            feature_code=row.get(cm.feature_code, "").strip(),
            description=row.get(cm.description, "").strip(),
            hrms_ft=optional_finite_float(row.get(cm.hrms_ft, "")),
            vrms_ft=optional_finite_float(row.get(cm.vrms_ft, "")),
            fix_type=row.get(cm.fix_type, "").strip(),
            collected_at=row.get(cm.collected_at, "").strip(),
            operator=row.get(cm.operator, "").strip(),
        ))
    if not out:
        if rejected:
            line, column, reason = rejected[0]
            details = "".join(f"; line {n}, column {col!r}: {msg}"
                              for n, col, msg in rejected[1:])
            raise InputError(f"RTK survey contains no valid points. {reason}{details}",
                             path=path, row=line, column=column)
        raise InputError("RTK survey contains no valid points (header only)", path=path)
    return out


def _parse_headerless_csv(
    path: Path,
    text: str,
    fmt: str,
    extra_columns: Optional[list[str]],
    qa: Optional[QACollector],
) -> list[RTKPoint]:
    rows = [(line, r) for line, r in _csv_rows(path, text) if any(c.strip() for c in r)]
    if not rows:
        raise InputError("RTK survey contains no valid points", path=path)
    width = len(rows[0][1])

    ragged = [(i, len(r)) for i, r in rows if len(r) != width]
    if ragged:
        i, n = ragged[0]
        raise InputError(
            f"ragged headerless CSV: row {i} has {n} column(s), expected "
            f"{width} (based on row 1) — {len(ragged)} row(s) disagree on "
            f"column count. Fix the file; headerless parsing assumes a "
            f"uniform column count for every row.", path=path,
        )

    if extra_columns is not None:
        unknown = [c for c in extra_columns if c not in _EXTRA_COLUMN_VOCAB]
        if unknown:
            raise ValueError(
                f"unrecognized --extra-columns field(s): {', '.join(unknown)}. "
                f"Valid vocabulary: {', '.join(_EXTRA_COLUMN_VOCAB)}."
            )
        if width == 5:
            if qa is not None:
                qa.add(SEV_WARNING, "extra_columns_noop",
                       "--extra-columns given on a 5-column file; there were "
                       "no extra columns to map.")
            extra_fields: list[str] = []
        elif len(extra_columns) != width - 5:
            raise ValueError(
                f"--extra-columns names {len(extra_columns)} field(s) but "
                f"the file has {width - 5} column(s) beyond the base 5 "
                f"(columns 6-{width}) — count must match exactly, or data "
                f"would be silently dropped or misaligned."
            )
        else:
            extra_fields = list(extra_columns)
    elif width == 11:
        extra_fields = list(_DEFAULT_11COL_EXTRA)
    elif width == 5:
        extra_fields = []
    else:
        raise InputError(
            f"headerless parsing only supports 5-column PNEZD/PENZD or "
            f"11-column extended layouts; got {width} columns. Use "
            f"--extra-columns to declare a custom layout.", path=path, row=1,
        )

    coord1_vals, coord2_vals, elevations = [], [], []
    for line, row in rows:
        for raw, label, target in ((row[1], "Coord1", coord1_vals),
                                   (row[2], "Coord2", coord2_vals),
                                   (row[3], "Elevation", elevations)):
            try:
                target.append(parse_finite_float(raw))
            except InputError as exc:
                raise InputError(
                    f"PointID {row[0].strip()!r}, row {line}: {label}: {exc.reason}",
                    path=path, row=line, column=label) from None
    northing_vals, easting_vals, warning = _resolve_coord_order(coord1_vals, coord2_vals, fmt)
    if warning and qa is not None:
        qa.add(SEV_WARNING, "guessed_coord_order", warning)

    out: list[RTKPoint] = []
    for idx, (_, r) in enumerate(rows):
        kwargs = {}
        for field_idx, field_name in enumerate(extra_fields):
            col_idx = 5 + field_idx
            raw_val = r[col_idx] if col_idx < len(r) else ""
            if field_name in ("hrms_ft", "vrms_ft", "pdop"):
                kwargs[field_name] = optional_finite_float(raw_val)
            elif field_name == "satellites":
                kwargs[field_name] = _to_int(raw_val)
            elif field_name == "fix_type":
                kwargs[field_name] = _normalize_fix_type(raw_val)
            else:
                kwargs[field_name] = raw_val.strip()
        out.append(RTKPoint(
            point_id=r[0].strip(),
            northing=northing_vals[idx],
            easting=easting_vals[idx],
            elevation_ft=elevations[idx],
            description=r[4].strip() if len(r) > 4 else "",
            **kwargs,
        ))
    return out


def _numeric_label(value: str) -> bool:
    try:
        float(value)  # NaN and infinity are also numeric tokens during detection.
    except ValueError:
        return False
    return True


def _is_header(row: list[str], cm: RTKColumnMap, remaining) -> bool:
    # Allow one missing name so read_rows can diagnose it. Metadata can match
    # all four names, so also check the three headerless coordinate slots.
    names = [cell.strip() for cell in row]
    if len(set(cm.required).intersection(names)) < 3:
        return False
    if any(name in vars(cm).values() for name in names[1:4]):
        return True
    numeric = [_numeric_label(name) for name in names[1:4]]
    if all(numeric):
        return False
    if not any(numeric):
        return True
    # A numeric metadata heading can resemble a malformed coordinate. Check
    # whether the next point actually uses these three positions as numbers.
    following = next((r for _, r in remaining if any(c.strip() for c in r)), [])
    return len(following) < 4 or not all(_numeric_label(c) for c in following[1:4])


def parse_rtk_csv(
    path: Path,
    column_map: Optional[RTKColumnMap] = None,
    coord_format: str = "auto",
    extra_columns: Optional[list[str]] = None,
    qa: Optional[QACollector] = None,
) -> list[RTKPoint]:
    """Keep valid headered points and warn for each rejection, or fail without QA.

    Headerless errors are fatal. Only an empty file without QA returns [].
    """
    cm = column_map or RTKColumnMap()
    path = Path(path)
    text = read_text(path, qa)
    records = _csv_rows(path, text)
    _, first_row = next(records, (None, None))
    if first_row is None:
        if qa is not None:
            raise InputError("RTK survey contains no valid points (empty file)", path=path)
        return []

    if _is_header(first_row, cm, records):
        if (coord_format != "auto" or extra_columns) and qa is not None:
            qa.add(SEV_WARNING, "format_options_ignored",
                   "--format/--extra-columns are no-ops on headered CSV input.")
        return _parse_headered_csv(path, cm, qa)

    return _parse_headerless_csv(path, text, coord_format, extra_columns, qa)


_RTK_FIX_TYPES = frozenset({"RTK_FIXED", "RTK_FLOAT", "NETWORK_RTK"})


def assign_qa_flags(
    point: RTKPoint,
    hrms_threshold_ft: float = 0.03,
    vrms_threshold_ft: float = 0.05,
) -> list[str]:
    flags: list[str] = []
    if point.hrms_ft is not None and point.hrms_ft > hrms_threshold_ft:
        flags.append("hrms_exceeds_threshold")
    if point.vrms_ft is not None and point.vrms_ft > vrms_threshold_ft:
        flags.append("vrms_exceeds_threshold")
    if point.fix_type and point.fix_type.upper() not in _RTK_FIX_TYPES:
        flags.append("fix_type_not_rtk")
    return flags


def import_rtk_survey(
    gdb_path: str,
    site_id: str,
    batch_id: str,
    points: list[RTKPoint],
    hrms_threshold_ft: float = 0.03,
    vrms_threshold_ft: float = 0.05,
) -> None:
    """Write RTKPoint list to SurveyPoints_Raw and SurveyPoints_QA (ArcGIS Pro).

    Raises RuntimeError when either target table is missing: silently skipping
    the write while the CLI still printed "Imported N points" turned a wrong
    --gdb into false success (2026-07-10 QA session).
    """
    import json
    from pathlib import Path as _P
    from ...runtime.sessions import arcpy_env as _arcpy
    _ax = _arcpy()
    gdb = str(gdb_path)

    raw_table = str(_P(gdb) / "SurveyPoints_Raw")
    qa_table = str(_P(gdb) / "SurveyPoints_QA")

    missing = [name for name, table in (("SurveyPoints_Raw", raw_table),
                                        ("SurveyPoints_QA", qa_table))
               if not _ax.Exists(table)]
    if missing:
        # ASCII only: this message crosses a cp1252 subprocess boundary.
        raise RuntimeError(
            f"{' and '.join(missing)} not found in {gdb} -- run "
            f"`autogis envmon upgrade-schema --gdb {gdb}` first, then re-import."
        )

    with _ax.da.InsertCursor(raw_table,
                             ["SiteID", "BatchID", "PointID",
                              "Northing", "Easting", "Elevation_ft",
                              "FeatureCode", "Description", "HRMS_ft", "VRMS_ft",
                              "PDOP", "Satellites",
                              "FixType", "CollectedAt", "Operator"]) as cur:
        for pt in points:
            cur.insertRow([site_id, batch_id, pt.point_id,
                           pt.northing, pt.easting, pt.elevation_ft,
                           pt.feature_code, pt.description, pt.hrms_ft, pt.vrms_ft,
                           pt.pdop, pt.satellites,
                           pt.fix_type, pt.collected_at, pt.operator])

    with _ax.da.InsertCursor(qa_table,
                             ["SiteID", "BatchID", "PointID", "QAStatus",
                              "QAFlags", "Approved"]) as cur:
        for pt in points:
            flags = assign_qa_flags(pt, hrms_threshold_ft, vrms_threshold_ft)
            status = "FAIL" if flags else "PASS"
            cur.insertRow([site_id, batch_id, pt.point_id, status,
                           json.dumps(flags), 0])
