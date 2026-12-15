"""PNEZD point CSV + projection metadata for Civil 3D surface input (Tool 8.10).

Headless leg of ExportContoursForCivil3D: PNEZD CSV, projection note, and
(ADR-0088) point-only LandXML CgPoints export, sharing
``core.common.landxml.write_cgpoints`` with export_survey_cad.py (issue
#164). Existing TIN surfaces export through the ArcGIS Pro `.pyt` tool
(ADR-0089). CRS validation and the projection note are owned by cad_layer_map
(Tool 8.9) and reused here.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..common.landxml import CgPoint, write_cgpoints
from ..common.qa import QACollector, SEV_WARNING
from ..common.tabular import InputError, parse_finite_float, read_rows
from .cad_layer_map import validate_crs, write_projection_note  # noqa: F401  (re-export)


@dataclass
class PNEZDPoint:
    point_number: int
    northing: float
    easting: float
    elevation: float
    description: str


def load_gwe_points_csv(path: Path, *, qa: Optional[QACollector] = None) -> list:
    """Rows of a points CSV; a blank, non-numeric, nan or inf x/y is an InputError."""
    rows = read_rows(path, required=("x", "y"), qa=qa)
    for row in rows:
        for c in ("x", "y"):
            try:
                parse_finite_float(row[c])
            except InputError as exc:   # read_rows gives no line; name the point
                raise InputError(f"point {row.get('location_id', '?')!r}: {exc.reason}",
                                 path=path, column=c) from None
    return rows


def build_pnezd(points: list, *, crs: str, start_number: int = 1,
                 qa: QACollector) -> list:
    """Build sequential PNEZD points from elevation records.

    A record with missing/blank/unparseable z is skipped with a SEV_WARNING.
    """
    validate_crs(crs, qa=qa)

    result = []
    number = start_number
    for rec in points:
        try:
            elevation = parse_finite_float(rec.get("z"))
        except InputError:
            qa.add(SEV_WARNING, "missing_elevation",
                   f"Point {rec.get('location_id', '?')} has no usable elevation; skipped.")
            continue
        result.append(PNEZDPoint(
            point_number=number,
            northing=parse_finite_float(rec["y"], column="y"),
            easting=parse_finite_float(rec["x"], column="x"),
            elevation=elevation,
            description=rec.get("description") or rec.get("location_id", ""),
        ))
        number += 1
    return result


def write_pnezd_csv(points: list, out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["point_number", "northing", "easting", "elevation", "description"])
        for p in points:
            writer.writerow([p.point_number, p.northing, p.easting, p.elevation, p.description])
    return out_path


def write_pnezd_landxml(points: list, out_path: Path, *,
                        crs: str = None, linear_unit: str = None) -> Path:
    """Write PNEZD points as a LandXML 1.2 ``<CgPoints>`` file (points only).

    Existing TIN surfaces use the separate ArcGIS Pro `.pyt` export.
    *crs*/*linear_unit* thread through to the shared writer's ``<Units>`` +
    ``<CoordinateSystem>`` emission (PR #246 review).
    """
    return write_cgpoints(
        (CgPoint(str(p.point_number), p.northing, p.easting, p.elevation,
                 description=p.description)
         for p in points),
        out_path,
        crs=crs, linear_unit=linear_unit,
    )
