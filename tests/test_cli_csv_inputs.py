"""CSV inputs that pass ``click.Path(exists=True)`` but cannot be read -- a
directory, a non-UTF-8 file -- are a clean CLI error, not a traceback (#573).
"""
import csv
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis


@pytest.mark.parametrize(("command", "flag", "csv_body"), [
    (
        "drone-checkpoint-qa", "--checkpoints",
        "gcp_id,expected_x,expected_y,expected_z,measured_x,measured_y,measured_z\n"
        "GCP-1,1,2,3,1,2,3\n",
    ),
    (
        "rtk-control-check", "--control-points",
        "control_id,published_x,published_y,published_z,surveyed_x,surveyed_y,surveyed_z\n"
        "CP-1,1,2,3,1,2,3\n",
    ),
])
def test_checkpoint_commands_accept_utf8_bom_csv(tmp_path, command, flag, csv_body):
    csv_path = tmp_path / "excel-export.csv"
    csv_path.write_text(csv_body, encoding="utf-8-sig")

    result = CliRunner().invoke(autogis, ["envmon", command, flag, str(csv_path)])
    assert result.exit_code == 0, result.output
    assert "Overall: PASS" in result.output


def _bad_inputs(tmp_path):
    a_dir = tmp_path / "a dir é"
    a_dir.mkdir()
    latin1 = tmp_path / "latin1.csv"
    latin1.write_bytes(b"sample_id,qc_type\n\xff\xfe,trip_blank\n")
    return a_dir, latin1


@pytest.mark.parametrize("argv", [
    ["envmon", "generate-qc-summary", "--results"],
    ["envmon", "build-gwe-event", "--event-date", "2025-01-01",
     "--water-levels"],
])
def test_unreadable_csv_input_is_a_clean_error(tmp_path, argv):
    huge_field = tmp_path / "huge.csv"  # csv.Error past the 131072-char limit (#678)
    huge_field.write_text('a\n"' + "x" * 200_000 + '"\n', encoding="utf-8")
    a_dir, latin1 = _bad_inputs(tmp_path)
    for bad in (a_dir, huge_field):
        result = CliRunner().invoke(
            autogis, argv + [str(bad), "--out", str(tmp_path / "o.out")])
        assert result.exit_code == 1, result.output
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit)
        assert result.output.startswith("Error: ") and str(bad) in result.output
    # A non-UTF-8 export is read as Windows-1252 and says so (tabular.read_rows).
    result = CliRunner().invoke(
        autogis, argv + [str(latin1), "--out", str(tmp_path / "o.out")])
    assert "input_encoding" in result.output, result.output


def test_generate_qc_summary_rejects_a_directory_out(tmp_path):
    results = tmp_path / "r.csv"
    results.write_text("sample_id,qc_type\n", encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "generate-qc-summary", "--results", str(results),
        "--out", str(tmp_path)])
    assert result.exit_code == 2, result.output
    assert result.exception is None or isinstance(result.exception,
                                                  SystemExit)


def test_batch_import_workbooks_bad_inputs_are_clean_errors(tmp_path):
    """#601: a bad --manifest / --analytes / --screening was a traceback."""
    a_dir, latin1 = _bad_inputs(tmp_path)
    wrong_cols = tmp_path / "wrong.csv"
    wrong_cols.write_text("foo,bar\n1,2\n", encoding="utf-8")
    broken_yaml = tmp_path / "broken.yaml"
    broken_yaml.write_text("a: [\n", encoding="utf-8")
    manifest = tmp_path / "m.csv"
    manifest.write_text("workbook_path,profile_path,site_id\nx.xlsx,p.yaml,S1\n",
                        encoding="utf-8")
    cases = [(["--manifest", str(p)], p) for p in (a_dir, latin1, wrong_cols)]
    cases += [(["--manifest", str(manifest), opt, str(p)], p)
              for opt in ("--analytes", "--screening")
              for p in (a_dir, latin1, broken_yaml)]
    for args, bad in cases:
        result = CliRunner().invoke(autogis, [
            "envmon", "batch-import-workbooks", *args,
            "--output-dir", str(tmp_path / "out")])
        assert result.exit_code == 1, (args, result.output)
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit), args
        assert result.output.startswith("Error:") and str(bad) in result.output


@pytest.mark.parametrize("argv", [
    ["envmon", "drone-checkpoint-qa", "--checkpoints"],
    ["envmon", "rtk-control-check", "--control-points"],
])
def test_checkpoint_csv_bad_input_is_a_clean_error(tmp_path, argv):
    """#595: unreadable files and malformed rows exit 1 with a message."""
    id_col = "gcp_id" if "drone" in argv[1] else "control_id"
    cols = (["expected_x", "expected_y", "expected_z", "measured_x", "measured_y",
             "measured_z"] if id_col == "gcp_id" else
            ["published_x", "published_y", "published_z", "surveyed_x",
             "surveyed_y", "surveyed_z"])
    header = ",".join([id_col, *cols]) + "\n"
    wrong_columns = tmp_path / "wrong.csv"
    wrong_columns.write_text("a,b\n1,2\n", encoding="utf-8")
    short_row = tmp_path / "short.csv"
    short_row.write_text(header + "P1,1,2\n", encoding="utf-8")
    after_blank = tmp_path / "blank.csv"
    after_blank.write_text(header + "\nP2,1,2,3,1,2,x\n", encoding="utf-8")
    not_finite = tmp_path / "nan.csv"
    not_finite.write_text(header + "P3,1,2,3,nan,2,3\n", encoding="utf-8")
    huge_field = tmp_path / "huge.csv"  # over csv's 131072-char field limit
    huge_field.write_text(header + '"' + "x" * 200_000 + '"\n', encoding="utf-8")
    a_dir, _ = _bad_inputs(tmp_path)
    for bad, expected in [(a_dir, "Error: "), (huge_field, "line 2"),
                          (wrong_columns, "missing required column"),
                          (short_row, f"column '{cols[2]}': {id_col} 'P1': blank"),
                          (after_blank, f"column '{cols[5]}': {id_col} 'P2'"),
                          (not_finite, f"column '{cols[3]}': {id_col} 'P3'")]:
        result = CliRunner().invoke(autogis, argv + [str(bad)])
        assert result.exit_code == 1, result.output
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit)
        assert expected in result.output and str(bad) in result.output


