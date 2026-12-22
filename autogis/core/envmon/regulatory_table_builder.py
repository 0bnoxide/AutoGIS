"""regulatory_table_builder.py — regulatory submission pivot table (openpyxl)."""
from __future__ import annotations

from collections import defaultdict
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill

from ..common.config import ND_QUALIFIERS
from .report_input import well_result_rows
from .result_parser import parse_excel_date
from ..common.qa import QACollector, QARecord, SEV_ERROR, SEV_INFO, SEV_WARNING
from ..common.tabular import optional_finite_float
from ..common.units import UnitError, convert, normalize_unit

_FILL_EXCEED = PatternFill(fill_type="solid", fgColor="FF9999")
_FILL_HEADER = PatternFill(fill_type="solid", fgColor="D9E1F2")
TABLE_UNIT = "ug/L"  # the "MCL (ug/L)" row; results are converted to it (#757)


@dataclass
class RegulatoryTableSpec:
    analyte_group: str
    analytes: list
    screening_levels: dict
    units: dict


@dataclass
class RegulatoryTableResult:
    workbook_path: Optional[Path]  # None: refused, nothing written
    group_count: int
    well_count: int
    exceedance_count: int
    qa: QACollector


def build_regulatory_table_specs(
    result_rows: list,
    group_map: Optional[dict] = None,
    screening_levels: Optional[dict] = None,
) -> list:
    gm = group_map or {}
    sl = screening_levels or {}
    result_rows = well_result_rows(result_rows)
    by_group: dict[str, set] = defaultdict(set)
    for r in result_rows:
        analyte = r.get("AnalyteName", "")
        group = gm.get(analyte, "All Analytes")
        by_group[group].add(analyte)

    specs = []
    for group, analytes in sorted(by_group.items()):
        sorted_analytes = sorted(analytes)
        specs.append(RegulatoryTableSpec(
            analyte_group=group,
            analytes=sorted_analytes,
            screening_levels={a: sl[a] for a in sorted_analytes if a in sl},
            units={a: TABLE_UNIT for a in sorted_analytes},
        ))
    return specs


_ISO_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}(?::\d{2})?)(?:\.\d+)?)?")


def _event_date(text: str) -> Optional[date]:
    """Calendar date of a SampleDate, time of day dropped (owner, ADR-0149):
    strict ISO first, then the importers' parser (ArcGIS Pro writes
    ``6/15/2026 0:00:00``); None when blank or unparseable."""
    text = text.strip()
    m = _ISO_DAY.fullmatch(text)
    if m:
        try:
            if m[2]:
                datetime.strptime(m[2], "%H:%M:%S" if m[2].count(":") == 2 else "%H:%M")
            return datetime.strptime(m[1], "%Y-%m-%d").date()
        except ValueError:
            pass
    return parse_excel_date(text)


def _to_table_unit(r: dict, qa: QACollector) -> tuple:
    """(row with ResultValue in TABLE_UNIT, ok). A nondetect whose unit can't be
    converted passes unchanged: it prints as ND and its value is not shown.
    Text with no digits ("NA") needs no unit; text with digits ("<0.001")
    prints as-is, so it must already be in TABLE_UNIT."""
    text = r.get("ResultValue", "").strip()
    val = optional_finite_float(text)
    unit = r.get("ReportedUnits", "").strip()
    loc, analyte = r.get("LocationID", ""), r.get("AnalyteName", "")
    detect = r.get("ResultQualifier", "").strip().upper() not in ND_QUALIFIERS
    if detect and val is None and _non_finite(text):  # #774: would print unscreened
        qa.add(QARecord(SEV_ERROR, "reg_table_non_finite_result",
                        f"{loc} {analyte} ({r.get('SampleID', '')}, "
                        f"{r.get('SampleDate', '')}): detected ResultValue "
                        f"{text!r} is not a finite number",
                        location_id=loc, analyte_name=analyte,
                        recommended_action="Fix the result value in the input; "
                                           "no workbook was written."))
        return r, False
    if normalize_unit(unit) == TABLE_UNIT or (
            val is None and not any(c.isdigit() for c in text)):
        return r, True
    try:
        if val is None:
            raise UnitError(f"text value {text!r} cannot be converted")
        return {**r, "ResultValue": repr(convert(val, unit, TABLE_UNIT)),
                "ReportedUnits": TABLE_UNIT}, True
    except UnitError as exc:
        if not detect:
            return r, True
        qa.add(QARecord(SEV_ERROR, "reg_table_unconvertible_units",
                        f"{loc} {analyte} ({r.get('SampleID', '')}, "
                        f"{r.get('SampleDate', '')}): ReportedUnits {unit!r} "
                        f"cannot be shown in {TABLE_UNIT} ({exc})",
                        location_id=loc, analyte_name=analyte,
                        recommended_action="Fix ReportedUnits in the input; "
                                           "no workbook was written."))
        return r, False


