"""#780: a detect whose ResultValue is textual nan/inf was read as a nondetect
by build-exceedance-event and build-max-result-dataset, and the run passed."""
import csv

import pytest
from click.testing import CliRunner

from autogis.adapters.cli import main

_HEADER = ["SiteID", "LocationID", "SampleID", "SampleDate", "AnalyteName",
           "ResultValue", "ResultQualifier", "ReportedUnits"]


def _run(tmp_path, cmd, rows, *extra):
    results, sl, out = tmp_path / "r.csv", tmp_path / "sl.yaml", tmp_path / "o.csv"
    with results.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([_HEADER, *rows])
    sl.write_text("Benzene: 5\n")
    r = CliRunner().invoke(main, ["envmon", cmd, "--results", str(results),
                                  "--screening-levels", str(sl), "--out", str(out), *extra])
    with out.open(encoding="utf-8") as fh:
        return r, list(csv.DictReader(fh))


@pytest.mark.parametrize("cmd", ["build-exceedance-event", "build-max-result-dataset"])
@pytest.mark.parametrize("bad", ["inf", "nan", "-Infinity", "1e999"])
def test_non_finite_detect_fails_the_run(tmp_path, cmd, bad):
    rows = [["S", "MW-1", "a", "2026-01-05", "Benzene", bad, "", "ug/L"],
            ["S", "MW-2", "b", "2026-01-05", "Benzene", "2", "", "ug/L"]]
    r, recs = _run(tmp_path, cmd, rows)
    assert r.exit_code == 1, r.output
    assert "result_non_finite: MW-1 Benzene (a, 2026-01-05)" in r.output
    assert [d["location_id"] for d in recs] == ["MW-2"]


@pytest.mark.parametrize("cmd", ["build-exceedance-event", "build-max-result-dataset"])
def test_non_finite_nondetect_still_passes(tmp_path, cmd):
    rows = [["S", "MW-1", "a", "2026-01-05", "Benzene", "nan", "U", "ug/L"],
            ["S", "MW-1", "b", "2026-02-05", "Benzene", "2", "", "ug/L"]]
    r, _ = _run(tmp_path, cmd, rows)
    assert r.exit_code == 0, r.output
    assert "result_non_finite" not in r.output


def test_latest_rule_does_not_fall_back_past_a_non_finite_row(tmp_path):
    rows = [["S", "MW-1", "OLD", "2025-01-01", "Benzene", "1", "", "ug/L"],
            ["S", "MW-1", "NEW", "2026-06-01", "Benzene", "inf", "", "ug/L"]]
    r, recs = _run(tmp_path, "build-exceedance-event", rows,
                   "--rule", "latest_per_location")
    assert r.exit_code == 1 and "result_non_finite: MW-1 Benzene (NEW" in r.output
    assert recs == []
