"""The S10 modules reach arcpy through runtime.sessions.arcpy_env (ADR-0040).

The arcpy bodies themselves need ArcGIS Pro, so these tests only prove the
seam: patching ``arcpy_env`` is enough to intercept each function's first
arcpy access, which a raw ``import arcpy`` would bypass.
"""
import logging

import pytest

from autogis.runtime import sessions


class _Reached(Exception):
    pass


def _boom():
    raise _Reached


@pytest.fixture
def seam(monkeypatch):
    monkeypatch.setattr(sessions, "arcpy_env", _boom)


def test_upgrade_gdb_schema_uses_arcpy_env(seam):
    from autogis.core.envmon.upgrade_schema import upgrade_gdb_schema
    with pytest.raises(_Reached):
        upgrade_gdb_schema("x.gdb")


def test_add_rasters_to_catalog_uses_arcpy_env(seam):
    from autogis.core.envmon.import_drone_products import add_rasters_to_catalog
    with pytest.raises(_Reached):
        add_rasters_to_catalog("x.gdb", "cat", [])


def test_export_event_snapshot_uses_arcpy_env(seam, tmp_path):
    from autogis.core.envmon.export_snapshot import export_event_snapshot
    with pytest.raises(_Reached):
        export_event_snapshot("x.gdb", "S1", "E1", str(tmp_path))


def _record(level):
    return logging.LogRecord("t", level, __file__, 1, "hello", None, None)


def test_arcpy_handler_is_silent_without_arcpy(monkeypatch):
    from autogis.core.common.logging import _ArcpyHandler

    def _missing():
        raise ImportError("no arcpy")
    monkeypatch.setattr(sessions, "arcpy_env", _missing)
    _ArcpyHandler().emit(_record(logging.INFO))  # must not raise


def test_arcpy_handler_routes_by_level(monkeypatch):
    from autogis.core.common.logging import _ArcpyHandler

    calls = []

    class _Fake:
        def AddMessage(self, m): calls.append(("msg", m))
        def AddWarning(self, m): calls.append(("warn", m))
        def AddError(self, m): calls.append(("err", m))

    monkeypatch.setattr(sessions, "arcpy_env", lambda: _Fake())
    h = _ArcpyHandler()
    for lvl in (logging.INFO, logging.WARNING, logging.ERROR):
        h.emit(_record(lvl))
    assert [c[0] for c in calls] == ["msg", "warn", "err"]
