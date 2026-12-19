"""The live #699 export rendered both files, then failed at the registry cursor."""
from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from autogis.core.common.qa import QACollector
from autogis.core.envmon import export_figures
from autogis.core.envmon.gdb_schema import TABLE_SCHEMAS


@pytest.mark.parametrize("event, expected_date, warnings", [
    ("2026-05-01", datetime(2026, 5, 1), []),
    ("2026Q2", None, ["bad_event_date"]),  # gen-map-series also accepts IDs
])
def test_register_exports_matches_gdb_schema(
        monkeypatch, tmp_path, event, expected_date, warnings):
    gdb = tmp_path / "site.gdb"
    rows = []

    def insert_cursor(table, fields):
        assert table == str(gdb / "Env_FigureRegistry")
        columns = {name for name, _, _ in TABLE_SCHEMAS["Env_FigureRegistry"]}
        assert set(fields) <= columns

        def insert_row(values):
            rows.append(dict(zip(fields, values, strict=True)))

        return nullcontext(SimpleNamespace(insertRow=insert_row))

    arcpy = SimpleNamespace(Exists=lambda table: True,
                            da=SimpleNamespace(InsertCursor=insert_cursor))
    monkeypatch.setattr(export_figures, "_arcpy", lambda: arcpy)
    qa = QACollector()
    written = [tmp_path / "figure_v2.pdf", tmp_path / "figure.png"]
    export_figures.register_exports(gdb, written, "S1", event, "F1", qa)

    assert [r.category for r in qa.records] == warnings
    assert [row["OutputFileName"] for row in rows] == ["figure_v2.pdf", "figure.png"]
    for row in rows:
        assert row["SiteID"] == "S1"
        assert row["FigureSpecID"] == "F1"
        assert row["EventDate"] == expected_date
        assert isinstance(row["LastExportDate"], datetime)
        assert row["ExportStatus"] == "EXPORTED"


def test_no_exports_do_not_open_cursor_or_report_a_stored_date(monkeypatch, tmp_path):
    arcpy = MagicMock()
    arcpy.Exists.return_value = True
    monkeypatch.setattr(export_figures, "_arcpy", lambda: arcpy)
    qa = QACollector()
    export_figures.register_exports(tmp_path, [], "S1", "2026Q2", "F1", qa)
    arcpy.da.InsertCursor.assert_not_called()
    assert qa.records == []
