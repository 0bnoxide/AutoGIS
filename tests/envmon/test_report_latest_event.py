"""#710 / ADR-0149: the regulatory table shows each well's latest event only.

Fixture and cell-by-cell rationale: ``tests/fixtures/report_latest_rule/``.
Same-date ties (``same_date.csv``) are an open owner question and are pinned
here only for the QC exclusion, never for a chosen value.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest
from click.testing import CliRunner
from openpyxl import load_workbook

from autogis.adapters.cli import autogis

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "report_latest_rule"
SL = str(FIX / "screening.yaml")
QC_SENTINEL = "777"  # value carried only by -TB/-MB/-FD rows


def _ordered(tmp_path, name, reverse):
    header, *rows = (FIX / name).read_text(encoding="utf-8").splitlines()
    src = tmp_path / f"{'rev' if reverse else 'fwd'}_{name}"
    src.write_text("\n".join([header, *(rows[::-1] if reverse else rows)]), encoding="utf-8")
    return src


def _run(args):
    result = CliRunner().invoke(autogis, ["envmon", *args])
    assert result.exit_code == 0, result.output
    return result


def _cells(path):
    if path.suffix == ".csv":
        with path.open(encoding="utf-8") as f:
            return [v for row in csv.reader(f) for v in row]
    return [str(c) for ws in load_workbook(path).worksheets
            for row in ws.iter_rows(values_only=True) for c in row if c is not None]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("name", ["results.csv", "same_date.csv"])
@pytest.mark.parametrize("cmd,extra,out", [
    ("generate-reg-tables", [], "reg.xlsx"),
    ("build-max-result-dataset", ["--include-nd"], "max.csv"),
    ("build-compliance-table", [], "compliance.xlsx"),
])
def test_qc_rows_never_reach_well_results(tmp_path, name, reverse, cmd, extra, out):
    src, dst = _ordered(tmp_path, name, reverse), tmp_path / out
    CliRunner().invoke(autogis, ["envmon", cmd, "--results", str(src),
                                 "--screening-levels", SL, *extra, "--out", str(dst)])
    assert dst.exists()
    assert not [c for c in _cells(dst) if QC_SENTINEL in c]


@pytest.mark.parametrize("reverse", [False, True])
def test_reg_table_keeps_each_wells_latest_event_only(tmp_path, reverse):
    src, out = _ordered(tmp_path, "results.csv", reverse), tmp_path / "reg.xlsx"
    result = _run(["generate-reg-tables", "--results", str(src),
                   "--screening-levels", SL, "--out", str(out)])
    assert "Exceedances: 0" in result.output, result.output
    ws = load_workbook(out)["All Analytes"]
    table = {row[0]: row[1:4] for row in ws.iter_rows(min_row=4, values_only=True)}
    # MW-A latest = 2026-06-15: Toluene untested there stays blank, never the
    # older 100; MW-B latest = 2026-05-01 (its own, not the site's latest).
    assert table == {"MW-A": (3, "—", "ND"), "MW-B": ("ND", 2, "—")}
