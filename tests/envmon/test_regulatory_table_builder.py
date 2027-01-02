import csv
import json

import pytest
import openpyxl
from click.testing import CliRunner

from autogis.adapters.cli import main
from autogis.core.envmon.regulatory_table_builder import (
    RegulatoryTableSpec, build_regulatory_table_specs,
    write_regulatory_workbook,
)

_ROWS = [
    {"LocationID": "MW-01", "AnalyteName": "Benzene",
     "ResultValue": "12.0", "ResultQualifier": "", "ReportedUnits": "ug/L",
     "SampleDate": "2026-01-15"},
    {"LocationID": "MW-01", "AnalyteName": "Toluene",
     "ResultValue": "ND", "ResultQualifier": "ND", "ReportedUnits": "ug/L",
     "SampleDate": "2026-01-15"},
    {"LocationID": "MW-02", "AnalyteName": "Benzene",
     "ResultValue": "2.0", "ResultQualifier": "", "ReportedUnits": "ug/L",
     "SampleDate": "2026-01-15"},
]
_SL = {"Benzene": 5.0, "Toluene": 1000.0}
_GROUPS = {"Benzene": "VOC", "Toluene": "VOC"}


def test_build_specs_groups_analytes():
    specs = build_regulatory_table_specs(_ROWS, group_map=_GROUPS, screening_levels=_SL)
    assert len(specs) == 1
    assert specs[0].analyte_group == "VOC"
    assert "Benzene" in specs[0].analytes


def test_write_workbook_produces_xlsx(tmp_path):
    specs = build_regulatory_table_specs(_ROWS, group_map=_GROUPS, screening_levels=_SL)
    out = tmp_path / "reg_tables.xlsx"
    result = write_regulatory_workbook(_ROWS, specs, out, screening_levels=_SL)
    assert out.exists()


def test_exceedance_marker_in_cell(tmp_path):
    specs = build_regulatory_table_specs(_ROWS, group_map=_GROUPS, screening_levels=_SL)
    out = tmp_path / "reg_tables.xlsx"
    result = write_regulatory_workbook(_ROWS, specs, out, screening_levels=_SL)
    wb = openpyxl.load_workbook(str(out))
    ws = wb["VOC"]
    found_marker = any(
        "**" in str(cell.value)
        for row in ws.iter_rows()
        for cell in row
        if cell.value
    )
    assert found_marker


def test_nd_text_in_cell(tmp_path):
    specs = build_regulatory_table_specs(_ROWS, group_map=_GROUPS, screening_levels=_SL)
    out = tmp_path / "reg_tables.xlsx"
    write_regulatory_workbook(_ROWS, specs, out, screening_levels=_SL)
    wb = openpyxl.load_workbook(str(out))
    ws = wb["VOC"]
    found_nd = any(
        str(cell.value) == "ND"
        for row in ws.iter_rows()
        for cell in row
        if cell.value
    )
    assert found_nd


def test_mcl_row_present(tmp_path):
    specs = build_regulatory_table_specs(_ROWS, group_map=_GROUPS, screening_levels=_SL)
    out = tmp_path / "reg_tables.xlsx"
    write_regulatory_workbook(_ROWS, specs, out, screening_levels=_SL)
    wb = openpyxl.load_workbook(str(out))
    ws = wb["VOC"]
    values = [str(cell.value) for row in ws.iter_rows() for cell in row if cell.value]
    assert "5.0" in values


def test_exceedance_count(tmp_path):
    specs = build_regulatory_table_specs(_ROWS, group_map=_GROUPS, screening_levels=_SL)
    out = tmp_path / "reg_tables.xlsx"
    result = write_regulatory_workbook(_ROWS, specs, out, screening_levels=_SL)
    assert result.exceedance_count == 1  # MW-01 Benzene 12.0 > 5.0


def test_footnotes_sheet_present(tmp_path):
    specs = build_regulatory_table_specs(_ROWS, group_map=_GROUPS, screening_levels=_SL)
    out = tmp_path / "reg_tables.xlsx"
    write_regulatory_workbook(_ROWS, specs, out, screening_levels=_SL)
    wb = openpyxl.load_workbook(str(out))
    assert any("Footnote" in s or "footnote" in s.lower() for s in wb.sheetnames)


