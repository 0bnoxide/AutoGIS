"""compliance_summary.py — cross-event compliance matrix with trend analysis."""
from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.styles import Font, PatternFill

from ..common.config import ND_QUALIFIERS
from .report_input import (SCREEN_UNIT, require_sample_days, rows_in_unit,
                           sample_day, validate_iso_date, well_result_rows)
from ..common.qa import QACollector, QARecord, SEV_INFO
from ..common.tabular import optional_finite_float

_FILL_EXCEED = PatternFill(fill_type="solid", fgColor="FF9999")
_FILL_DETECT = PatternFill(fill_type="solid", fgColor="FFFF99")


@dataclass
class ComplianceRecord:
    location_id: str
    analyte_name: str
    screening_level: Optional[float]
    units: str
    ever_detected: bool
    ever_exceeded: bool
    detection_count: int
    exceedance_count: int
    total_event_count: int
    max_value: Optional[float]
    max_event_date: str
    max_ratio: Optional[float]
    trend: str


@dataclass
class ComplianceSummaryResult:
    records: list
    well_count: int
    analyte_count: int
    locations_with_exceedances: int
    qa: QACollector


def _month_ordinal(d: str) -> float:
    """YYYY*12+MM, plus the elapsed fraction of the month for YYYY-MM-DD (#617)."""
    month = int(d[5:7])
    if not 1 <= month <= 12:
        raise ValueError(f"month out of range: {d!r}")
    months = int(d[:4]) * 12 + month
    if len(d) >= 10 and d[7] == "-":
        try:
            day = date.fromisoformat(d[:10])
        except ValueError:
            return months  # impossible day (e.g. 2023-02-29): keep month resolution
        months += (day.day - 1) / monthrange(day.year, day.month)[1]
    return months


def compute_trend(values: list, dates: list, min_points: int = 4) -> str:
    # Drop points whose date won't parse; a row-order index is not time (#626).
    pts = []
    for v, d in zip(values, dates):
        try:
            pts.append((_month_ordinal(d), v))
        except (ValueError, IndexError, TypeError):
            pass
    if len(pts) < min_points:
        return "insufficient_data"
    xs = [x for x, _ in pts]
    values = [v for _, v in pts]
    n = len(xs)
    mean = abs(sum(values) / n)
    if mean == 0:
        return "stable"
    # Relative slope (fraction of |mean| per month/sample) so the verdict is unit-independent (#615).
    ys = [v / mean for v in values]
    mx, my = sum(xs) / n, sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom == 0:
        return "stable"
    # Centered OLS avoids cancellation; rounding keeps the exact +/-1% boundary unit-independent.
    slope = round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom, 9)
    if slope > 0.01:
        return "worsening"
    if slope < -0.01:
        return "improving"
    return "stable"


