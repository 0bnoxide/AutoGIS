"""#710 / ADR-0149: the regulatory table shows each well's latest event only.

Fixture and cell-by-cell rationale: ``tests/fixtures/report_latest_rule/``.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from openpyxl import load_workbook

from autogis.adapters.cli import autogis

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "report_latest_rule"
SL = str(FIX / "screening.yaml")
QC_SENTINEL = "777"  # value carried only by -TB/-MB/-FD rows


def _write(tmp_path, name, keep=lambda line: True, reverse=False, extra=()):
    header, *rows = (FIX / name).read_text(encoding="utf-8").splitlines()
    rows = [r for r in rows if keep(r)] + list(extra)
    src = tmp_path / f"{'rev' if reverse else 'fwd'}_{name}"
    src.write_text("\n".join([header, *(rows[::-1] if reverse else rows)]), encoding="utf-8")
    return src


def _reg(src, out, *more):
    return CliRunner().invoke(autogis, [
        "envmon", "generate-reg-tables", "--results", str(src),
        "--screening-levels", SL, "--out", str(out), *more])


def _table(out):
    ws = load_workbook(out)["All Analytes"]
    return {row[0]: row[1:4] for row in ws.iter_rows(min_row=4, values_only=True)}


def _cells(path):
    if path.suffix == ".csv":
        with path.open(encoding="utf-8") as f:
            return [v for row in csv.reader(f) for v in row]
    return [str(c) for ws in load_workbook(path).worksheets
            for row in ws.iter_rows(values_only=True) for c in row if c is not None]


def _errors(output):
    return sorted(line for line in output.splitlines() if line.startswith("[ERROR]"))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("name", ["results.csv", "same_date.csv"])
@pytest.mark.parametrize("cmd,extra,out", [
    ("generate-reg-tables", [], "reg.xlsx"),
    ("build-max-result-dataset", ["--include-nd"], "max.csv"),
    ("build-compliance-table", [], "compliance.xlsx"),
])
def test_qc_rows_never_reach_well_results(tmp_path, name, reverse, cmd, extra, out):
    src, dst = _write(tmp_path, name, reverse=reverse), tmp_path / out
    result = CliRunner().invoke(autogis, ["envmon", cmd, "--results", str(src),
                                          "--screening-levels", SL, *extra, "--out", str(dst)])
    assert QC_SENTINEL not in result.output
    if dst.exists():  # generate-reg-tables refuses same_date.csv (see below)
        assert not [c for c in _cells(dst) if QC_SENTINEL in c]


@pytest.mark.parametrize("reverse", [False, True])
def test_reg_table_keeps_each_wells_latest_event_only(tmp_path, reverse):
    out = tmp_path / "reg.xlsx"
    result = _reg(_write(tmp_path, "results.csv", reverse=reverse), out)
    assert result.exit_code == 0 and "Exceedances: 0" in result.output, result.output
    # MW-A latest = 2026-06-15: Toluene untested there stays blank, never the
    # older 100; MW-B latest = 2026-05-01 (its own, not the site's latest).
    assert _table(out) == {"MW-A": (3, "—", "ND"), "MW-B": ("ND", 2, "—")}


def test_identical_duplicate_rows_are_not_a_conflict(tmp_path):
    dup = "H281,MW-A,MW-A-Q2,2026-06-15,Benzene,3.0,,ug/L,1.0,0.5,5,3.0,0,40.1,-105.2"
    out = tmp_path / "reg.xlsx"
    result = _reg(_write(tmp_path, "results.csv", extra=[dup]), out)
    assert result.exit_code == 0, result.output
    assert _table(out)["MW-A"] == (3, "—", "ND")


def test_qualifier_only_difference_is_a_conflict(tmp_path):
    j = "H281,MW-A,MW-A-Q2,2026-06-15,Benzene,3.0,J,ug/L,1.0,0.5,5,3.0,0,40.1,-105.2"
    out = tmp_path / "reg.xlsx"
    result = _reg(_write(tmp_path, "results.csv", extra=[j]), out)
    assert result.exit_code == 1 and not out.exists(), result.output
    assert _errors(result.output) == [
        "[ERROR] reg_table_conflicting_results: MW-A Benzene on 2026-06-15 has "
        "conflicting results (MW-A-Q2: 3.0; MW-A-Q2: 3.0 J) -> Resolve the "
        "duplicate results in the input; no workbook was written."]


def test_same_date_conflicts_refuse_whole_table_in_any_order(tmp_path):
    runs = []
    for reverse in (False, True):
        out, report = tmp_path / f"reg{reverse}.xlsx", tmp_path / f"qa{reverse}.json"
        result = _reg(_write(tmp_path, "same_date.csv", reverse=reverse), out,
                      "--report", str(report))
        assert result.exit_code == 1 and not out.exists(), result.output
        assert "Status: FAIL" in result.output
        assert json.loads(report.read_text(encoding="utf-8"))["status"] == "FAIL"
        runs.append(_errors(result.output))
    assert runs[0] == runs[1]
    assert [e.split(" has ")[0] for e in runs[0]] == [
        "[ERROR] reg_table_conflicting_results: MW-C Benzene on 2026-06-15",
        "[ERROR] reg_table_conflicting_results: MW-E Benzene on 2026-06-15",
        "[ERROR] reg_table_conflicting_results: MW-E Toluene on 2026-06-15"]
    assert "(MW-C-AM: 3.0; MW-C-PM: 7.0)" in runs[0][0]
    assert "(MW-E-Q2: 4.0; MW-E-Q2: 6.0)" in runs[0][1]
    assert "(MW-E-Q2: ND U; MW-E-Q2: 2.0)" in runs[0][2]


@pytest.mark.parametrize("reverse", [False, True])
def test_samples_on_one_date_form_one_event(tmp_path, reverse):
    # MW-C-AM and MW-C-PM share 2026-06-15; without the conflicting Benzene
    # they are one event, so AM-only Toluene 20 reports and Q1 Xylenes doesn't.
    out = tmp_path / "reg.xlsx"
    src = _write(tmp_path, "same_date.csv", reverse=reverse,
                 keep=lambda r: r.startswith("H281,MW-C,") and ",Benzene," not in r)
    result = _reg(src, out)
    assert result.exit_code == 0, result.output
    header = next(load_workbook(out)["All Analytes"].iter_rows(min_row=2, values_only=True))
    assert header[:3] == ("Location", "Toluene", "Xylenes")
    assert _table(out) == {"MW-C": (20, "—", None)}
