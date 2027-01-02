"""#771: the report commands besides generate-reg-tables convert ReportedUnits
to ug/L (trend charts: each series to its dimension's unit) and read a nested
--screening-levels file's declared units, as #757/ADR-0151 did."""
import csv

import openpyxl
import pytest
from click.testing import CliRunner

from autogis.adapters.cli import main
from autogis.core.common.units import UnitError
from autogis.core.envmon.compliance_summary import build_compliance_summary
from autogis.core.envmon.report_input import row_in_unit, rows_in_unit
from autogis.core.envmon.site_narrative_generator import generate_site_narrative
from autogis.core.envmon.well_trend_charts import load_history_csv

_HEADER = ["SiteID", "LocationID", "SampleID", "SampleDate", "AnalyteName",
           "ResultValue", "ResultQualifier", "ReportedUnits"]
# The issue's repro: 0.006 mg/L is 6 ug/L, over a level of 5.
_REPRO = [["S", "MW-1", "A1", "2026-06-01", "Benzene", "0.006", "", "mg/L"],
          ["S", "MW-2", "A2", "2026-06-01", "Benzene", "6", "", "ug/L"]]


def _csv(path, rows, header=_HEADER):
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    return path


def _run(*args):
    return CliRunner().invoke(main, ["envmon", *map(str, args)])


@pytest.fixture
def sl(tmp_path):
    p = tmp_path / "sl.yaml"
    p.write_text("Benzene: 5\n")
    return p


# --------------------------------------------------------------- helper --
def test_row_in_unit_converts_value_and_limits():
    r = row_in_unit({"ResultValue": "0.002", "ReportedUnits": "mg/L",
                     "ReportingLimit": "0.001", "DetectionLimit": "x"},
                    "ug/L", also=("ReportingLimit", "DetectionLimit"))
    assert (r["ResultValue"], r["ReportingLimit"], r["DetectionLimit"],
            r["ReportedUnits"]) == ("2.0", "1.0", "x", "ug/L")


@pytest.mark.parametrize("unit", ["", "furlongs", "mg/kg", "ppb"])
def test_row_in_unit_refuses_a_number_it_cannot_convert(unit):
    with pytest.raises(UnitError):
        row_in_unit({"ResultValue": "3", "ReportedUnits": unit}, "ug/L")


@pytest.mark.parametrize("row", [
    {"ResultValue": "ND", "ResultQualifier": "U", "ReportedUnits": ""},
    {"ResultValue": "NA", "ResultQualifier": "", "ReportedUnits": "furlongs"},
])
def test_row_in_unit_passes_a_row_with_no_number(row):
    assert row_in_unit(row, "ug/L") == row


def test_row_in_unit_refuses_digit_text_in_another_unit():
    with pytest.raises(UnitError, match="text value"):
        row_in_unit({"ResultValue": "<0.001", "ReportedUnits": "mg/L"}, "ug/L")


def test_strict_nondetect_with_a_limit_needs_a_unit():
    """Compliance trends use a nondetect's limit, so its unit matters."""
    nd = {"ResultValue": "", "ResultQualifier": "U", "ReportedUnits": "",
          "ReportingLimit": "1"}
    with pytest.raises(UnitError):
        row_in_unit(nd, "ug/L", also=("ReportingLimit",))
    assert row_in_unit(nd, "ug/L", also=("ReportingLimit",), nd_lenient=True) == nd


def test_rows_in_unit_leaves_refused_rows_out_with_an_error():
    from autogis.core.common.qa import QACollector
    qa = QACollector()
    out = rows_in_unit([{"LocationID": "MW-1", "AnalyteName": "Benzene",
                         "ResultValue": "3", "ReportedUnits": ""}], "ug/L", qa)
    assert out == [] and qa.status(allow_warnings=True) == "FAIL"
    assert [r.category for r in qa.records] == ["result_unconvertible_units"]


# ------------------------------------------------------------- commands --
def test_compliance_table_screens_mg_per_l_in_ug_per_l(tmp_path, sl):
    r = _run("build-compliance-table", "--results", _csv(tmp_path / "r.csv", _REPRO),
             "--screening-levels", sl, "--out", tmp_path / "c.xlsx")
    assert r.exit_code == 0, r.output
    assert "With exceedances: 2" in r.output