def build_compliance_summary(
    result_rows: list,
    *,
    screening_levels: Optional[dict] = None,
    analytes: Optional[list] = None,
    wells: Optional[list] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    nd_qualifiers: frozenset = ND_QUALIFIERS,
    min_events_for_trend: int = 4,
    qa: Optional[QACollector] = None,
) -> ComplianceSummaryResult:
    if qa is None:
        qa = QACollector()
    sl = screening_levels or {}
    validate_iso_date(date_from, "date_from")
    validate_iso_date(date_to, "date_to")

    rows = well_result_rows(result_rows, qa)
    if analytes:
        rows = [r for r in rows if r.get("AnalyteName") in analytes]
    if wells:
        rows = [r for r in rows if r.get("LocationID") in wells]
    if date_from or date_to:
        require_sample_days(rows)
    if date_from:
        rows = [r for r in rows
                if sample_day(r.get("SampleDate")) >= date.fromisoformat(date_from)]
    if date_to:
        rows = [r for r in rows
                if sample_day(r.get("SampleDate")) <= date.fromisoformat(date_to)]

    # #771: results and nondetect limits in SCREEN_UNIT, the unit
    # screening_levels must be in; after the filters, so a row outside the
    # report can't fail it.
    rows = rows_in_unit(rows, SCREEN_UNIT, qa,
                        also=("ReportingLimit", "DetectionLimit"),
                        nd_qualifiers=nd_qualifiers)

    groups: dict[tuple, list] = defaultdict(list)
    for r in rows:
        groups[(r.get("LocationID", ""), r.get("AnalyteName", ""))].append(r)

    records = []
    exceed_locations: set = set()

    for (loc, analyte), grp in sorted(groups.items()):
        qual_detected = [
            r for r in grp
            if r.get("ResultQualifier", "").upper().strip() not in nd_qualifiers
            and optional_finite_float(r.get("ResultValue", "")) is not None
        ]
        ever_detected = len(qual_detected) > 0
        screening = sl.get(analyte)
        exceedances = [
            r for r in qual_detected
            if screening is not None
            and (optional_finite_float(r.get("ResultValue", "")) or 0) > screening
        ]
        ever_exceeded = len(exceedances) > 0
        if ever_exceeded:
            exceed_locations.add(loc)

        det_values = [optional_finite_float(r.get("ResultValue", "")) for r in qual_detected
                      if optional_finite_float(r.get("ResultValue", "")) is not None]
        det_dates  = [r.get("SampleDate", "") for r in qual_detected
                      if optional_finite_float(r.get("ResultValue", "")) is not None]

        if det_values:
            max_val = max(det_values)
            max_idx = det_values.index(max_val)
            max_date = det_dates[max_idx] if max_idx < len(det_dates) else ""
            max_ratio = (max_val / screening) if screening else None
        else:
            max_val = None
            max_date = ""
            max_ratio = None

        # Non-detects enter the trend at half the reporting limit (#615 policy);
        # one pass in row order so an index fallback in compute_trend stays honest.
        trend_vals, trend_dates = [], []
        nd_no_limit = 0
        for r in grp:
            if r.get("ResultQualifier", "").upper().strip() in nd_qualifiers:
                limits = [optional_finite_float(r.get(k, "")) for k in ("ReportingLimit", "DetectionLimit")]
                limit = next((x for x in limits if x is not None and x > 0), None)
                if limit is None:
                    nd_no_limit += 1
                    continue
                val = limit / 2
            else:
                val = optional_finite_float(r.get("ResultValue", ""))
                if val is None:
                    continue
            # ISO text for compute_trend; a slash date reads as a date, not a dropped point (#756).
            d = sample_day(r.get("SampleDate"))
            trend_vals.append(val)
            trend_dates.append(d.isoformat() if d else r.get("SampleDate", ""))
        if nd_no_limit:
            qa.add(SEV_INFO, "trend_nondetect_no_limit",
                   f"{loc}/{analyte}: {nd_no_limit} nondetect(s) without a positive "
                   "ReportingLimit/DetectionLimit left out of the trend",
                   location_id=loc)
        trend = compute_trend(trend_vals, trend_dates, min_points=min_events_for_trend)

        records.append(ComplianceRecord(
            location_id=loc, analyte_name=analyte,
            screening_level=screening, units=SCREEN_UNIT,
            ever_detected=ever_detected, ever_exceeded=ever_exceeded,
            detection_count=len(qual_detected),
            exceedance_count=len(exceedances),
            total_event_count=len(grp),
            max_value=max_val, max_event_date=max_date,
            max_ratio=round(max_ratio, 4) if max_ratio is not None else None,
            trend=trend,
        ))

    all_wells = sorted({r.location_id for r in records})
    all_analytes = sorted({r.analyte_name for r in records})

    qa.add(QARecord(SEV_INFO, "compliance_built",
                    f"{len(all_wells)} wells, {len(all_analytes)} analytes, "
                    f"{len(exceed_locations)} with exceedances"))

    return ComplianceSummaryResult(
        records=records, well_count=len(all_wells),
        analyte_count=len(all_analytes),
        locations_with_exceedances=len(exceed_locations), qa=qa,
    )


def write_compliance_workbook(
    result: ComplianceSummaryResult,
    out_path: Path,
) -> None:
    wb = openpyxl.Workbook()

    # Matrix sheet
    matrix_ws = wb.active
    matrix_ws.title = "Compliance Matrix"
    all_wells = sorted({r.location_id for r in result.records})
    all_analytes = sorted({r.analyte_name for r in result.records})

    # Index records
    rec_idx = {(r.location_id, r.analyte_name): r for r in result.records}

    # Header row
    matrix_ws.cell(1, 1, "Location").font = Font(bold=True)
    for col_idx, analyte in enumerate(all_analytes, start=2):
        matrix_ws.cell(1, col_idx, analyte).font = Font(bold=True)

    for row_idx, well in enumerate(all_wells, start=2):
        matrix_ws.cell(row_idx, 1, well).font = Font(bold=True)
        for col_idx, analyte in enumerate(all_analytes, start=2):
            rec = rec_idx.get((well, analyte))
            cell = matrix_ws.cell(row_idx, col_idx)
            if rec is None:
                cell.value = "—"
            elif not rec.ever_detected:
                cell.value = "ND"
            elif rec.ever_exceeded:
                cell.value = f"{rec.max_value}**"
                cell.fill = _FILL_EXCEED
            else:
                cell.value = rec.max_value
                cell.fill = _FILL_DETECT

    # Detail sheet
    detail_ws = wb.create_sheet("Detail")
    det_headers = [
        "LocationID", "AnalyteName", "ScreeningLevel", "Units",
        "EverDetected", "EverExceeded", "DetectionCount", "ExceedanceCount",
        "TotalEvents", "MaxValue", "MaxRatio", "Trend",
    ]
    detail_ws.append(det_headers)
    for rec in result.records:
        detail_ws.append([
            rec.location_id, rec.analyte_name, rec.screening_level, rec.units,
            rec.ever_detected, rec.ever_exceeded, rec.detection_count,
            rec.exceedance_count, rec.total_event_count,
            rec.max_value, rec.max_ratio, rec.trend,
        ])

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
