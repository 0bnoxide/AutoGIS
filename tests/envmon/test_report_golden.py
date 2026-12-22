"""Golden output for the report-family commands (S4 of the slice plan).

Runs each report command on one fixture set and compares every output file to
``tests/fixtures/report_golden/expected.json``, so moving the builders onto the
shared readers cannot change a figure. Regenerate (only for an intended change)
with ``AUTOGIS_REGEN_GOLDEN=1``.
"""
from __future__ import annotations

import csv
import json
import os
import re
from datetime import date, datetime, timezone
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "report_golden"
EXPECTED = FIX / "expected.json"


def _commands(t: Path):
    res, sl = str(FIX / "results.csv"), str(FIX / "screening.yaml")
    return [
        ("max_result.csv", ["build-max-result-dataset", "--results", res,
                            "--screening-levels", sl, "--include-nd"]),
        ("qc.xlsx", ["generate-qc-summary", "--results", res]),
        ("compliance.xlsx", ["build-compliance-table", "--results", res,
                             "--screening-levels", sl]),
        ("reg.xlsx", ["generate-reg-tables", "--results", res, "--screening-levels", sl]),
        ("appendix.xlsx", ["build-report-appendix", "--results", res,
                           "--screening-levels", sl]),
        ("exceed_max.csv", ["build-exceedance-event", "--results", res,
                            "--screening-levels", sl]),
        ("exceed_latest.csv", ["build-exceedance-event", "--results", res,
                               "--screening-levels", sl, "--rule", "latest_per_location"]),
        ("trend.xlsx", ["generate-trend-charts", "--history-csv", res]),
        ("changelog.csv", ["generate-event-changelog", "--prior-csv", str(FIX / "prior.csv"),
                           "--current-csv", str(FIX / "current.csv"),
                           "--out-xlsx", str(t / "changelog.xlsx")]),
        ("env.gpkg", ["export-geopackage", "--wells", str(FIX / "wells.csv"),
                      "--results", res]),
        ("narrative.md", ["generate-site-narrative", "--site", "H281",
                          "--event-label", "Q2", "--max-results", str(t / "max_result.csv"),
                          "--change-log", str(t / "changelog.csv"),
                          "--plan", str(FIX / "plan.csv"), "--results", res,
                          "--screening-levels", sl]),
    ]


def _snapshot(path: Path):
    if path.suffix == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(path)
        return {ws.title: [[None if c is None else str(c) for c in row]
                           for row in ws.iter_rows(values_only=True)]
                for ws in wb.worksheets}
    if path.suffix == ".gpkg":
        con = sqlite3.connect(path)
        try:
            names = [r[0] for r in con.execute(
                "SELECT table_name FROM gpkg_contents ORDER BY table_name")]
            return {n: [[v.hex() if isinstance(v, bytes) else v for v in row]
                        for row in con.execute(f'SELECT * FROM "{n}" ORDER BY 1')]
                    for n in names}
        finally:
            con.close()
    return path.read_text(encoding="utf-8").splitlines()


def test_report_outputs_match_golden(tmp_path):
    got = {}
    for out, args in _commands(tmp_path):
        result = CliRunner().invoke(autogis, ["envmon", *args, "--out", str(tmp_path / out)])
        # exit 1 is a QA gate (warnings in the fixture are deliberate), not a crash
        assert result.exit_code in (0, 1) and not isinstance(
            result.exception, Exception) or isinstance(result.exception, SystemExit), \
            (args[0], result.output)
        got[out] = {"exit": result.exit_code, "stdout": result.output.replace(str(tmp_path), "<tmp>").replace("\\", "/").splitlines(),
                    "file": _snapshot(tmp_path / out)}
    got["changelog.xlsx"] = {"file": _snapshot(tmp_path / "changelog.xlsx")}
    # Today's date (workbook "Generated:" cells) and log timestamps vary by run.
    text = re.sub(r"\n *\"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ [^\n]*", "",
                  json.dumps(got, indent=1, sort_keys=True))
    for today in {date.today(), datetime.now(timezone.utc).date()}:
        text = text.replace(today.isoformat(), "<today>")
    got = json.loads(text)
    if os.environ.get("AUTOGIS_REGEN_GOLDEN"):
        EXPECTED.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n",
                            encoding="utf-8")
    assert got == json.loads(EXPECTED.read_text(encoding="utf-8"))


