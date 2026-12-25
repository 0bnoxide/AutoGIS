"""The optional engine must never affect unrelated AutoGIS tools."""
from importlib.machinery import SourceFileLoader
from pathlib import Path
import sys
from types import SimpleNamespace

from click.testing import CliRunner
import pytest

from autogis.adapters.cli import autogis
from autogis.runtime import capabilities

TOOLBOX = Path(__file__).resolve().parents[1] / "autogis/adapters/toolbox.pyt"
COMMAND = "assess-surface-accuracy"


def load_toolbox(monkeypatch):
    monkeypatch.setitem(sys.modules, "arcpy", SimpleNamespace(
        Parameter=lambda **kw: SimpleNamespace(**kw, setErrorMessage=lambda text: None)))
    module = SimpleNamespace()
    exec(SourceFileLoader("auto_test", str(TOOLBOX)).get_code("auto_test"), vars(module))
    return module


def test_registry_and_redirect():
    assert capabilities.PYT_TOOLS[COMMAND] == "AssessSurfaceAccuracy"
    assert capabilities.requires_arcpy(COMMAND) and COMMAND in capabilities.PYT_ONLY
    result = CliRunner().invoke(autogis, ["envmon", COMMAND])
    assert result.exit_code != 0 and "AssessSurfaceAccuracy" in result.output


def test_missing_companion_keeps_other_tools_available(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(tmp_path / "history.csv"))
    module = load_toolbox(monkeypatch)
    assert module.CompareDroneSurfaces in module.Toolbox().tools
    assert module.AssessSurfaceAccuracy in module.Toolbox().tools
    from autogis.adapters import surface_accuracy as sa
    monkeypatch.setattr(sa.metadata, "distribution", lambda name: (_ for _ in ()).throw(
        sa.metadata.PackageNotFoundError(name)))
    tool = module.AssessSurfaceAccuracy()
    params = tool.getParameterInfo()
    assert len(params) == 1 and params[0].name == "installation"
    tool.updateParameters(params)
    tool.updateMessages(params)
    errors = []
    params[0].valueAsText = ""
    with pytest.raises(sa.EngineError, match="0.9.1"):
        tool.execute(params, SimpleNamespace(addErrorMessage=errors.append))
    assert "docs/pro-install.md" in errors[0]
    history = (tmp_path / "history.csv").read_text(encoding="utf-8-sig")
    assert COMMAND in history and "error" in history


def test_identity_fails_closed(monkeypatch, tmp_path):
    from autogis.adapters import surface_accuracy as sa
    dist = SimpleNamespace(version="0.9.0", locate_file=lambda _: tmp_path)
    monkeypatch.setattr(sa.metadata, "distribution", lambda name: dist)
    with pytest.raises(sa.EngineError, match="0.9.0"):
        sa.engine()
    dist.version = sa.VERSION
    (tmp_path / "core.py").write_text("unexpected", encoding="utf-8")
    with pytest.raises(sa.EngineError, match="digest"):
        sa.engine()
    monkeypatch.setattr(sa, "DIGEST", sa.digest(tmp_path))
    monkeypatch.setitem(sys.modules, sa.PACKAGE + ".core", SimpleNamespace(
        __file__=str(tmp_path.parent / "core.py")))
    with pytest.raises(sa.EngineError, match="Restart"):
        sa.engine()


def test_missing_report_dependency_is_actionable(monkeypatch):
    from autogis.adapters import surface_accuracy as sa
    def missing(name):
        if name == "matplotlib":
            raise ImportError("missing plotting library")
    monkeypatch.setattr(sa, "import_module", missing)
    with pytest.raises(sa.EngineError, match="matplotlib"):
        sa.dependencies(["grid.tif"])


def test_wrapper_delegates_parameters_and_execution(monkeypatch):
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    module = load_toolbox(monkeypatch)
    from autogis.adapters import surface_accuracy as sa
    calls = []
    params = [SimpleNamespace(name="surfaces", values=["a.tif"], valueAsText="a.tif")]
    fake = SimpleNamespace(getParameterInfo=lambda: params,
                           updateParameters=lambda p: calls.append(p),
                           updateMessages=lambda p: calls.append(p),
                           execute=lambda p, m: calls.append(p))
    monkeypatch.setattr(sa, "engine", lambda: fake)
    monkeypatch.setattr(sa, "dependencies", lambda paths: calls.append(paths))
    tool = module.AssessSurfaceAccuracy()
    assert tool.getParameterInfo() is params
    tool.updateParameters(params)
    tool.updateMessages(params)
    tool.execute(params, SimpleNamespace(addMessage=lambda message: None))
    assert calls == [params, params, ["a.tif"], params]


def test_history_cannot_overwrite_a_survey_on_failure(monkeypatch, tmp_path):
    module = load_toolbox(monkeypatch)
    from autogis.adapters import surface_accuracy as sa

    raw = b"P1,1200,400000,100,CHK\n"
    survey = tmp_path / "run_history.csv"
    survey.write_bytes(raw)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTOGIS_RUN_HISTORY", raising=False)

    def unavailable():
        raise sa.EngineError("No engine")

    monkeypatch.setattr(sa, "engine", unavailable)
    params = [SimpleNamespace(name="checkpoints", valueAsText=str(survey))]
    errors = []
    with pytest.raises(sa.EngineError):
        module.AssessSurfaceAccuracy().execute(params, SimpleNamespace(addErrorMessage=errors.append))
    assert survey.read_bytes() == raw
    assert "AUTOGIS_RUN_HISTORY" in errors[0]


def test_builder_rejects_moved_tag_before_writing(monkeypatch, tmp_path):
    from tools import build_surface_accuracy as builder

    monkeypatch.setattr(builder.subprocess, "check_output", lambda args: b"deadbeef\n")
    with pytest.raises(ValueError, match="v0.9.1"):
        builder.build(tmp_path / "source", tmp_path / "stage")
    assert not (tmp_path / "stage").exists()


def test_shadowed_package_is_rejected_before_import(monkeypatch, tmp_path):
    from autogis.adapters import surface_accuracy as sa

    dist = SimpleNamespace(version=sa.VERSION, locate_file=lambda _: tmp_path)
    monkeypatch.setattr(sa.metadata, "distribution", lambda name: dist)
    monkeypatch.setattr(sa, "DIGEST", sa.digest(tmp_path))
    wrong = SimpleNamespace(origin=str(tmp_path.parent / "__init__.py"))
    monkeypatch.setattr(sa.util, "find_spec", lambda name: wrong)
    with pytest.raises(sa.EngineError, match="shadows"):
        sa.engine()
