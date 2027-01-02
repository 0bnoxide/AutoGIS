"""#755: choose an event independently of CSV order or refuse the output."""
import csv
import json

import pytest
from click.testing import CliRunner
from openpyxl import load_workbook

from autogis.adapters.cli import autogis
from autogis.core.envmon.compliance_summary import build_compliance_summary

_HEADER = ("LocationID,SampleID,SampleDate,AnalyteName,ResultValue,ResultQualifier,"
           "ReportedUnits,ReportingLimit,ResultFraction,DepthTop_ft,DepthBottom_ft")
_LATEST = ["--rule", "latest_per_location"]
_RANGE = ["--rule", "date_range_latest", "--date-from", "2026-01-01", "--date-to", "2026-06-15"]
_EXACT = ["--rule", "specific_event_date", "--event-date", "2026-06-15"]
_AM = "W,A,6/15/2026 9:14:00,Benzene,3,,ug/L,1,Total,1,2"
_PM = "W,B,2026-06-15T16:00,Benzene,7,,ug/L,1,Total,1,2"


def _run(tmp_path, cmd, rows, *options, header=_HEADER, levels="Benzene: 5\nLead: 15\n"):
    src, sl = tmp_path / "results.csv", tmp_path / "levels.yaml"
    out = tmp_path / ("report.xlsx" if cmd == "build-compliance-table" else "report.csv")
    src.write_text("\n".join([header, *rows]), encoding="utf-8")
    sl.write_text(levels, encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", cmd, "--results", str(src), "--screening-levels", str(sl),
        "--out", str(out), *options])
    return result, out


@pytest.mark.parametrize("options", [_LATEST, _RANGE, _EXACT])
@pytest.mark.parametrize("second", [
    _PM, _AM.replace("3,,", "3,J,"), _PM.replace("Total", "Dissolved"),
    _PM.replace("1,2", "4,5"),
])
def test_conflicting_primaries_refuse_whole_event(tmp_path, options, second):
    messages = []
    for rows in ([_AM, second], [second, _AM]):
        result, out = _run(tmp_path, "build-exceedance-event", rows, *options)
        assert result.exit_code == 1, result.output
        assert "conflicting" in result.output, result.output
        assert "2026-06-15" in result.output
        assert "Benzene" in result.output
        assert not out.exists()
        messages.append(result.output)
    assert messages[0] == messages[1]


@pytest.mark.parametrize("options", [_LATEST, _RANGE])
def test_latest_per_well_excludes_qc_and_never_backfills(tmp_path, options):
    rows = [_PM, "W,C,2026-01-01,Lead,20,,ug/L,1,Total,1,2",
            "W,C-FD,2026-06-16,Lead,999,,ug/L,1,Total,1,2",
            "Z,Z1,2026-02-01,Lead,4,,ug/L,1,Total,1,2"]
    for order in (rows, rows[::-1]):
        result, out = _run(tmp_path, "build-exceedance-event", order, *options)
        assert result.exit_code == 0, result.output
        with out.open(encoding="utf-8") as stream:
            assert [r["sample_id"] for r in csv.DictReader(stream)] == ["B", "Z1"]


@pytest.mark.parametrize("cmd,options", [
    ("build-max-result-dataset", ["--include-nd"]),
    ("build-exceedance-event", []), ("build-exceedance-event", _LATEST),
])
def test_tied_nondetect_limits_do_not_overwrite_existing_output(tmp_path, cmd, options):
    nd = _AM.replace("3,,", "ND,U,")
    other = nd.replace("ug/L,1,", "ug/L,5,")
    out = tmp_path / "report.csv"
    out.write_bytes(b"earlier report")
    for rows in ([nd, other], [other, nd]):
        result, _ = _run(tmp_path, cmd, rows, *options)
        assert result.exit_code == 1, result.output
        assert "conflicting" in result.output, result.output
        assert out.read_bytes() == b"earlier report"


@pytest.mark.parametrize("cmd,options", [
    ("build-max-result-dataset", []), ("build-exceedance-event", []),
    ("build-exceedance-event", _LATEST),
])
def test_tied_sample_provenance_cannot_be_chosen_by_order(tmp_path, cmd, options):
    for rows in ([_AM, _PM.replace("7,,", "3,,")], [_PM.replace("7,,", "3,,"), _AM]):
        result, out = _run(tmp_path, cmd, rows, *options)
        assert result.exit_code == 1, result.output
        assert "SampleID" in result.output, result.output
        assert not out.exists()


