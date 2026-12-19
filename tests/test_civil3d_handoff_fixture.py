"""Drift guard for the synthetic Civil 3D handoff fixture (#542 / #238).

Regenerates tests/fixtures/civil3d_handoff/ through the real arcpy-free
paths and checks it against the committed files and expected.json, which
docs/qa/civil3d-handoff-checklist.md quotes as the native-QA expectations.
"""
import csv
import importlib.util
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from autogis.core.common.landxml import parse_landxml_surface, read_source_metadata
from autogis.core.envmon.cad_layer_map import load_cad_mapping, resolve_cad_plan

_GEN_PATH = Path(__file__).parent / "fixtures" / "make_civil3d_handoff_fixture.py"
_spec = importlib.util.spec_from_file_location("make_civil3d_handoff_fixture", _GEN_PATH)
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

FIX = gen.FIXTURE_DIR
EXPECTED = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))


def _lf(path):
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


@pytest.mark.parametrize("name", gen.GENERATED)
def test_regenerated_fixture_matches_committed(tmp_path, name):
    gen.generate(tmp_path)
    assert _lf(tmp_path / name) == _lf(FIX / name), f"{name} drifted; rerun the generator"


@pytest.mark.parametrize("name", gen.GENERATED)
def test_committed_hashes_match_expected(name):
    assert gen.lf_sha256(FIX / name) == EXPECTED["sha256_lf_normalized"][name]


def test_cgpoints_landxml():
    exp, crs = EXPECTED["cgpoints"], EXPECTED["crs"]
    meta = read_source_metadata(FIX / exp["file"])
    assert meta.crs == (crs["name"],)
    assert (meta.linear_unit, meta.elevation_unit) == (crs["linear_unit"], crs["elevation_unit"])
    assert meta.surface_names == ()
    points = ET.parse(FIX / exp["file"]).getroot().findall(".//{*}CgPoints/{*}CgPoint")
    assert len(points) == exp["count"]
    assert [p.get("name") for p in points] == exp["point_numbers"]
    for el, key in ((points[0], "first"), (points[-1], "last")):
        n, e, z = (float(v) for v in el.text.split())
        assert (n, e, z) == (exp[key]["northing"], exp[key]["easting"], exp[key]["elevation"])


def test_tin_landxml():
    exp, crs = EXPECTED["tin"], EXPECTED["crs"]
    meta = read_source_metadata(FIX / exp["file"])
    assert meta.crs == (crs["name"],)
    assert (meta.linear_unit, meta.elevation_unit) == (crs["linear_unit"], crs["elevation_unit"])
    assert meta.surface_names == (exp["surface_name"],)
    definitions = ET.parse(FIX / exp["file"]).getroot().findall(".//{*}Surface/{*}Definition")
    assert [d.get("surfType") for d in definitions] == [exp["surf_type"]]
    surface = parse_landxml_surface(FIX / exp["file"])
    assert (len(surface.points), len(surface.faces)) == (exp["points"], exp["faces"])
    faces = [list(f) for f in surface.faces]
    assert faces == exp["face_triples"]
    assert len({frozenset(f) for f in faces}) == len(faces), "duplicate TIN face"
    # The TIN reuses the CgPoints locations: same 9 vertices, deduplicated.
    with open(FIX / "points.csv", newline="", encoding="utf-8") as fh:
        source = {(float(r["y"]), float(r["x"]), float(r["z"])) for r in csv.DictReader(fh)}
    assert set(surface.points.values()) == source


def _extent(nez):
    n, e, z = zip(*nez)
    return {"northing_min": min(n), "northing_max": max(n),
            "easting_min": min(e), "easting_max": max(e),
            "elevation_min": min(z), "elevation_max": max(z)}


def test_extent_matches_every_geometry_file():
    """The checklist quotes these extents (N1.5, N5.4); every file must agree."""
    # Every crs key is asserted somewhere; an unchecked key added later fails here.
    assert set(EXPECTED["crs"]) == {"epsg", "name", "linear_unit", "elevation_unit", "extent"}
    assert EXPECTED["crs"]["name"] == f"EPSG:{EXPECTED['crs']['epsg']}"
    exp = EXPECTED["crs"]["extent"]
    assert _extent(parse_landxml_surface(FIX / "tin_surface.xml").points.values()) == exp
    cg = ET.parse(FIX / "points_pnezd.xml").getroot().findall(".//{*}CgPoints/{*}CgPoint")
    assert _extent(tuple(float(v) for v in p.text.split()) for p in cg) == exp
    with open(FIX / "points.csv", newline="", encoding="utf-8") as fh:
        assert _extent((float(r["y"]), float(r["x"]), float(r["z"]))
                       for r in csv.DictReader(fh)) == exp
    # The CAD inputs are 2D; their N/E extent must be the same.
    xy = exp.copy()
    del xy["elevation_min"], xy["elevation_max"]
    for name, coords in (
            ("points.json", lambda g: [(g["y"], g["x"])]),
            ("lines.json", lambda g: [(y, x) for x, y in g["paths"][0]])):
        pts = [c for f in json.loads((FIX / name).read_text(encoding="utf-8"))["features"]
               for c in coords(f["geometry"])]
        n, e = zip(*pts)
        actual = {"northing_min": min(n), "northing_max": max(n),
                  "easting_min": min(e), "easting_max": max(e)}
        assert actual == xy, name


def test_cad_sources_and_mapping():
    exp = EXPECTED["cad"]
    layers = exp["layers"]
    for layer in layers.values():
        fs = json.loads((FIX / layer["source_file"]).read_text(encoding="utf-8"))
        # Esri JSON FeatureSet shape that JSON To Features reads (checklist N2.1).
        assert fs["geometryType"] == {"point": "esriGeometryPoint",
                                      "polyline": "esriGeometryPolyline"}[layer["geometry"]]
        assert fs["spatialReference"] == {"wkid": EXPECTED["crs"]["epsg"]}
        assert len(fs["features"]) == layer["entities"]
        assert all(set(f) == {"attributes", "geometry"} for f in fs["features"])
    assert sum(v["entities"] for v in layers.values()) == exp["total_entities"]

    mapping = load_cad_mapping(FIX / exp["mapping_file"])
    plan = resolve_cad_plan([v["gis_layer"] for v in layers.values()], mapping,
                            crs=EXPECTED["crs"]["name"])
    assert not plan.qa.has_blocking()
    got = {m.cad_layer: (m.gis_layer, m.color, m.linetype) for m in plan.mappings}
    assert got == {k: (v["gis_layer"], v["color"], v["linetype"]) for k, v in layers.items()}


@pytest.mark.parametrize("case,layers,crs", [
    ("unmapped_layer", ["fixture_points", "fixture_lines", "not_in_mapping"], "EPSG:2256"),
    ("blank_crs", ["fixture_points", "fixture_lines"], "  "),
])
def test_blocking_qa_cases(case, layers, crs):
    plan = resolve_cad_plan(layers, load_cad_mapping(FIX / "cad_mapping.yaml"), crs=crs)
    assert plan.qa.has_blocking()
    assert EXPECTED["blocking_qa"][case] in {r.category for r in plan.qa.records}
