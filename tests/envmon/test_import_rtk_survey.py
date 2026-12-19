import csv
from pathlib import Path

import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis
from autogis.core.common.qa import QACollector
from autogis.core.common.tabular import InputError
from autogis.core.envmon.import_rtk_survey import (
    RTKPoint, RTKColumnMap, parse_rtk_csv, assign_qa_flags,
)

_FIXTURES = Path(__file__).parent / "fixtures" / "rtk"
_BROADWATER_PATH = Path(r"C:\Users\ichbi\OneDrive\Desktop\AutoGIS\BroadWATER2059.csv")

_CSV_CONTENT = """\
PointID,Northing,Easting,Elevation_ft,FeatureCode,Description,HRMS_ft,VRMS_ft,FixType,CollectedAt,Operator
MW-01,4527893.12,293847.55,512.34,WELL,Monitoring Well,0.01,0.02,RTK_FIXED,2026-06-15,Alice
MW-02,4527750.00,293900.00,509.12,WELL,Monitoring Well,0.05,0.08,RTK_FLOAT,2026-06-15,Alice
INV001,4527800.00,293870.00,510.00,INV,Invalid high precision,0.50,0.80,AUTONOMOUS,2026-06-15,Alice
"""


def _write_csv(tmp_path, content=_CSV_CONTENT):
    p = tmp_path / "rtk.csv"
    p.write_text(content, encoding="utf-8")
    return p


def test_parse_rtk_csv_count(tmp_path):
    points = parse_rtk_csv(_write_csv(tmp_path))
    assert len(points) == 3


def test_parse_rtk_csv_northing(tmp_path):
    points = parse_rtk_csv(_write_csv(tmp_path))
    assert abs(points[0].northing - 4527893.12) < 0.001


def test_parse_rtk_csv_point_id(tmp_path):
    points = parse_rtk_csv(_write_csv(tmp_path))
    assert points[0].point_id == "MW-01"


def test_assign_qa_flags_fixed_no_flags(tmp_path):
    points = parse_rtk_csv(_write_csv(tmp_path))
    mw01 = next(p for p in points if p.point_id == "MW-01")
    flags = assign_qa_flags(mw01, hrms_threshold_ft=0.03, vrms_threshold_ft=0.05)
    assert flags == []


def test_assign_qa_flags_poor_hrms(tmp_path):
    points = parse_rtk_csv(_write_csv(tmp_path))
    mw02 = next(p for p in points if p.point_id == "MW-02")
    flags = assign_qa_flags(mw02, hrms_threshold_ft=0.03, vrms_threshold_ft=0.05)
    assert "hrms_exceeds_threshold" in flags


def test_assign_qa_flags_autonomous_fix(tmp_path):
    points = parse_rtk_csv(_write_csv(tmp_path))
    inv = next(p for p in points if p.point_id == "INV001")
    flags = assign_qa_flags(inv, hrms_threshold_ft=0.10, vrms_threshold_ft=0.10)
    assert "fix_type_not_rtk" in flags


def test_custom_column_map(tmp_path):
    content = "ID,Y,X,Z,Code\nMW-01,4527893.12,293847.55,512.34,WELL\n"
    p = tmp_path / "custom.csv"
    p.write_text(content, encoding="utf-8")
    cm = RTKColumnMap(point_id="ID", northing="Y", easting="X",
                      elevation_ft="Z", feature_code="Code")
    points = parse_rtk_csv(p, column_map=cm)
    assert len(points) == 1
    assert points[0].northing == 4527893.12


def test_import_rtk_survey_in_help():
    result = CliRunner().invoke(autogis, ["envmon", "--help"])
    assert "import-rtk-survey" in result.output


# --------------------------------------------------------------------------
# Headerless format detection (2026-07-03 design)
# --------------------------------------------------------------------------

_HEADERLESS_5COL_CONFIDENT = """\
1,558281.5482,2206038.3110,3224.0823,PT-1
2,558300.1200,2206050.4400,3225.1000,PT-2
"""

_HEADERLESS_5COL_AMBIGUOUS = """\
1,555000.12,545000.34,510.50,PT-1
2,556000.00,546000.00,511.00,PT-2
"""

_HEADERLESS_MALFORMED_7COL = """\
1,558281.5482,2206038.3110,3224.0823,PT-1,extra1,extra2
"""


def _write(tmp_path, name, content):
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