def test_max_result_dataset_converts_before_picking_the_max(tmp_path, sl):
    rows = [["S", "MW-1", "A1", "2026-06-01", "Benzene", "0.006", "", "mg/L"],
            ["S", "MW-1", "A2", "2026-07-01", "Benzene", "5", "", "ug/L"]]
    out = tmp_path / "m.csv"
    r = _run("build-max-result-dataset", "--results", _csv(tmp_path / "r.csv", rows),
             "--screening-levels", sl, "--out", out)
    assert r.exit_code == 0, r.output
    (rec,) = list(csv.DictReader(out.open(encoding="utf-8")))
    assert (rec["max_result_value"], rec["reported_units"], rec["max_sample_id"],
            rec["has_exceedance"]) == ("6.0", "ug/L", "A1", "True")


def test_exceedance_event_converts(tmp_path, sl):
    out = tmp_path / "e.csv"
    r = _run("build-exceedance-event", "--results", _csv(tmp_path / "r.csv", _REPRO),
             "--screening-levels", sl, "--out", out)
    assert r.exit_code == 0, r.output
    recs = {d["location_id"]: d for d in csv.DictReader(out.open(encoding="utf-8"))}
    assert recs["MW-1"]["result_value"] == "6.0" and recs["MW-1"]["has_exceedance"] == "True"


def test_report_appendix_shows_ug_per_l(tmp_path, sl):
    out = tmp_path / "a.xlsx"
    r = _run("build-report-appendix", "--results", _csv(tmp_path / "r.csv", _REPRO),
             "--screening-levels", sl, "--out", out)
    assert r.exit_code == 0, r.output
    ws = openpyxl.load_workbook(out).worksheets[0]
    assert ws.cell(3, 2).value == "ug/L" and ws.cell(3, 3).value == 6.0


@pytest.mark.parametrize("cmd,ext", [("build-compliance-table", "xlsx"),
                                     ("build-max-result-dataset", "csv"),
                                     ("build-exceedance-event", "csv"),
                                     ("build-report-appendix", "xlsx")])
def test_unconvertible_detect_fails_the_run(tmp_path, sl, cmd, ext):
    rows = _REPRO + [["S", "MW-3", "A3", "2026-06-01", "Benzene", "9", "", "mg/kg"]]
    r = _run(cmd, "--results", _csv(tmp_path / "r.csv", rows),
             "--screening-levels", sl, "--out", tmp_path / f"o.{ext}")
    assert r.exit_code == 1 and "result_unconvertible_units: MW-3" in r.output


def test_nested_levels_are_read_in_ug_per_l(tmp_path):
    """A nested file's declared units were dropped: 0.005 mg/L read as 0.005."""
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Benzene:\n    value: 0.005\n    units: mg/L\n")
    rows = [["S", "MW-1", "A1", "2026-06-01", "Benzene", "4", "", "ug/L"]]
    r = _run("build-compliance-table", "--results", _csv(tmp_path / "r.csv", rows),
             "--screening-levels", p, "--out", tmp_path / "c.xlsx")
    assert r.exit_code == 0 and "With exceedances: 0" in r.output, r.output


def test_compliance_converts_nondetect_limits_for_the_trend():
    rows = [{"LocationID": "MW-1", "AnalyteName": "Benzene", "SampleDate": d,
             "ResultValue": "", "ResultQualifier": "U", "ReportedUnits": "mg/L",
             "ReportingLimit": "0.004"} for d in ("2025-01-01", "2025-02-01")]
    rows += [{"LocationID": "MW-1", "AnalyteName": "Benzene", "SampleDate": d,
              "ResultValue": "3", "ResultQualifier": "", "ReportedUnits": "ug/L"}
             for d in ("2025-03-01", "2025-04-01")]
    # NDs at RL/2 = 2 ug/L, then detects at 1: improving. Unconverted (0.002)
    # it read as worsening.
    for r in rows[2:]:
        r["ResultValue"] = "1"
    rec = build_compliance_summary(rows).records[0]
    assert rec.trend == "improving" and rec.units == "ug/L"


