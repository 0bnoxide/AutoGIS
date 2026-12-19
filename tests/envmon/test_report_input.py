"""Regression tests for the report-family input guards (issues #339, #376)."""
import csv

import pytest

from autogis.core.common.qa import QACollector
from autogis.core.envmon.build_exceedance_event import build_exceedance_event
from autogis.core.envmon.compliance_summary import build_compliance_summary
from autogis.core.envmon.max_result_dataset import build_max_result_dataset
from autogis.core.envmon.report_input import (
    normalize_report_rows,
    validate_iso_date,
)

# A row in the CANONICAL vocabulary (what every sibling command emits) --
# this is exactly the input that used to be silently misread.
CANONICAL_ROW = {
    "LocationID": "MW-1", "AnalyteName": "Benzene",
    "SampleID": "MW-1-20260701", "SampleDate": "2026-07-01",
    "ResultNumeric": "50", "Qualifier": "", "Units": "ug/L",
}
REPORT_ROW = {
    "LocationID": "MW-1", "AnalyteName": "Benzene",
    "SampleID": "MW-1-20260701", "SampleDate": "2026-07-01",
    "ResultValue": "50", "ResultQualifier": "", "ReportedUnits": "ug/L",
}


# --------------------------------------------------------------- #339 --
def test_canonical_row_backfills_report_vocabulary():
    out = normalize_report_rows([CANONICAL_ROW])
    assert out[0]["ResultValue"] == "50"
    assert out[0]["ReportedUnits"] == "ug/L"


def test_normalize_does_not_mutate_input():
    row = dict(CANONICAL_ROW)
    normalize_report_rows([row])
    assert "ResultValue" not in row


def test_no_copy_when_there_is_nothing_to_backfill():
    """Report-vocabulary input is handed back as-is -- no per-row copy on the
    common path (and nothing is mutated, since no alias is active)."""
    rows = [dict(REPORT_ROW)]
    out = normalize_report_rows(rows)
    assert out[0] is rows[0]


def test_report_vocabulary_wins_when_both_present():
    row = {**CANONICAL_ROW, "ResultValue": "99"}
    assert normalize_report_rows([row])[0]["ResultValue"] == "99"


def test_neither_vocabulary_emits_qa_warning():
    qa = QACollector()
    normalize_report_rows([{"LocationID": "MW-1", "AnalyteName": "Benzene"}], qa)
    cats = [r.category for r in qa.records]
    assert "result_vocabulary_unrecognized" in cats


def test_max_result_dataset_no_longer_drops_canonical_rows():
    """Issue #339: this returned zero records, silently."""
    records = build_max_result_dataset([CANONICAL_ROW],
                                       screening_levels={"Benzene": 5.0})
    assert len(records) == 1
    assert records[0].max_result_value == 50.0
    assert records[0].has_exceedance is True


def test_exceedance_event_no_longer_misclassifies_canonical_detect():
    """Issue #339: a detected 50 ug/L read as a nondetect."""
    records = build_exceedance_event([CANONICAL_ROW], {"Benzene": 5.0},
                                     rule="max_exceedance_per_location")
    assert len(records) == 1
    assert records[0].has_detection is True
    assert records[0].has_exceedance is True
    assert records[0].result_value == 50.0


def test_compliance_summary_counts_canonical_detect():
    result = build_compliance_summary([CANONICAL_ROW],
                                      screening_levels={"Benzene": 5.0})
    assert result.records[0].ever_detected is True
    assert result.records[0].ever_exceeded is True


def test_report_vocabulary_input_is_unchanged_by_normalization():
    """The existing vocabulary must keep working identically."""
    assert build_max_result_dataset(
        [REPORT_ROW], screening_levels={"Benzene": 5.0}
    )[0].max_result_value == 50.0


def test_soil_and_trend_loaders_accept_canonical_csv(tmp_path):
    from autogis.core.envmon.soil_interval_selector import load_soil_results_csv
    from autogis.core.envmon.well_trend_charts import load_history_csv

    path = tmp_path / "canonical.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "LocationID", "AnalyteName", "SampleDate", "TopDepthFt",
            "BottomDepthFt", "ResultNumeric", "Qualifier", "Units",
            "ScreeningLevel", "ExceedsScreeningLevel"])
        w.writeheader()
        w.writerow({"LocationID": "SB-1", "AnalyteName": "Lead",
                    "SampleDate": "2026-07-01", "TopDepthFt": "0",
                    "BottomDepthFt": "2", "ResultNumeric": "50",
                    "Qualifier": "", "Units": "mg/kg",
                    "ScreeningLevel": "10", "ExceedsScreeningLevel": "True"})

    intervals = load_soil_results_csv(path)
    assert intervals[0].result_value == 50.0
    assert intervals[0].is_detect is True
    assert intervals[0].units == "mg/kg"

    series = load_history_csv(path)
    assert series and series[0].values == [50.0]


# --------------------------------------------------------------- #376 --
@pytest.mark.parametrize("bad", ["not-a-date", "2026-13-01", "20260701",
                                 "07/01/2026", "2026-7-1"])
def test_validate_iso_date_rejects_malformed(bad):
    with pytest.raises(ValueError, match="not a valid ISO date"):
        validate_iso_date(bad, "date_from")


@pytest.mark.parametrize("good", [None, "", "2026-07-01"])
def test_validate_iso_date_accepts_valid(good):
    assert validate_iso_date(good, "date_from") == good


def test_max_result_dataset_rejects_malformed_date_from():
    """Issue #376: this silently returned zero rows and exited 0."""
    with pytest.raises(ValueError, match="not a valid ISO date"):
        build_max_result_dataset([REPORT_ROW], date_from="not-a-date")