def test_headerless_5col_is_not_treated_as_header(tmp_path):
    points = parse_rtk_csv(_write(tmp_path, "hl5.csv", _HEADERLESS_5COL_CONFIDENT))
    assert len(points) == 2


def test_headerless_5col_confident_order_and_warning(tmp_path):
    qa = QACollector()
    points = parse_rtk_csv(_write(tmp_path, "hl5.csv", _HEADERLESS_5COL_CONFIDENT), qa=qa)
    assert points[0].point_id == "1"
    assert points[0].easting == pytest.approx(558281.5482)
    assert points[0].northing == pytest.approx(2206038.3110)
    assert points[0].description == "PT-1"
    assert any(r.category == "guessed_coord_order" for r in qa.records)


def test_headerless_5col_ambiguous_magnitude_raises(tmp_path):
    p = _write(tmp_path, "amb.csv", _HEADERLESS_5COL_AMBIGUOUS)
    with pytest.raises(ValueError, match="--format"):
        parse_rtk_csv(p)


def test_headerless_5col_explicit_pnezd_bypasses_guess(tmp_path):
    p = _write(tmp_path, "amb.csv", _HEADERLESS_5COL_AMBIGUOUS)
    qa = QACollector()
    points = parse_rtk_csv(p, coord_format="pnezd", qa=qa)
    assert points[0].northing == pytest.approx(555000.12)
    assert points[0].easting == pytest.approx(545000.34)
    assert not any(r.category == "guessed_coord_order" for r in qa.records)


def test_headerless_5col_explicit_penzd_bypasses_guess(tmp_path):
    p = _write(tmp_path, "amb.csv", _HEADERLESS_5COL_AMBIGUOUS)
    points = parse_rtk_csv(p, coord_format="penzd")
    assert points[0].easting == pytest.approx(555000.12)
    assert points[0].northing == pytest.approx(545000.34)


def test_headerless_11col_extended_layout():
    points = parse_rtk_csv(_FIXTURES / "extended_11col_sample.csv")
    assert len(points) == 1
    pt = points[0]
    assert pt.point_id == "1"
    assert pt.easting == pytest.approx(558281.5482)
    assert pt.northing == pytest.approx(2206038.3110)
    assert pt.elevation_ft == pytest.approx(3224.0823)
    assert pt.description == "MW-5R"
    assert pt.hrms_ft == pytest.approx(0.011)
    assert pt.vrms_ft == pytest.approx(0.019)
    assert pt.pdop == pytest.approx(1.2)
    assert pt.satellites == 22
    assert pt.fix_type == "RTK_FIXED"  # normalized from "FIXED"
    assert pt.collected_at == "14:23:10"


def test_fix_type_normalization_variants(tmp_path):
    content = (
        "1,558281.55,2206038.31,3224.08,A,,,,,FIXED,\n"
        "2,558290.55,2206040.31,3225.08,B,,,,,float,\n"
        "3,558295.55,2206045.31,3226.08,C,,,,,nrtk,\n"
        "4,558298.55,2206048.31,3227.08,D,,,,,DGPS,\n"
    )
    points = parse_rtk_csv(_write(tmp_path, "fix.csv", content))
    assert points[0].fix_type == "RTK_FIXED"
    assert points[1].fix_type == "RTK_FLOAT"
    assert points[2].fix_type == "NETWORK_RTK"
    assert points[3].fix_type == "DGPS"
    assert "fix_type_not_rtk" in assign_qa_flags(points[3])
    assert assign_qa_flags(points[0]) == []


def test_extra_columns_override_non_11col(tmp_path):
    content = "1,558281.55,2206038.31,3224.08,PT-1,0.02,0.03\n"
    p = _write(tmp_path, "custom7.csv", content)
    points = parse_rtk_csv(p, extra_columns=["hrms_ft", "vrms_ft"])
    assert points[0].hrms_ft == pytest.approx(0.02)
    assert points[0].vrms_ft == pytest.approx(0.03)


def test_extra_columns_count_mismatch_raises_not_silently_drops(tmp_path):
    # File has 2 trailing columns (0.02, 0.03); naming only 1 must not
    # silently discard the other -- it must error.
    content = "1,558281.55,2206038.31,3224.08,PT-1,0.02,0.03\n"
    p = _write(tmp_path, "custom7.csv", content)
    with pytest.raises(ValueError, match="count must match"):
        parse_rtk_csv(p, extra_columns=["hrms_ft"])