def test_missing_screening_level_no_crash(tmp_path):
    specs = build_regulatory_table_specs(_ROWS, group_map=_GROUPS)
    out = tmp_path / "reg_tables.xlsx"
    result = write_regulatory_workbook(_ROWS, specs, out)
    assert out.exists()
    assert result.exceedance_count == 0


def test_zero_mcl_flags_exceedance(tmp_path):
    rows = [
        {"LocationID": "MW-01", "AnalyteName": "Benzene",
         "ResultValue": "0.5", "ResultQualifier": "", "ReportedUnits": "ug/L",
         "SampleDate": "2026-01-15"},
    ]
    sl = {"Benzene": 0.0}
    specs = build_regulatory_table_specs(rows, group_map=_GROUPS, screening_levels=sl)
    out = tmp_path / "reg_tables.xlsx"
    result = write_regulatory_workbook(rows, specs, out, screening_levels=sl)
    assert result.exceedance_count == 1


def _reg_cli(tmp_path, rows):
    src, out, report = tmp_path / "samples.csv", tmp_path / "reg.xlsx", tmp_path / "qa.json"
    with src.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["LocationID", "SampleID", "SampleDate", "AnalyteName", "ResultNumeric",
                         "Qualifier", "Units", "ResultFraction", "DepthTop_ft", "DepthBottom_ft"])
        writer.writerows(rows)
    levels, groups = tmp_path / "levels.yaml", tmp_path / "groups.yaml"
    levels.write_text("Lead: 5\nBenzene: 5\n")
    groups.write_text("Lead: Metals\nBenzene: VOC\nToluene: VOC\n")
    result = CliRunner().invoke(main, [
        "envmon", "generate-reg-tables", "--results", str(src), "--group-map", str(groups),
        "--screening-levels", str(levels), "--out", str(out), "--report", str(report)])
    return result, out, json.loads(report.read_text(encoding="utf-8"))["status"]


@pytest.mark.parametrize("reverse", [False, True])
def test_fraction_and_depth_rows_per_sheet(tmp_path, reverse):
    rows = [
        ("MW-1", "A", "2026-06-01", "Lead", "0.012", "", "mg/L", "TOTAL", "", ""),
        ("MW-1", "A", "6/1/2026", "Lead", "3", "", "ug/L", "Dissolved", "", ""),
        ("MW-1", "B", "2026-06-01", "Benzene", "6", "", "ug/L", "", "2", "4"),
        ("MW-1", "C", "2026-06-01", "Benzene", "6", "", "ug/L", "", "10", "12"),
        ("MW-1", "C", "2026-06-01", "Benzene", "6.0", "", "ug/L", "", "10.0", "12"),
        ("MW-1", "D", "2026-06-01", "Benzene", "3", "", "ug/L", "", "2", "5"),
        ("MW-1", "E", "2026-06-01", "Toluene", "", "U", "ug/L", "", "2", "4"),
        ("MW-1", "OLD", "2026-05-01", "Lead", ">10", "", "ug/L", "", "bad", ""),
        ("MW-1", "A-TB", "2026-07-01", "Lead", "77", "", "ug/L", "OTHER", "", ""),
        ("MW-2", "F", "2026-04-01", "Lead", "1", "", "ug/L", "", "", ""),
    ]
    result, out, status = _reg_cli(tmp_path, rows[::-1] if reverse else rows)
    assert result.exit_code == 0 and status == "PASS", result.output
    assert "Wells: 2  Exceedances: 3" in result.output
    wb = openpyxl.load_workbook(out)
    metals, voc = wb["Metals"], wb["VOC"]
    assert list(metals.iter_rows(min_row=2, max_col=3, values_only=True)) == [
        ("Location", "Fraction", "Lead"), ("MCL (ug/L)", None, "5.0"),
        ("MW-1", "DISSOLVED", 3), ("MW-1", "TOTAL", "12.0**"), ("MW-2", None, 1)]
    assert metals["C5"].fill.patternType == "solid"
    assert list(voc.iter_rows(min_row=2, values_only=True)) == [
        ("Location", "Top (ft)", "Bottom (ft)", "Benzene", "Toluene"),
        ("MCL (ug/L)", None, None, "5.0", "\u2014"),
        ("MW-1", 2, 4, "6.0**", "ND"), ("MW-1", 2, 5, 3, "\u2014"),
        ("MW-1", 10, 12, "6.0**", "\u2014"), ("MW-2", None, None, "\u2014", "\u2014")]


