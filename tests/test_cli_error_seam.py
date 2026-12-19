"""Tests for the CLI error seam (S1, ADR-0141).

RecordingCommand.invoke turns an unhandled input error (file, encoding, CSV,
YAML, JSON, ConfigError, InputError, not-an-xlsx workbook -- or a domain error raised ``from`` one) into a clean
one-line ``Error: ...`` exit 1. Programming errors keep their traceback, and
AUTOGIS_DEBUG=1 re-raises the original. Run history still records the
original exception.
"""
import csv
import errno
import json
import zipfile
import xml.etree.ElementTree as ET

import click
import pytest
import yaml
from click.testing import CliRunner
from openpyxl.utils.exceptions import InvalidFileException

from autogis.adapters.cli import RecordingGroup, autogis
from autogis.core.common.config import ConfigError
from autogis.core.common.tabular import InputError
from autogis.core.common.run_history import RunHistory


def _cli(exc):
    """A one-command RecordingGroup whose command raises ``exc``."""
    @click.group(cls=RecordingGroup)
    def root():
        pass

    @root.command("boom")
    def boom():
        raise exc

    return root


def _yaml_error():
    try:
        yaml.safe_load("a: [1, 2\n b: }\n")
    except yaml.YAMLError as exc:
        return exc
    raise AssertionError("YAML parsed")


def _xml_error(parse):
    try:
        parse("<Types><Def")
    except Exception as exc:
        return exc
    raise AssertionError("XML parsed")


INPUT_ERRORS = [
    FileNotFoundError(errno.ENOENT, "No such file or directory", "x.csv"),
    PermissionError(errno.EACCES, "Permission denied", "locked.xlsx"),
    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
    csv.Error("field larger than field limit (131072)"),
    _yaml_error(),
    json.JSONDecodeError("Expecting value", "{", 1),
    ConfigError("site config missing 'site_id'"),
    InputError("'nan' is not a finite number", path="wells.csv", row=3, column="x"),
    zipfile.BadZipFile("File is not a zip file"),
    InvalidFileException("openpyxl does not support .txt file format"),
    _xml_error(ET.fromstring),
]
try:  # openpyxl parses with lxml when it is installed (#705)
    from lxml import etree as _lxml_etree
    INPUT_ERRORS.append(_xml_error(_lxml_etree.fromstring))
except ImportError:
    pass


@pytest.mark.parametrize("exc", INPUT_ERRORS, ids=lambda e: type(e).__name__)
def test_input_error_becomes_clean_one_line_error(exc):
    result = CliRunner().invoke(_cli(exc), ["boom"])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    lines = result.output.strip().splitlines()
    assert len(lines) == 1, result.output
    assert lines[0].startswith("Error: ")
    assert "AUTOGIS_DEBUG=1" in lines[0]


def test_yaml_error_marks_are_folded_onto_one_line():
    result = CliRunner().invoke(_cli(_yaml_error()), ["boom"])

    assert "line 2, column 3" in result.output
    assert len(result.output.strip().splitlines()) == 1


def test_oserror_names_the_path_as_given():
    """str(OSError) repr-quotes the path, doubling Windows backslashes (S3)."""
    path = r"C:\Users\me\wells.csv"
    result = CliRunner().invoke(_cli(PermissionError(errno.EACCES, "Permission denied", path)), ["boom"])
    assert result.exit_code == 1
    assert f"Error: {path}: Permission denied" in result.output
    # os.replace(tmp, out) onto a file open in Excel names both paths.
    exc = PermissionError(errno.EACCES, "Permission denied", "out.tmp", None, "out.csv")
    result = CliRunner().invoke(_cli(exc), ["boom"])
    assert "Error: out.tmp -> out.csv: Permission denied" in result.output


@pytest.mark.parametrize("exc", INPUT_ERRORS, ids=lambda e: type(e).__name__)
def test_autogis_debug_reraises_original(exc, monkeypatch):
    monkeypatch.setenv("AUTOGIS_DEBUG", "1")

    result = CliRunner().invoke(_cli(exc), ["boom"])

    assert result.exception is exc


@pytest.mark.parametrize("exc", [
    TypeError("unsupported operand"),
    KeyError("site_id"),
    AttributeError("'NoneType' object has no attribute 'x'"),
    ValueError("could not convert string to float: 'abc'"),
    RuntimeError("arcpy failed"),
], ids=lambda e: type(e).__name__)
def test_programming_errors_keep_their_traceback(exc):
    result = CliRunner().invoke(_cli(exc), ["boom"])

    assert result.exception is exc