@pytest.mark.parametrize("argv,body", [
    (["drone-checkpoint-qa", "--checkpoints", "{f}"],
     "gcp_id,expected_x,expected_y,expected_z,measured_x,measured_y,measured_z\n"
     "GCP-µ,1,2,3,1,2,3\n"),
    (["rtk-control-check", "--control-points", "{f}"],
     "control_id,published_x,published_y,published_z,surveyed_x,surveyed_y,surveyed_z\n"
     "CP-µ,1,2,3,1,2,3\n"),
    (["select-soil-intervals", "--results-csv", "{f}", "--out", "{o}.csv"],
     "LocationID,TopDepthFt,BottomDepthFt,AnalyteName,ResultValue\nSB-µ,0,2,Lead,5\n"),
    (["validate-rtk-survey", "{f}"],
     "PointID,Northing,Easting,Elevation_ft,Description\nµ1,100,200,10,MW\n"),
    (["validate-rtk-survey", "{f}"],
     "1,500000.0,2000000.0,10.0,MW µ\n2,500010.0,2000010.0,11.0,MW\n"),
    (["ingest-reviewer-comments", "{f}", "--out", "{o}.csv"],
     "figure,comment\nFig 1,µ label\n"),
    (["export-survey-cad", "{f}", "--feature-code-map", "{y}", "--output-dir", "{o}"],
     "PointID,Northing,Easting,Elevation_ft,FeatureCode\nµ1,100,200,10,MW\n"),
    (["survey-to-well-elevation", "{f}", "--wells-csv", "{w}", "--site", "S1"],
     "PointID,Northing,Easting,Elevation_ft,FeatureCode\nMW-1,100,200,10,MW µ\n"),
])
def test_windows_1252_importer_input_is_read_with_a_warning(tmp_path, argv, body):
    """S5: importers read a cp1252 export and say so (input_encoding)."""
    f = tmp_path / "cp1252.csv"
    f.write_bytes(body.encode("cp1252"))
    y = tmp_path / "codes.yaml"
    y.write_text("MW: MonitoringWells\n", encoding="utf-8")
    w = tmp_path / "wells.csv"
    w.write_text("well_id\nMW-1\n", encoding="utf-8")
    args = [a.format(f=f, o=tmp_path / "out", y=y, w=w) for a in argv]
    result = CliRunner().invoke(autogis, ["envmon", *args])
    assert not isinstance(result.exception, Exception) or isinstance(
        result.exception, SystemExit), result.output
    assert "input_encoding" in result.output, result.output


_RTK_HEADER = "PointID,Northing,Easting,Elevation_ft,FeatureCode\n"
_RTK_BAD = "MW-2,abc,2000000,10,MW\n"
_RTK_GOOD = "MW-1,500010,2000010,11,MW\n"


@pytest.mark.parametrize("args,exit_code,status", [
    ([], 1, "FAIL"), (["--fail-on", "warning"], 1, "FAIL"),
    (["--fail-on", "error"], 0, "WARNING"),
])
def test_validate_rtk_rejected_point_in_report_and_exit_policy(tmp_path, args, exit_code, status):
    survey = tmp_path / "rtk.csv"
    survey.write_text(_RTK_HEADER + _RTK_BAD + _RTK_GOOD, encoding="utf-8")
    report = tmp_path / "qa.json"
    result = CliRunner().invoke(autogis, [
        "envmon", "validate-rtk-survey", str(survey), "--report", str(report), *args])
    assert result.exit_code == exit_code, result.output
    assert f"Status: {status}" in result.output
    assert "[WARNING] invalid_rtk_coordinate" in result.output and "'MW-2'" in result.output
    summary = json.loads(report.read_text(encoding="utf-8"))
    assert summary["status"] == "WARNING"
    assert summary["counts_by_category"]["WARNING/invalid_rtk_coordinate"] == 1


