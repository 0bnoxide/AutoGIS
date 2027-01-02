"""Tests for report_appendix_builder (Tool 9.2) — arcpy-free.

Checklist mirrors the Approved design spec
docs/superpowers/specs/2026-06-28-build-monitoring-report-appendix-design.md
"""
import pytest
from click.testing import CliRunner
from openpyxl import load_workbook

from autogis.adapters.cli import autogis
from autogis.core.envmon.report_appendix_builder import (
    AppendixSheetSpec,
    build_appendix_sheet_specs,
    write_appendix_workbook,
    YELLOW_FILL,
    RED_FILL,
)


# Two analyte groups (VOC, Metals), 2 wells, 2 events.
_ROWS = [
    # MW-01 Benzene (VOC): detected both events, 2026-04 exceeds SL=5
    {"LocationID": "MW-01", "AnalyteName": "Benzene", "ResultValue": "5.2",
     "ResultQualifier": "", "ReportedUnits": "ug/L", "SampleDate": "2026-01-15"},
    {"LocationID": "MW-01", "AnalyteName": "Benzene", "ResultValue": "12.0",
     "ResultQualifier": "", "ReportedUnits": "ug/L", "SampleDate": "2026-04-15"},
    # MW-01 Toluene (VOC): ND then detected
    {"LocationID": "MW-01", "AnalyteName": "Toluene", "ResultValue": "ND",
     "ResultQualifier": "ND", "ReportedUnits": "ug/L", "SampleDate": "2026-01-15"},
    {"LocationID": "MW-01", "AnalyteName": "Toluene", "ResultValue": "8.5",
     "ResultQualifier": "", "ReportedUnits": "ug/L", "SampleDate": "2026-04-15"},
    # MW-02 Benzene (VOC): ND both
    {"LocationID": "MW-02", "AnalyteName": "Benzene", "ResultValue": "ND",
     "ResultQualifier": "ND", "ReportedUnits": "ug/L", "SampleDate": "2026-01-15"},
    {"LocationID": "MW-02", "AnalyteName": "Benzene", "ResultValue": "ND",
     "ResultQualifier": "ND", "ReportedUnits": "ug/L", "SampleDate": "2026-04-15"},
    # MW-02 Lead (Metals): detected, exceeds SL=15
    {"LocationID": "MW-02", "AnalyteName": "Lead", "ResultValue": "40.0",
     "ResultQualifier": "", "ReportedUnits": "ug/L", "SampleDate": "2026-01-15"},
    {"LocationID": "MW-02", "AnalyteName": "Lead", "ResultValue": "10.0",
     "ResultQualifier": "", "ReportedUnits": "ug/L", "SampleDate": "2026-04-15"},
]

_SL = {"Benzene": 5.0, "Toluene": 1000.0, "Lead": 15.0}
_GROUP_MAP = {"Benzene": "VOC", "Toluene": "VOC", "Lead": "Metals"}


def test_build_specs_groups_by_group_map():
    specs = build_appendix_sheet_specs(_ROWS, screening_levels=_SL,
                                       group_map=_GROUP_MAP)
    by_group = {s.analyte_group: s for s in specs}
    assert set(by_group) == {"VOC", "Metals"}
    assert sorted(by_group["VOC"].analytes) == ["Benzene", "Toluene"]
    assert by_group["Metals"].analytes == ["Lead"]
    assert by_group["VOC"].screening_levels["Benzene"] == 5.0


def test_build_specs_default_group_when_no_map():
    specs = build_appendix_sheet_specs(_ROWS, screening_levels=_SL)
    # Without a group map every analyte falls into one default group.
    assert len(specs) == 1


def test_workbook_one_sheet_per_group(tmp_path):
    specs = build_appendix_sheet_specs(_ROWS, screening_levels=_SL,
                                       group_map=_GROUP_MAP)
    out = tmp_path / "appendix.xlsx"
    res = write_appendix_workbook(_ROWS, specs, out, site_id="SITE1")
    assert out.exists()
    wb = load_workbook(out)
    assert "VOC" in wb.sheetnames and "Metals" in wb.sheetnames
    assert res.sheet_count == 2


def test_well_and_event_counts(tmp_path):
    specs = build_appendix_sheet_specs(_ROWS, screening_levels=_SL,
                                       group_map=_GROUP_MAP)
    out = tmp_path / "appendix.xlsx"
    res = write_appendix_workbook(_ROWS, specs, out)
    assert res.well_count == 2
    assert res.event_count == 2


def _find_cell(ws, analyte):
    """Return (row, header_col_offset) for the data row whose first col == analyte."""
    for row in ws.iter_rows():
        if row[0].value == analyte:
            return row
    raise AssertionError(f"analyte row {analyte!r} not found")


def test_nd_cell_no_fill(tmp_path):
    specs = build_appendix_sheet_specs(_ROWS, screening_levels=_SL,
                                       group_map=_GROUP_MAP)
    out = tmp_path / "appendix.xlsx"
    write_appendix_workbook(_ROWS, specs, out)
    ws = load_workbook(out)["VOC"]
    row = _find_cell(ws, "Benzene")
    # MW-02 columns are ND -> value "ND", no solid fill.
    nd_cells = [c for c in row[2:] if c.value == "ND"]
    assert nd_cells, "expected at least one ND cell"
    for c in nd_cells:
        assert c.fill.fill_type != "solid"