def test_narrative_shows_max_results_in_ug_per_l(tmp_path):
    mr = [{"location_id": "MW-1", "analyte_name": "Benzene", "max_result_value": "0.006",
           "max_result_qualifier": "", "reported_units": "mg/L",
           "max_sample_date": "2026-06-01", "exceedance_ratio": "1.2"}]
    res = generate_site_narrative("S", "Q2", max_result_rows=mr,
                                  screening_levels={"Benzene": 5.0})
    assert "was 6.0 ug/L at MW-1" in res.full_text
    assert "MCL of 5.0 ug/L" in res.full_text


def test_narrative_cli_reads_nested_levels_in_ug_per_l(tmp_path):
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Benzene:\n    value: 0.005\n    units: mg/L\n")
    mr = _csv(tmp_path / "mr.csv",
              [["MW-1", "Benzene", "6", "", "ug/L", "2026-06-01", "1.2"]],
              header=["location_id", "analyte_name", "max_result_value",
                      "max_result_qualifier", "reported_units", "max_sample_date",
                      "exceedance_ratio"])
    out = tmp_path / "n.md"
    r = _run("generate-site-narrative", "--site", "S", "--event-label", "Q2",
             "--max-results", mr, "--screening-levels", p, "--out", out)
    assert r.exit_code == 0, r.output
    assert "MCL of 5.0 ug/L" in out.read_text(encoding="utf-8")


_HIST = ["LocationID", "AnalyteName", "SampleDate", "ResultValue",
         "ReportedUnits", "ScreeningLevel"]


def _assert_trend_chart(out, level):
    ws = openpyxl.load_workbook(out)["Benzene"]
    chart, = ws._charts
    assert chart.y_axis.title.tx.rich.p[0].r[0].t == "ug/L"
    assert chart.series[0].cat.numRef.f == "'Benzene'!$A$2:$A$3"
    refs = ["'Benzene'!$B$2:$B$3"]
    if level is not None:
        refs.append("'Benzene'!$C$2:$C$3")
    assert [s.val.numRef.f for s in chart.series] == refs
    assert list(ws.iter_rows(min_row=2, max_col=3, values_only=True)) == [
        ("2026-01-01", 6, level), ("2026-04-01", 4, level)]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("value,unit", [(5, "ug/L"), (0.005, "mg/L")])
def test_trend_from_apply_screening_uses_the_level_unit(tmp_path, reverse, value, unit):
    """#783: both CLI commands, in either result order and conversion direction."""
    rows = [["MW-1", "Benzene", "2026-01-01", "0.006", "mg/L", "GW", "Benzene", "A"],
            ["MW-1", "Benzene", "2026-04-01", "4", "ug/L", "GW", "Benzene", "B"]]
    if reverse:
        rows.reverse()
    src = _csv(tmp_path / "r.csv", rows, header=_HIST[:3] + [
        "ResultNumeric", "Units", "Matrix", "AnalyteCanonicalName", "SampleID"])
    lv, screened, out = tmp_path / "sl.yaml", tmp_path / "screened.csv", tmp_path / "t.xlsx"
    lv.write_text("screening_levels:\n  GW:\n"
                  f"    Benzene: {{value: {value}, units: {unit}, source: synthetic}}\n")
    r = _run("apply-screening", "--results-csv", src, "--screening", lv, "--output", screened)
    assert r.exit_code == 0, r.output
    before = screened.read_bytes()
    r = _run("generate-trend-charts", "--history-csv", screened, "--out", out,
             "--fail-on", "warning")
    assert r.exit_code == 0, r.output
    _assert_trend_chart(out, 5)
    assert screened.read_bytes() == before
    with screened.open(encoding="utf-8") as f:
        by_id = {row["SampleID"]: row for row in csv.DictReader(f)}
    assert [by_id[k]["ExceedsScreeningLevel"] for k in "AB"] == ["1", "0"]
    assert [by_id[k]["Units"] for k in "AB"] == ["mg/L", "ug/L"]
    assert {row["ScreeningLevelUnits"] for row in by_id.values()} == {unit}


