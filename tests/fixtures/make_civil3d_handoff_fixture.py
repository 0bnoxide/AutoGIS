# tests/fixtures/make_civil3d_handoff_fixture.py
"""Generator for tests/fixtures/civil3d_handoff/ (issues #542 / #238).

Synthetic, arcpy-free Civil 3D handoff fixture. Coordinates are invented
round EPSG:2256 (NAD83 Montana State Plane, international feet) values, not
survey or client data. The generated LandXML comes from the real headless
paths: ``envmon export-civil3d --landxml`` for CgPoints, and the `.pyt` TIN
export's own arcpy-free tail (``toolbox_core.surface_from_triangle_json`` ->
``landxml.write_landxml_surface``) for the TIN. DWG/DXF need ArcPy
``ExportCAD`` and are NOT generated here — see
docs/qa/civil3d-handoff-checklist.md.

The writers stamp the current time into LandXML and the projection note, so
generation freezes the clock at FROZEN_CLOCK to keep bytes and hashes stable.
The XML and note writers use platform line endings, so every comparison and
every sha256 in expected.json is over LF-normalized bytes (see lf_sha256).
tests/test_civil3d_handoff_fixture.py regenerates into a temp dir and
compares, so the fixture cannot drift. Run from the repo root:
    python tests/fixtures/make_civil3d_handoff_fixture.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest import mock

FIXTURE_DIR = Path(__file__).resolve().parent / "civil3d_handoff"
FROZEN_CLOCK = datetime(2026, 1, 1, 0, 0, 0)
CRS = "EPSG:2256"
UNIT = "foot"
SURFACE_NAME = "AutoGIS_Fixture_TIN"
X0, Y0, STEP = 1968500.0, 500000.0, 100.0

# 3x3 grid: point (i, j) at X0 + i*STEP, Y0 + j*STEP; centre raised 5 ft.
GRID = {(i, j): (X0 + i * STEP, Y0 + j * STEP,
                 3200.0 + 2.0 * i + 3.0 * j + (5.0 if (i, j) == (1, 1) else 0.0))
        for j in range(3) for i in range(3)}
# Five polylines: the three grid rows and the two outer columns.
LINES = [[GRID[(i, j)][:2] for i in range(3)] for j in range(3)] + \
        [[GRID[(i, j)][:2] for j in range(3)] for i in (0, 2)]

GENERATED = ("points.csv", "points.json", "lines.json", "cad_mapping.yaml",
             "points_pnezd.xml", "projection_note.txt", "tin_surface.xml",
             "mapping_report.csv")

CAD_MAPPING = """\
# Synthetic GIS -> CAD mapping for the #542 / #238 handoff fixture.
fixture_points:
  cad_layer: AUTOGIS-FIX-PT
  color: 1
  linetype: Continuous
fixture_lines:
  cad_layer: AUTOGIS-FIX-LN
  color: 3
  linetype: Continuous
"""


def _triangles():
    """Esri-JSON triangle polygons (closed rings) as TinTriangle would emit."""
    rows = []
    for j in range(2):
        for i in range(2):
            a, b, c, d = GRID[(i, j)], GRID[(i + 1, j)], GRID[(i + 1, j + 1)], GRID[(i, j + 1)]
            for tri in ((a, b, c), (a, c, d)):
                rows.append({"rings": [[list(v) for v in tri + (tri[0],)]]})
    return rows


def _write_featureset(path: Path, geometry_type: str, geometries: list) -> None:
    """Esri JSON FeatureSet for ArcGIS Pro JSON To Features (2D, attribute ``name``)."""
    prefix = "FP" if geometry_type == "esriGeometryPoint" else "FL"
    path.write_text(json.dumps({
        "geometryType": geometry_type,
        "spatialReference": {"wkid": 2256},
        "fields": [{"name": "name", "type": "esriFieldTypeString", "alias": "name",
                    "length": 16}],
        "features": [{"attributes": {"name": f"{prefix}-{n}"}, "geometry": g}
                     for n, g in enumerate(geometries, start=1)],
    }, indent=2) + "\n", encoding="utf-8", newline="\n")


def lf_sha256(path: Path) -> str:
    """sha256 of the file with CRLF normalized to LF (platform/git-neutral)."""
    import hashlib
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(*FROZEN_CLOCK.timetuple()[:6])


@contextmanager
def _frozen_clock():
    with mock.patch("autogis.core.common.landxml.datetime", _FrozenDatetime), \
         mock.patch("autogis.core.envmon.cad_layer_map.datetime", _FrozenDatetime):
        yield


def generate(out_dir: Path) -> list:
    """Write every fixture file except expected.json into *out_dir*."""
    from click.testing import CliRunner

    from autogis.adapters.cli import autogis
    from autogis.adapters.toolbox_core import surface_from_triangle_json
    from autogis.core.common.landxml import write_landxml_surface
    from autogis.core.envmon.cad_layer_map import (
        load_cad_mapping, resolve_cad_plan, write_mapping_report)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    points_csv = out_dir / "points.csv"
    with open(points_csv, "w", newline="", encoding="utf-8") as fh:
        fh.write("location_id,x,y,z,description\n")
        for n, (x, y, z) in enumerate(GRID.values(), start=1):
            fh.write(f"FX-{n:02d},{x},{y},{z},synthetic\n")
    _write_featureset(out_dir / "points.json", "esriGeometryPoint",
                      [{"x": x, "y": y} for x, y, _ in GRID.values()])
    _write_featureset(out_dir / "lines.json", "esriGeometryPolyline",
                      [{"paths": [[list(v) for v in line]]} for line in LINES])
    mapping_path = out_dir / "cad_mapping.yaml"
    mapping_path.write_text(CAD_MAPPING, encoding="utf-8", newline="\n")

    with _frozen_clock(), tempfile.TemporaryDirectory() as tmp, \
            mock.patch.dict(os.environ, {"AUTOGIS_RUN_HISTORY": "off"}):
        result = CliRunner().invoke(autogis, [
            "envmon", "export-civil3d", "--points", str(points_csv),
            "--crs", CRS, "--out-dir", tmp, "--landxml", "--units", UNIT])
        if result.exit_code != 0:
            raise RuntimeError(f"export-civil3d failed:\n{result.output}")
        for name in ("points_pnezd.xml", "projection_note.txt"):
            shutil.copyfile(Path(tmp) / name, out_dir / name)

        write_landxml_surface(surface_from_triangle_json(_triangles(), SURFACE_NAME),
                              out_dir / "tin_surface.xml", crs=CRS, linear_unit=UNIT)

    plan = resolve_cad_plan(["fixture_points", "fixture_lines"],
                            load_cad_mapping(mapping_path), crs=CRS)
    if plan.qa.has_blocking():
        raise RuntimeError("fixture CAD mapping does not resolve cleanly")
    write_mapping_report(plan, out_dir / "mapping_report.csv")
    return list(GENERATED)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    for name in generate(FIXTURE_DIR):
        print(FIXTURE_DIR / name)
