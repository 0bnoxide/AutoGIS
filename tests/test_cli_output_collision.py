"""An analytical report's --out cannot be one of its inputs (#776)."""
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis


@pytest.mark.parametrize("command, extra", [
    ("generate-reg-tables", []),
    ("build-compliance-table", []),
    ("build-max-result-dataset", []),
    ("build-exceedance-event", ["--screening-levels", "levels.yaml"]),
    ("build-report-appendix", []),
    ("generate-trend-charts", []),
    ("generate-site-narrative", ["--site", "S", "--event-label", "June"]),
    ("export-geopackage", ["--wells", "wells.csv", "--overwrite"]),
    ("generate-qc-summary", []),
    ("validate-field-completeness", ["--plan", "wells.csv"]),
    ("merge-event-results", ["--results", "wells.csv"]),
])
def test_report_out_cannot_replace_results(tmp_path, monkeypatch, command, extra):
    monkeypatch.chdir(tmp_path)
    src = Path("r.csv")
    data = (b"SiteID,LocationID,SampleID,SampleDate,AnalyteName,ResultValue,"
            b"ResultQualifier,ReportedUnits\nS,MW-1,A,2026-06-01,Benzene,3,,ug/L\n")
    src.write_bytes(data)
    Path("levels.yaml").write_bytes(b"Benzene: 5\n")
    Path("wells.csv").write_bytes(b"LocationID,X,Y\nMW-1,1,2\n")
    option = "--history-csv" if command == "generate-trend-charts" else "--results"

    result = CliRunner().invoke(autogis, [
        "envmon", command, *extra, option, "r.csv", "--out", "./r.csv",
        "--report", "qa.md"])

    assert result.exit_code == 1, result.output
    assert "--out must not overwrite an input file: r.csv" in result.output
    assert src.read_bytes() == data
    assert not Path("qa.md").exists()


def test_out_hard_link_to_optional_input_refused_before_read(tmp_path):
    src = tmp_path / "bad.csv"
    src.write_bytes(b"\xff")
    levels = tmp_path / "levels.yaml"
    levels.write_bytes(b"Benzene: 5\n")
    out = tmp_path / "old.xlsx"
    os.link(levels, out)

    result = CliRunner().invoke(autogis, [
        "envmon", "generate-reg-tables", "--results", str(src),
        "--screening-levels", str(levels), "--out", str(out)])

    assert result.exit_code == 1
    assert f"--out must not overwrite an input file: {levels}" in result.output
    assert out.samefile(levels)
    assert out.read_bytes() == b"Benzene: 5\n"


@pytest.mark.parametrize("out, manifest", [
    ("src/a.csv", "manifest.csv"),
    ("merged.csv", "src/a.csv"),
    ("merged.csv", "./merged.csv"),
])
def test_merge_checks_both_outputs_after_expansion(tmp_path, monkeypatch, out, manifest):
    monkeypatch.chdir(tmp_path)
    Path("src").mkdir()
    src = Path("src/a.csv")
    src.write_bytes(b"SampleID\nA\n")
    result = CliRunner().invoke(autogis, [
        "envmon", "merge-event-results", "--results-dir", "src",
        "--out", out, "--manifest", manifest])

    assert result.exit_code == 1, result.output
    assert "must not overwrite" in result.output
    assert src.read_bytes() == b"SampleID\nA\n"
    assert not Path("merged.csv").exists()
    assert not Path("manifest.csv").exists()


def test_event_report_output_cannot_replace_optional_history(tmp_path):
    src = tmp_path / "history.csv"
    src.write_bytes(b"tool_name\nread\n")
    result = CliRunner().invoke(autogis, [
        "envmon", "generate-event-report", "--site", "S", "--event", "E",
        "--history-csv", str(src), "--output", str(src)])

    assert result.exit_code == 1, result.output
    assert "--output must not overwrite" in result.output
    assert src.read_bytes() == b"tool_name\nread\n"


@pytest.mark.parametrize("command", [
    "run-history-report", "export-summary", "export-report-format-summary-tables",
    "export-geojson",
])
def test_results_csv_cannot_be_the_report_output(tmp_path, command):
    src = tmp_path / "results.csv"
    data = b"LocationID,SampleID,AnalyteName,ResultNumeric,Units\nMW-1,A,Benzene,3,ug/L\n"
    src.write_bytes(data)
    coords = tmp_path / "coords.csv"
    coords.write_bytes(b"location_id,x,y\nMW-1,1,2\n")
    extra = ["--coords-csv", str(coords)] if command == "export-geojson" else []
    result = CliRunner().invoke(autogis, [
        "envmon", command, "--results-csv", str(src), "--output", str(src), *extra])

    assert result.exit_code == 1, result.output
    assert "--output must not overwrite an input file" in result.output
    assert src.read_bytes() == data