def test_nan_and_inf_are_not_results(tmp_path):
    """One float rule: a nan/inf cell reads like ND or '<0.5', never as a value."""
    text = (FIX / "results.csv").read_text(encoding="utf-8")
    text = text.replace("MW-2-Q2,2026-06-15,Benzene,3.25", "MW-2-Q2,2026-06-15,Benzene,nan")
    text = text.replace("MW-3,MW-3-Q2,2026-06-15,Toluene,-1.5", "MW-3,MW-3-Q2,2026-06-15,Toluene,inf")
    text = text.replace(",40.2,-105.3\n", ",nan,-105.3\n")
    res = tmp_path / "results.csv"
    res.write_text(text, encoding="utf-8")
    fix_res = str(FIX / "results.csv")
    for out, args in _commands(tmp_path):
        args = [str(res) if a == fix_res else a for a in args]
        if out == "env.gpkg":
            args[args.index(str(FIX / "wells.csv"))] = str(res)
        result = CliRunner().invoke(autogis, ["envmon", *args, "--out", str(tmp_path / out)])
        assert not isinstance(result.exception, Exception) or isinstance(
            result.exception, SystemExit), (args[0], result.output)
        if out == "reg.xlsx":  # #774: a non-finite detect refuses the table
            assert result.exit_code == 1 and "reg_table_non_finite_result" in result.output
            assert not (tmp_path / out).exists()
            continue
        snap = json.dumps(_snapshot(tmp_path / out)).lower()
        # the raw-text cells (gpkg results table) echo the input
        snap = snap.replace('"nan"', "").replace('"inf"', "")
        assert "nan" not in snap and "inf" not in snap, (out, snap)


@pytest.mark.parametrize("reverse", [False, True])
def test_regulatory_exceedance_survives_qc_order(tmp_path, reverse):
    from openpyxl import load_workbook
    header, *rows = (FIX / "results.csv").read_text(encoding="utf-8").splitlines()
    event = [row for row in rows if "2026-06-15" in row]
    if reverse:
        event.reverse()
    src, out = tmp_path / "event.csv", tmp_path / "reg.xlsx"
    src.write_text("\n".join([header, *event]), encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "generate-reg-tables", "--results", str(src),
        "--screening-levels", str(FIX / "screening.yaml"), "--out", str(out)])
    assert result.exit_code == 0 and "Exceedances: 1" in result.output, result.output
    cell = load_workbook(out)["All Analytes"]["B4"]
    assert cell.value == "12.5**" and cell.fill.patternType == "solid"


@pytest.mark.parametrize("options,expected", [
    (["--rule", "latest_per_location"], "MW-1-Q2"),
    (["--rule", "specific_event_date", "--event-date", "2026-06-15"], "MW-1-Q2"),
    (["--rule", "date_range_latest", "--date-from", "2026-03-01",
      "--date-to", "2026-03-31"], "MW-1-Q1"),
    (["--rule", "max_exceedance_per_location"], "MW-1-Q2"),
])
def test_exceedance_event_filters_before_selection(tmp_path, options, expected):
    header, *rows = (FIX / "results.csv").read_text(encoding="utf-8").splitlines()
    # Put the blank first and make the duplicate the highest concentration.
    src, out = tmp_path / "events.csv", tmp_path / "exceed.csv"
    src.write_text("\n".join([header, *reversed(rows)]).replace(",11.0,", ",99.0,"),
                   encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "build-exceedance-event", "--results", str(src), *options,
        "--screening-levels", str(FIX / "screening.yaml"), "--out", str(out)])
    assert result.exit_code == 0, result.output
    with out.open(encoding="utf-8") as f:
        [record] = [r for r in csv.DictReader(f)
                    if r["location_id"] == "MW-1" and r["analyte_name"] == "Benzene"]
    assert record["sample_id"] == expected and record["has_exceedance"] == "True"


def test_appendix_qc_only_event_cannot_substitute_another_date(tmp_path):
    header, *rows = (FIX / "results.csv").read_text(encoding="utf-8").splitlines()
    selected = [row for row in rows if "2026-03-15" in row or "MW-1-Q2-TB" in row]
    src, out = tmp_path / "events.csv", tmp_path / "appendix.xlsx"
    src.write_text("\n".join([header, *selected]), encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "build-report-appendix", "--results", str(src),
        "--event-dates", "2026-06-15", "--out", str(out)])
    assert result.exit_code == 1 and "empty_appendix_workbook" in result.output
    assert set(_snapshot(out)) == {"No Data"}
