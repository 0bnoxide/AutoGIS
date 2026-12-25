import builtins

import pytest

from click.testing import CliRunner

from autogis.adapters.cli import autogis
from autogis.core.common.qa import QACollector, SEV_WARNING
from autogis.core.envmon.civil3d_points import (
    build_pnezd, load_gwe_points_csv, write_pnezd_csv, write_projection_note)


def _no_arcpy_monkeypatch(monkeypatch):
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "arcpy":
            raise ModuleNotFoundError("No module named 'arcpy'")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)


def _rec(loc, x=1000.0, y=2000.0, z=512.5, **kw):
    return {"location_id": loc, "x": x, "y": y, "z": z, **kw}


def test_build_pnezd_sequential_numbering():
    qa = QACollector()
    pts = build_pnezd(
        [_rec("MW-1"), _rec("MW-2"), _rec("MW-3")], crs="EPSG:2256",
        start_number=100, qa=qa)
    assert [p.point_number for p in pts] == [100, 101, 102]


def test_build_pnezd_maps_nez_from_records():
    qa = QACollector()
    pts = build_pnezd([_rec("MW-1", x=1000.0, y=2000.0, z=512.5)],
                       crs="EPSG:2256", qa=qa)
    assert pts[0].easting == 1000.0
    assert pts[0].northing == 2000.0
    assert pts[0].elevation == 512.5
    assert pts[0].description == "MW-1"


def test_write_pnezd_csv_header_and_order(tmp_path):
    qa = QACollector()
    pts = build_pnezd([_rec("MW-1"), _rec("MW-2")], crs="EPSG:2256", qa=qa)
    out = write_pnezd_csv(pts, tmp_path / "points_pnezd.csv")
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "point_number,northing,easting,elevation,description"
    assert len(lines) == 3
    assert lines[1].split(",")[0] == str(pts[0].point_number)


def test_missing_elevation_skipped_with_warning():
    qa = QACollector()
    pts = build_pnezd(
        [_rec("MW-1"), {"location_id": "MW-2", "x": 1.0, "y": 2.0, "z": ""}],
        crs="EPSG:2256", start_number=1, qa=qa)
    assert len(pts) == 1
    assert pts[0].point_number == 1
    assert any(r.severity == SEV_WARNING and r.category == "missing_elevation"
               for r in qa.records)


def test_load_gwe_points_csv(tmp_path):
    path = tmp_path / "points.csv"
    path.write_text("location_id,x,y,z\nMW-1,1000.0,2000.0,512.5\n", encoding="utf-8")
    records = load_gwe_points_csv(path)
    assert records == [{"location_id": "MW-1", "x": "1000.0", "y": "2000.0", "z": "512.5"}]


def test_export_civil3d_headless_writes_csv_and_note(tmp_path):
    points = tmp_path / "points.csv"
    points.write_text("location_id,x,y,z\nMW-1,1000.0,2000.0,512.5\n", encoding="utf-8")
    out_dir = tmp_path / "out"

    result = CliRunner().invoke(
        autogis,
        ["envmon", "export-civil3d",
         "--points", str(points), "--crs", "EPSG:2256", "--out-dir", str(out_dir)],
    )
    assert result.exit_code == 0, result.output
    assert (out_dir / "points_pnezd.csv").exists()
    assert "EPSG:2256" in (out_dir / "projection_note.txt").read_text(encoding="utf-8")


def test_export_civil3d_landxml_is_headless(monkeypatch, tmp_path):
    """--landxml (CgPoints) needs no arcpy; only contours/TIN would (issue #166)."""
    _no_arcpy_monkeypatch(monkeypatch)
    points = tmp_path / "points.csv"
    points.write_text("location_id,x,y,z\nMW-1,1000.0,2000.0,512.5\n", encoding="utf-8")
    out_dir = tmp_path / "out"

    result = CliRunner().invoke(
        autogis,
        ["envmon", "export-civil3d",
         "--points", str(points), "--crs", "EPSG:2256",
         "--out-dir", str(out_dir), "--landxml", "--units", "foot"],
    )
    assert result.exit_code == 0, result.output
    xml = (out_dir / "points_pnezd.xml").read_text(encoding="utf-8")
    assert "CgPoint" in xml
    # CRS + units travel INSIDE the LandXML (PR #246 review) — Civil 3D
    # ignores the sidecar projection note on import.
    assert 'epsgCode="2256"' in xml
    assert 'linearUnit="foot"' in xml


