import builtins, pytest
from autogis.adapters.guard import require_runtime, RuntimeUnavailable


def test_local_tool_errors_without_arcpy(monkeypatch):
    real = builtins.__import__
    def fake(name, *a, **k):
        if name == "arcpy":
            raise ModuleNotFoundError("No module named 'arcpy'")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(RuntimeUnavailable) as e:
        require_runtime("validate-db")
    assert str(e.value) == (
        "Tool 'validate-db' needs arcpy (ArcGIS Pro). Run this CLI command "
        "inside a cloned arcgispro-py3 env, or use the ValidateDatabase tool "
        "in the .pyt toolbox inside Pro.")


def test_redirect_only_tool_points_at_the_pyt_only(monkeypatch):
    # #732: these CLI bodies redirect to Pro even with arcpy present, so a
    # cloned env is no help.
    from autogis.adapters import guard
    monkeypatch.setattr(guard, "_arcpy_present", lambda: False)
    with pytest.raises(RuntimeUnavailable) as e:
        require_runtime("import-gdb")
    assert str(e.value) == (
        "Tool 'import-gdb' runs in ArcGIS Pro only: use the ImportToGdb tool "
        "in the .pyt toolbox.")


def test_local_tool_without_pyt_entry_says_so(monkeypatch):
    from autogis.adapters import guard
    from autogis.runtime.capabilities import PYT_TOOLS, TOOLS, Runtime
    name = next(n for n, rt in TOOLS.items()
                if rt is Runtime.LOCAL and n not in PYT_TOOLS)
    monkeypatch.setattr(guard, "_arcpy_present", lambda: False)
    with pytest.raises(RuntimeUnavailable) as e:
        require_runtime(name)
    assert str(e.value) == (
        f"Tool '{name}' needs arcpy (ArcGIS Pro). Run this CLI command "
        f"inside a cloned arcgispro-py3 env. This tool has no .pyt toolbox "
        f"entry (ADR-0039), so the cloned env is the only way to run it.")


def test_cloud_ok_tool_passes_without_arcpy():
    require_runtime("inspect")   # no raise