def test_non_numeric_coordinate_row_raises_with_row_context(tmp_path):
    # Row 2 has the correct column count but a non-numeric coordinate cell
    # (a plausible transcription error). Must name the row, not just
    # surface Python's bare "could not convert string to float" message.
    content = (
        "1,558281.5482,2206038.3110,3224.0823,PT-1\n"
        "2,N/A,2206050.4400,3225.1000,PT-2\n"
    )
    p = _write(tmp_path, "badnum.csv", content)
    with pytest.raises(ValueError, match=r"row 2"):
        parse_rtk_csv(p)


def test_ragged_row_raises_clear_error_not_indexerror(tmp_path):
    # Row 2 is missing its trailing description column -- a realistic
    # field-data typo (dropped trailing comma). Must not crash with a raw
    # IndexError; must raise a clear, catchable ValueError instead.
    content = (
        "1,558281.5482,2206038.3110,3224.0823,PT-1\n"
        "2,558300.1200,2206050.4400\n"
    )
    p = _write(tmp_path, "ragged.csv", content)
    with pytest.raises(ValueError, match="ragged"):
        parse_rtk_csv(p)


def test_extra_columns_unrecognized_field_raises(tmp_path):
    content = "1,558281.55,2206038.31,3224.08,PT-1,0.02\n"
    p = _write(tmp_path, "custom6.csv", content)
    with pytest.raises(ValueError, match="unrecognized"):
        parse_rtk_csv(p, extra_columns=["bogus_field"])


def test_extra_columns_noop_on_5col_with_warning(tmp_path):
    p = _write(tmp_path, "hl5.csv", _HEADERLESS_5COL_CONFIDENT)
    qa = QACollector()
    points = parse_rtk_csv(p, extra_columns=["hrms_ft"], qa=qa)
    assert len(points) == 2
    assert any("no extra columns" in r.message.lower() or "nothing to map" in r.message.lower()
               for r in qa.records)


def test_malformed_column_count_no_extra_columns_raises(tmp_path):
    p = _write(tmp_path, "bad7.csv", _HEADERLESS_MALFORMED_7COL)
    with pytest.raises(ValueError, match="--extra-columns"):
        parse_rtk_csv(p)


def test_headered_csv_ignores_format_and_extra_columns_with_warning(tmp_path):
    qa = QACollector()
    points = parse_rtk_csv(_write_csv(tmp_path), coord_format="pnezd",
                            extra_columns=["hrms_ft"], qa=qa)
    assert len(points) == 3
    assert any(r.category == "format_options_ignored" for r in qa.records)


@pytest.mark.skipif(not _BROADWATER_PATH.exists(),
                    reason="real fixture only available on the dev machine "
                          "(C:\\Users\\ichbi\\OneDrive\\Desktop\\AutoGIS\\BroadWATER2059.csv)")
def test_broadwater_real_fixture_12_points():
    points = parse_rtk_csv(_BROADWATER_PATH)
    assert len(points) == 12
    # Count alone doesn't catch a Northing/Easting swap -- assert the actual
    # confirmed-real values for row 1 (MW-5R), the exact regression this
    # feature exists to prevent.
    mw5r = points[0]
    assert mw5r.point_id == "1"
    assert mw5r.description == "MW-5R"
    assert mw5r.easting == pytest.approx(558281.5482)
    assert mw5r.northing == pytest.approx(2206038.3110)


# --------------------------------------------------------------------------
# import_rtk_survey() GDB writes, via a fake arcpy (2026-07-10: the real bug
# was a silent no-op when the tables were missing while the CLI still
# printed "Imported N points").
# --------------------------------------------------------------------------

class _FakeCursor:
    def __init__(self, sink):
        self._sink = sink

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def insertRow(self, row):
        self._sink.append(row)


def _install_fake_arcpy(monkeypatch, existing_tables):
    """sys.modules['arcpy'] fake; returns row and cursor-field sinks."""
    import sys
    import types
    raw_rows, qa_rows = [], []
    cursor_fields = {}
    fake = types.ModuleType("arcpy")
    fake.Exists = lambda path: Path(path).name in existing_tables

    def insert_cursor(table, fields):
        name = Path(table).name
        cursor_fields[name] = fields
        return _FakeCursor(raw_rows if name == "SurveyPoints_Raw" else qa_rows)

    fake.da = types.SimpleNamespace(InsertCursor=insert_cursor)
    monkeypatch.setitem(sys.modules, "arcpy", fake)
    return raw_rows, qa_rows, cursor_fields