@pytest.mark.parametrize("override", [None, "Toluene", "Benzene"])
def test_trend_legacy_canonical_level_needs_an_applicable_override(tmp_path, override):
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "0.006", "mg/L", "5"],
                                  ["MW-1", "Benzene", "2026-04-01", "4", "ug/L", "5"]],
             header=_HIST[:3] + ["ResultNumeric", "Units", "ScreeningLevel"])
    out, lv = tmp_path / "t.xlsx", tmp_path / "sl.yaml"
    args = []
    if override:
        lv.write_text(f"GW:\n  {override}: {{value: 0.005, units: mg/L}}\n")
        args = ["--screening-levels", lv]
    r = _run("generate-trend-charts", "--history-csv", p, "--out", out,
             "--fail-on", "warning", *args)
    applies = override == "Benzene"
    assert r.exit_code == (0 if applies else 1), r.output
    assert r.output.count("[WARNING] trend_ambiguous_screening_level") == (0 if applies else 1)
    _assert_trend_chart(out, 5 if applies else None)


@pytest.mark.parametrize("unit", ["", "ppm", "mg/kg", "ug/L"])
def test_trend_ambiguous_or_conflicting_level_omitted(tmp_path, unit):
    p = _csv(tmp_path / "h.csv", [
        ["MW-1", "Benzene", "2026-01-01", "0.006", "mg/L", "5", "ug/L"],
        ["MW-1", "Benzene", "2026-04-01", "4", "ug/L", "7", unit]],
        header=_HIST[:3] + ["ResultNumeric", "Units", "ScreeningLevel", "ScreeningLevelUnits"])
    out = tmp_path / "t.xlsx"
    r = _run("generate-trend-charts", "--history-csv", p, "--out", out)
    assert r.exit_code == 0 and "trend_ambiguous_screening_level" in r.output, r.output
    _assert_trend_chart(out, None)


def test_trend_report_history_levels_share_explicit_reported_units(tmp_path):
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "0.006", "mg/L", "0.005"],
                                  ["MW-1", "Benzene", "2026-04-01", "4", "ug/L", "5"]],
             header=_HIST)
    out = tmp_path / "t.xlsx"
    r = _run("generate-trend-charts", "--history-csv", p, "--out", out,
             "--fail-on", "warning")
    assert r.exit_code == 0, r.output
    _assert_trend_chart(out, 5)


def test_trend_series_is_in_one_unit(tmp_path):
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "0.004", "mg/L", "0.005"],
                                  ["MW-1", "Benzene", "2026-04-01", "6", "ug/L", "5"]],
             header=_HIST)
    (s,) = load_history_csv(p)
    assert (s.values, s.units, s.screening_level) == ([4.0, 6.0], "ug/L", 5.0)


def test_trend_soil_series_stays_in_mg_per_kg(tmp_path):
    p = _csv(tmp_path / "h.csv", [["SB-1", "Lead", "2026-01-01", "50", "mg/kg", "10"],
                                  ["SB-1", "Lead", "2026-04-01", "40000", "ug/kg", ""]],
             header=_HIST)
    (s,) = load_history_csv(p)
    assert (s.values, s.units, s.screening_level) == ([50.0, 40.0], "mg/kg", 10.0)


def test_trend_blank_unit_is_an_error(tmp_path):
    from autogis.core.common.qa import QACollector
    qa = QACollector()
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "3", "", ""]],
             header=_HIST)
    assert load_history_csv(p, qa=qa) == []
    assert [r.category for r in qa.records if r.severity == "ERROR"] == \
        ["result_unconvertible_units"]


def test_trend_cli_override_is_read_in_the_series_unit(tmp_path):
    lv = tmp_path / "sl.yaml"
    lv.write_text("GW:\n  Benzene:\n    value: 0.005\n    units: mg/L\n")
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "3", "ug/L", ""],
                                  ["MW-1", "Benzene", "2026-04-01", "4", "ug/L", ""]],
             header=_HIST)
    out = tmp_path / "t.xlsx"
    r = _run("generate-trend-charts", "--history-csv", p, "--screening-levels", lv,
             "--out", out)
    assert r.exit_code == 0, r.output
    ws = openpyxl.load_workbook(out)["Benzene"]
    assert [ws.cell(row, 3).value for row in range(1, 6)
            if isinstance(ws.cell(row, 3).value, (int, float))] == [5.0, 5.0]


