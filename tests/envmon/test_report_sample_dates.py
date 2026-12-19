"""#756: report builders order and filter SampleDate as dates, not text.

ArcGIS Pro's CSV export of Env_AnalyticalResults writes M/D/YYYY (with a
time), where text order puts 10/1/2025 before 9/1/2025.
"""
import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis
from autogis.core.envmon.build_exceedance_event import build_exceedance_event
from autogis.core.envmon.compliance_summary import build_compliance_summary
from autogis.core.envmon.max_result_dataset import build_max_result_dataset
from autogis.core.envmon.report_input import sample_day

_HEADER = "SiteID,LocationID,SampleID,SampleDate,AnalyteName,ResultValue,ResultQualifier,ReportedUnits"


def _row(loc, sid, d, val, qual=""):
    return {"SiteID": "S", "LocationID": loc, "SampleID": sid, "SampleDate": d,
            "AnalyteName": "Benzene", "ResultValue": val, "ResultQualifier": qual,
            "ReportedUnits": "ug/L"}


# The issue's repro rows.
_ROWS = [_row("MW-1", "A1", "9/1/2025", "1", "U"), _row("MW-1", "A2", "10/1/2025", "1", "U"),
         _row("MW-2", "B1", "9/1/2025", "2"), _row("MW-2", "B2", "10/1/2025", "3")]


@pytest.mark.parametrize("text, expected", [
    ("2026-06-15", "2026-06-15"),
    ("6/15/2026 0:00:00", "2026-06-15"),   # Pro ExportTable, US locale
    ("3/1/2026 9:14:00", "2026-03-01"),
    ("2026-06-15T16:00", "2026-06-15"),
    ("", None), (None, None), ("2024-13-05", None), ("not a date", None),
])
def test_sample_day(text, expected):
    got = sample_day(text)
    assert (got.isoformat() if got else None) == expected


def test_max_result_orders_slash_dates_chronologically():
    recs = {r.location_id: r for r in build_max_result_dataset(_ROWS, include_nd=True)}
    assert recs["MW-1"].max_sample_date == "10/1/2025"  # latest all-ND row
    assert recs["MW-2"].first_detection_date == "9/1/2025"
    assert recs["MW-2"].last_detection_date == "10/1/2025"


def test_max_result_date_filter_reads_slash_dates():
    recs = build_max_result_dataset(_ROWS, date_from="2025-09-15")
    assert [(r.location_id, r.max_sample_date, r.total_sample_count) for r in recs] \
        == [("MW-2", "10/1/2025", 1)]


def test_max_result_refuses_unreadable_date():
    rows = _ROWS + [_row("MW-2", "B3", "13/45/2025", "4")]
    with pytest.raises(ValueError, match="13/45/2025"):
        build_max_result_dataset(rows)


def test_exceedance_latest_and_event_rules_read_slash_dates():
    sl = {"Benzene": 2.5}
    latest = build_exceedance_event(_ROWS, sl, rule="latest_per_location")
    assert {r.location_id: r.sample_id for r in latest} == {"MW-1": "A2", "MW-2": "B2"}
    pro = [_row("MW-2", "B1", "9/1/2025 0:00:00", "2"), _row("MW-2", "B2", "10/1/2025 0:00:00", "3")]
    event = build_exceedance_event(pro, sl, rule="specific_event_date", event_date="2025-10-01")
    assert [r.sample_id for r in event] == ["B2"]
    ranged = build_exceedance_event(_ROWS, sl, rule="date_range_latest",
                                    date_range=("2025-08-01", "2025-09-30"))
    assert {r.sample_id for r in ranged} == {"A1", "B1"}


def test_exceedance_refuses_blank_date_only_where_it_orders():
    rows = _ROWS + [_row("MW-3", "C1", "", "9")]
    with pytest.raises(ValueError, match="SampleDate"):
        build_exceedance_event(rows, {"Benzene": 2.5}, rule="latest_per_location")
    # Max-exceedance uses the date only to break a tie, so an untied blank is fine.
    picked = build_exceedance_event(rows, {"Benzene": 2.5})
    assert {r.location_id: r.sample_id for r in picked} == {"MW-1": "A2", "MW-2": "B2", "MW-3": "C1"}
    with pytest.raises(ValueError, match="SampleDate"):
        build_exceedance_event(rows + [_row("MW-3", "C2", "9/1/2025", "9")], {"Benzene": 2.5})


def test_max_result_ignores_dates_it_does_not_use():
    rows = _ROWS + [_row("MW-3", "C1", "", "1", "U")]  # all-ND group, left out without --include-nd
    assert {r.location_id for r in build_max_result_dataset(rows)} == {"MW-2"}


def test_compliance_date_filter_and_trend_read_slash_dates():
    rows = [_row("MW-2", f"B{i}", d, v) for i, (d, v) in enumerate(
        [("9/1/2025", "1"), ("10/1/2025", "2"), ("11/1/2025", "3"), ("12/1/2025", "4")])]
    assert build_compliance_summary(rows).records[0].trend == "worsening"
    rec = build_compliance_summary(rows, date_from="2025-10-15").records[0]
    assert rec.total_event_count == 2


def test_cli_unreadable_date_is_a_clean_error(tmp_path):
    src = tmp_path / "r.csv"
    src.write_text(_HEADER + "\nS,MW-2,B1,someday,Benzene,2,,ug/L\n", encoding="utf-8")
    out = tmp_path / "out.csv"
    result = CliRunner().invoke(autogis, ["envmon", "build-max-result-dataset",
                                          "--results", str(src), "--out", str(out)])
    assert result.exit_code == 1
    assert "'someday'" in result.output
    assert not out.exists()
