"""Generate per-location/analyte trend charts in Excel (Tool 4.6).

Reads a history CSV (columns: LocationID, AnalyteName, SampleDate,
ResultValue, ReportedUnits, ScreeningLevel) and writes an openpyxl
workbook with one LineChart per location/analyte pair, grouped by
analyte into named sheets.

Headless: openpyxl only, no arcpy.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date as _date
from math import isfinite
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.chart import LineChart, Reference
from openpyxl.utils import get_column_letter

from .report_input import SCREEN_UNIT, rows_in_unit, well_result_rows
from ..common.qa import QACollector, SEV_WARNING
from ..common.tabular import optional_finite_float, read_rows
from ..common.units import UnitError, convert, dimension_of

# #771: each series is charted in its dimension's unit, so soil history still
# charts (in mg/kg) while water history is in the report family's ug/L.
CHART_UNITS = {"aqueous": SCREEN_UNIT, "soil": "mg/kg"}

# Each series block occupies this many rows so stacked charts never overlap.
_BLOCK_ROWS = 20

# Data columns within each block:
#   Col A (1): SampleDate
#   Col B (2): ResultValue
#   Col C (3): ScreeningLevel  (present only when screening_level is not None)
# Charts are anchored at Col E (5) of the block start row.
_COL_DATE = 1
_COL_VALUE = 2
_COL_SL = 3
_COL_CHART_ANCHOR = 5


@dataclass
class TrendSeries:
    location_id: str
    analyte_name: str
    dates: list[str] = field(default_factory=list)
    values: list[float] = field(default_factory=list)
    screening_level: Optional[float] = None
    units: str = ""
    # The CLI can still supply a matching YAML override before the workbook is written.
    _omitted_level_qa: Optional[QACollector] = field(default=None, init=False,
                                                    repr=False, compare=False)

    def warn_if_level_omitted(self):
        if self.screening_level is None and self._omitted_level_qa is not None:
            self._omitted_level_qa.add(
                SEV_WARNING, "trend_ambiguous_screening_level",
                f"{self.location_id} {self.analyte_name} ({self.units}): screening line omitted "
                "because levels conflict or their units or values are missing or invalid.",
                location_id=self.location_id, analyte_name=self.analyte_name,
                recommended_action="Supply ScreeningLevelUnits or a matching --screening-levels override.")
            self._omitted_level_qa = None


def _chart_level(row, unit):
    level = optional_finite_float(row["ScreeningLevel"])
    if level is None:
        return None
    try:
        converted = convert(level, row.get("ScreeningLevelUnits"), unit)
    except UnitError:
        return None
    return converted if isfinite(converted) else None


def load_history_csv(path: Path, *, qa=None, analytes=None,
                     wells=None) -> list[TrendSeries]:
    """Read history CSV; group by (LocationID, AnalyteName, unit); skip ND rows;
    sort by date. ``analytes``/``wells`` keep only those rows, before their
    units are checked.

    Rows are skipped when ResultValue is empty, 'ND', 'NONE', 'N/A', or
    non-numeric. Only draw a single, unambiguous ScreeningLevel per series.
    A missing or conflicting basis warns at write time unless overridden.
    """
    path = Path(path)
    groups: dict[tuple[str, str, str], TrendSeries] = {}

    # Only explicit report history shares its result unit with ScreeningLevel.
    # Capture that basis before #339 backfills ReportedUnits from canonical Units.
    history = read_rows(path, qa=qa)
    for row in history:
        if row.get("ResultValue", "").strip():
            row.setdefault("ScreeningLevelUnits", row.get("ReportedUnits", ""))

    levels = defaultdict(set)
    rows = [r for r in well_result_rows(history, qa)
            if optional_finite_float(r.get("ResultValue", "")) is not None
            and (analytes is None or r.get("AnalyteName", "").strip() in analytes)
            and (wells is None or r.get("LocationID", "").strip() in wells)]
    for raw in rows:
        unit = CHART_UNITS.get(dimension_of(raw.get("ReportedUnits")), SCREEN_UNIT)
        converted = rows_in_unit([raw], unit, qa, qualifier=None)
        if not converted:
            continue
        row = converted[0]
        loc = row.get("LocationID", "").strip()
        analyte = row.get("AnalyteName", "").strip()
        sample_date = row.get("SampleDate", "").strip()
        units = str(row.get("ReportedUnits", "")).strip()

        val = optional_finite_float(row.get("ResultValue", ""))   # ND, blank, nan
        if val is None:
            continue

        key = (loc, analyte, units)  # water and soil rows never share a series
        if key not in groups:
            groups[key] = TrendSeries(location_id=loc, analyte_name=analyte, units=units)
        if raw.get("ScreeningLevel", "").strip():
            levels[key].add(_chart_level(raw, units))

        groups[key].dates.append(sample_date)
        groups[key].values.append(val)

    result: list[TrendSeries] = []
    for key, series in groups.items():
        candidates = levels[key]
        if len(candidates) == 1 and None not in candidates:
            series.screening_level, = candidates
        elif candidates:
            series._omitted_level_qa = qa
        if series.dates:
            # Sort chronologically. Parse ISO dates so ordering is by real date,
            # not lexicographic (which would mis-order e.g. M/D/YYYY input); fall
            # back to the raw string when a value isn't an ISO date.
            paired = sorted(zip(series.dates, series.values),
                            key=lambda dv: (_date_sort_key(dv[0]), dv[0]))
            dates, values = zip(*paired)
            series.dates = list(dates)
            series.values = list(values)
        result.append(series)
    return result


def _date_sort_key(s: str):
    """Sort key that orders ISO dates chronologically.

    Returns ``(0, date)`` for a parseable ISO ``YYYY-MM-DD`` (so real dates sort
    correctly), or ``(1, date.min)`` for anything else so non-ISO values fall to
    the end deterministically (the caller uses the raw string as the tiebreaker).
    """
    try:
        return (0, _date.fromisoformat(s.strip()))
    except (ValueError, AttributeError):
        return (1, _date.min)


def _safe_sheet_name(name: str, suffix: str = "") -> str:
    """Produce a valid Excel sheet name (max 31 chars, no forbidden chars)."""
    for ch in r"/\?*[]:'":
        name = name.replace(ch, "_")
    return (name + suffix)[:31]


def write_trend_charts(
    series_list: list[TrendSeries],
    out_path: Path,
    *,
    max_per_sheet: int = 20,
) -> int:
    """Write one Excel workbook with one LineChart per location/analyte pair.

    Sheets are named after analytes; more than *max_per_sheet* locations for one
    analyte spill into additional sheets suffixed "(2)", "(3)", etc. Each series
    occupies a fixed block of _BLOCK_ROWS rows so stacked charts do not overlap.

    Returns the total number of charts written.
    """
    out_path = Path(out_path)

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    by_analyte: dict[str, list[TrendSeries]] = defaultdict(list)
    for series in series_list:
        by_analyte[series.analyte_name].append(series)

    chart_count = 0

    for analyte, analyte_series in sorted(by_analyte.items()):
        pages = [
            analyte_series[i:i + max_per_sheet]
            for i in range(0, max(1, len(analyte_series)), max_per_sheet)
        ]
        for page_idx, page_series in enumerate(pages):
            suffix = f" ({page_idx + 1})" if len(pages) > 1 else ""
            ws = wb.create_sheet(title=_safe_sheet_name(analyte, suffix))

            data_start_row = 1
            for series in page_series:
                n = len(series.dates)

                ws.cell(data_start_row, _COL_DATE, "Date")
                ws.cell(data_start_row, _COL_VALUE, series.location_id)
                has_sl = series.screening_level is not None
                if has_sl:
                    ws.cell(data_start_row, _COL_SL, "Screening Level")

                for i, (d, v) in enumerate(zip(series.dates, series.values)):
                    r = data_start_row + 1 + i
                    ws.cell(r, _COL_DATE, d)
                    ws.cell(r, _COL_VALUE, v)
                    if has_sl:
                        ws.cell(r, _COL_SL, series.screening_level)

                chart = LineChart()
                chart.title = f"{series.location_id} — {analyte} ({series.units})" \
                    if series.units else f"{series.location_id} — {analyte}"
                chart.y_axis.title = series.units or "Concentration"
                chart.x_axis.title = "Sample Date"
                chart.style = 10
                chart.grouping = "standard"
                chart.width = 18
                chart.height = 10

                values_ref = Reference(
                    ws, min_col=_COL_VALUE, max_col=_COL_VALUE,
                    min_row=data_start_row, max_row=data_start_row + n,
                )
                chart.add_data(values_ref, titles_from_data=True)

                cats_ref = Reference(
                    ws, min_col=_COL_DATE,
                    min_row=data_start_row + 1, max_row=data_start_row + n,
                )
                chart.set_categories(cats_ref)

                if has_sl:
                    sl_ref = Reference(
                        ws, min_col=_COL_SL, max_col=_COL_SL,
                        min_row=data_start_row, max_row=data_start_row + n,
                    )
                    chart.add_data(sl_ref, titles_from_data=True)

                anchor = f"{get_column_letter(_COL_CHART_ANCHOR)}{data_start_row}"
                ws.add_chart(chart, anchor)
                chart_count += 1

                # Advance past this block. Use at least _BLOCK_ROWS (so the
                # chart image has room), but never fewer than the data rows
                # actually written (header + n) plus a 1-row gap — otherwise a
                # series with >= _BLOCK_ROWS points would be overwritten by the
                # next series' header and corrupt both charts' data ranges.
                data_start_row += max(_BLOCK_ROWS, n + 2)

    if not wb.worksheets:
        # No series (empty input): openpyxl refuses to save a zero-sheet
        # workbook, so emit a placeholder sheet instead of crashing.
        ws = wb.create_sheet(title="No Data")
        ws.cell(1, 1, "No trend data for the given inputs.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
    for series in series_list:
        series.warn_if_level_omitted()
    return chart_count
