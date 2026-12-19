"""CLI tests for envmon process-level-loop (Tool 8.1)."""
import csv
import dataclasses
from datetime import date
from pathlib import Path

import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis
from autogis.core.common.schema.survey import LevelLoopObservation


def _write_obs_csv(path: Path, obs_list):
    fields = [f.name for f in dataclasses.fields(LevelLoopObservation)
              if f.name != "table_name"]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for obs in obs_list:
            row = {f: getattr(obs, f) for f in fields}
            w.writerow(row)


def _obs(setup, point, bs=None, fs=None, is_=None):
    return LevelLoopObservation(run_id="L1", setup_id=str(setup), point_id=point,
                                backsight=bs, foresight=fs, intermediate_sight=is_)


def test_help_lists_options():
    r = CliRunner().invoke(autogis, ["envmon", "process-level-loop", "--help"])
    assert r.exit_code == 0
    for opt in ("--observations-csv", "--known-elevation", "--benchmark-id",
                "--tolerance", "--run-output", "--observations-output"):
        assert opt in r.output


def test_happy_path_perfect_loop(tmp_path):
    obs = [
        _obs(1, "BM", bs=2.000),
        _obs(1, "TP1", fs=3.000),
        _obs(2, "TP1", bs=4.000),
        _obs(2, "BM", fs=3.000),
    ]
    obs_csv = tmp_path / "obs.csv"
    run_out = tmp_path / "run.csv"
    obs_out = tmp_path / "obs_out.csv"
    _write_obs_csv(obs_csv, obs)

    r = CliRunner().invoke(autogis, [
        "envmon", "process-level-loop",
        "--observations-csv", str(obs_csv),
        "--run-id", "L1",
        "--site-id", "S",
        "--survey-date", "2026-04-01",
        "--benchmark-id", "BM",
        "--known-elevation", "100.0",
        "--tolerance", "0.05",
        "--run-output", str(run_out),
        "--observations-output", str(obs_out),
    ])
    assert r.exit_code == 0, r.output
    assert run_out.exists()
    assert obs_out.exists()
    with run_out.open(encoding="utf-8") as fh:
        run_rows = list(csv.DictReader(fh))
    assert len(run_rows) == 1
    assert float(run_rows[0]["misclosure_ft"]) == 0.0


def test_misclosure_error_exits_nonzero(tmp_path):
    obs = [
        _obs(1, "BM", bs=2.000),
        _obs(1, "TP1", fs=3.000),
        _obs(2, "TP1", bs=4.000),
        _obs(2, "BM", fs=2.900),  # misclosure 0.100 > 0.05
    ]
    obs_csv = tmp_path / "obs.csv"
    run_out = tmp_path / "run.csv"
    obs_out = tmp_path / "obs_out.csv"
    _write_obs_csv(obs_csv, obs)

    r = CliRunner().invoke(autogis, [
        "envmon", "process-level-loop",
        "--observations-csv", str(obs_csv),
        "--run-id", "L1",
        "--site-id", "S",
        "--survey-date", "2026-04-01",
        "--benchmark-id", "BM",
        "--known-elevation", "100.0",
        "--tolerance", "0.05",
        "--run-output", str(run_out),
        "--observations-output", str(obs_out),
    ])
    # Should exit 1 because misclosure ERROR with --fail-on error
    assert r.exit_code == 1


@pytest.mark.parametrize("option", ["--known-elevation", "--tolerance"])
@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1e999"])
def test_nonfinite_option_rejected_before_writing(tmp_path, option, value):
    result = _invoke_loop(tmp_path, value if option == "--known-elevation" else "100",
                          value if option == "--tolerance" else "0.05")
    assert result.exit_code == 2, result.output
    assert option in result.output and "Invalid value" in result.output


def test_finite_inputs_overflow_misclosure(tmp_path):
    # Final elevation -1e308 and benchmark +1e308 are finite, their difference isn't.
    result = _invoke_loop(tmp_path, "1e308", "1", foresight=1e308)
    assert result.exit_code == 1, result.output
    assert "misclosure" in result.output.lower() and "finite" in result.output


def _invoke_loop(tmp_path, known, tolerance, foresight=1.0):
    src, run, adjusted = (tmp_path / f"{name}.csv" for name in ("src", "run", "adj"))
    _write_obs_csv(src, [_obs(1, "BM", bs=1), _obs(1, "TP", fs=foresight),
                         _obs(2, "TP", bs=1), _obs(2, "BM", fs=foresight)])
    run.write_bytes(b"prior run")
    result = CliRunner().invoke(autogis, [
        "envmon", "process-level-loop", "--observations-csv", str(src),
        "--run-id", "L1", "--site-id", "S", "--survey-date", "2026-04-01",
        "--benchmark-id", "BM", "--known-elevation", known, "--tolerance", tolerance,
        "--run-output", str(run), "--observations-output", str(adjusted)])
    assert "Status: PASS" not in result.output and "Adjusted: True" not in result.output
    assert "Traceback" not in result.output
    assert run.read_bytes() == b"prior run"
    assert not adjusted.exists()
    return result