@pytest.mark.parametrize("command", ["survey-to-well-elevation", "export-survey-cad"])
def test_rtk_plan_and_export_warn_and_keep_only_valid_points(tmp_path, command):
    survey = tmp_path / "rtk.csv"
    survey.write_text(_RTK_HEADER + _RTK_BAD + _RTK_GOOD, encoding="utf-8")
    report = tmp_path / "qa.md"
    if command == "survey-to-well-elevation":
        wells = tmp_path / "wells.csv"
        wells.write_text("LocationID\nMW-1\nMW-2\n", encoding="utf-8")
        args = ["--site", "S", "--wells-csv", str(wells)]
    else:
        codes = tmp_path / "codes.yml"
        codes.write_text("MW: Wells\n", encoding="utf-8")
        args = ["--feature-code-map", str(codes), "--output-dir", str(tmp_path / "cad")]
    result = CliRunner().invoke(autogis, [
        "envmon", command, str(survey), *args, "--report", str(report)])
    assert result.exit_code == 0, result.output
    assert "[WARNING] invalid_rtk_coordinate" in result.output and "'MW-2'" in result.output
    md = report.read_text(encoding="utf-8")
    assert "Overall status: **WARNING**" in md and "Status: WARNING" in result.output
    assert "invalid_rtk_coordinate" in md and "'MW-2'" in md
    if command == "survey-to-well-elevation":
        assert "Updates: 1" in result.output and "MW-1: 11.000 ft" in result.output
    else:
        with (tmp_path / "cad" / "Wells.csv").open(encoding="utf-8") as f:
            assert [r["point_id"] for r in csv.DictReader(f)] == ["MW-1"]


def test_rtk_duplicate_point_ids_still_reach_validation(tmp_path):
    survey = tmp_path / "rtk.csv"
    survey.write_text(_RTK_HEADER + _RTK_GOOD * 2, encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "validate-rtk-survey", str(survey), "--fail-on", "error"])
    assert result.exit_code == 0 and "Status: PASS" in result.output
    assert "[WARNING] duplicate_point_id" in result.output and "1/2 points" in result.output


@pytest.mark.parametrize("body", [_RTK_BAD + _RTK_GOOD, _RTK_HEADER + _RTK_BAD,
                                  _RTK_HEADER, "", "name,value\nA,1\n"])
@pytest.mark.parametrize("command", ["validate-rtk-survey", "export-survey-cad"])
def test_invalid_rtk_file_never_passes_or_creates_export(tmp_path, command, body):
    survey = tmp_path / "rtk.csv"
    survey.write_text(body, encoding="utf-8")
    out = tmp_path / "cad"
    args = []
    if command == "export-survey-cad":
        codes = tmp_path / "codes.yml"
        codes.write_text("MW: Wells\n", encoding="utf-8")
        args = ["--feature-code-map", str(codes), "--output-dir", str(out)]
    result = CliRunner().invoke(autogis, ["envmon", command, str(survey), *args])
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit), result.output
    assert "Error:" in result.output and str(survey) in result.output
    assert "Status: PASS" not in result.output and not out.exists()


def test_batch_import_workbooks_ragged_or_empty_manifest_is_clean_error(tmp_path):
    """#611: short rows tracebacked; empty/header-only manifests were a false PASS."""
    header = "workbook_path,profile_path,site_id\n"
    for name, text in [("empty.csv", ""), ("header.csv", header),
                       ("short.csv", header + "x.xlsx\n"),
                       ("blank_site.csv", header + "x.xlsx,p.yaml,\n")]:
        bad = tmp_path / name
        bad.write_text(text, encoding="utf-8")
        result = CliRunner().invoke(autogis, [
            "envmon", "batch-import-workbooks", "--manifest", str(bad),
            "--output-dir", str(tmp_path / "out")])
        assert result.exit_code == 1, (name, result.output)
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit), name
        assert result.output.startswith("Error:") and str(bad) in result.output
        assert "PASS" not in result.output
        assert not (tmp_path / "out").exists()


def test_batch_import_workbooks_all_rows_skipped_is_not_pass(tmp_path):
    """#621: every workbook missing gave 0/N OK but Status: PASS, exit 0."""
    manifest = tmp_path / "m.csv"
    manifest.write_text("workbook_path,profile_path,site_id\nnope.xlsx,nope.yaml,S1\n",
                        encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "batch-import-workbooks", "--manifest", str(manifest),
        "--output-dir", str(tmp_path / "out")])
    assert result.exit_code == 1, result.output
    assert "no_workbooks_imported" in result.output
    assert "Status: PASS" not in result.output


def test_batch_import_workbooks_unwraps_shipped_yaml(tmp_path, monkeypatch):
    """#638: wrapped analyte/screening YAML reached run_batch_import raw."""
    from types import SimpleNamespace
    import autogis.core.envmon.batch_workbook_importer as bwi
    seen = {}

    def fake_run(rows, **kw):
        seen.update(kw)
        return SimpleNamespace(manifest=[], all_samples=[], all_results=[])

    monkeypatch.setattr(bwi, "run_batch_import", fake_run)
    manifest = tmp_path / "m.csv"
    manifest.write_text("workbook_path,profile_path,site_id\nx.xlsx,p.yaml,S1\n",
                        encoding="utf-8")
    cfg = Path(__file__).resolve().parents[1] / "autogis" / "config"
    CliRunner().invoke(autogis, [
        "envmon", "batch-import-workbooks", "--manifest", str(manifest),
        "--analytes", str(cfg / "analytes" / "analyte_dictionary.yaml"),
        "--screening", str(cfg / "screening_levels" / "screening_levels.yaml"),
        "--output-dir", str(tmp_path / "out")])
    assert "Benzene" in seen["analyte_dictionary"]
    assert "screening_levels" not in seen["screening_levels"]


