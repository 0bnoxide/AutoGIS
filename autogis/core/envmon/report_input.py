"""report_input.py — shared input guards for the headless report family.

The report-family builders (max-result dataset, compliance table, exceedance
event, appendix, regulatory table, QC summary, soil intervals, trend charts)
consume plain ``csv.DictReader`` dicts rather than ``AnalyticalResultRecord``
dataclasses. Two silent-wrong-answer defects came out of that:

- **#339** — those builders hard-coded a second column vocabulary
  (``ResultValue``/``ResultQualifier``/``ReportedUnits``) that nothing in the
  pipeline actually produces. Feeding them the canonical CSV every sibling
  command emits made a detected result read as a nondetect, or dropped the
  row entirely, with no error and no QA record.
- **#376** — date filters compared the raw option text against the raw
  ``SampleDate`` text, so a typo'd ``--date-from`` sorted before every real
  ISO date and silently filtered out every row, exit 0.

Both helpers are arcpy-free and operate on plain dicts/strings.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Dict, List, Optional, Sequence

from ..common.config import ND_QUALIFIERS
from ..common.qa import QACollector, SEV_ERROR, SEV_INFO, SEV_WARNING
from ..common.tabular import optional_finite_float
from ..common.units import UnitError, convert, normalize_unit, same_dimension
from .result_parser import STATUS_CODES, parse_excel_date
from .sample_id import PRIMARY, report_sample_type

#: Report-family column name -> canonical ``AnalyticalResultRecord`` field.
#: The report vocabulary stays the one the builders read, so this is a
#: widening (accept both), not a rename.
REPORT_FIELD_ALIASES: Dict[str, str] = {
    "ResultValue": "ResultNumeric",
    "ResultQualifier": "Qualifier",
    "ReportedUnits": "Units",
}


def _blank(value) -> bool:
    return value is None or str(value).strip() == ""


def normalize_report_rows(rows: Sequence[dict],
                          qa: Optional[QACollector] = None) -> List[dict]:
    """Return *rows* with report-vocabulary keys backfilled from their
    canonical equivalents wherever the report key is absent or blank.

    Rows already in the report vocabulary pass through unchanged, so this is
    safe to apply unconditionally at a builder's entry point. Input dicts are
    never mutated; a row needing no backfill is returned as-is.

    A row set carrying *neither* vocabulary is the genuinely broken input that
    used to fail silently — it gets a QA WARNING rather than being coerced.
    """
    rows = list(rows)
    if not rows:
        return rows

    present = {k for r in rows if isinstance(r, dict) for k in r}
    # Only the aliases whose canonical source is actually present can do any
    # work. When that set is empty -- the overwhelmingly common case of input
    # already in the report vocabulary -- nothing is copied and the caller's
    # own dicts are handed straight back.
    active = {rep: can for rep, can in REPORT_FIELD_ALIASES.items()
              if can in present}
    out = [dict(r) if isinstance(r, dict) else r for r in rows] if active \
        else rows

    substituted: set = set()
    for report_name, canonical_name in active.items():
        for r in out:
            if isinstance(r, dict) and _blank(r.get(report_name)) \
                    and not _blank(r.get(canonical_name)):
                r[report_name] = r[canonical_name]
                substituted.add(report_name)

    if qa is not None:
        if substituted:
            qa.add(SEV_INFO, "result_vocabulary_normalized",
                   "Canonical result columns were read for "
                   f"{sorted(substituted)}; the report vocabulary "
                   f"({', '.join(sorted(REPORT_FIELD_ALIASES))}) was absent "
                   "or blank for those fields.")
        elif not (present & set(REPORT_FIELD_ALIASES)):
            qa.add(SEV_WARNING, "result_vocabulary_unrecognized",
                   "Input rows carry neither the report vocabulary "
                   f"({', '.join(sorted(REPORT_FIELD_ALIASES))}) nor the "
                   "canonical one "
                   f"({', '.join(sorted(REPORT_FIELD_ALIASES.values()))}); "
                   "every result will read as an unparseable nondetect. "
                   "Check that this CSV is an analytical-results export.")
    return out


#: The unit the report family screens and reports in (ADR-0151, ADR-0153).
SCREEN_UNIT = "ug/L"


def row_in_unit(r: dict, unit: str, *, value: str = "ResultValue",
                units: str = "ReportedUnits",
                qualifier: Optional[str] = "ResultQualifier",
                also: Sequence[str] = (), nd_lenient: bool = False,
                nd_qualifiers=ND_QUALIFIERS, preserve_precision: bool = False) -> dict:
    """*r* with its ``value`` (and the numeric ``also`` columns) converted from
    its ``units`` to *unit* with the ADR-0022 registry (ADR-0151, #771).

    A row with no number to convert (``ND``, ``NA``, blanks) passes whatever
    its unit. Raises ``UnitError`` when a number can't be shown in *unit*
    (blank, unknown or other-dimension unit), or a detect's text value has
    digits (``<0.001``) in another unit. With ``nd_lenient`` a nondetect
    always passes: its value is never shown or screened. With
    ``preserve_precision`` preserve precision when comparing readings (#755).
    """
    text = str(r.get(value) or "").strip()
    u = str(r.get(units) or "").strip()
    if normalize_unit(u) == normalize_unit(unit):
        return {**r, units: unit}
    nd = qualifier is not None and \
        str(r.get(qualifier) or "").strip().upper() in nd_qualifiers
    nums = {k: x for k in (value, *also)
            if (x := optional_finite_float(r.get(k))) is not None}
    digit_text = value not in nums and any(c.isdigit() for c in text)
    if nd_lenient and (nd or (value not in nums and not digit_text)):
        if digit_text or not same_dimension(u, unit):
            return r  # unused limits alone do not require a convertible unit
    if same_dimension(u, unit) and not (digit_text and not nd):
        scaled = {k: repr(convert(x, u, unit, preserve_precision=preserve_precision))
                  for k, x in nums.items()}
        return {**r, **scaled, units: unit}
    if not nums and not (digit_text and not nd):
        return r
    what = f"text value {text!r}" if digit_text and not nd else "a result"
    raise UnitError(f"ReportedUnits {u!r}: {what} cannot be shown in {unit}")


def rows_in_unit(rows: Sequence[dict], unit: str,
                 qa: Optional[QACollector] = None, **keys) -> List[dict]:
    """``row_in_unit`` for each row; a row it refuses is left out with a
    blocking ``result_unconvertible_units`` ERROR, so it is never screened
    as if it were in *unit*. The caller still writes its output without the
    row; the ERROR fails the run."""
    out = []
    for r in rows:
        try:
            out.append(row_in_unit(r, unit, **keys))
        except UnitError as exc:
            if qa is not None:
                loc = str(r.get("LocationID", r.get("location_id", "")))
                analyte = str(r.get("AnalyteName", r.get("analyte_name", "")))
                sid = r.get("SampleID", r.get("max_sample_id", ""))
                day = r.get("SampleDate", r.get("max_sample_date", ""))
                qa.add(SEV_ERROR, "result_unconvertible_units",
                       f"{loc} {analyte} ({sid}, {day}): {exc}; left out",
                       location_id=loc, analyte_name=analyte,
                       recommended_action="Fix the unit or the value in the "
                                          "input and run again.")
    return out


def drop_non_finite_detects(rows: Sequence[dict], qa: QACollector,
                            nd_qualifiers=ND_QUALIFIERS) -> List[dict]:
    """*rows* without detects whose ResultValue is a textual nan/inf, each
    left out with a blocking ``result_non_finite`` ERROR (#780): read as a
    number-less value it would pass as a nondetect."""
    out = []
    for r in rows:
        text = str(r.get("ResultValue") or "").strip()
        detect = str(r.get("ResultQualifier") or "").strip().upper() not in nd_qualifiers
        try:
            bad = detect and not math.isfinite(float(text))
        except (ValueError, OverflowError):
            bad = False
        if not bad:
            out.append(r)
            continue
        loc, analyte = r.get("LocationID", ""), r.get("AnalyteName", "")
        qa.add(SEV_ERROR, "result_non_finite",
               f"{loc} {analyte} ({r.get('SampleID', '')}, {r.get('SampleDate', '')}): "
               f"detected ResultValue {text!r} is not a finite number; left out",
               location_id=loc, analyte_name=analyte,
               recommended_action="Fix the result value in the input and run again.")
    return out


def well_result_rows(rows: Sequence[dict], qa: Optional[QACollector] = None) -> List[dict]:
    """Keep QC available to the QC summary and raw exports, out of well reports."""
    results = []
    rows = normalize_report_rows(rows, qa)
    for row in rows:
        if row.get("QCType"):
            continue
        if report_sample_type(row.get("SampleID"), row.get("SampleType"), metadata=row) == PRIMARY:
            results.append(row)
    if rows and not results and qa is not None:
        qa.add(SEV_WARNING, "no_well_results", "All result rows were QC samples.")
    return results


def validate_iso_date(value: Optional[str], option: str) -> Optional[str]:
    """Return *value* unchanged, or raise ``ValueError`` if it is not a
    well-formed ``YYYY-MM-DD`` date.

    Round-trip equality is the check, not just ``fromisoformat`` success:
    since 3.11 that accepts basic forms like ``20260701`` which parse fine but
    compare wrong against the hyphenated ``SampleDate`` text these filters are
    matched against lexicographically.
    """
    if value is None or value == "":
        return value
    text = str(value)
    try:
        ok = date.fromisoformat(text).isoformat() == text
    except ValueError:
        ok = False
    if not ok:
        raise ValueError(
            f"{option}: {text!r} is not a valid ISO date (YYYY-MM-DD). "
            "A malformed filter date would silently match no rows instead "
            "of failing.")
    return value


_ISO_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}(?::\d{2})?)(?:\.\d+)?)?")


def sample_day(value) -> Optional[date]:
    """Calendar date of a ``SampleDate`` cell, time of day dropped; None when
    blank or unreadable.

    Strict ISO first (an optional valid time is ignored), then the importers'
    ``parse_excel_date``, which reads slash dates as month/day: ArcGIS Pro's
    CSV export writes ``6/15/2026 0:00:00`` (#756). Same rule as ADR-0149.
    """
    text = "" if value is None else str(value).strip()
    m = _ISO_DAY.fullmatch(text)
    if m:
        try:
            if m[2]:
                datetime.strptime(m[2], "%H:%M:%S" if m[2].count(":") == 2 else "%H:%M")
            return datetime.strptime(m[1], "%Y-%m-%d").date()
        except ValueError:
            pass
    return parse_excel_date(text)


def require_sample_days(rows: Sequence[dict]) -> None:
    """Raise ``ValueError`` if any row's ``SampleDate`` is blank or unreadable.

    Builders that order or filter by date call this first, so a date that
    cannot be read stops the run instead of being guessed at or compared as
    text (#756).
    """
    bad = sorted({str(r.get("SampleDate") or "").strip() for r in rows
                  if sample_day(r.get("SampleDate")) is None})
    if bad:
        shown = ", ".join(repr(b) for b in bad[:5])
        more = f" and {len(bad) - 5} more" if len(bad) > 5 else ""
        raise ValueError(
            f"SampleDate is blank or not a readable date: {shown}{more}. "
            "Use YYYY-MM-DD or month/day/year (as ArcGIS Pro exports it).")


def require_unambiguous_sites(rows: Sequence[dict]) -> None:
    """Reports keyed only by LocationID cannot combine wells from two sites."""
    sites = {}
    for row in rows:
        well = str(row.get("LocationID") or "")
        sites.setdefault(well, set()).add(str(row.get("SiteID") or "").strip())
    for well, ids in sorted(sites.items()):
        if len(ids) > 1:
            raise ValueError(f"LocationID {well!r} has conflicting SiteID values "
                             f"{sorted(ids)}. Report each site separately.")


def latest_sample_rows(rows: Sequence[dict]) -> List[dict]:
    """Keep the entire latest calendar day, including ties (#755)."""
    if len(rows) < 2:
        return list(rows)
    require_sample_days(rows)
    dated = [(sample_day(r.get("SampleDate")), r) for r in rows]
    last = max(d for d, _ in dated)
    return [r for d, r in dated if d == last]


def event_date_text(rows: Sequence[dict]) -> str:
    """Preserve a single source label, use ISO for mixed labels on one day."""
    labels = {r.get("SampleDate", "") for r in rows}
    if len(labels) == 1:
        return labels.pop()
    return sample_day(rows[0]["SampleDate"]).isoformat()


def _numeric_or_text(value):
    number = optional_finite_float(value)
    if number is None:
        text = str(value or "").strip()
        return text.upper() if text.upper() in STATUS_CODES else text
    return number or 0.0  # One spelling for signed zero in a tie.


def _nd_threshold(value, unit, limits):
    # row_in_unit preserves qualified "<x" text in its source unit. Compare
    # only simple, convertible thresholds, without relabelling arbitrary text.
    if not str(value).startswith("<") or not same_dimension(unit, SCREEN_UNIT):
        return value, unit, limits
    threshold = optional_finite_float(value[1:])
    if threshold is None:
        return value, unit, limits
    scaled = convert(threshold, unit, SCREEN_UNIT, preserve_precision=True)
    converted = tuple(convert(x, unit, SCREEN_UNIT, preserve_precision=True)
                      if isinstance(x, float) else x for x in limits)
    if any(isinstance(x, float) and not math.isfinite(x) for x in (scaled, *converted)):
        return value, unit, limits
    return f"<{scaled or 0.0}", SCREEN_UNIT, converted


def _sample_identity(row):
    # A single-sample output cannot represent different matrices,
    # fractions or depth intervals under the same SampleID.
    fields = ("Matrix", "ResultFraction", "DepthIntervalText",
              "DepthTop_ft", "DepthBottom_ft")
    return tuple((name, _numeric_or_text(row[name]) if name.endswith("_ft")
                  else str(row[name]).strip()) for name in fields if not _blank(row.get(name)))


def _candidate(row, nd_qualifiers):
    value = _numeric_or_text(row.get("ResultValue"))
    qual = str(row.get("ResultQualifier") or "").strip().upper()
    unit = row.get("ReportedUnits", "")
    limits = ()
    if qual in nd_qualifiers or isinstance(value, str):
        limits = tuple(_numeric_or_text(row.get(k)) for k in ("ReportingLimit", "DetectionLimit"))
    if qual in nd_qualifiers:
        value, unit, limits = _nd_threshold(value, unit, limits)
    return (row.get("SampleID", ""), value, qual, unit, limits, _sample_identity(row))


def select_latest_result(rows: Sequence[dict], nd_qualifiers=ND_QUALIFIERS) -> dict:
    """Resolve a maximum's date tie or a selected event without inventing
    a sample identity. Inputs are already in the reporting unit (#755)."""
    tied = latest_sample_rows(rows)
    first = tied[0]
    if len(tied) == 1:
        return first
    candidates = {_candidate(r, nd_qualifiers) for r in tied}
    if len(candidates) > 1:
        label = sample_day(first["SampleDate"]).isoformat()
        detail = sorted(f"SampleID {sid!r}: {val} {unit} {qual}".rstrip()
                        + (f" (RL, DL: {limits})" if limits else "")
                        + "".join(f" {name}={v!r}" for name, v in identity)
                        for sid, val, qual, unit, limits, identity in candidates)
        raise ValueError(f"{first.get('LocationID', '')} {first.get('AnalyteName', '')} "
                         f"on {label} has conflicting results or sample provenance "
                         f"({'; '.join(detail)}). Resolve them before reporting.")
    # Equivalent readings can carry different date or qualifier spellings.
    _, value, qualifier, unit, _, _ = candidates.pop()
    return {**first, "SampleDate": event_date_text(tied), "ReportedUnits": unit,
            "ResultValue": value, "ResultQualifier": qualifier}


def maximum_detections(detected: Sequence[dict]) -> tuple:
    """Return the maximum and every row attaining it, after unit conversion."""
    values = [(optional_finite_float(r["ResultValue"]), r) for r in detected]
    maximum = max(v for v, _ in values) or 0.0
    return maximum, [r for v, r in values if v == maximum]
