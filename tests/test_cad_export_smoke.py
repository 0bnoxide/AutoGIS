"""Arcpy-free checks for the opt-in native CAD export smoke harness (#272).

The harness itself needs ArcGIS Pro; these cover its stdlib DXF readback and
that it refuses to report a pass when arcpy is missing.
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "docs" / "qa" / "cad_export_smoke.py"
_spec = importlib.util.spec_from_file_location("cad_export_smoke", SCRIPT)
smoke = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(smoke)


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
                          capture_output=True, text=True, cwd=tmp_path)
    assert proc.returncode == 2
    assert "NATIVE CHECK NOT RUN" in proc.stdout
    assert "not a pass" in proc.stdout
    assert list(tmp_path.iterdir()) == []