def _non_finite(text: str) -> bool:
    try:
        return not math.isfinite(float(text))
    except (ValueError, OverflowError):
        return False


def _flag_stale(out_path: Path, qa: QACollector) -> None:
    """#773: an earlier workbook at --out survives a refused run (it is left
    alone, ADR-0149) and must not pass for this input's table."""
    try:
        stale = out_path.is_file()
    except OSError:  # e.g. a symlink loop
        stale = False
    if stale:
        qa.add(QARecord(SEV_ERROR, "reg_table_stale_output",
                        f"{out_path} is from an earlier run and does not "
                        f"reflect this input; it was left in place",
                        recommended_action="Do not use that file; fix the "
                                           "input and run again."))


def write_regulatory_workbook(
    result_rows: list,
    specs: list,
    out_path: Path,
    *,
    site_id: str = "",
    event_label: str = "",
    screening_levels: Optional[dict] = None,
    nd_text: str = "ND",
    exceed_marker: str = "**",
    qa: Optional[QACollector] = None,
) -> RegulatoryTableResult:
    if qa is None:
        qa = QACollector()
    sl = screening_levels or {}

    result_rows = well_result_rows(result_rows, qa)
    # ADR-0149 (#710): each well's own latest event (sample date) only; an
    # analyte not tested then stays blank rather than borrowing an older result.
    by_well: dict[str, list] = defaultdict(list)
    for r in result_rows:
        by_well[r.get("LocationID", "")].append(r)
    latest: dict[str, str] = {}
    checked: list = []  # (row, event label) pairs to check for conflicts
    result_rows, refused = [], False
    for loc, rows in by_well.items():
        raw = {r.get("SampleDate", "").strip() for r in rows}
        days = {_event_date(t) for t in raw}
        if len(raw) == 1:
            latest[loc] = raw.pop()
            result_rows += rows
            checked += [(r, latest[loc]) for r in rows]
        elif None in days:
            refused = True
            qa.add(QARecord(SEV_ERROR, "reg_table_unordered_dates",
                            f"{loc}: cannot tell the latest event from SampleDate "
                            f"values {sorted(raw)}", location_id=loc,
                            recommended_action="Fix the blank or unreadable sample "
                                               "dates; no workbook was written."))
            # Still report conflicts within each readable date (all in one run).
            checked += [(r, d.isoformat()) for r in rows
                        if (d := _event_date(r.get("SampleDate", ""))) is not None]
        else:
            last = max(days)
            latest[loc] = last.isoformat()
            kept = [r for r in rows if _event_date(r.get("SampleDate", "")) == last]
            result_rows += kept
            checked += [(r, latest[loc]) for r in kept]
    # #757 (owner, 2026-12-21: "Convert to ug/L"): only rows that reach the
    # table or the conflict check; a detect the registry can't convert refuses.
    conv = {}
    for r, _ in checked:
        if id(r) not in conv:
            conv[id(r)], ok = _to_table_unit(r, qa)
            refused |= not ok
    result_rows = [conv[id(r)] for r in result_rows]
    checked = [(conv[id(r)], label) for r, label in checked]
    # Index: {(loc, analyte): row}
    data: dict[tuple, dict] = {
        (r.get("LocationID", ""), r.get("AnalyteName", "")): r for r in result_rows}
    candidates: dict[tuple, dict] = defaultdict(dict)
    for r, label in checked:
        val = r.get("ResultValue", "").strip()
        num = optional_finite_float(val)
        reading = (val if num is None else num, r.get("ResultQualifier", "").strip().upper())
        key = (r.get("LocationID", ""), r.get("AnalyteName", ""), label)
        candidates[key].setdefault(reading, []).append(r.get("SampleID", ""))
    # ADR-0149: differing results (value or qualifier) for one well, analyte
    # and event refuse the whole table; identical duplicates are fine.
    conflicts = {k: v for k, v in candidates.items() if len(v) > 1}
    for (loc, analyte, label), readings in sorted(conflicts.items()):
        found = "; ".join(f"{', '.join(sorted(set(sids)))}: {val} {qual}".rstrip()
                          for (val, qual), sids in sorted(readings.items(), key=str))
        qa.add(QARecord(SEV_ERROR, "reg_table_conflicting_results",
                        f"{loc} {analyte} on {label} has conflicting "
                        f"results ({found})", location_id=loc, analyte_name=analyte,
                        recommended_action="Resolve the duplicate results in the "
                                           "input; no workbook was written."))
    if conflicts or refused:
        _flag_stale(Path(out_path), qa)
        return RegulatoryTableResult(workbook_path=None, group_count=len(specs),
                                     well_count=len(by_well), exceedance_count=0, qa=qa)

    all_wells = sorted({r.get("LocationID", "") for r in result_rows})
    if not all_wells:  # #758: an empty table is not a PASS
        qa.add(QARecord(SEV_WARNING, "reg_table_no_wells",
                        "No well result rows to tabulate; the workbook has no "
                        "data sheets.",
                        recommended_action="Check the results input is not empty "
                                           "or header-only."))
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    total_exceedances = 0

    for spec in specs:
        ws = wb.create_sheet(spec.analyte_group[:31])
        generated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        # Row 1: site header
        ws.cell(1, 1, f"Site: {site_id}")
        ws.cell(1, 3, f"Event: {event_label}")
        ws.cell(1, 5, f"Generated: {generated}")

        # Row 2: analyte headers (offset from col 2)
        ws.cell(2, 1, "Location")
        for col_idx, analyte in enumerate(spec.analytes, start=2):
            cell = ws.cell(2, col_idx, analyte)
            cell.font = Font(bold=True)
            cell.fill = _FILL_HEADER

        # Row 3: MCL values
        ws.cell(3, 1, "MCL (ug/L)")
        ws.cell(3, 1).font = Font(italic=True)
        for col_idx, analyte in enumerate(spec.analytes, start=2):
            mcl = spec.screening_levels.get(analyte)
            ws.cell(3, col_idx, str(mcl) if mcl is not None else "—")

        # Data rows
        for row_idx, well in enumerate(all_wells, start=4):
            ws.cell(row_idx, 1, well)
            ws.cell(row_idx, 1).font = Font(bold=True)
            for col_idx, analyte in enumerate(spec.analytes, start=2):
                r = data.get((well, analyte))
                cell = ws.cell(row_idx, col_idx)
                if r is None:
                    cell.value = "—"
                else:
                    qual = r.get("ResultQualifier", "").upper().strip()
                    val_str = r.get("ResultValue", "")
                    if qual in ND_QUALIFIERS:
                        cell.value = nd_text
                    elif (val := optional_finite_float(val_str)) is None:
                        cell.value = val_str
                    else:
                        mcl = sl.get(analyte)
                        if mcl is None:
                            mcl = spec.screening_levels.get(analyte)
                        if mcl is not None and val > mcl:
                            cell.value = f"{val}{exceed_marker}"
                            cell.fill = _FILL_EXCEED
                            total_exceedances += 1
                        else:
                            cell.value = val

    # Footnotes sheet
    fn_ws = wb.create_sheet("Footnotes")
    fn_ws.cell(1, 1, "Symbol").font = Font(bold=True)
    fn_ws.cell(1, 2, "Meaning").font = Font(bold=True)
    fn_ws.cell(2, 1, exceed_marker)
    fn_ws.cell(2, 2, "Concentration exceeds the MCL/RSL")
    fn_ws.cell(3, 1, nd_text)
    fn_ws.cell(3, 2, "Not detected at or above the method detection limit")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
    qa.add(QARecord(SEV_INFO, "reg_tables_built",
                    f"{len(specs)} groups, {len(all_wells)} wells, "
                    f"{total_exceedances} exceedances -> {out_path}"))

    return RegulatoryTableResult(
        workbook_path=out_path,
        group_count=len(specs),
        well_count=len(all_wells),
        exceedance_count=total_exceedances,
        qa=qa,
    )
