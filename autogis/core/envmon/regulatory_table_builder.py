"""regulatory_table_builder.py — regulatory submission pivot table (openpyxl)."""
from __future__ import annotations

from collections import defaultdict
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.styles import Font, PatternFill

from ..common.config import ND_QUALIFIERS
from .report_input import SCREEN_UNIT, require_unambiguous_sites, row_in_unit, well_result_rows
from .result_parser import parse_excel_date
from ..common.qa import QACollector, QARecord, SEV_ERROR, SEV_INFO, SEV_WARNING
from ..common.tabular import InputError, optional_finite_float, parse_finite_float
from ..common.units import UnitError

_FILL_EXCEED = PatternFill(fill_type="solid", fgColor="FF9999")
_FILL_HEADER = PatternFill(fill_type="solid", fgColor="D9E1F2")
TABLE_UNIT = SCREEN_UNIT  # the "MCL (ug/L)" row; results are converted to it (#757)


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


def _decimal_field(row: dict, field: str) -> Optional[Decimal]:
    """Use the CSV number rule, retaining exact flags and sample depths."""
    value = row.get(field)
    text = "" if value is None else str(value).strip()
    if not text:
        return None
    parse_finite_float(value, column=field)
    try:
        with localcontext() as ctx:
            ctx.prec = len(text)
            number = Decimal(text)
            if not number:
                return Decimal(0)
            if number.adjusted() < ctx.Emin:
                raise InvalidOperation
            return number.normalize()
    except InvalidOperation:
        raise InputError("number cannot be represented", column=field) from None


def _detection_flag(row: dict, field: str) -> bool:
    value = _decimal_field(row, field)
    if value not in (None, 0, 1):
        raise InputError("expected 0 or 1", column=field)
    return value == 1


def _table_reading(r: dict, qa: QACollector) -> Optional[tuple]:
    """Validate detects before and after conversion. Nondetects print as ND."""
    loc, analyte = r.get("LocationID", ""), r.get("AnalyteName", "")
    qual = (r.get("ResultQualifier") or "").strip().upper()
    # The canonical EDD export can flag a nondetect with no qualifier.
    try:
        nd = _detection_flag(r, "IsNonDetect") or qual in ND_QUALIFIERS
        detected = _detection_flag(r, "IsDetected")
    except InputError as exc:
        qa.add(SEV_ERROR, "reg_table_invalid_detection_flag",
               f"{loc} {analyte} ({r.get('SampleID', '')}, {r.get('SampleDate', '')}): {exc}",
               location_id=loc, analyte_name=analyte,
               recommended_action="Fix the detection flags; no workbook was written.")
        return None
    if nd and detected:
        qa.add(SEV_ERROR, "nondetect_detected_conflict",
               f"{loc} {analyte} ({r.get('SampleID', '')}, {r.get('SampleDate', '')}): "
               "result marked both detected and nondetect",
               location_id=loc, analyte_name=analyte,
               recommended_action="Fix the detection flags or qualifier; no workbook was written.")
        return None
    try:
        if not nd:
            parse_finite_float(r.get("ResultValue"))
        converted = row_in_unit(r, TABLE_UNIT, nd_lenient=True,
                                nd_qualifiers=(qual,) if nd else ())
        value = str(converted.get("ResultValue", "")).strip()
        if not nd:
            number = parse_finite_float(value)  # conversion can overflow
        else:
            number = optional_finite_float(value)
        return (value if number is None else number, qual, nd)
    except InputError:
        qa.add(QARecord(SEV_ERROR, "reg_table_non_finite_result",
                        f"{loc} {analyte} ({r.get('SampleID', '')}, "
                        f"{r.get('SampleDate', '')}): detected ResultValue "
                        f"{r.get('ResultValue', '')!r} must be a finite number in {TABLE_UNIT}",
                        location_id=loc, analyte_name=analyte,
                        recommended_action="Fix the result value or qualifier in the input; "
                                           "no workbook was written."))
        return None
    except UnitError as exc:
        qa.add(QARecord(SEV_ERROR, "reg_table_unconvertible_units",
                        f"{loc} {analyte} ({r.get('SampleID', '')}, "
                        f"{r.get('SampleDate', '')}): {exc}",
                        location_id=loc, analyte_name=analyte,
                        recommended_action="Fix ReportedUnits in the input; "
                                           "no workbook was written."))
        return None


def _flag_stale(out_path: Path, qa: QACollector) -> None:
    """#773: an earlier workbook at --out survives a refused run (it is left
    alone, ADR-0149) and must not pass for this input's table."""
    try:
        stale = out_path.is_file()
    except OSError:  # e.g. a symlink loop
        stale = False
    if stale:
        qa.add(QARecord(SEV_ERROR, "reg_table_stale_output",
                        f"A file already at {out_path} was not written by this "
                        f"run and does not reflect this input; it was left in place",
                        recommended_action="Do not use that file; fix the "
                                           "input and run again."))


_DIMENSIONS = ("Fraction", "Top (ft)", "Bottom (ft)")


def _sample_dimensions(row: dict) -> tuple:
    """Use numeric depth identity (2 = 2.0), keeping missing endpoints distinct."""
    fraction = (row.get("ResultFraction") or "").strip()
    if fraction.upper() in ("TOTAL", "DISSOLVED"):
        fraction = fraction.upper()
    if len(fraction) > 32767 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", fraction):
        raise InputError("cannot be represented in an Excel cell", column="ResultFraction")
    depths = []
    for field in ("DepthTop_ft", "DepthBottom_ft"):
        depth = _decimal_field(row, field)
        if depth is not None and len(str(depth)) > 32767:
            raise InputError("depth cannot be represented in an Excel cell", column=field)
        depths.append(depth)
    return (fraction, *depths)