@pytest.mark.parametrize("crs,unit,expected", [
    ("epsg: 2256", "USSurveyFoot", "foot"),
    ("2232", "foot", "USSurveyFoot"),
    ("EPSG:26913", "foot", "meter"),
])
def test_export_civil3d_unit_conflict_preserves_package(tmp_path, crs, unit, expected):
    points = tmp_path / "points.csv"
    data = b"location_id,x,y,z\nA,500000,2000,512.5\n"
    points.write_bytes(data)
    out = tmp_path / "out"
    args = ["envmon", "export-civil3d", "--points", str(points), "--crs", crs,
            "--out-dir", str(out), "--landxml", "--units", unit]
    result = CliRunner().invoke(autogis, args)
    assert result.exit_code == 2, result.output
    assert "--units" in result.output
    assert "EPSG:" in result.output
    assert expected in result.output
    assert unit in result.output
    assert not out.exists()

    out.mkdir()
    files = ["points_pnezd.csv", "projection_note.txt", "points_pnezd.xml"]
    for name in files:
        (out / name).write_bytes(b"old")
    assert CliRunner().invoke(autogis, args).exit_code == 2
    assert all((out / name).read_bytes() == b"old" for name in files)
    assert points.read_bytes() == data


def test_export_civil3d_landxml_requires_units(monkeypatch, tmp_path):
    """--landxml without --units is a usage error, not a unit-less file."""
    _no_arcpy_monkeypatch(monkeypatch)
    points = tmp_path / "points.csv"
    points.write_text("location_id,x,y,z\nMW-1,1000.0,2000.0,512.5\n", encoding="utf-8")

    result = CliRunner().invoke(
        autogis,
        ["envmon", "export-civil3d",
         "--points", str(points), "--crs", "EPSG:2256",
         "--out-dir", str(tmp_path / "out"), "--landxml"],
    )
    assert result.exit_code != 0
    assert "--units" in result.output
    # usage errors must not leave a partial package (issue #238)
    assert not (tmp_path / "out").exists()


def test_export_civil3d_landxml_requires_epsg_crs(monkeypatch, tmp_path):
    """--landxml with a non-EPSG --crs is a usage error before any artifact
    is written — a name-only <CoordinateSystem> is not machine-readable
    (issue #238)."""
    _no_arcpy_monkeypatch(monkeypatch)
    points = tmp_path / "points.csv"
    points.write_text("location_id,x,y,z\nMW-1,1000.0,2000.0,512.5\n", encoding="utf-8")

    result = CliRunner().invoke(
        autogis,
        ["envmon", "export-civil3d",
         "--points", str(points), "--crs", "NAD83 State Plane",
         "--out-dir", str(tmp_path / "out"), "--landxml", "--units", "foot"],
    )
    assert result.exit_code != 0
    assert "EPSG" in result.output
    assert not (tmp_path / "out").exists()


def test_write_pnezd_landxml(tmp_path):
    qa = QACollector()
    pts = build_pnezd([_rec("MW-1")], crs="EPSG:2256", qa=qa)
    from autogis.core.envmon.civil3d_points import write_pnezd_landxml
    out = write_pnezd_landxml(pts, tmp_path / "points_pnezd.xml",
                              crs="EPSG:2256", linear_unit="foot")
    xml = out.read_text(encoding="utf-8")
    assert 'name="1"' in xml
    assert "2000.0 1000.0 512.5" in xml
    assert 'epsgCode="2256"' in xml


def test_write_projection_note_reexported(tmp_path):
    out = write_projection_note("EPSG:2256", tmp_path / "note.txt")
    assert "EPSG:2256" in out.read_text(encoding="utf-8")


def test_build_pnezd_rejects_nan_xy_and_skips_nan_z(tmp_path):
    """S3: nan/inf coordinates are an input error, a nan elevation is skipped."""
    from autogis.core.common.tabular import InputError
    path = tmp_path / "points.csv"
    path.write_text("location_id,x,y,z\nMW-1,1,2,nan\nMW-2,3,4,5\n", encoding="utf-8")
    qa = QACollector()
    pts = build_pnezd(load_gwe_points_csv(path), crs="EPSG:2256", qa=qa)
    assert [p.description for p in pts] == ["MW-2"]
    assert any(r.category == "missing_elevation" for r in qa.records)
    path.write_text("location_id,x,y,z\nMW-1,inf,2,5\n", encoding="utf-8")
    with pytest.raises(InputError, match="column 'x': point 'MW-1'"):
        build_pnezd(load_gwe_points_csv(path), crs="EPSG:2256", qa=QACollector())
    # An unsurveyed well (no x, y or z) is skipped like any row without z.
    path.write_text("location_id,x,y,z\nMW-PLANNED,,,\nMW-2,3,4,5\n", encoding="utf-8")
    assert len(build_pnezd(load_gwe_points_csv(path), crs="EPSG:2256", qa=QACollector())) == 1
    path.write_bytes(b"location_id,x,y,z\nMW-\xb5,1,2,5\n")   # cp1252, not UTF-8
    qa = QACollector()
    load_gwe_points_csv(path, qa=qa)
    assert any(r.category == "input_encoding" for r in qa.records)
    path.write_text("location_id,z\nMW-1,5\n", encoding="utf-8")
    with pytest.raises(InputError, match="missing required column"):
        load_gwe_points_csv(path)
