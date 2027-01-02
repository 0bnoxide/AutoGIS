"""max_result_dataset.py — cross-event max-detected aggregation."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

from ..common.config import ND_QUALIFIERS
from ..common.qa import QACollector, QARecord, SEV_INFO
from ..common.tabular import optional_finite_float
from .report_input import (SCREEN_UNIT, drop_non_finite_detects, event_date_text,
                           maximum_detections, require_sample_days, require_unambiguous_sites,
                           rows_in_unit,
                           sample_day, select_latest_result, validate_iso_date, well_result_rows)


@dataclass
class MaxResultRecord:
    location_id: str
    analyte_name: str
    max_result_value: Optional[float]
    max_result_qualifier: str
    reported_units: str
    max_sample_date: str
    max_sample_id: str
    detection_count: int
    total_sample_count: int
    screening_level: Optional[float]
    exceedance_ratio: Optional[float]
    has_exceedance: bool
    first_detection_date: str
    last_detection_date: str


def build_max_result_dataset(
    result_rows: list,
    *,
    screening_levels: Optional[dict] = None,
    analytes: Optional[list] = None,
    wells: Optional[list] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    include_nd: bool = False,
    nd_qualifiers: frozenset = ND_QUALIFIERS,
    qa: Optional[QACollector] = None,
) -> list:
    if qa is None:
        qa = QACollector()
    sl = screening_levels or {}
    validate_iso_date(date_from, "date_from")
    validate_iso_date(date_to, "date_to")

    # Filters
    rows = well_result_rows(result_rows, qa)
    if analytes:
        rows = [r for r in rows if r.get("AnalyteName") in analytes]
    if wells:
        rows = [r for r in rows if r.get("LocationID") in wells]
    def day(r):
        return sample_day(r.get("SampleDate"))

    if date_from or date_to:
        require_sample_days(rows)
    if date_from:
        rows = [r for r in rows if day(r) >= date.fromisoformat(date_from)]
    if date_to:
        rows = [r for r in rows if day(r) <= date.fromisoformat(date_to)]

    require_unambiguous_sites(rows)

    # #771: results in SCREEN_UNIT, the unit screening_levels must be in;
    # after the filters, so a row outside the report can't fail it.
    rows = rows_in_unit(rows, SCREEN_UNIT, qa, preserve_precision=True, nd_lenient=True,
                        also=("ReportingLimit", "DetectionLimit"), nd_qualifiers=nd_qualifiers)
    rows = drop_non_finite_detects(rows, qa, nd_qualifiers)

    # Group
    groups: dict[tuple, list] = {}
    for r in rows:
        key = (r.get("LocationID", ""), r.get("AnalyteName", ""))
        groups.setdefault(key, []).append(r)

    records = []
    for (loc, analyte), grp in sorted(groups.items()):
        total = len(grp)
        detected = [r for r in grp
                    if r.get("ResultQualifier", "").upper().strip() not in nd_qualifiers
                    and optional_finite_float(r.get("ResultValue", "")) is not None]

        if not detected and not include_nd:
            continue
        # Dates order the detections, or pick the latest row of an all-ND group.
        require_sample_days(detected or grp)

        first_det = last_det = ""
        val = None
        if detected:
            by_day = {}
            for row in detected:
                by_day.setdefault(day(row), []).append(row)
            first_det = event_date_text(by_day[min(by_day)])
            last_det = event_date_text(by_day[max(by_day)])
            val, grp = maximum_detections(detected)
        best = select_latest_result(grp, nd_qualifiers)
        qual = best.get("ResultQualifier", "" if detected else "ND")

        screening = sl.get(analyte)
        ratio = (val / screening) if (val is not None and screening) else None
        has_exceedance = ratio is not None and ratio >= 1.0

        records.append(MaxResultRecord(
            location_id=loc, analyte_name=analyte,
            max_result_value=val, max_result_qualifier=qual,
            reported_units=best.get("ReportedUnits", ""),
            max_sample_date=best.get("SampleDate", ""), max_sample_id=best.get("SampleID", ""),
            detection_count=len(detected), total_sample_count=total,
            screening_level=screening,
            exceedance_ratio=round(ratio, 4) if ratio is not None else None,
            has_exceedance=has_exceedance,
            first_detection_date=first_det, last_detection_date=last_det,
        ))

    qa.add(QARecord(SEV_INFO, "max_result_built",
                    f"{len(records)} location-analyte max records built"))
    return records


def write_max_result_csv(records: list, path: Path) -> None:
    import dataclasses
    if not records:
        Path(path).write_text("")
        return
    fields = [f.name for f in dataclasses.fields(records[0])]
    with Path(path).open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in records:
            w.writerow(dataclasses.asdict(r))