def test_repeated_maximum_uses_latest_day_after_conversion_and_keeps_counts(tmp_path):
    earlier = "W,Q1,3/1/2026 0:00:00,Benzene,0.007,,mg/L,1,Total,1,2"
    rows = [earlier, _PM, "A,S,2026-06-20,Lead,1,,ug/L,1,Total,1,2"]
    outputs = []
    for order in (rows, rows[::-1]):
        result, out = _run(tmp_path, "build-max-result-dataset", order)
        assert result.exit_code == 0, result.output
        outputs.append(out.read_bytes())
        with out.open(encoding="utf-8") as stream:
            rec = next(r for r in csv.DictReader(stream) if r["location_id"] == "W")
        assert (rec["max_sample_id"], rec["detection_count"], rec["max_result_value"]) == ("B", "2", "7.0")
        summary = build_compliance_summary(list(csv.DictReader([_HEADER, *order])))
        assert summary.records[1].max_event_date == "2026-06-15T16:00"
        result, wb = _run(tmp_path, "build-compliance-table", order)
        assert result.exit_code == 0, result.output
        assert [c.value for c in load_workbook(wb)["Detail"][3][6:10]] == [2, 2, 2, 7]
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize("cmd,options", [
    ("build-max-result-dataset", []), ("build-exceedance-event", _LATEST),
    ("build-exceedance-event", []),
])
def test_identical_results_share_one_day_and_keep_provenance(tmp_path, cmd, options):
    other = _AM.replace("6/15/2026 9:14:00", "2026-06-15").replace("3,,ug/L", "0.003,,mg/L")
    outputs = []
    for rows in ([_AM, other], [other, _AM]):
        result, out = _run(tmp_path, cmd, rows, *options)
        assert result.exit_code == 0, result.output
        outputs.append(out.read_bytes())
        with out.open(encoding="utf-8") as stream:
            [record] = csv.DictReader(stream)
        assert record.get("sample_id", record.get("max_sample_id")) == "A"
    assert outputs[0] == outputs[1]


def test_zero_ratio_is_a_score_not_a_tie_with_nondetect(tmp_path):
    zero = _AM.replace("3,,", "0,,")
    nd = _PM.replace("7,,", "ND,U,")
    for rows in ([zero, nd], [nd, zero]):
        result, out = _run(tmp_path, "build-exceedance-event", rows)
        assert result.exit_code == 0, result.output
        with out.open(encoding="utf-8") as stream:
            [record] = csv.DictReader(stream)
        assert (record["sample_id"], record["has_detection"]) == ("A", "True")


@pytest.mark.parametrize("cmd", ["build-exceedance-event", "build-max-result-dataset"])
def test_equal_zeros_have_one_representation(tmp_path, cmd):
    rows = [_AM.replace("3,,", "0,,"), _AM.replace("3,,", "-0.0,,")]
    outputs = []
    for order in (rows, rows[::-1]):
        result, out = _run(tmp_path, cmd, order)
        assert result.exit_code == 0, result.output
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize("options", [_LATEST, _RANGE, _EXACT])
def test_non_finite_result_in_selected_event_is_always_checked(tmp_path, options):
    rows = [_AM.replace("3,,", "nan,,"), _PM]
    for order in (rows, rows[::-1]):
        result, out = _run(tmp_path, "build-exceedance-event", order, *options)
        assert result.exit_code == 1, result.output
        assert "result_non_finite" in result.output, result.output
        with out.open(encoding="utf-8") as stream:
            [record] = csv.DictReader(stream)
        assert record["sample_id"] == "B"
        assert record["has_exceedance"] == "True"


@pytest.mark.parametrize("cmd,options", [
    ("build-max-result-dataset", ["--include-nd"]), ("build-exceedance-event", []),
    ("build-exceedance-event", _LATEST),
])
@pytest.mark.parametrize("left,right", [
    ("ND,,,1", "nd,,,1"), ("NA,,,1", "na,,,1"),
    ("ND,,ug/L,1", "nd,,ug/L,1"), ("<0.001,U,mg/L,0.001", "<1,U,ug/L,1"),
    ("1.234567890123,,ug/L,1", "0.001234567890123,,mg/L,0.001"),
])
def test_equivalent_tied_readings(tmp_path, cmd, options, left, right):
    rows = [_AM.replace("3,,ug/L,1", text) for text in (left, right)]
    outputs = []
    for order in (rows, rows[::-1]):
        result, out = _run(tmp_path, cmd, order, *options)
        assert result.exit_code == 0, result.output
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]