def test_import_edd_unwraps_shipped_yaml(tmp_path, monkeypatch):
    """#638: import-edd passed wrapped analyte/screening YAML to run_edd_import raw."""
    import autogis.adapters.cli as cli_mod
    import autogis.core.envmon.edd_importer as ei
    import autogis.core.envmon.edd_profile as ep
    seen = {}
    monkeypatch.setattr(cli_mod.intake, "_guard", lambda name: None)
    monkeypatch.setattr(ep.LabEDDProfile, "load", classmethod(lambda cls, p: None))
    monkeypatch.setattr(ei, "run_edd_import", lambda **kw: seen.update(kw) or "B1")
    edd = tmp_path / "e.csv"
    edd.write_text("x", encoding="utf-8")
    cfg = Path(__file__).resolve().parents[1] / "autogis" / "config"
    r = CliRunner().invoke(autogis, [
        "envmon", "import-edd", "--edd", str(edd), "--profile-path", str(edd),
        "--site", "S1", "--gdb", str(tmp_path / "o.gdb"),
        "--analytes", str(cfg / "analytes" / "analyte_dictionary.yaml"),
        "--screening", str(cfg / "screening_levels" / "screening_levels.yaml")])
    assert r.exit_code == 0, r.output
    assert "Benzene" in seen["analyte_dictionary"]
    assert "screening_levels" not in seen["screening_levels"]


@pytest.mark.parametrize("body", [
    "sites: [\n",
    "sites: []\nsites: []\n",
    "args: {event_date: 2026-02-30}",
    r'sites: ["\U00110000"]',
    "args: {approved: !!bool maybe}",
    "args: {event_date: !!timestamp tomorrow}",
    "args: {count: !!int ''}",
])
def test_direct_yaml_load_malformed_is_clean_error(tmp_path, body):
    """#635: malformed / duplicate-key YAML escaped as a raw parser traceback."""
    bad = tmp_path / "bad.yaml"
    bad.write_text(body, encoding="utf-8")
    output = tmp_path / "queue.json"
    output.write_bytes(b"previous queue")
    r = CliRunner().invoke(autogis, ["envmon", "generate-job-queue", "--manifest", str(bad),
                                     "--output", str(output)], catch_exceptions=False)
    assert r.exit_code == 1, r.output
    assert f"Error: cannot read {bad}:" in r.output
    assert output.read_bytes() == b"previous queue"


def test_validate_db_bad_analyte_dictionary_is_clean_error(tmp_path, monkeypatch):
    """#639: a malformed --analytes escaped validate-db as a ConfigError traceback."""
    import autogis.adapters.cli as cli_mod
    monkeypatch.setattr(cli_mod.qa, "_guard", lambda name: None)  # validate-db lives in qa
    bad = tmp_path / "a.yaml"
    bad.write_text("analytes: [1]\n", encoding="utf-8")
    r = CliRunner().invoke(autogis, ["envmon", "validate-db", str(tmp_path / "x.gdb"),
                                     "--analytes", str(bad)])
    assert r.exit_code == 1 and "must be a mapping" in r.output, r.output
    assert not r.exception or isinstance(r.exception, SystemExit)


@pytest.mark.parametrize("body", ["", "- 1\n"])
def test_direct_yaml_load_non_mapping_is_clean_error(tmp_path, body):
    """#647: an empty or list YAML crashed validate-schedule with AttributeError."""
    p = tmp_path / "s.yaml"
    p.write_text(body, encoding="utf-8")
    r = CliRunner().invoke(autogis, ["envmon", "validate-schedule", "--schedule", str(p)])
    assert r.exit_code == 1 and "expected a YAML mapping" in r.output, r.output


@pytest.mark.parametrize("body", [b'{"a":', b"[1]", b"\xff\xfe"])
def test_route_survey123_json_input_is_clean_error(tmp_path, monkeypatch, body):
    """#656: malformed / non-object / non-UTF-8 --format json input raised a raw traceback."""
    import autogis.adapters.cli as cli_mod
    monkeypatch.setattr(cli_mod.field, "_guard", lambda name: None)  # route-survey123 lives in field
    p = tmp_path / "s.json"
    p.write_bytes(body)
    r = CliRunner().invoke(autogis, ["envmon", "route-survey123", str(p), "--site", "S",
                                     "--gdb", str(tmp_path / "x.gdb"), "--format", "json"])
    assert r.exit_code == 1 and "--input" in r.output, r.output
    assert not r.exception or isinstance(r.exception, SystemExit)