def test_import_rtk_survey_raises_when_tables_missing(tmp_path, monkeypatch):
    from autogis.core.envmon.import_rtk_survey import import_rtk_survey
    _install_fake_arcpy(monkeypatch, existing_tables=set())
    points = parse_rtk_csv(_write_csv(tmp_path))
    with pytest.raises(RuntimeError, match="upgrade-schema"):
        import_rtk_survey(str(tmp_path / "x.gdb"), "SITE", "B1", points)


def test_import_rtk_survey_missing_error_names_both_tables(tmp_path, monkeypatch):
    from autogis.core.envmon.import_rtk_survey import import_rtk_survey
    _install_fake_arcpy(monkeypatch, existing_tables={"SurveyPoints_Raw"})
    points = parse_rtk_csv(_write_csv(tmp_path))
    with pytest.raises(RuntimeError, match="SurveyPoints_QA"):
        import_rtk_survey(str(tmp_path / "x.gdb"), "SITE", "B1", points)


def test_import_rtk_survey_writes_raw_and_qa_rows(tmp_path, monkeypatch):
    from autogis.core.envmon.import_rtk_survey import import_rtk_survey
    raw_rows, qa_rows, cursor_fields = _install_fake_arcpy(
        monkeypatch, existing_tables={"SurveyPoints_Raw", "SurveyPoints_QA"})
    points = parse_rtk_csv(_write_csv(tmp_path))
    import_rtk_survey(str(tmp_path / "x.gdb"), "SITE", "B1", points)
    assert len(raw_rows) == 3
    assert len(qa_rows) == 3
    assert cursor_fields["SurveyPoints_Raw"][:2] == ["SiteID", "BatchID"]
    assert cursor_fields["SurveyPoints_QA"][:2] == ["SiteID", "BatchID"]
    assert all(row[:2] == ["SITE", "B1"] for row in raw_rows + qa_rows)
    statuses = {row[2]: row[3] for row in qa_rows}
    assert statuses["MW-01"] == "PASS"       # clean RTK_FIXED point
    assert statuses["INV001"] == "FAIL"      # AUTONOMOUS fix + bad RMS


@pytest.mark.parametrize("rows,match", [
    ("1,500000.0,2000000.0,10.0,MW\n2,500010.0,2000010.0,nan,MW\n",
     "row 2: Elevation: 'nan' is not a finite number"),
    # row 1 must still be taken as data, not as a header with no points
    ("1,nan,2000000.0,10.0,MW\n2,500010.0,2000010.0,11.0,MW\n",
     "row 1: Coord1: 'nan' is not a finite number"),
    ("1,500000.0,2000000.0,inf,MW\n2,500010.0,2000010.0,11.0,MW\n",
     "row 1: Elevation: 'inf' is not a finite number"),
])
def test_non_finite_headerless_coordinate_raises(tmp_path, rows, match):
    """S5: nan/inf is not a coordinate (it used to import as NaN or inf)."""
    p = tmp_path / "pnezd.csv"
    p.write_text(rows, encoding="utf-8")
    with pytest.raises(InputError, match=match):
        parse_rtk_csv(p)


@pytest.mark.parametrize("index,label", [(1, "Coord1"), (2, "Coord2"), (3, "Elevation")])
@pytest.mark.parametrize("bad", ["abc", "", "nan", "inf"])
def test_headerless_bad_first_coordinate_is_data(tmp_path, index, label, bad):
    row = ["1", "500000", "2000000", "10", "MW"]
    row[index] = bad
    path = _write_csv(tmp_path, ",".join(row) + "\n2,500010,2000010,11,MW\n")
    with pytest.raises(InputError, match=f"row 1: {label}") as err:
        parse_rtk_csv(path, qa=QACollector())
    assert err.value.path == path


def test_headerless_point_id_and_description_can_match_column_names(tmp_path):
    p = _write_csv(tmp_path, "PointID,500000,2000000,10,Northing\n")
    [pt] = parse_rtk_csv(p)
    assert (pt.point_id, pt.description) == ("PointID", "Northing")