def test_precision_does_not_select_an_earlier_maximum(tmp_path):
    old = _AM.replace("6/15/2026", "6/1/2026").replace("3,,ug/L", "1.234567890123,,ug/L")
    newer = _PM.replace("7,,ug/L", "0.001234567890123,,mg/L")
    for rows in ([old, newer], [newer, old]):
        for cmd in ("build-exceedance-event", "build-max-result-dataset"):
            result, out = _run(tmp_path, cmd, rows)
            assert result.exit_code == 0, result.output
            with out.open(encoding="utf-8") as stream:
                [record] = csv.DictReader(stream)
            assert record.get("sample_id", record.get("max_sample_id")) == "B"
        summary = build_compliance_summary(list(csv.DictReader([_HEADER, *rows])))
        assert summary.records[0].max_event_date == "2026-06-15T16:00"


@pytest.mark.parametrize("levels", ["Lead: 15\n", "Benzene: 0\n"])
def test_no_ratio_cannot_break_same_day_conflicts(tmp_path, levels):
    result, out = _run(tmp_path, "build-exceedance-event", [_AM, _PM], levels=levels)
    assert result.exit_code == 1, result.output
    assert "conflicting" in result.output
    assert not out.exists()


@pytest.mark.parametrize("cmd", ["build-exceedance-event", "build-max-result-dataset"])
def test_unequal_scores_on_one_day_have_a_unique_maximum(tmp_path, cmd):
    for order in ([_AM, _PM], [_PM, _AM]):
        result, out = _run(tmp_path, cmd, order)
        assert result.exit_code == 0, result.output
        with out.open(encoding="utf-8") as stream:
            [record] = csv.DictReader(stream)
        assert record.get("sample_id", record.get("max_sample_id")) == "B"


@pytest.mark.parametrize("other", [
    "<2,U,ug/L,1", "<1,U,ug/L,2", "<1,U,ppm,1", "<text1,U,mg/L,1", "<1e307,U,mg/L,1",
])
def test_unresolved_nondetect_threshold_or_units_still_refuse(tmp_path, other):
    rows = [_AM.replace("3,,ug/L,1", text) for text in ("<0.001,U,mg/L,0.001", other)]
    result, out = _run(tmp_path, "build-exceedance-event", rows, *_LATEST)
    assert result.exit_code == 1
    assert "conflicting" in result.output
    assert not out.exists()


@pytest.mark.parametrize("reading", ["4.999999999999,,ug/L", "0.004999999999999,,mg/L"])
def test_comparing_maxima_does_not_round_up_to_a_screening_level(tmp_path, reading):
    rows = [_AM.replace("3,,ug/L", reading)]
    for cmd in ("build-exceedance-event", "build-max-result-dataset"):
        result, out = _run(tmp_path, cmd, rows)
        assert result.exit_code == 0, result.output
        with out.open(encoding="utf-8") as stream:
            [record] = csv.DictReader(stream)
        assert record["has_exceedance"] == "False"
    summary = build_compliance_summary(list(csv.DictReader([_HEADER, *rows])),
                                       screening_levels={"Benzene": 5})
    assert summary.records[0].max_value < 5


def test_precision_cannot_hide_a_conflict_in_one_event(tmp_path):
    rows = [_AM.replace("3,,", value + ",,") for value in ("4.999999999999", "5")]
    result, out = _run(tmp_path, "build-exceedance-event", rows, *_LATEST)
    assert result.exit_code == 1
    assert "conflicting" in result.output
    assert not out.exists()