def test_detected_cell_yellow(tmp_path):
    specs = build_appendix_sheet_specs(_ROWS, screening_levels=_SL,
                                       group_map=_GROUP_MAP)
    out = tmp_path / "appendix.xlsx"
    write_appendix_workbook(_ROWS, specs, out)
    ws = load_workbook(out)["VOC"]
    row = _find_cell(ws, "Toluene")
    # Toluene 8.5 (below SL 1000) -> detected, yellow.
    yellow = [c for c in row[2:]
              if c.fill.fill_type == "solid"
              and c.fill.fgColor.rgb.endswith("FFFF99")]
    assert yellow, "expected a yellow detected cell for Toluene"


def test_exceedance_cell_red(tmp_path):
    specs = build_appendix_sheet_specs(_ROWS, screening_levels=_SL,
                                       group_map=_GROUP_MAP)
    out = tmp_path / "appendix.xlsx"
    write_appendix_workbook(_ROWS, specs, out)
    ws = load_workbook(out)["VOC"]
    row = _find_cell(ws, "Benzene")
    # Benzene 12.0 exceeds SL 5.0 -> red.
    red = [c for c in row[2:]
           if c.fill.fill_type == "solid"
           and c.fill.fgColor.rgb.endswith("FF9999")]
    assert red, "expected a red exceedance cell for Benzene"


def test_summary_detection_frequency_format(tmp_path):
    specs = build_appendix_sheet_specs(_ROWS, screening_levels=_SL,
                                       group_map=_GROUP_MAP)
    out = tmp_path / "appendix.xlsx"
    write_appendix_workbook(_ROWS, specs, out)
    ws = load_workbook(out)["VOC"]
    detect_row = _find_cell(ws, "Detects")
    freqs = [c.value for c in detect_row[2:] if isinstance(c.value, str)
             and "/" in str(c.value)]
    assert freqs, "expected d/n detection-frequency cells in summary"


def test_empty_results_produces_placeholder_not_crash(tmp_path):
    """Empty results -> no specs -> workbook still saves with a placeholder sheet
    and a QA warning, rather than openpyxl raising on a zero-sheet workbook."""
    specs = build_appendix_sheet_specs([], screening_levels=_SL,
                                       group_map=_GROUP_MAP)
    assert specs == []
    out = tmp_path / "empty.xlsx"
    res = write_appendix_workbook([], specs, out)
    assert out.exists()
    assert len(load_workbook(out).worksheets) >= 1
    assert any(r.category == "empty_appendix_workbook" for r in res.qa.records)


def _appendix(tmp_path, rows, *args):
    src, out = tmp_path / "results.csv", tmp_path / "appendix.xlsx"
    src.write_text("LocationID,SampleID,SampleDate,AnalyteName,ResultNumeric,Qualifier,Units\n"
                   + "\n".join(rows), encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "build-report-appendix", "--results", str(src), "--out", str(out), *args])
    return result, out


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("options,dates,values", [
    ([], ["2025-09-01", "2025-10-01"], [2, 3, "--", 4]),
    (["--event-dates", "2025-10-01"], ["2025-10-01"], [3, 4]),
    (["--event-dates", "10/1/2025,9/1/2025,2025-10-01"], ["2025-09-01", "2025-10-01"], [2, 3, "--", 4]),
])
def test_appendix_columns_are_calendar_days(tmp_path, reverse, options, dates, values):
    rows = ["MW-1,A,9/1/2025,Benzene,2,,ug/L",
            "MW-1,B,10/1/2025 0:00:00,Benzene,3,,ug/L",
            "MW-1,C,2025-10-01T16:00,Benzene,0.003,,mg/L",
            "MW-2,D,10/1/2025 9:14:00,Benzene,4,,ug/L",
            "MW-1,A-FD,bad,Benzene,999,,ug/L"]
    result, out = _appendix(tmp_path, rows[::-1] if reverse else rows, *options)
    assert result.exit_code == 0, result.output
    ws = load_workbook(out).active
    assert [c.value for c in ws[2][2:]] == dates * 2
    assert [c.value for c in ws[3][2:]] == values
    assert [c.value for c in ws[4][2:]] == ["--" if v == "--" else "1/1" for v in values]


@pytest.mark.parametrize("day,options,error", [
    ("", [], "SampleDate"), ("2/30/2025", [], "SampleDate"),
    ("9/1/2025", ["--event-dates", "2025-09-01,bad"], "--event-dates"),
    ("9/1/2025", ["--event-dates", ""], "--event-dates"),
])
def test_appendix_refuses_unreadable_dates(tmp_path, day, options, error):
    result, out = _appendix(tmp_path, [f"MW-1,A,{day},Benzene,2,,ug/L"], *options)
    assert result.exit_code == 1, result.output
    assert error in result.output
    assert not out.exists()


@pytest.mark.parametrize("other", ["7,", "3,J"])
def test_appendix_refuses_conflicting_primaries_before_writing(tmp_path, other):
    rows = ["MW-1,A,10/1/2025 9:14:00,Benzene,3,,ug/L",
            f"MW-1,B,2025-10-01T16:00,Benzene,{other},ug/L"]
    out = tmp_path / "appendix.xlsx"
    out.write_bytes(b"prior workbook")
    for order in (rows, rows[::-1]):
        result, _ = _appendix(tmp_path, order)
        assert result.exit_code == 1, result.output
        assert "conflicting" in result.output
        assert "MW-1" in result.output
        assert "2025-10-01" in result.output
        assert out.read_bytes() == b"prior workbook"