def test_compliance_summary_rejects_malformed_date_from():
    with pytest.raises(ValueError, match="not a valid ISO date"):
        build_compliance_summary([REPORT_ROW], date_from="not-a-date")


def test_exceedance_event_rejects_malformed_event_date():
    with pytest.raises(ValueError, match="not a valid ISO date"):
        build_exceedance_event([REPORT_ROW], {}, rule="specific_event_date",
                               event_date="not-a-date")


def test_exceedance_event_rejects_malformed_date_range():
    with pytest.raises(ValueError, match="not a valid ISO date"):
        build_exceedance_event([REPORT_ROW], {}, rule="date_range_latest",
                               date_range=("2026-01-01", "bogus"))


def test_valid_date_filter_still_selects_rows():
    records = build_max_result_dataset([REPORT_ROW],
                                       screening_levels={"Benzene": 5.0},
                                       date_from="2026-01-01",
                                       date_to="2026-12-31")
    assert len(records) == 1


def test_qc_identity_is_excluded_before_well_counts_and_trends():
    from autogis.core.envmon.sample_id import QC_SUFFIXES

    rows = [dict(CANONICAL_ROW, ResultNumeric="99", SampleID="event" + suffix.upper())
            for suffix in QC_SUFFIXES]
    rows.extend([dict(CANONICAL_ROW, QCType="SURROGATE"),
                 dict(CANONICAL_ROW, SampleType="field_blank"),
                 dict(CANONICAL_ROW, IsDuplicate="1"),
                 dict(CANONICAL_ROW, SampleType="primary", IsFieldDuplicate="1"),
                 dict(CANONICAL_ROW, SampleID="CODE123", ParentSampleID="MW-1-20260701"),
                 dict(CANONICAL_ROW, IsFieldDuplicate=True),
                 dict(CANONICAL_ROW, SampleID="QC-only", QCType="LAB_DUP",
                      LocationID="Blank", AnalyteName="Other")])
    for batch in ([*rows, CANONICAL_ROW], [CANONICAL_ROW, *reversed(rows)]):
        [maximum] = build_max_result_dataset(batch)
        assert maximum.detection_count == maximum.total_sample_count == 1
        assert maximum.max_result_value == 50
        [summary] = build_compliance_summary(batch, screening_levels={"Benzene": 5}).records
        assert summary.detection_count == summary.exceedance_count == summary.total_event_count == 1
    assert "ResultValue" not in CANONICAL_ROW


def test_only_qc_is_not_a_well_or_an_analyte(tmp_path):
    from autogis.core.envmon.regulatory_table_builder import (
        build_regulatory_table_specs, write_regulatory_workbook)
    from autogis.core.envmon.qc_sample_summary import classify_qc_rows

    rows = [dict(CANONICAL_ROW, SampleID="MW-1-Q2-tB ")]
    specs = build_regulatory_table_specs(rows)
    assert specs == []
    report = write_regulatory_workbook(rows, specs, tmp_path / "reg.xlsx")
    assert report.well_count == report.exceedance_count == 0
    assert any(r.category == "no_well_results" for r in report.qa.records)
    [blank] = classify_qc_rows(rows)
    assert blank.qc_type == "trip_blank"


@pytest.mark.parametrize("duplicate", [
    "MW-1-20260715-GW-DUP", "MW-1-20260715-GW-D", "MW-1-DUP-20260715-GW",
])
def test_lab_duplicate_identity_cannot_hide_an_exceedance(tmp_path, duplicate):
    from openpyxl import load_workbook
    from autogis.core.envmon.regulatory_table_builder import (
        build_regulatory_table_specs, write_regulatory_workbook)
    from autogis.core.envmon.qc_sample_summary import classify_qc_rows

    rows = [dict(CANONICAL_ROW, SampleID="MW-1-20260715-GW", ResultNumeric="12.5"),
            dict(CANONICAL_ROW, SampleID=duplicate, ResultNumeric="0.6")]
    specs = build_regulatory_table_specs(rows, screening_levels={"Benzene": 5})
    out = tmp_path / "reg.xlsx"
    report = write_regulatory_workbook(rows, specs, out)
    assert report.exceedance_count == 1 and load_workbook(out).active["B4"].value == "12.5**"
    [qc] = classify_qc_rows(rows)
    assert qc.sample_id == duplicate and qc.qc_type == "field_duplicate"


def test_declared_primary_beats_a_duplicate_marker_in_the_name():
    rows = [dict(REPORT_ROW, SampleID="MW-DEEP-20260715-GW", SampleType="primary")]
    [record] = build_max_result_dataset(rows)
    assert record.detection_count == 1


def test_survey_primary_flag_beats_a_duplicate_marker_in_the_well_name():
    from autogis.core.envmon.normalize_survey123 import normalize_survey123_submission
    from autogis.core.envmon.qc_sample_summary import classify_qc_rows

    _, [sample] = normalize_survey123_submission(
        {"WellID": "MW-DEEP", "SamplingDate": "2026-07-15", "Matrix": "GW"},
        "site", "batch", QACollector())
    primary = {**REPORT_ROW, **sample, "ResultValue": "12.5"}
    assert primary["IsDuplicate"] == 0
    blank = dict(primary, SampleID=sample["SampleID"] + "-TB", ResultValue="0.6")
    [maximum] = build_max_result_dataset([primary, blank])
    assert maximum.max_result_value == 12.5 and maximum.detection_count == 1
    [qc] = classify_qc_rows([primary, blank])
    assert qc.qc_type == "trip_blank"
