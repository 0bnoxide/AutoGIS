"""``read_records_csv`` inputs that pass ``click.Path(exists=True)`` but cannot
be read -- a directory -- are a clean CLI error, not a traceback (#672). A
Windows-1252 file is read with an ``input_encoding`` WARNING (ADR-0140), and a
bad value is a clean error naming the data row and column (#694, #704).
"""
import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis

_COMMANDS = ("export-report-format-summary-tables", "export-summary")


def _argv(command, results, out):
    return ["envmon", command, "--results-csv", str(results),
            "--output", str(out)]


@pytest.mark.parametrize("command", _COMMANDS)
def test_directory_results_csv_is_a_clean_error(tmp_path, command):
    a_dir = tmp_path / "a dir é"
    a_dir.mkdir()
    out = tmp_path / "o.xlsx"
    result = CliRunner().invoke(autogis, _argv(command, a_dir, out))
    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert f"cannot read {a_dir}" in result.output
    assert not out.exists()


@pytest.mark.parametrize("command", _COMMANDS)
def test_windows_1252_results_csv_is_read_with_a_warning(tmp_path, command):
    cp1252 = tmp_path / "cp1252.csv"
    cp1252.write_bytes("SiteID,SampleID,LocationID\nS1,S-1,MW-\u00e9\n".encode("cp1252"))
    out = tmp_path / "o.xlsx"
    result = CliRunner().invoke(autogis, _argv(command, cp1252, out))
    assert result.exception is None or isinstance(result.exception, SystemExit), result.output
    assert "input_encoding" in result.output


@pytest.mark.parametrize("command", _COMMANDS)
@pytest.mark.parametrize("body, column", [
    ("SiteID,SampleID,ResultNumeric\nS1,S-1,5\nS1,S-2,abc\n", "ResultNumeric"),
    ("SiteID,SampleID,ResultNumeric\nS1,S-1,5\nS1,S-2,nan\n", "ResultNumeric"),
])
def test_bad_number_is_a_clean_error_naming_row_and_column(tmp_path, command, body, column):
    bad = tmp_path / "bad.csv"
    bad.write_text(body, encoding="utf-8")
    out = tmp_path / "o.xlsx"
    result = CliRunner().invoke(autogis, _argv(command, bad, out))
    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "data row 2" in result.output and column in result.output
    assert not out.exists()


@pytest.mark.parametrize("command", _COMMANDS)
def test_unterminated_quote_is_a_clean_error(tmp_path, command):
    bad = tmp_path / "bad.csv"
    bad.write_text('SiteID,SampleID\nS1,"S-1\nS1,S-2\n', encoding="utf-8")
    out = tmp_path / "o.xlsx"
    result = CliRunner().invoke(autogis, _argv(command, bad, out))
    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "Error:" in result.output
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
