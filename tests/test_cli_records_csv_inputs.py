"""``read_records_csv`` inputs that pass ``click.Path(exists=True)`` but cannot
be read -- a directory, a non-UTF-8 file -- are a clean CLI error, not a
traceback (#672).
"""
from click.testing import CliRunner

from autogis.adapters.cli import autogis


def _bad_inputs(tmp_path):
    a_dir = tmp_path / "a dir é"
    a_dir.mkdir()
    latin1 = tmp_path / "latin1.csv"
    latin1.write_bytes(b"SiteID,SampleID\n\xff\xfe,S-1\n")
    return a_dir, latin1


def test_unreadable_results_csv_is_a_clean_error(tmp_path):
    out = tmp_path / "o.xlsx"
    for bad in _bad_inputs(tmp_path):
        for argv in (
            ["envmon", "export-report-format-summary-tables",
             "--results-csv", str(bad), "--output", str(out)],
            ["envmon", "export-summary", "--results-csv", str(bad),
             "--output", str(out)],
        ):
            result = CliRunner().invoke(autogis, argv)
            assert result.exit_code == 1, result.output
            assert result.exception is None or isinstance(result.exception, SystemExit)
            assert f"cannot read {bad}" in result.output
    assert not out.exists()


def test_directory_output_is_rejected(tmp_path):
    results = tmp_path / "r.csv"
    results.write_text("SiteID,SampleID\nS1,S-1\n", encoding="utf-8")
    a_dir = tmp_path / "out dir"
    a_dir.mkdir()
    result = CliRunner().invoke(autogis, [
        "envmon", "export-report-format-summary-tables",
        "--results-csv", str(results), "--output", str(a_dir)])
    assert result.exit_code == 2, result.output
    assert isinstance(result.exception, SystemExit)
    assert "is a directory" in result.output