def test_headerless_metadata_can_match_all_four_column_names(tmp_path):
    p = _write_csv(tmp_path, "PointID,500000,2000000,10,Northing,Easting,Elevation_ft\n"
                   "2,500010,2000010,11,4,5,6\n")
    first, second = parse_rtk_csv(p, extra_columns=["operator", "feature_code"])
    assert (first.point_id, first.operator, first.feature_code) == ("PointID", "Easting", "Elevation_ft")
    assert (second.northing, second.easting, second.elevation_ft) == (2000010, 500010, 11)
    with pytest.raises(InputError, match="--extra-columns"):
        parse_rtk_csv(p)


@pytest.mark.parametrize("coords", ["abc,2000000,10", "nan,inf,bad", "nan,inf,-inf"])
def test_invalid_first_coordinate_with_header_names_in_metadata(tmp_path, coords):
    p = _write_csv(tmp_path, f"PointID,{coords},Northing,Easting,Elevation_ft\n"
                   "2,500010,2000010,11,4,5,6\n")
    with pytest.raises(InputError, match="row 1: Coord1"):
        parse_rtk_csv(p, extra_columns=["operator", "feature_code"])


def test_reordered_header_can_have_only_optional_labels_in_columns_2_to_4(tmp_path):
    p = _write_csv(tmp_path, "PointID,Description,Operator,FeatureCode,Easting,Northing,Elevation_ft\n"
                   "A,Well,Sam,MW,1,2,3\n")
    [pt] = parse_rtk_csv(p)
    assert (pt.point_id, pt.northing, pt.easting, pt.elevation_ft) == ("A", 2, 1, 3)


def test_bad_first_elevation_is_located_even_if_order_is_ambiguous(tmp_path):
    p = _write_csv(tmp_path, "1,10,20,abc,MW\n2,15,24,90,MW\n")
    with pytest.raises(InputError, match="row 1: Elevation"):
        parse_rtk_csv(p)


_HEADER = "PointID,Northing,Easting,Elevation_ft,Description\n"


def test_headered_rejections_name_point_and_physical_line_once_per_row(tmp_path):
    p = _write_csv(tmp_path, _HEADER + 'A,1,2,3,"two\nlines"\n\n'
                   "B,inf,2,nan\nC,1,abc,3\nD,1,2\nE,1,2,nan\nF,4,5,6\n")
    qa = QACollector()
    assert [pt.point_id for pt in parse_rtk_csv(p, qa=qa)] == ["A", "F"]
    assert len(qa.records) == 4
    for rec, (pid, line, column, reason) in zip(qa.records, [
        ("B", 5, "Northing", "not a finite number"),
        ("C", 6, "Easting", "not a number"),
        ("D", 7, "Elevation_ft", "blank value"),
        ("E", 8, "Elevation_ft", "not a finite number"),
    ]):
        assert (rec.severity, rec.category) == ("WARNING", "invalid_rtk_coordinate")
        assert f"PointID '{pid}'" in rec.message
        assert f"line {line}, column '{column}'" in rec.message
        assert reason in rec.message


def test_headered_without_collector_cannot_silently_drop_a_point(tmp_path):
    p = _write_csv(tmp_path, _HEADER + "A,1,2,3\nB,inf,2,3\n")
    with pytest.raises(InputError, match="not a finite number") as err:
        parse_rtk_csv(p)
    assert (err.value.path, err.value.row, err.value.column) == (p, 3, "Northing")


def test_headered_all_rejected_keeps_first_error_and_every_warning(tmp_path):
    qa = QACollector()
    p = _write_csv(tmp_path, _HEADER + "A,abc,2,3\nB,1,2,nan\n")
    with pytest.raises(InputError, match="no valid points") as err:
        parse_rtk_csv(p, qa=qa)
    assert (err.value.path, err.value.row, err.value.column) == (p, 2, "Northing")
    assert all(s in str(err.value) for s in ("'A'", "line 2", "Northing", "abc"))
    assert len(qa.records) == 2


@pytest.mark.parametrize("body,reason", [
    ("PointID,Northing,Elevation_ft\nA,1,2\n", "missing required column.*Easting"),
    ("Northing,Easting,Elevation_ft\n1,2,3\n", "missing required column.*PointID"),
    ("name,value\nA,1\n", "column"),
    (" \t\n", "no valid points"),
    (_HEADER, "no valid points"),
])
def test_nonempty_invalid_survey_is_an_input_error(tmp_path, body, reason):
    with pytest.raises(InputError, match=reason):
        parse_rtk_csv(_write_csv(tmp_path, body), qa=QACollector())