def test_gw_flow_wells_csv_bad_input_is_a_clean_error(tmp_path):
    """#670: bad --wells-csv was a traceback; a nan GWE reported PASS."""
    header = "well_id,easting,northing,gwe_ft\n"
    ok = "W2,1,0,2\nW3,0,1,3\n"
    cases = [(b, "cannot read") for b in _bad_inputs(tmp_path)]
    for name, text, expected in [
        ("wrong.csv", "a,b\n1,2\n", "line 2"),
        ("blank.csv", header + "W1,0,0,\n" + ok, "line 2"),
        ("text.csv", header + ok + "W1,0,0,x\n", "line 4"),
        ("short.csv", header + ok + "W1,0,0\n", "line 4"),
        ("nan.csv", header + "W1,0,0,nan\n" + ok, "line 2"),
        ("inf.csv", header + "W1,inf,0,1\n" + ok, "line 2"),
        ("id_last.csv", "easting,northing,gwe_ft,well_id\n1,2\n", "line 2"),
        ("huge.csv", 'a\n"' + "x" * 200_000 + '"\n', "cannot read"),
    ]:
        bad = tmp_path / name
        bad.write_text(text, encoding="utf-8")
        cases.append((bad, expected))
    for bad, expected in cases:
        result = CliRunner().invoke(autogis, [
            "envmon", "estimate-gw-flow-direction", "--wells-csv", str(bad),
            "--site-id", "S", "--event-date", "2025-01-01"])
        assert result.exit_code == 1, (bad, result.output)
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit), bad
        assert expected in result.output and str(bad) in result.output


def test_export_geojson_bad_coords_csv_is_a_clean_error(tmp_path):
    """#678: --coords-csv was read without the #573 guard."""
    results = tmp_path / "ok.csv"
    results.write_text("SiteID,SampleID\nS1,S-1\n", encoding="utf-8")
    huge_field = tmp_path / "huge.csv"
    huge_field.write_text('location_id,x,y\n"' + "x" * 200_000 + '"\n', encoding="utf-8")
    wrong_cols = tmp_path / "wrong.csv"
    wrong_cols.write_text("a,b\n1,2\n", encoding="utf-8")
    not_numeric = tmp_path / "text_x.csv"
    not_numeric.write_text("location_id,x,y\nMW-1,east,2\n", encoding="utf-8")
    short_row = tmp_path / "short.csv"
    short_row.write_text("location_id,x,y\nMW-1\n", encoding="utf-8")
    # S3: read through tabular.read_rows; the CLI seam words the error.
    for bad, expected in [*((b, "Error:") for b in _bad_inputs(tmp_path)),
                          (huge_field, "unreadable CSV"),
                          (wrong_cols, "missing required column(s) location_id, x, y"),
                          (not_numeric, "'east' is not a number"),
                          (short_row, "location_id 'MW-1': blank value")]:
        out = tmp_path / "g.json"
        result = CliRunner().invoke(autogis, [
            "envmon", "export-geojson", "--results-csv", str(results),
            "--coords-csv", str(bad), "--output", str(out)])
        assert result.exit_code == 1, (bad, result.output)
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit), bad
        assert expected in result.output and str(bad) in result.output
        assert not out.exists()


def test_draft_plume_boundary_bad_csv_input_is_a_clean_error(tmp_path):
    """#683: --points/--results/--coords were read without the #573 guard."""
    results = tmp_path / "results.csv"
    results.write_text("LocationID,ExceedsScreeningLevel\nMW-1,1\n", encoding="utf-8")
    coords = tmp_path / "coords.csv"
    coords.write_text("location_id,x,y\nMW-1,1,2\n", encoding="utf-8")
    huge_field = tmp_path / "huge.csv"
    huge_field.write_text('location_id\n"' + "x" * 200_000 + '"\n', encoding="utf-8")
    wrong_cols = tmp_path / "wrong.csv"
    wrong_cols.write_text("a,b\n1,2\n", encoding="utf-8")
    not_numeric = tmp_path / "text_x.csv"
    not_numeric.write_text("location_id,x,y\nMW-1,east,2\n", encoding="utf-8")
    short_row = tmp_path / "short.csv"
    short_row.write_text("location_id,x,y\nMW-1\n", encoding="utf-8")
    id_last = tmp_path / "id_last.csv"  # short row leaves location_id None
    id_last.write_text("x,y,location_id\n1,2\n", encoding="utf-8")
    unreadable = [*_bad_inputs(tmp_path), huge_field]
    shape = [wrong_cols, not_numeric, short_row]
    # S3: coordinate files go through tabular.read_rows; the CLI seam words the error.
    shape_msgs = ["missing required column(s) location_id, x, y",
                  "'east' is not a number", "location_id 'MW-1': blank value"]
    cases = [(["--points", b], b, "Error:") for b in unreadable]
    cases += [(["--points", b], b, m) for b, m in
              zip([*shape, id_last], [*shape_msgs, "blank location_id"])]
    cases += [(["--results", results, "--coords", b], b, "Error:")
              for b in unreadable]
    cases += [(["--results", results, "--coords", b], b, m)
              for b, m in zip(shape, shape_msgs)]
    cases += [(["--results", b, "--coords", coords], b, "cannot read")
              for b in unreadable]
    out = tmp_path / "plume.geojson"
    for args, bad, expected in cases:
        result = CliRunner().invoke(autogis, [
            "envmon", "draft-plume-boundary", *map(str, args), "--out", str(out)])
        assert result.exit_code == 1, (args, result.output)
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit), args
        assert expected in result.output and str(bad) in result.output
        assert not out.exists()
    # A short --results row leaves LocationID/AnalyteCanonicalName as None.
    for name, text in [("short_r1.csv", "ExceedsScreeningLevel,LocationID\n1\n"),
                       ("short_r2.csv", "LocationID,ExceedsScreeningLevel,"
                                        "AnalyteCanonicalName\nMW-1,1\n")]:
        short_results = tmp_path / name
        short_results.write_text(text, encoding="utf-8")
        result = CliRunner().invoke(autogis, [
            "envmon", "draft-plume-boundary", "--results", str(short_results),
            "--coords", str(coords)])
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit), result.output