def test_domain_error_raised_from_input_error_is_mapped():
    class ReadError(Exception):
        pass

    def make():
        try:
            b"\xff".decode("utf-8")
        except UnicodeDecodeError as cause:
            try:
                raise ReadError("Cannot read store at s.csv") from cause
            except ReadError as exc:
                return exc

    result = CliRunner().invoke(_cli(make()), ["boom"])

    assert result.exit_code == 1
    assert result.output.startswith("Error: Cannot read store at s.csv")


def test_domain_error_raised_from_defect_keeps_traceback():
    class ReadError(Exception):
        pass

    exc = ReadError("Cannot read store")
    exc.__cause__ = TypeError("bad decode")

    result = CliRunner().invoke(_cli(exc), ["boom"])

    assert result.exception is exc


def test_broken_pipe_is_left_to_click():
    exc = BrokenPipeError(errno.EPIPE, "Broken pipe")

    result = CliRunner().invoke(_cli(exc), ["boom"])

    # click.main's own quiet exit for a closed pipe, not an "Error:" line.
    assert result.exit_code == 1
    assert "Error" not in result.output


def test_click_exception_raised_from_oserror_keeps_its_exit_code():
    exc = click.UsageError("bad --site")
    exc.__cause__ = FileNotFoundError("site.yaml")

    result = CliRunner().invoke(_cli(exc), ["boom"])

    assert result.exit_code == 2
    assert "AUTOGIS_DEBUG" not in result.output


def test_real_command_bad_utf8_run_history_is_clean_and_recorded(
        tmp_path, monkeypatch):
    """Real call site: `envmon run-history` on a non-UTF-8 file raised a
    RunHistoryError traceback before the seam."""
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"\xff\xfe\x00bad,\x81\n")
    rh = tmp_path / "rh.csv"
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(rh))

    result = CliRunner().invoke(
        autogis, ["envmon", "run-history", "--run-history", str(bad)])

    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert result.output.startswith("Error: Cannot read run history at")
    records = RunHistory(rh).query()
    assert len(records) == 1
    assert records[0].status == "error"
    assert records[0].tool_name == "run-history"
    # The record keeps the original type, not the seam's ClickException.
    assert records[0].message.startswith("RunHistoryError: ")


def test_real_command_empty_workbook_is_clean(tmp_path):
    """Real call site: `envmon inspect` on a 0-byte .xlsx raised BadZipFile."""
    empty = tmp_path / "empty.xlsx"
    empty.write_bytes(b"")

    result = CliRunner().invoke(autogis, ["envmon", "inspect", str(empty)])

    assert result.exit_code == 1
    assert result.output.startswith("Error: File is not a zip file")


def _truncated_xml_workbook(tmp_path):
    """Valid zip, broken [Content_Types].xml: the #705 repro."""
    path = tmp_path / "trunc.xlsx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="x"><Def')
    return path


def test_real_command_broken_workbook_xml_is_clean(tmp_path):
    """openpyxl raises lxml's XMLSyntaxError (lxml installed) or ElementTree's
    ParseError; either is a one-line error, not a traceback (#705)."""
    result = CliRunner().invoke(
        autogis, ["envmon", "inspect", str(_truncated_xml_workbook(tmp_path))])

    assert result.exit_code == 1, repr(result.exception)
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert result.output.startswith("Error: ")
    assert "(set AUTOGIS_DEBUG=1 for the traceback)" in result.output


def test_real_command_broken_workbook_xml_is_clean_without_lxml(tmp_path):
    """lxml is optional: with it blocked, openpyxl falls back to ElementTree."""
    import subprocess
    import sys
    code = (
        "import sys; sys.modules['lxml'] = sys.modules['lxml.etree'] = None\n"
        "from click.testing import CliRunner\n"
        "from autogis.adapters.cli import autogis\n"
        "r = CliRunner().invoke(autogis, ['envmon', 'inspect', sys.argv[1]])\n"
        "print(r.exit_code, type(r.exception).__name__)\n"
        "print(r.output)\n")
    proc = subprocess.run(
        [sys.executable, "-c", code, str(_truncated_xml_workbook(tmp_path))],
        capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    status, output = proc.stdout.split("\n", 1)
    assert status == "1 SystemExit", proc.stdout
    assert output.startswith("Error: ")
    assert "(set AUTOGIS_DEBUG=1 for the traceback)" in output


def test_real_command_broken_workbook_xml_debug_keeps_traceback(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOGIS_DEBUG", "1")
    result = CliRunner().invoke(
        autogis, ["envmon", "inspect", str(_truncated_xml_workbook(tmp_path))])

    assert isinstance(result.exception, SyntaxError), repr(result.exception)
