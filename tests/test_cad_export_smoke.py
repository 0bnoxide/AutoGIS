"""Arcpy-free checks for the opt-in native CAD export smoke harness (#272).

These exercise DXF readback and the real worker lifecycle without ArcGIS Pro.
"""
import atexit
import importlib.util
import multiprocessing
import subprocess
import sys
import time
from pathlib import Path

import pytest

from docs.qa import cad_export_smoke as smoke

SCRIPT = Path(smoke.__file__)


def _dxf(tmp_path, body):
    path = tmp_path / "t.dxf"
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    return path


# A block definition POINT must not count; model-space POINT/LINE do.
DXF = [
    "0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1032", "0", "ENDSEC",
    "0", "SECTION", "2", "BLOCKS",
    "0", "BLOCK", "8", "0", "2", "B1", "10", "0.0", "20", "0.0", "30", "0.0",
    "0", "POINT", "8", "0", "10", "9.0", "20", "9.0", "30", "0.0",
    "0", "ENDBLK", "0", "ENDSEC",
    "0", "SECTION", "2", "ENTITIES",
    "0", "POINT", "5", "2A", "8", "AUTOGIS-SMOKE-PT",
    " 10", "2500000.125", " 20", "700000.25", " 30", "0.0",
    "0", "LINE", "8", "OTHER", "10", "1.0", "20", "2.0", "30", "0.0",
    "11", "3.0", "21", "4.0", "31", "0.0",
    "0", "ENDSEC",
    "0", "EOF",
]


def test_reads_model_space_entities_only(tmp_path):
    entities = smoke.read_dxf_entities(_dxf(tmp_path, DXF))
    assert [e["type"] for e in entities] == ["POINT", "LINE"]
    assert entities[0] == {"type": "POINT", "layer": "AUTOGIS-SMOKE-PT",
                           "x": 2500000.125, "y": 700000.25, "z": 0.0}
    assert (entities[1]["x"], entities[1]["y"]) == (1.0, 2.0)


def test_rejects_binary_dxf(tmp_path):
    path = tmp_path / "b.dxf"
    path.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00rest")
    with pytest.raises(ValueError, match="binary DXF"):
        smoke.read_dxf_entities(path)


def test_rejects_truncated_entities_section(tmp_path):
    truncated = DXF[:DXF.index("ENTITIES") + 1] + ["0", "POINT", "8", "L"]
    with pytest.raises(ValueError, match="not closed"):
        smoke.read_dxf_entities(_dxf(tmp_path, truncated))


def test_unmatched_points_needs_one_actual_per_expected():
    expected = [(1.0, 1.0), (1.0, 1.0)]
    assert smoke.unmatched_points(expected, [(1.0004, 0.9996)]) == [(1.0, 1.0)]
    assert smoke.unmatched_points(expected, [(1.0, 1.0), (1.0, 1.0)]) == []
    assert smoke.unmatched_points([(1.0, 1.0)], [(1.002, 1.0)]) == [(1.0, 1.0)]


@pytest.mark.skipif(importlib.util.find_spec("arcpy") is not None,
                    reason="arcpy present; the not-run path is unreachable")
def test_without_arcpy_reports_not_run(tmp_path):
    proc = subprocess.run([sys.executable, "-I", str(SCRIPT)],
                          capture_output=True, text=True, cwd=tmp_path, timeout=15)
    assert proc.returncode == 2
    assert "NATIVE CHECK NOT RUN" in proc.stdout
    assert "not a pass" in proc.stdout
    assert list(tmp_path.iterdir()) == []


class _BrokenOutput:
    def flush(self):
        raise BrokenPipeError("injected flush failure")


def _probe(args, isolate):
    root, result = args
    if result == "early":
        raise SystemExit(0)
    if result == "stuck":
        time.sleep(60)
    if result not in (2, "normal"):
        isolate()
    atexit.register((root / "cleanup").write_text, "done")
    if result == "flush":
        atexit.register(setattr, sys, "stdout", _BrokenOutput())
        return 0
    if result == "hook":
        atexit.register(int, "injected exit hook failure")
        return 0
    if result == "error":
        raise RuntimeError("injected failure")
    return 0 if result == "normal" else result


@pytest.mark.parametrize(("result", "code"), [
    (0, 0), (1, 1), (2, 2), ("normal", 0), ("error", 1), ("early", 1), (7, 1),
    ("flush", 1), ("hook", 1),
])
def test_worker_requires_verdict_and_runs_cleanup(tmp_path, result, code, capsys):
    assert smoke._supervise(_probe, (tmp_path, result), timeout=15) == code
    assert "communication failed" not in capsys.readouterr().err
    if result != "early":
        assert (tmp_path / "cleanup").read_text() == "done"


def test_stalled_worker_never_passes(tmp_path):
    before = set(multiprocessing.active_children())
    assert smoke._supervise(_probe, (tmp_path, "stuck"), timeout=0.5) == 1
    assert set(multiprocessing.active_children()) <= before


def test_bad_run_count_never_starts_worker(tmp_path):
    result = subprocess.run([sys.executable, "-I", str(SCRIPT), "--runs", "0"],
                            capture_output=True, text=True, cwd=tmp_path, timeout=15)
    assert result.returncode == 2
    assert "--runs must be at least 1" in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_drawing_inventory_pins_layer_style_and_every_vertex():
    features = smoke._drawing_features()
    expected = smoke._expected_rows(features)
    assert {kind: sum(rows.values()) for kind, rows in expected.items()} == {
        "Point": 9, "Polyline": 5, "Polygon": 1,
    }
    line = features["Polyline"][0]
    key = smoke._drawing_key("AUTOGIS-FIX-LN", 3, "Continuous", line)
    assert expected["Polyline"][key] == 1
    for style in [("wrong", 3, "Continuous"), ("AUTOGIS-FIX-LN", 1, "Continuous"),
                  ("AUTOGIS-FIX-LN", 3, "Dashed")]:
        assert smoke._drawing_key(*style, line) not in expected["Polyline"]
    line["paths"][0][1][0] += 1
    assert smoke._drawing_key("AUTOGIS-FIX-LN", 3, "Continuous", line) not in expected["Polyline"]


def test_cad_polygon_is_also_visible_as_a_closed_polyline():
    features = smoke._drawing_features()
    expected = smoke._expected_rows(features)
    ring = features["Polygon"][0]["rings"][0]
    path = {"paths": [[[x, y, 0] for x, y in ring]]}
    key = smoke._drawing_key("AUTOGIS-FIX-PG", 5, "Continuous", path)
    assert expected["Polygon"][key] == 1
    lines = expected["Polyline"].copy()
    assert smoke._matches_rows("Polyline", lines, expected)
    lines[key] += 1
    assert smoke._matches_rows("Polyline", lines, expected)
    lines[key] += 1
    assert not smoke._matches_rows("Polyline", lines, expected)
    assert not smoke._matches_rows("Polygon", lines, expected)


def test_drawings_flag_is_opt_in(monkeypatch):
    seen = []
    monkeypatch.setattr(smoke, "_supervise", lambda check, args, timeout: seen.append(args.drawings))
    smoke.main([])
    smoke.main(["--drawings"])
    assert seen == [False, True]
