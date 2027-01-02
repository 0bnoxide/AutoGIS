"""Report/output guards fail cleanly on a path ``Path.resolve`` cannot resolve (#743).

Before Python 3.13 ``Path.resolve`` raises ``RuntimeError`` on a symlink loop.
The dev venv is newer, so these tests make ``resolve`` raise the same way for
one path name and run on every Python version.
"""
import json
import os
import pathlib

import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis

LOOP = "q1"


@pytest.fixture
def loop_resolve(monkeypatch):
    real = pathlib.Path.resolve

    def resolve(self, strict=False):
        if self.name == LOOP:
            raise RuntimeError(f"Symlink loop from {str(self)!r}")
        return real(self, strict=strict)

    monkeypatch.setattr(pathlib.Path, "resolve", resolve)


def _assert_clean_error(result):
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert result.exit_code != 0, result.output
    assert "Traceback" not in result.output
    assert "Error:" in result.output, result.output


def _wqx(tmp_path, report):
    results, locs = tmp_path / "r.csv", tmp_path / "l.csv"
    results.write_text("", encoding="utf-8")
    locs.write_text("", encoding="utf-8")
    return CliRunner().invoke(autogis, [
        "envmon", "export-wqx", "--results", str(results), "--locations",
        str(locs), "--out-dir", str(tmp_path / "out"), "--report", str(report)])


def test_export_wqx_report_guard_unresolvable_path(tmp_path, loop_resolve):
    # _reject_report_path_in_artifact (also used by the reporting/intake commands)
    result = _wqx(tmp_path, tmp_path / LOOP)
    _assert_clean_error(result)
    assert not (tmp_path / "out").exists()


def test_photos_output_guard_unresolvable_path(tmp_path, loop_resolve):
    # _reject_harvest_input_overwrite
    (tmp_path / "manifest.json").write_text(json.dumps([]), encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "photos", "qa", "--harvest-dir", str(tmp_path),
        "--report", str(tmp_path / LOOP)])
    _assert_clean_error(result)


def test_export_wqx_out_dir_unresolvable_path(tmp_path, loop_resolve):
    # The report passes _check_report_writable; resolving --out-dir is what raises.
    results, locs = tmp_path / "r.csv", tmp_path / "l.csv"
    results.write_text("", encoding="utf-8")
    locs.write_text("", encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "export-wqx", "--results", str(results), "--locations",
        str(locs), "--out-dir", str(tmp_path / LOOP),
        "--report", str(tmp_path / "r.md")])
    _assert_clean_error(result)
    assert "Error: cannot resolve: " in result.output, result.output
    assert not (tmp_path / LOOP).exists()
    assert not (tmp_path / "r.md").exists()


def test_photos_out_unresolvable_path(tmp_path, loop_resolve):
    (tmp_path / "manifest.json").write_text(json.dumps([]), encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "photos", "points", "--harvest-dir", str(tmp_path),
        "--out-csv", str(tmp_path / LOOP), "--report", str(tmp_path / "r.md")])
    _assert_clean_error(result)
    assert "Error: cannot resolve: " in result.output, result.output
    assert not (tmp_path / LOOP).exists()
    assert not (tmp_path / "r.md").exists()


def test_download_msl_dem_report_guard_unresolvable_path(tmp_path, loop_resolve):
    # _reject_msl_report_collision: its call site already maps RuntimeError.
    result = CliRunner().invoke(autogis, [
        "envmon", "download-msl-dem", "--bbox", "0", "0", "1", "1",
        "--out", str(tmp_path / "dem.tif"), "--report", str(tmp_path / LOOP)])
    _assert_clean_error(result)
    assert not (tmp_path / "dem.tif").exists()


def _loop(tmp_path):
    loop1, loop2 = tmp_path / LOOP, tmp_path / "q2"
    try:
        os.symlink(loop2, loop1)
        os.symlink(loop1, loop2)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported here")
    return loop1


def _photos_points(tmp_path, report):
    (tmp_path / "manifest.json").write_text(json.dumps([]), encoding="utf-8")
    return CliRunner().invoke(autogis, [
        "envmon", "photos", "points", "--harvest-dir", str(tmp_path),
        "--out-csv", str(tmp_path / "o.csv"), "--report", str(report)])


def test_export_wqx_report_real_symlink_loop(tmp_path):
    # 3.13+: resolve no longer raises, so the loop must still fail before any write.
    _assert_clean_error(_wqx(tmp_path, _loop(tmp_path)))
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("previous", [None, b"previous export"])
def test_photos_geojson_loop_preserves_csv(tmp_path, previous):
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(b"[]")
    csv = tmp_path / "o.csv"
    if previous:
        csv.write_bytes(previous)

    result = CliRunner().invoke(autogis, [
        "envmon", "photos", "points", "--harvest-dir", str(tmp_path),
        "--out-csv", str(csv), "--out-geojson", str(_loop(tmp_path))])

    _assert_clean_error(result)
    assert (csv.read_bytes() if csv.exists() else None) == previous
    assert manifest.read_bytes() == b"[]"


def test_photos_report_real_symlink_loop(tmp_path):
    _assert_clean_error(_photos_points(tmp_path, _loop(tmp_path)))
    assert not (tmp_path / "o.csv").exists()


@pytest.mark.parametrize("simulate_311", [False, True], ids=["native", "py311-resolve"])
@pytest.mark.parametrize("run", [_wqx, _photos_points], ids=["export-wqx", "photos-points"])
def test_looping_report_message_is_the_same_on_every_python(
        tmp_path, monkeypatch, run, simulate_311):
    loop = _loop(tmp_path)
    if simulate_311:  # resolve raises on the loop, as on 3.10-3.12
        real = pathlib.Path.resolve

        def resolve(self, strict=False):
            if self.name == LOOP:
                raise RuntimeError(f"Symlink loop from {str(self)!r}")
            return real(self, strict=strict)

        monkeypatch.setattr(pathlib.Path, "resolve", resolve)
    result = run(tmp_path, loop)
    _assert_clean_error(result)
    assert "dangling or looping symlink or junction" in result.output, result.output


@pytest.fixture
def unwritable_report(monkeypatch):
    """The report writability check refuses, as it does for a loop on 3.13+."""
    import click
    from autogis.adapters.cli import _shared, reporting

    def refuse(report, inputs=()):
        raise click.ClickException(f"cannot write {report}: looping symlink")

    monkeypatch.setattr(_shared, "_check_report_writable", refuse)
    monkeypatch.setattr(reporting, "_check_report_writable", refuse, raising=False)


def test_export_wqx_checks_report_before_any_write(tmp_path, unwritable_report):
    _assert_clean_error(_wqx(tmp_path, tmp_path / "r.md"))
    assert not (tmp_path / "out").exists()


def test_photos_checks_report_before_any_write(tmp_path, unwritable_report):
    _assert_clean_error(_photos_points(tmp_path, tmp_path / "r.md"))
    assert not (tmp_path / "o.csv").exists()