# ------------------------------------------------- #779 review fixes --
def test_trend_cli_with_shipped_levels_and_soil_history(tmp_path):
    from pathlib import Path
    import autogis
    shipped = Path(autogis.__file__).parent / "config" / "screening_levels" / "screening_levels.yaml"
    p = _csv(tmp_path / "h.csv", [["SB-1", "Lead", "2026-01-01", "50", "mg/kg", ""],
                                  ["SB-1", "Lead", "2026-04-01", "40", "mg/kg", ""]],
             header=_HIST)
    r = _run("generate-trend-charts", "--history-csv", p, "--screening-levels", shipped,
             "--out", tmp_path / "t.xlsx")
    assert r.exit_code == 0, r.output


def test_trend_cli_mixed_water_and_soil_levels(tmp_path):
    lv = tmp_path / "sl.yaml"
    lv.write_text("GW:\n  Benzene:\n    value: 5\n    units: ug/L\n"
                  "SOIL:\n  Lead:\n    value: 400\n    units: mg/kg\n")
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "3", "ug/L", ""],
                                  ["SB-1", "Lead", "2026-01-01", "50", "mg/kg", ""]],
             header=_HIST)
    out = tmp_path / "t.xlsx"
    r = _run("generate-trend-charts", "--history-csv", p, "--screening-levels", lv,
             "--out", out)
    assert r.exit_code == 0, r.output
    wb = openpyxl.load_workbook(out)
    levels = {name: [c.value for c in wb[name]["C"] if isinstance(c.value, (int, float))]
              for name in ("Benzene", "Lead")}
    assert levels == {"Benzene": [5.0], "Lead": [400.0]}


def test_rows_outside_the_filters_do_not_fail_the_run(tmp_path, sl):
    rows = _REPRO + [["S", "SB-1", "B1", "2026-06-01", "Lead", "9", "", "mg/kg"]]
    r = _run("build-max-result-dataset", "--results", _csv(tmp_path / "r.csv", rows),
             "--screening-levels", sl, "--analytes", "Benzene", "--out", tmp_path / "m.csv")
    assert r.exit_code == 0, r.output
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "3", "ug/L", ""],
                                  ["MW-2", "Benzene", "2026-01-01", "3", "", ""]],
             header=_HIST)
    r = _run("generate-trend-charts", "--history-csv", p, "--wells", "MW-1",
             "--out", tmp_path / "t.xlsx")
    assert r.exit_code == 0, r.output


def test_narrative_without_a_units_column_reads_ug_per_l():
    mr = [{"location_id": "MW-1", "analyte_name": "Benzene", "max_result_value": "6",
           "max_sample_date": "2026-06-01"}]
    res = generate_site_narrative("S", "Q2", max_result_rows=mr)
    assert "was 6 ug/L at MW-1" in res.full_text


def test_narrative_never_says_no_detections_over_rows_left_out():
    mr = [{"location_id": "MW-1", "analyte_name": "Benzene", "max_result_value": "6",
           "reported_units": "", "max_sample_date": "2026-06-01"}]
    res = generate_site_narrative("S", "Q2", max_result_rows=mr)
    assert "No detections" not in res.full_text
    assert "1 max result(s) were left out" in res.full_text
    assert res.qa.status(allow_warnings=True) == "FAIL"


def test_lenient_nondetect_text_is_not_relabelled():
    nd = {"ResultValue": "<0.001", "ResultQualifier": "U", "ReportedUnits": "mg/L"}
    assert row_in_unit(nd, "ug/L", nd_lenient=True) == nd


# ------------------------------------------------ #779 re-review fixes --
def test_mistyped_level_unit_in_a_water_block_still_fails(tmp_path):
    """A GW block with one mg/kg entry is a typo, not a soil block to skip."""
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Benzene:\n    value: 0.005\n    units: mg/kg\n"
                 "  Toluene:\n    value: 1000\n    units: ug/L\n")
    with pytest.raises(ConfigError, match="Benzene"):
        load_flat_screening_levels(p, unit="ug/L")


