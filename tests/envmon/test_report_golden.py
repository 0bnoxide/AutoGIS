"""Golden output for the report-family commands (S4 of the slice plan).

Runs each report command on one fixture set and compares every output file to
``tests/fixtures/report_golden/expected.json``, so moving the builders onto the
shared readers cannot change a figure. Regenerate (only for an intended change)
with ``AUTOGIS_REGEN_GOLDEN=1``.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timezone
import sqlite3
from pathlib import Path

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
        snap = json.dumps(_snapshot(tmp_path / out)).lower()
        # the raw-text cells (gpkg results table, reg-table text) echo the input
        snap = snap.replace('"nan"', "").replace('"inf"', "")
        assert "nan" not in snap and "inf" not in snap, (out, snap)