@pytest.mark.parametrize("reading", ["0.004999999999999", "0.005000000000001"])
def test_result_equal_to_nested_level_keeps_csv_and_workbook_boundaries(tmp_path, reading):
    levels = f"GW: {{Benzene: {{value: {reading}, units: mg/L}}}}\n"
    rows = [_AM.replace("3,,ug/L", f"{reading},,mg/L")]
    for cmd in ("build-max-result-dataset", "build-exceedance-event"):
        result, out = _run(tmp_path, cmd, rows, levels=levels)
        assert result.exit_code == 0, result.output
        with out.open(encoding="utf-8") as stream:
            [record] = csv.DictReader(stream)
        # Both CSVs use >= for exceedances.
        assert record["has_exceedance"] == "True"
        assert record.get("result_value", record.get("max_result_value")) == record["screening_level"]

    result, out = _run(tmp_path, "build-compliance-table", rows, levels=levels)
    assert result.exit_code == 0, result.output
    # The compliance summary uses strict >.
    detail = load_workbook(out)["Detail"]
    assert detail["F2"].value is False
    assert detail["H2"].value == 0
    assert detail["C2"].value == detail["J2"].value


@pytest.mark.parametrize("cmd,options", [
    ("build-max-result-dataset", []), ("build-exceedance-event", []),
    ("build-exceedance-event", _LATEST),
])
@pytest.mark.parametrize("field,other", [
    ("SiteID", "S2"), ("ResultFraction", "Dissolved"), ("DepthTop_ft", "0.5"),
    ("DepthBottom_ft", "3"), ("DepthIntervalText", "deep"), ("Matrix", "SW"),
])
def test_tied_results_differing_by_one_sample_field_refuse(tmp_path, cmd, options, field, other):
    header = _HEADER + ",SiteID,DepthIntervalText,Matrix"
    row = _AM + ",S1,shallow,GW"
    values = row.split(",")
    values[header.split(",").index(field)] = other
    changed = ",".join(values)
    for rows in ([row, changed], [changed, row]):
        result, out = _run(tmp_path, cmd, rows, *options, header=header)
        assert result.exit_code == 1, result.output
        assert field in result.output
        assert not out.exists()


@pytest.mark.parametrize("cmd,options", [
    ("build-max-result-dataset", []), ("build-exceedance-event", []),
    ("build-exceedance-event", _LATEST), ("build-exceedance-event", _RANGE),
    ("build-exceedance-event", _EXACT),
])
def test_conflicting_rerun_keeps_earlier_file_and_replaces_qa_pass(tmp_path, cmd, options):
    qa = tmp_path / "QA.json"
    args = [*options, "--report", str(qa)]
    success, out = _run(tmp_path, cmd, [_AM], *args)
    assert success.exit_code == 0, success.output
    assert json.loads(qa.read_text(encoding="utf-8"))["status"] == "PASS"
    previous = out.read_bytes()

    failed, _ = _run(tmp_path, cmd, [_AM, _PM.replace("7,,", "3,,")], *args)
    assert failed.exit_code == 1, failed.output
    assert out.read_bytes() == previous
    report = json.loads(qa.read_text(encoding="utf-8"))
    assert report["status"] == "FAIL"
    assert report["counts_by_category"]["ERROR/report_selection_refused"] == 1
    assert report["counts_by_category"]["ERROR/report_stale_output"] == 1
    assert str(out) in failed.output
    assert "earlier" in failed.output


@pytest.mark.parametrize("cmd,options", [
    ("build-max-result-dataset", []), ("build-exceedance-event", []),
    ("build-exceedance-event", _LATEST), ("build-exceedance-event", _RANGE),
    ("build-compliance-table", []),
])
def test_shared_well_names_cannot_select_or_aggregate_across_sites(tmp_path, cmd, options):
    early = _PM.replace("2026-06-15", "2026-06-01") + ",S"
    later = _AM + ",U"
    for rows in ([early, later], [later, early]):
        result, out = _run(tmp_path, cmd, rows, *options, header=_HEADER + ",SiteID")
        assert result.exit_code == 1, result.output
        assert "SiteID" in result.output
        assert not out.exists()


def test_site_identity_checked_only_on_eligible_rows(tmp_path):
    rows = [_PM + ",S", _AM.replace("6/15/2026", "6/1/2026") + ",U",
            _AM.replace("W,A,", "W,A-TB,") + ",U"]
    result, out = _run(tmp_path, "build-exceedance-event", rows, *_EXACT,
                       header=_HEADER + ",SiteID")
    assert result.exit_code == 0, result.output
    with out.open(encoding="utf-8") as stream:
        assert next(csv.DictReader(stream))["sample_id"] == "B"