def test_mistyped_level_unit_fails_a_command(tmp_path):
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Benzene:\n    value: 0.005\n    units: mg/kg\n"
                 "  Toluene:\n    value: 1000\n    units: ug/L\n")
    r = _run("build-compliance-table", "--results", _csv(tmp_path / "r.csv", _REPRO),
             "--screening-levels", p, "--out", tmp_path / "c.xlsx")
    assert r.exit_code != 0 and "Benzene" in r.output


def test_latest_rule_does_not_fall_back_to_an_older_row(tmp_path, sl):
    rows = [["S", "MW-1", "OLD", "2025-01-01", "Benzene", "1", "", "ug/L"],
            ["S", "MW-1", "NEW", "2026-06-01", "Benzene", "9", "", ""]]
    out = tmp_path / "e.csv"
    r = _run("build-exceedance-event", "--results", _csv(tmp_path / "r.csv", rows),
             "--screening-levels", sl, "--rule", "latest_per_location", "--out", out)
    assert r.exit_code == 1 and "result_unconvertible_units: MW-1 Benzene (NEW" in r.output
    assert list(csv.DictReader(out.open(encoding="utf-8"))) == []


def test_latest_rule_ignores_a_bad_unit_on_an_older_row(tmp_path, sl):
    rows = [["S", "MW-1", "OLD", "2025-01-01", "Benzene", "1", "", ""],
            ["S", "MW-1", "NEW", "2026-06-01", "Benzene", "0.006", "", "mg/L"]]
    out = tmp_path / "e.csv"
    r = _run("build-exceedance-event", "--results", _csv(tmp_path / "r.csv", rows),
             "--screening-levels", sl, "--rule", "latest_per_location", "--out", out)
    assert r.exit_code == 0, r.output
    (rec,) = list(csv.DictReader(out.open(encoding="utf-8")))
    assert (rec["sample_id"], rec["result_value"]) == ("NEW", "6.0")


def test_trend_cli_checks_levels_file_even_with_no_series(tmp_path):
    lv = tmp_path / "sl.yaml"
    lv.write_text("GW:\n  Benzene:\n    value: 5\n    units: parsecs\n")
    p = _csv(tmp_path / "h.csv", [], header=_HIST)
    r = _run("generate-trend-charts", "--history-csv", p, "--screening-levels", lv,
             "--out", tmp_path / "t.xlsx")
    assert r.exit_code != 0 and "parsecs" in r.output



# ------------------------------------------------ #779 round-3 fixes --
def test_unitless_siblings_do_not_hide_a_mistyped_unit(tmp_path):
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Benzene: 5\n  Toluene:\n    value: 1000\n"
                 "  Xylenes:\n    value: 10\n    units: mg/kg\n")
    with pytest.raises(ConfigError, match="Xylenes"):
        load_flat_screening_levels(p, unit="ug/L")


@pytest.mark.parametrize("text", [
    "SOIL:\n  Benzene:\n    value: 5\n    units: mg/kg\n",       # soil-only file
    "GW:\n  Benzene:\n    value: 0.005\n    units: mg/kg\n",      # lone typo
])
@pytest.mark.parametrize("cmd,ext", [("generate-reg-tables", "xlsx"),
                                     ("build-compliance-table", "xlsx"),
                                     ("build-max-result-dataset", "csv")])
def test_file_with_no_levels_in_ug_per_l_fails(tmp_path, text, cmd, ext):
    """#434: a file whose every level is skipped must not read as no exceedances."""
    p = tmp_path / "sl.yaml"
    p.write_text(text)
    r = _run(cmd, "--results", _csv(tmp_path / "r.csv", _REPRO),
             "--screening-levels", p, "--out", tmp_path / f"o.{ext}")
    assert r.exit_code != 0 and "another dimension" in r.output, r.output


def test_unknown_unit_error_names_its_own_level(tmp_path):
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    p = tmp_path / "sl.yaml"
    p.write_text("SOIL:\n  Benzene:\n    value: 5\n    units: mg/kg\n"
                 "  Toluene:\n    value: 7\n    units: ppm\n")
    with pytest.raises(ConfigError, match="Toluene.*ppm"):
        load_flat_screening_levels(p, unit="ug/L")