def test_combined_keys_and_partial_intervals_keep_zero_and_blank_distinct(tmp_path):
    rows = [("MW-1", "S", "2026-06-01", "Lead", "3", "", "ug/L", frac, top, bottom)
            for frac, top, bottom in [("TOTAL", "0", ""), ("TOTAL", "", "0"),
                                      ("TOTAL", "", ""), ("=A1", "0", "")]]
    result, out, _ = _reg_cli(tmp_path, rows)
    assert result.exit_code == 0, result.output
    ws = openpyxl.load_workbook(out).active
    assert list(ws.iter_rows(min_row=4, values_only=True)) == [
        ("MW-1", "=A1", 0, None, 3), ("MW-1", "TOTAL", None, None, 3),
        ("MW-1", "TOTAL", None, 0, 3), ("MW-1", "TOTAL", 0, None, 3)]
    assert ws["B4"].data_type == "s"


def test_same_fraction_depth_conflict_preserves_previous_workbook(tmp_path):
    rows = [("MW-1", "A", "2026-06-01", "Lead", "3", "", "ug/L", " total ", "2", ""),
            ("MW-1", "B", "6/1/2026", "Lead", "7", "", "ug/L", "TOTAL", "2.0", "")]
    (tmp_path / "reg.xlsx").write_bytes(b"previous")
    for batch in (rows, rows[::-1]):
        result, out, status = _reg_cli(tmp_path, batch)
        assert result.exit_code == 1 and status == "FAIL", result.output
        assert "reg_table_conflicting_results" in result.output
        assert "TOTAL" in result.output and "A: 3.0; B: 7.0" in result.output
        assert "reg_table_stale_output" in result.output and out.read_bytes() == b"previous"


@pytest.mark.parametrize("depth", ["unknown", "nan", "1_0", "1e-9999999"])
def test_invalid_depth_cannot_manufacture_a_distinct_row(tmp_path, depth):
    rows = [("MW-1", "A", "2026-06-01", "Lead", "3", "", "ug/L", "TOTAL", depth, "")]
    result, out, status = _reg_cli(tmp_path, rows)
    assert result.exit_code == 1 and status == "FAIL" and not out.exists(), result.output
    assert "reg_table_invalid_dimensions" in result.output and "DepthTop_ft" in result.output


@pytest.mark.parametrize("fraction", ["A\x01B", "a" * 32768], ids=["control", "too-long"])
def test_unwritable_fraction_refuses_before_save(tmp_path, fraction):
    rows = [("MW-1", "A", "2026-06-01", "Lead", "3", "", "ug/L", fraction, "", "")]
    result, out, status = _reg_cli(tmp_path, rows)
    assert result.exit_code == 1 and status == "FAIL" and not out.exists(), result.output
    assert "reg_table_invalid_dimensions" in result.output and "ResultFraction" in result.output


def test_depth_labels_survive_excel_precision(tmp_path):
    rows = [("MW-1", "A", "2026-06-01", "Lead", "3", "", "ug/L", "", top, "")
            for top in ("2", "2.0000000000000001", "2.0000000000000004")]
    result, out, _ = _reg_cli(tmp_path, rows)
    assert result.exit_code == 0, result.output
    ws = openpyxl.load_workbook(out).active
    assert [c.value for c in ws["B"][3:]] == [2, "2.0000000000000001", "2.0000000000000004"]
    assert ws.column_dimensions["B"].width >= 18


def test_one_fraction_and_depth_preserves_simple_layout(tmp_path):
    rows = [("MW-1", "A", "2026-06-01", "Lead", "3", "", "ug/L", "Total", "2", "4")]
    result, out, _ = _reg_cli(tmp_path, rows)
    assert result.exit_code == 0, result.output
    ws = openpyxl.load_workbook(out).active
    assert [ws["B2"].value, ws["B3"].value, ws["B4"].value] == ["Lead", "5.0", 3]
