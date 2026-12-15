"""Owner policy for two CSV input cases (2026-12-15):

- A coords CSV that repeats a location_id with different x/y is an error; the
  same x/y repeated is kept once with a WARNING (#686, the ADR-0084 rule).
- A records CSV whose header names none of the record's columns is rejected
  (#547 ledger probe-f28e10219c25); one known column is enough to read it.
"""
import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis
from autogis.core.common.qa import QACollector
from autogis.core.envmon.export_geojson import (DuplicateLocationError,
                                                load_well_coords)

RESULTS = ("SiteID,SampleID,LocationID,AnalyteCanonicalName,ResultValue,"
           "SampleDate,ExceedsScreeningLevel\n"
           "S1,S-1,MW-1,Benzene,5,2024-01-01,1\n")


def _write(tmp_path, name, body):
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return p


def test_load_well_coords_duplicate_policy(tmp_path):
    differ = _write(tmp_path, "d.csv", "location_id,x,y\nMW-1,1,2\nMW-1,9,9\n")
    with pytest.raises(DuplicateLocationError, match="different coordinates"):
        load_well_coords(differ)
    same = _write(tmp_path, "s.csv", "location_id,x,y\nMW-1,1,2\nMW-1,1.0,2\n")
    qa = QACollector()
    assert load_well_coords(same, qa=qa) == {"MW-1": (1.0, 2.0)}
    assert [r.category for r in qa.records] == ["duplicate_location_id"]
    assert load_well_coords(same) == {"MW-1": (1.0, 2.0)}  # qa is optional


@pytest.mark.parametrize("command", ["export-geojson", "draft-plume-boundary"])
def test_duplicate_location_with_different_xy_is_a_clean_error(tmp_path, command):
    results = _write(tmp_path, "r.csv", RESULTS)
    coords = _write(tmp_path, "c.csv", "location_id,x,y\nMW-1,1,2\nMW-1,9,9\n")
    out = tmp_path / "o.geojson"
    argv = (["--results-csv", results, "--coords-csv", coords, "--output", out]
            if command == "export-geojson"
            else ["--results", results, "--coords", coords, "--out", out])
    result = CliRunner().invoke(autogis, ["envmon", command, *map(str, argv)])
    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "'MW-1' appears more than once with different coordinates" in result.output
    assert not out.exists()


def test_export_geojson_same_xy_duplicate_warns_and_writes(tmp_path):
    results = _write(tmp_path, "r.csv", RESULTS)
    coords = _write(tmp_path, "c.csv", "location_id,x,y\nMW-1,1,2\nMW-1,1,2\n")
    out = tmp_path / "o.geojson"
    result = CliRunner().invoke(autogis, [
        "envmon", "export-geojson", "--results-csv", str(results),
        "--coords-csv", str(coords), "--output", str(out)])
    assert result.exit_code == 0, result.output
    assert "[WARNING] duplicate_location_id" in result.output
    assert out.exists()


def test_records_csv_with_no_known_column_is_a_clean_error(tmp_path):
    bad = _write(tmp_path, "bad.csv", "foo,bar\n1,2\n")
    out = tmp_path / "o.xlsx"
    result = CliRunner().invoke(autogis, [
        "envmon", "export-report-format-summary-tables",
        "--results-csv", str(bad), "--output", str(out)])
    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "header has none of the AnalyticalResultRecord columns" in result.output
    assert "Status: PASS" not in result.output
    assert not out.exists()