def test_trend_cli_soil_only_levels_with_soil_history(tmp_path):
    lv = tmp_path / "sl.yaml"
    lv.write_text("SOIL:\n  Lead:\n    value: 400\n    units: mg/kg\n")
    p = _csv(tmp_path / "h.csv", [["SB-1", "Lead", "2026-01-01", "50", "mg/kg", ""],
                                  ["MW-1", "Benzene", "2026-01-01", "3", "ug/L", ""]],
             header=_HIST)
    out = tmp_path / "t.xlsx"
    r = _run("generate-trend-charts", "--history-csv", p, "--screening-levels", lv,
             "--out", out)
    assert r.exit_code == 0, r.output
    ws = openpyxl.load_workbook(out)["Lead"]
    assert [c.value for c in ws["C"] if isinstance(c.value, (int, float))] == [400.0]


# ------------------------------------------------ #779 round-4 fixes --
_MIXED_GW = "GW:\n  Benzene:\n    value: 5\n    units: ug/L\n  Lead: 15\n"


def test_trend_cli_mixed_declared_and_unitless_levels_for_water(tmp_path):
    lv = tmp_path / "sl.yaml"
    lv.write_text(_MIXED_GW)
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "3", "ug/L", ""],
                                  ["MW-1", "Lead", "2026-01-01", "3", "ug/L", ""]],
             header=_HIST)
    out = tmp_path / "t.xlsx"
    r = _run("generate-trend-charts", "--history-csv", p, "--screening-levels", lv,
             "--out", out)
    assert r.exit_code == 0, r.output
    wb = openpyxl.load_workbook(out)
    assert {n: [c.value for c in wb[n]["C"] if isinstance(c.value, (int, float))]
            for n in ("Benzene", "Lead")} == {"Benzene": [5.0], "Lead": [15.0]}


def test_trend_cli_mixed_levels_refused_for_a_soil_series(tmp_path):
    lv = tmp_path / "sl.yaml"
    lv.write_text(_MIXED_GW)
    p = _csv(tmp_path / "h.csv", [["SB-1", "Lead", "2026-01-01", "50", "mg/kg", ""]],
             header=_HIST)
    r = _run("generate-trend-charts", "--history-csv", p, "--screening-levels", lv,
             "--out", tmp_path / "t.xlsx")
    assert r.exit_code != 0 and "mg/kg" in r.output


@pytest.mark.parametrize("bad", ["abc", "true"])  # true: #781
def test_skipped_matrix_still_reports_a_bad_value(tmp_path, bad):
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Benzene:\n    value: 5\n    units: ug/L\n"
                 f"SOIL:\n  Benzene:\n    value: {bad}\n    units: mg/kg\n")
    with pytest.raises(ConfigError, match="not a number"):
        load_flat_screening_levels(p, unit="ug/L")


def test_trend_cli_warns_when_levels_file_gives_a_series_no_level(tmp_path):
    lv = tmp_path / "sl.yaml"
    lv.write_text("GW:\n  Benzene:\n    value: 5\n    units: mg/kg\n")  # lone typo
    p = _csv(tmp_path / "h.csv", [["MW-1", "Benzene", "2026-01-01", "3", "ug/L", ""]],
             header=_HIST)
    r = _run("generate-trend-charts", "--history-csv", p, "--screening-levels", lv,
             "--fail-on", "warning", "--out", tmp_path / "t.xlsx")
    assert r.exit_code == 1 and "trend_no_levels_in_unit" in r.output, r.output


def test_custom_nd_qualifiers_reach_the_unit_check():
    from autogis.core.envmon.max_result_dataset import build_max_result_dataset
    rows = [{"LocationID": "MW-1", "AnalyteName": "Benzene", "SampleID": "A",
             "SampleDate": "2026-06-01", "ResultValue": "3", "ResultQualifier": "U",
             "ReportedUnits": ""}]
    from autogis.core.common.qa import QACollector
    qa = QACollector()
    recs = build_max_result_dataset(rows, nd_qualifiers=frozenset({"ND"}), qa=qa)
    assert recs == [] and any(r.category == "result_unconvertible_units" for r in qa.records)