def _sheet_layout(data: dict, wells: list, analytes: list) -> tuple:
    """Keep one row for an untested well and only expand this group's samples."""
    by_well = defaultdict(set)
    wanted = set(analytes)
    for well, sample, analyte in data:
        if analyte in wanted:
            by_well[well].add(sample)
    samples = {s for group in by_well.values() for s in group}
    columns = [i for i in range(len(_DIMENSIONS))
               if len(samples) > 1 and any(s[i] not in (None, "") for s in samples)]

    def order(sample):
        return tuple((v is not None, v) for v in sample)

    rows = [(well, sample) for well in wells
            for sample in sorted(by_well[well] or {("", None, None)}, key=order)]
    return rows, columns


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
    checked: list = []  # (row, event label) pairs to check for conflicts
    refused = False
    # Two sites can reuse a well name. They are not fractions of one well.
    try:
        require_unambiguous_sites(result_rows)
    except ValueError as exc:
        qa.add(SEV_ERROR, "reg_table_ambiguous_site", str(exc))
        refused = True
    for loc, rows in by_well.items():
        raw = {r.get("SampleDate", "").strip() for r in rows}
        days = {_event_date(t) for t in raw}
        if len(raw) == 1:
            label = raw.pop()
            checked += [(r, label) for r in rows]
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
            checked += [(r, last.isoformat()) for r in rows
                        if _event_date(r.get("SampleDate", "")) == last]

    candidates: dict[tuple, dict] = defaultdict(dict)
    for r, label in checked:
        reading = _table_reading(r, qa)
        if reading is None:
            refused = True
            continue
        loc, analyte = r.get("LocationID", ""), r.get("AnalyteName", "")
        try:
            sample = _sample_dimensions(r)
        except InputError as exc:
            refused = True
            qa.add(SEV_ERROR, "reg_table_invalid_dimensions",
                   f"{loc} {analyte} ({r.get('SampleID', '')}, {label}): {exc}",
                   location_id=loc, analyte_name=analyte,
                   recommended_action="Fix the fraction or depth; no workbook was written.")
            continue
        candidates[loc, analyte, label, sample].setdefault(reading, []).append(r.get("SampleID", ""))

    # ADR-0149: refuse conflicting readings within a fraction and depth, even
    # across SampleIDs. Only identical readings may share a cell.
    conflicts = {k: v for k, v in candidates.items() if len(v) > 1}
    for loc, analyte, label, sample in sorted(conflicts, key=str):
        readings = conflicts[loc, analyte, label, sample]
        detail = "".join(f" {name}={v}" for name, v in zip(_DIMENSIONS, sample)
                         if v not in (None, ""))
        found = "; ".join(
            f"{', '.join(sorted(set(sids)))}: {val} {qual}".rstrip()
            + (" (ND)" if nd and qual not in ND_QUALIFIERS else "")
            for (val, qual, nd), sids in sorted(readings.items(), key=str))
        qa.add(QARecord(SEV_ERROR, "reg_table_conflicting_results",
                        f"{loc} {analyte} on {label}{detail} has conflicting "
                        f"results ({found})", location_id=loc, analyte_name=analyte,
                        recommended_action="Resolve the duplicate results in the "
                                           "input; no workbook was written."))
    if conflicts or refused:
        _flag_stale(Path(out_path), qa)
        return RegulatoryTableResult(workbook_path=None, group_count=len(specs),
                                     well_count=len(by_well), exceedance_count=0, qa=qa)

    # One event per well, one distinct reading per cell after validation.
    data = {}
    for (loc, analyte, _, sample), readings in candidates.items():
        [reading] = readings
        data[loc, sample, analyte] = reading
    all_wells = sorted(by_well)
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

        rows, columns = _sheet_layout(data, all_wells, spec.analytes)
        first_analyte = 2 + len(columns)
        ws.cell(2, 1, "Location")
        for col, index in enumerate(columns, start=2):
            header = ws.cell(2, col, _DIMENSIONS[index])
            ws.column_dimensions[header.column_letter].width = 16
        for col_idx, analyte in enumerate(spec.analytes, start=first_analyte):
            cell = ws.cell(2, col_idx, analyte)
            cell.font = Font(bold=True)
            cell.fill = _FILL_HEADER

        # Row 3: MCL values
        ws.cell(3, 1, "MCL (ug/L)")
        ws.cell(3, 1).font = Font(italic=True)
        for col_idx, analyte in enumerate(spec.analytes, start=first_analyte):
            mcl = spec.screening_levels.get(analyte)
            ws.cell(3, col_idx, str(mcl) if mcl is not None else "—")

        # Data rows
        for row_idx, (well, sample) in enumerate(rows, start=4):
            ws.cell(row_idx, 1, well).font = Font(bold=True)
            for col, index in enumerate(columns, start=2):
                value = sample[index]
                # Excel numbers retain only 15 significant digits.
                if isinstance(value, Decimal):
                    numeric = float(value)
                    value = numeric if Decimal(f"{numeric:.15g}") == value else str(value)
                field = ws.cell(row_idx, col, value)
                if isinstance(value, str):
                    field.data_type = "s"  # a lab fraction is never an Excel formula
                    column = ws.column_dimensions[field.column_letter]
                    column.width = max(column.width, min(48, len(value) + 2))
            for col_idx, analyte in enumerate(spec.analytes, start=first_analyte):
                reading = data.get((well, sample, analyte))
                cell = ws.cell(row_idx, col_idx)
                if reading is None:
                    cell.value = "—"
                    continue
                val, _, nd = reading
                if nd:
                    cell.value = nd_text
                    continue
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