# #677: file outputs declared as plain click.Path() let a directory through to
# the writer, which crashed with a raw IsADirectoryError traceback.
_FILE_OUTPUTS = [
    ("agol audit-dependencies", "--output"),
    ("agol audit-schema", "--output"),
    ("agol fieldmaps-preflight", "--output"),
    ("agol sync-to-gdb", "--out-csv"),
    ("envmon apply-screening", "--output"),
    ("envmon build-compliance-table", "--out"),
    ("envmon build-exceedance-event", "--out"),
    ("envmon build-gwe-event", "--out"),
    ("envmon build-max-result-dataset", "--out"),
    ("envmon build-report-appendix", "--out"),
    ("envmon compare-events", "--output"),
    ("envmon compare-schedule-vs-actual", "--output"),
    ("envmon create-sampling-plan", "--bottles-output"),
    ("envmon create-sampling-plan", "--samples-output"),
    ("envmon draft-edd-profile", "--output"),
    ("envmon draft-parser-profile", "--output"),
    ("envmon draft-plume-boundary", "--out"),
    ("envmon drone-checkpoint-qa", "--output"),
    ("envmon estimate-gw-flow-direction", "--output"),
    ("envmon evaluate-gw-models", "--output"),
    ("envmon export-comparison-excel", "--output"),
    ("envmon export-geojson", "--output"),
    ("envmon export-geopackage", "--out"),
    ("envmon export-lab-request", "--csv-also"),
    ("envmon export-lab-request", "--out"),
    ("envmon export-summary", "--output"),
    ("envmon gen-synthetic-workbook", "--out"),
    ("envmon generate-arcade-labels", "--out"),
    ("envmon generate-event-changelog", "--out"),
    ("envmon generate-event-changelog", "--out-xlsx"),
    ("envmon generate-event-report", "--output"),
    ("envmon generate-inspection-report", "--out"),
    ("envmon generate-job-queue", "--output"),
    ("envmon generate-python-labels", "--out"),
    ("envmon generate-reg-tables", "--out"),
    ("envmon generate-site-narrative", "--out"),
    ("envmon generate-subsurface-profile", "--out"),
    ("envmon generate-trend-charts", "--out"),
    ("envmon gw-level-summary", "--output"),
    ("envmon identify-data-gaps", "--output"),
    ("envmon lab-qa-trends", "--out"),
    ("envmon merge-event-results", "--manifest"),
    ("envmon merge-event-results", "--out"),
    ("envmon migrate-legacy-data", "--output"),
    ("envmon new-flight-yaml", "--output"),
    ("envmon portfolio-metrics", "--output"),
    ("envmon process-level-loop", "--observations-output"),
    ("envmon process-level-loop", "--run-output"),
    ("envmon reconcile-event", "--out-csv"),
    ("envmon reconcile-event", "--out-json"),
    ("envmon reconcile-field-lab", "--output"),
    ("envmon rtk-control-check", "--output"),
    ("envmon run-history-report", "--output"),
    ("envmon select-soil-intervals", "--out"),
    ("envmon validate-field-completeness", "--out"),
]


@pytest.mark.parametrize(("command", "flag"), _FILE_OUTPUTS)
def test_directory_file_output_is_a_usage_error(tmp_path, command, flag):
    result = CliRunner().invoke(autogis, [*command.split(), flag, str(tmp_path)])
    assert result.exit_code == 2, result.output
    assert "is a directory" in result.output and flag in result.output


def test_export_summary_directory_output_is_a_usage_error(tmp_path):
    """The #677 repro end to end: valid inputs, only --output is wrong."""
    ok = tmp_path / "ok.csv"
    ok.write_text("SiteID,SampleID\nS1,S-1\n", encoding="utf-8")
    for command in ("export-summary", "compare-events"):
        result = CliRunner().invoke(autogis, [
            "envmon", command, "--results-csv", str(ok), "--output", str(tmp_path)])
        assert result.exit_code == 2, result.output
        assert result.exception is None or isinstance(result.exception, SystemExit)


@pytest.mark.parametrize("bad_xy", ["nan,2", "1,inf", "-inf,2", "1,NaN"])
def test_non_finite_xy_is_a_clean_error(tmp_path, bad_xy):
    """#686/#688: nan/inf x/y wrote NaN/Infinity (invalid JSON) with exit 0."""
    bad = tmp_path / "bad_xy.csv"
    bad.write_text(f"location_id,x,y\nMW-1,{bad_xy}\nMW-2,1,1\nMW-3,2,5\n",
                   encoding="utf-8")
    results = tmp_path / "results.csv"
    results.write_text(
        "SiteID,SampleID,LocationID,AnalyteCanonicalName,ResultValue,"
        "SampleDate,ExceedsScreeningLevel\n"
        "S1,S-1,MW-1,Benzene,5,2024-01-01,1\n", encoding="utf-8")
    out = tmp_path / "out.json"
    for args in (["envmon", "draft-plume-boundary", "--points", bad],
                 ["envmon", "draft-plume-boundary", "--results", results,
                  "--coords", bad],
                 ["envmon", "export-geojson", "--results-csv", results,
                  "--coords-csv", bad, "--output", out]):
        if args[1] == "draft-plume-boundary":
            args = [*args, "--out", out]
        result = CliRunner().invoke(autogis, list(map(str, args)))
        assert result.exit_code == 1, (args, result.output)
        assert result.exception is None or isinstance(result.exception,
                                                      SystemExit), args
        assert "is not a finite number" in result.output and str(bad) in result.output
        assert not out.exists()