def test_empty_survey_still_reads_as_empty(tmp_path):
    assert parse_rtk_csv(_write_csv(tmp_path, "")) == []


@pytest.mark.parametrize("encoding,warnings", [("utf-8-sig", []), ("cp1252", ["input_encoding"])])
def test_reordered_custom_header_preserves_encoding_and_optional_numbers(tmp_path, encoding, warnings):
    cm = RTKColumnMap(point_id="ID", northing="Y", easting="X", elevation_ft="Z")
    p = tmp_path / "custom.csv"
    p.write_bytes("Z, X ,ID,Y,HRMS_ft,VRMS_ft\n3,2,µ1,1,nan,bad\n4,2,µ2,,,\n".encode(encoding))
    qa = QACollector()
    [pt] = parse_rtk_csv(p, column_map=cm, qa=qa)
    assert (pt.point_id, pt.northing, pt.easting, pt.elevation_ft) == ("µ1", 1, 2, 3)
    assert pt.hrms_ft is pt.vrms_ft is None
    assert [r.category for r in qa.records] == warnings + ["invalid_rtk_coordinate"]
    assert "column 'Y'" in qa.records[-1].message


def test_import_cli_warns_and_writes_only_valid_points(tmp_path, monkeypatch):
    raw, qa, _ = _install_fake_arcpy(monkeypatch, {"SurveyPoints_Raw", "SurveyPoints_QA"})
    p = _write_csv(tmp_path, _HEADER + "A,1,2,3\nB,inf,2,3\n")
    result = CliRunner().invoke(autogis, [
        "envmon", "import-rtk-survey", str(p), "--site", "S", "--gdb", str(tmp_path / "x.gdb")])
    assert result.exit_code == 0, result.output
    assert "[WARNING] invalid_rtk_coordinate" in result.output and "'B'" in result.output
    assert [r[2] for r in raw] == [r[2] for r in qa] == ["A"]


@pytest.mark.parametrize("body", ["1,abc,2000000,10,MW\n2,500010,2000010,11,MW\n",
                                  _HEADER + "B,abc,2,3\n"])
@pytest.mark.parametrize("command", ["import-rtk-survey", "survey-to-well-elevation"])
def test_bad_survey_stops_before_gdb_access(tmp_path, monkeypatch, command, body):
    _install_fake_arcpy(monkeypatch, set())
    monkeypatch.setattr("autogis.runtime.sessions.arcpy_env", lambda: pytest.fail("GDB access"))
    monkeypatch.setattr("autogis.core.envmon.import_rtk_survey.import_rtk_survey",
                        lambda *args: pytest.fail("import writer invoked"))
    result = CliRunner().invoke(autogis, [
        "envmon", command, str(_write_csv(tmp_path, body)), "--site", "S",
        "--gdb", str(tmp_path / "x.gdb")])
    assert result.exit_code == 1 and "Error:" in result.output
    assert "abc" in result.output


def test_headerless_rejection_reports_id_and_physical_line(tmp_path):
    p = _write_csv(tmp_path, 'A,1,2,3,"two\nlines"\n\nB,4,abc,6,MW\n')
    with pytest.raises(InputError, match="PointID 'B'") as err:
        parse_rtk_csv(p, qa=QACollector())
    assert (err.value.row, err.value.column) == (4, "Coord2")


def test_header_can_include_numeric_extra_label(tmp_path):
    p = _write_csv(tmp_path, "PointID,1,Northing,Easting,Elevation_ft\nA,job,11,22,33\n")
    [pt] = parse_rtk_csv(p)
    assert pt.northing == 11


def test_explicit_numeric_column_label_is_honored(tmp_path):
    p = _write_csv(tmp_path, "PointID,1,Easting,Elevation_ft\nA,11,22,33\n")
    [pt] = parse_rtk_csv(p, column_map=RTKColumnMap(northing="1"))
    assert pt.northing == 11


@pytest.mark.parametrize("labels", ["Job,Crew,Zone", "1,Job,Crew", "1,2,Crew"])
def test_headered_extra_metadata_does_not_hide_required_columns(tmp_path, labels):
    p = _write_csv(tmp_path, f"PointID,{labels},Northing,Easting,Elevation_ft\n"
                   "A,west,site,sam,11,22,33\n")
    [point] = parse_rtk_csv(p)
    assert (point.point_id, point.elevation_ft) == ("A", 33)
