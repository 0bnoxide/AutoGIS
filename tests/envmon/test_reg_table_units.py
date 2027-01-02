"""#757: generate-reg-tables converts ReportedUnits to the table's ug/L and
refuses rows whose units it cannot convert (owner, 2026-12-21: "Convert to ug/L")."""
import csv
import json
from pathlib import Path

import openpyxl
import pytest
from click.testing import CliRunner

from autogis.adapters.cli import main
from autogis.core.common.config import ConfigError, load_flat_screening_levels
from autogis.core.envmon.regulatory_table_builder import (
    build_regulatory_table_specs, write_regulatory_workbook)

_HEADER = ["SiteID", "LocationID", "SampleID", "SampleDate", "AnalyteName",
           "ResultValue", "ResultQualifier", "ReportedUnits"]


def _row(loc, value, unit, qual="", sid=None, date="2026-06-01", analyte="Benzene"):
    return dict(zip(_HEADER, ["S", loc, sid or f"{loc}-A", date, analyte,
                              value, qual, unit]))


def _build(rows, tmp_path, sl=None):
    sl = {"Benzene": 5.0} if sl is None else sl
    specs = build_regulatory_table_specs(rows, screening_levels=sl)
    out = tmp_path / "reg.xlsx"
    res = write_regulatory_workbook(rows, specs, out, screening_levels=sl)
    cells = {}
    if res.workbook_path is not None:
        ws = openpyxl.load_workbook(out).worksheets[0]
        cells = {ws.cell(r, 1).value: ws.cell(r, 2).value for r in range(4, ws.max_row + 1)}
    return res, cells


def test_mg_per_l_is_converted_and_screened_in_ug_per_l(tmp_path):
    res, cells = _build([_row("MW-1", "0.006", "mg/L")], tmp_path)
    assert cells["MW-1"] == "6.0**"
    assert res.exceedance_count == 1


def test_converted_value_below_level_prints_in_ug_per_l(tmp_path):
    res, cells = _build([_row("MW-1", "0.0007", "MG/L"), _row("MW-2", "4000", "ng/L"),
                         _row("MW-3", "3", "µg/L")], tmp_path)
    assert cells == {"MW-1": 0.7, "MW-2": 4.0, "MW-3": 3.0}
    assert res.exceedance_count == 0


@pytest.mark.parametrize("unit", ["furlongs", "", "  ", "mg/kg", "ppb"])
def test_unconvertible_units_refuse_the_table(tmp_path, unit):
    res, _ = _build([_row("MW-1", "0.006", unit), _row("MW-2", "2", "ug/L")], tmp_path)
    assert res.workbook_path is None and not (tmp_path / "reg.xlsx").exists()
    errs = [r for r in res.qa.records if r.category == "reg_table_unconvertible_units"]
    assert len(errs) == 1 and "MW-1" in errs[0].message


def test_nondetect_needs_no_units(tmp_path):
    res, cells = _build([_row("MW-1", "ND", "", qual="U")], tmp_path)
    assert res.workbook_path is not None and cells["MW-1"] == "ND"


def test_same_reading_in_two_units_is_not_a_conflict(tmp_path):
    res, cells = _build([_row("MW-1", "0.006", "mg/L", sid="A"),
                         _row("MW-1", "6", "ug/L", sid="B")], tmp_path)
    assert res.workbook_path is not None and cells["MW-1"] == "6.0**"


def test_flat_loader_converts_declared_units(tmp_path):
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Lead:\n    value: 0.015\n    units: mg/L\n"
                 "  Benzene:\n    value: 5\n    units: ug/L\n"
                 "SOIL:\n  Benzene:\n    value:\n    units: mg/kg\n")
    assert load_flat_screening_levels(p, unit="ug/L") == {"Lead": 15.0, "Benzene": 5.0}
    assert load_flat_screening_levels(p) == {"Lead": 0.015, "Benzene": 5.0}


def test_flat_loader_refuses_unknown_declared_units(tmp_path):
    p = tmp_path / "sl.yaml"
    p.write_text("SOIL:\n  Benzene:\n    value: 1\n    units: parsecs\n")
    with pytest.raises(ConfigError, match="Benzene"):
        load_flat_screening_levels(p, unit="ug/L")