def test_draft_plume_boundary_creates_missing_out_folder(tmp_path):
    """#689: --out in a missing folder crashed with FileNotFoundError."""
    pts = tmp_path / "pts.csv"
    pts.write_text("location_id,x,y\nA,0,0\nB,1,0\nC,0,1\n", encoding="utf-8")
    out = tmp_path / "new" / "sub" / "plume.geojson"
    result = CliRunner().invoke(autogis, [
        "envmon", "draft-plume-boundary", "--points", str(pts), "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert out.is_file()
    blocker = tmp_path / "file_not_dir"
    blocker.write_text("x", encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "draft-plume-boundary", "--points", str(pts),
        "--out", str(blocker / "plume.geojson")])
    assert result.exit_code != 0
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "--out" in result.output


@pytest.mark.parametrize("argv", [
    ["build-max-result-dataset", "--results", "{f}", "--out", "{o}.csv"],
    ["generate-qc-summary", "--results", "{f}", "--out", "{o}.xlsx"],
    ["build-compliance-table", "--results", "{f}", "--out", "{o}.xlsx"],
    ["generate-reg-tables", "--results", "{f}", "--out", "{o}.xlsx"],
    ["build-report-appendix", "--results", "{f}", "--out", "{o}.xlsx"],
    ["generate-trend-charts", "--history-csv", "{f}", "--out", "{o}.xlsx"],
    ["export-geopackage", "--wells", "{f}", "--results", "{f}", "--out", "{o}.gpkg"],
    ["generate-event-changelog", "--prior-csv", "{f}", "--current-csv", "{f}",
     "--out", "{o}.csv"],
    ["validate-field-completeness", "--plan", "{f}", "--results", "{f}", "--out", "{o}.csv"],
    ["export-lab-request", "--plan", "{f}", "--analyte-groups", "{y}", "--out", "{o}.xlsx"],
    ["export-comparison-excel", "--comparison-csv", "{f}", "--output", "{o}.xlsx"],
])
def test_windows_1252_report_input_is_read_with_a_warning(tmp_path, argv):
    """S4: every report command reads a cp1252 export and says so (input_encoding)."""
    f = tmp_path / "cp1252.csv"
    f.write_bytes("LocationID,SampleID,SampleDate,AnalyteName,ResultValue,"
                  "ReportedUnits\nMW-1,MW-1-Q1,2026-03-15,Benzene,8,µg/L\n"
                  .encode("cp1252"))
    y = tmp_path / "groups.yaml"
    y.write_text("VOCs: [Benzene]\n", encoding="utf-8")
    args = [a.format(f=f, o=tmp_path / "out", y=y) for a in argv]
    result = CliRunner().invoke(autogis, ["envmon", *args])
    assert not isinstance(result.exception, Exception) or isinstance(
        result.exception, SystemExit), result.output
    assert "input_encoding" in result.output, result.output


@pytest.mark.parametrize("flag", ["--points", "--coords", "--results"])
def test_draft_plume_boundary_out_must_not_overwrite_an_input(tmp_path, flag):
    pts = tmp_path / "pts.csv"
    pts.write_text("location_id,x,y\nA,0,0\nB,1,0\nC,0,1\n", encoding="utf-8")
    res = tmp_path / "res.csv"
    res.write_text("LocationID,ExceedsScreeningLevel\nA,1\n", encoding="utf-8")
    inputs = (["--points", str(pts)] if flag == "--points"
              else ["--results", str(res), "--coords", str(pts)])
    victim = res if flag == "--results" else pts
    before = victim.read_bytes()
    # The second spelling goes through a folder the writer would create.
    for out in (victim, tmp_path / "nodir" / ".." / victim.name):
        result = CliRunner().invoke(autogis, [
            "envmon", "draft-plume-boundary", *inputs, "--out", str(out)])
        assert result.exit_code != 0, result.output
        assert "must not overwrite an input file" in result.output, result.output
        assert victim.read_bytes() == before


def test_draft_plume_boundary_out_symlink_alias_and_loop(tmp_path):
    import os
    pts = tmp_path / "pts.csv"
    pts.write_text("location_id,x,y\nA,0,0\nB,1,0\nC,0,1\n", encoding="utf-8")
    link, loop1, loop2 = tmp_path / "link.json", tmp_path / "l1", tmp_path / "l2"
    try:
        os.symlink(pts, link)
        os.symlink(loop2, loop1)
        os.symlink(loop1, loop2)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported here")
    before = pts.read_bytes()
    alias = CliRunner().invoke(autogis, [
        "envmon", "draft-plume-boundary", "--points", str(pts), "--out", str(link)])
    assert alias.exit_code == 1, alias.output
    assert "must not overwrite an input file" in alias.output
    assert pts.read_bytes() == before
    # A symlink-loop --out is a clean write error, never a raw traceback (#741).
    loop = CliRunner().invoke(autogis, [
        "envmon", "draft-plume-boundary", "--points", str(pts), "--out", str(loop1)])
    assert isinstance(loop.exception, SystemExit) and loop.exit_code != 0, loop.output
    assert "cannot write" in loop.output, loop.output


def _plume_report_case(tmp_path, flag):
    pts = tmp_path / "pts.csv"
    pts.write_text("location_id,x,y\nA,0,0\nB,1,0\nC,0,1\n", encoding="utf-8")
    res = tmp_path / "res.csv"
    res.write_text("LocationID,ExceedsScreeningLevel\nA,1\n", encoding="utf-8")
    inputs = (["--points", "pts.csv"] if flag == "--points"
              else ["--results", "res.csv", "--coords", "pts.csv"])
    return inputs, (res if flag == "--results" else pts)


@pytest.mark.parametrize("flag", ["--points", "--coords", "--results"])
def test_draft_plume_boundary_report_must_not_overwrite_an_input(
        tmp_path, monkeypatch, flag):
    import hashlib
    import os
    monkeypatch.chdir(tmp_path)
    inputs, victim = _plume_report_case(tmp_path, flag)
    digest = hashlib.sha256(victim.read_bytes()).hexdigest()
    aliases = [victim.name, f"./{victim.name}", str(victim)]
    upper = tmp_path / victim.name.upper()
    if os.path.exists(upper):  # case-insensitive filesystem (Windows, macOS)
        aliases.append(str(upper))
    for report in aliases:
        out = tmp_path / "out.json"
        result = CliRunner().invoke(autogis, [
            "envmon", "draft-plume-boundary", *inputs, "--out", str(out),
            "--report", report])
        assert isinstance(result.exception, SystemExit), result.output
        assert result.exit_code != 0, result.output
        assert "Traceback" not in result.output
        assert "--report must not overwrite an input file" in result.output, result.output
        assert hashlib.sha256(victim.read_bytes()).hexdigest() == digest, report
        assert not out.exists(), report  # rejected before the GeoJSON write


def test_draft_plume_boundary_report_must_not_replace_the_out_geojson(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    inputs, _ = _plume_report_case(tmp_path, "--points")
    for out, report in (("same.json", "same.json"), ("same.json", "./same.json"),
                        ("sub/same.json", str(tmp_path / "sub" / "same.json"))):
        result = CliRunner().invoke(autogis, [
            "envmon", "draft-plume-boundary", *inputs, "--out", out,
            "--report", report])
        assert isinstance(result.exception, SystemExit), result.output
        assert result.exit_code != 0, result.output
        assert "Traceback" not in result.output
        assert "--report must not overwrite" in result.output, result.output
        assert not (tmp_path / out).exists(), (out, report)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["pts.csv", "res.csv"]


def test_nonfinite_extended_first_point_cannot_turn_precision_into_elevation(tmp_path):
    survey = tmp_path / "extended.csv"
    survey.write_text(
        "PointID,nan,inf,-inf,Northing,Easting,Elevation_ft,PDOP,Satellites,FixType,CollectedAt\n"
        "MW-1,500010,2000010,11,4,0.01,0.02,2,9,RTK_FIXED,2026\n", encoding="utf-8")
    wells = tmp_path / "wells.csv"
    wells.write_text("LocationID\nMW-1\n", encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "survey-to-well-elevation", str(survey), "--site", "S",
        "--wells-csv", str(wells)])
    assert result.exit_code == 1 and "row 1: Coord1" in result.output
    assert "Updates:" not in result.output


def test_all_invalid_rtk_points_are_identified_before_writing(tmp_path):
    survey = tmp_path / "rtk.csv"
    survey.write_text(_RTK_HEADER + _RTK_BAD + "MW-3,1,2,inf,MW\n", encoding="utf-8")
    report = tmp_path / "qa.csv"
    result = CliRunner().invoke(autogis, [
        "envmon", "validate-rtk-survey", str(survey), "--report", str(report)])
    assert result.exit_code == 1 and not report.exists()
    for detail in ("MW-2", "line 2", "Northing", "MW-3", "line 3", "Elevation_ft"):
        assert detail in result.output


@pytest.mark.parametrize("valid,exit_code", [(True, 0), (False, 1)])
def test_rtk_recipe_validation_step(tmp_path, valid, exit_code):
    import yaml
    recipe = Path(__file__).resolve().parents[1] / "autogis/config/recipes/rtk_to_cad.yaml"
    data = yaml.safe_load(recipe.read_text(encoding="utf-8"))
    data["steps"] = data["steps"][:1]  # Only run validation, never the local writes.
    survey = tmp_path / "rtk.csv"
    survey.write_text(_RTK_HEADER + _RTK_BAD + (_RTK_GOOD if valid else ""), encoding="utf-8")
    data["steps"][0]["values"]["csv_path"] = str(survey)
    workflow = tmp_path / "check.yaml"
    workflow.write_text(yaml.safe_dump(data), encoding="utf-8")
    jobs = tmp_path / "jobs"
    result = CliRunner().invoke(autogis, [
        "envmon", "run-recipe", str(workflow), "--job-root", str(jobs)])
    assert result.exit_code == exit_code, result.output
    if valid:
        assert "Final: done" in result.output
        [qa] = jobs.rglob("qa.csv")
        assert "invalid_rtk_coordinate" in qa.read_text(encoding="utf-8")
    else:
        assert "halt" in result.output.lower()