def test_flat_loader_skips_other_dimension_levels(tmp_path):
    """ADR-0153: a SOIL mg/kg level never screens water results, and no longer
    aborts a ug/L load (#779 review)."""
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Benzene:\n    value: 5\n    units: ug/L\n"
                 "SOIL:\n  Lead:\n    value: 400\n    units: mg/kg\n")
    assert load_flat_screening_levels(p, unit="ug/L") == {"Benzene": 5.0}
    assert load_flat_screening_levels(p, unit="mg/kg") == {"Lead": 400.0}


def test_cli_issue_757_repro(tmp_path):
    """The issue's own repro at the CLI seam: 0.006 mg/L vs Benzene: 5."""
    results = tmp_path / "results.csv"
    with results.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=_HEADER)
        w.writeheader()
        w.writerow(_row("MW-1", "0.006", "mg/L", sid="A1"))
    sl = tmp_path / "sl.yaml"
    sl.write_text("Benzene: 5\n")
    out = tmp_path / "reg.xlsx"
    res = CliRunner().invoke(main, ["envmon", "generate-reg-tables", "--results",
                                    str(results), "--screening-levels", str(sl),
                                    "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert "Exceedances: 1" in res.output


def test_cli_converts_nested_mg_per_l_screening_level(tmp_path):
    results = tmp_path / "results.csv"
    with results.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=_HEADER)
        w.writeheader()
        w.writerow(_row("MW-1", "20", "ug/L", analyte="Lead"))
    sl = tmp_path / "sl.yaml"
    sl.write_text("GW:\n  Lead:\n    value: 0.015\n    units: mg/L\n")
    out = tmp_path / "reg.xlsx"
    res = CliRunner().invoke(main, ["envmon", "generate-reg-tables", "--results",
                                    str(results), "--screening-levels", str(sl),
                                    "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert "Exceedances: 1" in res.output
    assert openpyxl.load_workbook(out).worksheets[0].cell(3, 2).value == "15.0"


def test_converted_level_equal_to_result_is_not_an_exceedance(tmp_path):
    # Float noise once made 0.0049 mg/L read as 4.8999999999999995 ug/L (#772 review).
    p = tmp_path / "sl.yaml"
    p.write_text("GW:\n  Benzene:\n    value: 0.0049\n    units: mg/L\n"
                 "SOIL:\n  Benzene:\n    value: 4.9\n    units: ug/L\n")
    sl = load_flat_screening_levels(p, unit="ug/L")
    assert sl == {"Benzene": 4.9}
    res, cells = _build([_row("MW-1", "4.9", "ug/L"), _row("MW-2", "0.0049", "mg/L")],
                        tmp_path, sl=sl)
    assert cells == {"MW-1": 4.9, "MW-2": 4.9} and res.exceedance_count == 0


def test_bad_unit_on_an_older_event_does_not_refuse(tmp_path):
    res, cells = _build([_row("MW-1", "9", "furlongs", sid="OLD", date="2025-01-01"),
                         _row("MW-1", "0.006", "mg/L", sid="NEW")], tmp_path)
    assert res.workbook_path is not None and cells["MW-1"] == "6.0**"


def test_nondetects_in_two_units_are_not_a_conflict(tmp_path):
    res, cells = _build([_row("MW-1", "0.0005", "mg/L", qual="U", sid="A"),
                         _row("MW-1", "0.5", "ug/L", qual="U", sid="B"),
                         _row("MW-2", "1", "furlongs", qual="U")], tmp_path)
    assert res.workbook_path is not None and cells == {"MW-1": "ND", "MW-2": "ND"}


@pytest.mark.parametrize("bad", ["1,000", ">100", "1_000", "<0.001", "<0.5", "NA", "", "ND"])
def test_cli_unscreenable_detect_refuses_workbook(tmp_path, bad):
    src, out, report = tmp_path / "r.csv", tmp_path / "r.xlsx", tmp_path / "qa.json"
    with src.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=_HEADER)
        writer.writeheader()
        writer.writerow(_row("MW-1", bad, "ug/L", sid="S1"))
    sl = tmp_path / "sl.yaml"
    sl.write_text("Benzene: 5\n")
    result = CliRunner().invoke(main, [
        "envmon", "generate-reg-tables", "--results", str(src),
        "--screening-levels", str(sl), "--out", str(out), "--report", str(report)])
    assert result.exit_code == 1 and not out.exists(), result.output
    assert "reg_table_non_finite_result: MW-1 Benzene (S1, 2026-06-01)" in result.output
    assert repr(bad) in result.output and "Exceedances:" not in result.output
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "FAIL"


@pytest.mark.parametrize("qual", ["ND", " u ", "UJ", "BDL"])
def test_explicit_nondetect_can_still_carry_text(tmp_path, qual):
    res, cells = _build([_row("MW-1", "<0.001", "mg/L", qual=qual),
                         _row("MW-2", "", "", qual=qual)], tmp_path)
    assert cells == {"MW-1": "ND", "MW-2": "ND"} and res.exceedance_count == 0


@pytest.mark.parametrize("value", ["<0.001", "1e308"])
def test_invalid_or_overflowing_detect_in_other_units(tmp_path, value):
    res, _ = _build([_row("MW-1", value, "mg/L", qual="J")], tmp_path, sl={})
    assert res.workbook_path is None
    assert [r.category for r in res.qa.records] == ["reg_table_non_finite_result"]


def test_invalid_detect_outside_latest_primary_event_is_ignored(tmp_path):
    res, cells = _build([_row("MW-1", ">100", "ug/L", date="2026-05-01"),
                         _row("MW-1", "1_000", "ug/L", sid="S1-TB"),
                         _row("MW-1", "6e-3", "mg/L", qual="J")], tmp_path)
    assert cells == {"MW-1": "6.0**"} and res.exceedance_count == 1


@pytest.mark.parametrize("bad", ["inf", "nan", "-Infinity", "1e999"])
def test_non_finite_detect_refuses_the_table(tmp_path, bad):
    """#774: printed as text, unscreened, and the run passed."""
    res, _ = _build([_row("MW-1", bad, "ug/L"), _row("MW-2", "2", "ug/L")], tmp_path)
    assert res.workbook_path is None
    assert [r.location_id for r in res.qa.records
            if r.category == "reg_table_non_finite_result"] == ["MW-1"]


def test_edd_nondetect_flags_reach_the_workbook(tmp_path):
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.edd_importer import normalize_edd_rows
    from autogis.core.envmon.edd_profile import LabEDDProfile

    profile = LabEDDProfile.load(Path(__file__).resolve().parents[2] /
                                 "autogis/config/lab_profiles/testamerica.yaml")
    rows = [dict(SysLocCode=f"MW-{i}", CollDate="6/1/2026", Medium="WS",
                 Chemical="Benzene", Result=value, Unit="ug/L", Qualifier=qual)
            for i, (value, qual) in enumerate([("<0.001", ""), ("ND", ""), ("6", "U J"), ("7", "J")])]
    _, records = normalize_edd_rows(rows, profile, "S", "B", {}, {}, QACollector())
    src = write_records_csv(records, tmp_path / "edd.csv")
    sl, out = tmp_path / "sl.yaml", tmp_path / "reg.xlsx"
    sl.write_text("Benzene: 5\n")
    result = CliRunner().invoke(main, [
        "envmon", "generate-reg-tables", "--results", str(src),
        "--screening-levels", str(sl), "--out", str(out)])
    assert result.exit_code == 0 and "Exceedances: 1" in result.output, result.output
    assert [c.value for c in openpyxl.load_workbook(out).active["B"][3:]] == [
        "ND", "ND", "ND", "7.0**"]


def test_two_sites_cannot_appear_as_fractions_of_one_well(tmp_path):
    rows = [dict(_row("MW-1", "12", "ug/L"), SiteID="A", ResultFraction="Total"),
            dict(_row("MW-1", "3", "ug/L"), SiteID="B", ResultFraction="Dissolved")]
    for batch in (rows, rows[::-1]):
        res, _ = _build(batch, tmp_path)
        assert res.workbook_path is None
        assert [r.category for r in res.qa.records] == ["reg_table_ambiguous_site"]


def test_detection_status_is_part_of_a_reading(tmp_path):
    detect = dict(_row("MW-1", "6", "ug/L"), IsDetected="1", IsNonDetect="0")
    nd = dict(detect, IsDetected="0", IsNonDetect="1")
    res, _ = _build([nd, detect], tmp_path)
    assert res.workbook_path is None
    assert [r.category for r in res.qa.records] == ["reg_table_conflicting_results"]


@pytest.mark.parametrize("non_detect, detected, qual", [
    ("1", "1", ""), ("1", "1.0", ""), ("0", "1.0", "U")])
def test_contradictory_detection_flags_refuse_the_table(tmp_path, non_detect, detected, qual):
    row = dict(_row("MW-1", "6", "ug/L", qual=qual), IsDetected=detected, IsNonDetect=non_detect)
    res, _ = _build([row], tmp_path)
    assert res.workbook_path is None
    assert [r.category for r in res.qa.records] == ["nondetect_detected_conflict"]


@pytest.mark.parametrize("nd, detected, expected", [
    ("1.0", "0.0", "ND"), ("0", "1e0", "6.0**"), ("", "", "6.0**"),
    ("garbled", "0", None), ("0.9", "0", None), ("2", "0", None),
    ("1.00000000000000001", "0", None), ("1", "nan", None), ("0", "-1", None)])
def test_cli_canonical_detection_flags(tmp_path, nd, detected, expected):
    src, out, levels = tmp_path / "r.csv", tmp_path / "out.xlsx", tmp_path / "levels.yaml"
    src.write_text("LocationID,AnalyteName,ResultNumeric,Units,IsNonDetect,IsDetected\n"
                   f"MW-1,Benzene,6,ug/L,{nd},{detected}\n")
    levels.write_text("Benzene: 5\n")
    result = CliRunner().invoke(main, [
        "envmon", "generate-reg-tables", "--results", str(src),
        "--screening-levels", str(levels), "--out", str(out)])
    if expected is None:
        assert result.exit_code == 1 and not out.exists(), result.output
        assert "reg_table_invalid_detection_flag" in result.output
    else:
        assert result.exit_code == 0, result.output
        assert openpyxl.load_workbook(out).active["B4"].value == expected


def test_non_finite_nondetect_still_prints_nd(tmp_path):
    res, cells = _build([_row("MW-1", "nan", "ug/L", qual="U")], tmp_path)
    assert cells["MW-1"] == "ND"


def test_refusal_flags_an_earlier_workbook(tmp_path):
    """#773: a stale --out stayed in place and nothing said so."""
    (tmp_path / "reg.xlsx").write_text("stale")
    res, _ = _build([_row("MW-1", "3", "ug/L", sid="A"),
                     _row("MW-1", "7", "ug/L", sid="B")], tmp_path)
    assert res.workbook_path is None
    assert (tmp_path / "reg.xlsx").read_text() == "stale"  # ADR-0149: left alone
    errs = [r for r in res.qa.records if r.category == "reg_table_stale_output"]
    assert len(errs) == 1 and "does not reflect this input" in errs[0].message


def test_refusal_without_an_earlier_workbook_adds_no_stale_error(tmp_path):
    res, _ = _build([_row("MW-1", "inf", "ug/L")], tmp_path)
    assert not any(r.category == "reg_table_stale_output" for r in res.qa.records)


def test_cli_refusal_flags_stale_out(tmp_path):
    results = tmp_path / "r.csv"
    with results.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=_HEADER)
        w.writeheader()
        w.writerow(_row("MW-1", "inf", "ug/L"))
    out = tmp_path / "o.xlsx"
    out.write_text("stale")
    r = CliRunner().invoke(main, ["envmon", "generate-reg-tables",
                                  "--results", str(results), "--out", str(out)])
    assert r.exit_code == 1 and "reg_table_non_finite_result" in r.output
    assert "reg_table_stale_output" in r.output and out.read_text() == "stale"
