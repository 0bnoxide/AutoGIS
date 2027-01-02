"""The optional engine must never affect unrelated AutoGIS tools."""
import csv
from importlib import import_module
from importlib.machinery import SourceFileLoader
import json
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


def test_wrapper_delegates_parameters_and_execution(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    module = load_toolbox(monkeypatch)
    from autogis.adapters import surface_accuracy as sa
    calls = []
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"status":"COMPLETE","warnings":[],"errors":{}}', encoding="utf-8")
    params = [SimpleNamespace(name="surfaces", values=["a.tif"], valueAsText="a.tif"),
              SimpleNamespace(name="manifest", valueAsText=str(manifest))]
    fake = SimpleNamespace(getParameterInfo=lambda: params,
                           updateParameters=lambda p: calls.append(p),
                           updateMessages=lambda p: calls.append(p),
                           execute=lambda p, m: calls.append(p))
    monkeypatch.setattr(sa, "engine", lambda: fake)
    monkeypatch.setattr(sa, "import_module", lambda name: SimpleNamespace(a=object()))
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


@pytest.mark.parametrize(("source", "destination", "existing"), [
    ("survey.shp", "survey.dbf", True),
    ("A.tif", "A.tfw", True),
    ("A.tif", "A.tif.aux.xml", False),
    ("survey.shp", "survey.prj", False),
    ("tin", "tin/log.csv", False),
    ("a.gdb/Survey", "a.gdb/log.csv", False),
    ("A.tif", "survey.csv", True),
    ("A.tif", "other.csv", True),
    ("A.tif", "link.csv", True),
])
def test_history_protects_components_before_execute(monkeypatch, tmp_path, source, destination, existing):
    from autogis.adapters import surface_accuracy as sa

    path = tmp_path / source
    history = tmp_path / destination
    if source == "tin":
        path.mkdir()
    elif ".gdb" in source:
        path.parent.mkdir()
    else:
        path.touch()
    if destination == "link.csv":
        dbf = tmp_path / "survey.dbf"
        dbf.touch()
        history.hardlink_to(dbf)
    elif existing:
        history.write_bytes(b"field,measure\nA,3\n")
    before = history.read_bytes() if existing else None
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(history))
    params = [SimpleNamespace(name="surfaces", values=[path], valueAsText=str(path)),
              SimpleNamespace(name="checkpoints", valueAsText=str(tmp_path / "survey.shp"))]
    monkeypatch.setattr(sa, "engine", lambda: pytest.fail("unsafe history reached execution"))
    with pytest.raises(sa.EngineError, match="AUTOGIS_RUN_HISTORY"):
        load_toolbox(monkeypatch).AssessSurfaceAccuracy().execute(
            params, SimpleNamespace(addErrorMessage=lambda text: None))
    assert history.read_bytes() == before if existing else not history.exists()


@pytest.mark.parametrize("conflict", ["cold", "cached_path", "cached_spec", "namespace", "cached_child"])
def test_first_engine_resolution(monkeypatch, tmp_path, conflict):
    from autogis.adapters import surface_accuracy as sa

    name = "_qa_engine_" + conflict
    pkg = tmp_path / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text(f"VERSION = {sa.VERSION!r}")
    (pkg / "binding.py").write_text("class Assess: pass")
    core = pkg / "core.py"
    core.write_text("# identical")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(sa, "PACKAGE", name)
    monkeypatch.setattr(sa, "DIGEST", sa.digest(pkg))
    dist = SimpleNamespace(version=sa.VERSION, locate_file=lambda _: pkg)
    monkeypatch.setattr(sa.metadata, "distribution", lambda _: dist)
    try:
        if conflict == "cold":
            (pkg / "core").mkdir()
            (pkg / "core/__init__.py").write_bytes(core.read_bytes())
        else:
            parent = import_module(name)
            if conflict == "cached_path":
                parent.__path__ = [str(tmp_path), str(pkg)]
            elif conflict == "cached_spec":
                parent.__spec__.submodule_search_locations = [str(tmp_path)]
            elif conflict == "namespace":
                parent.__spec__.origin = None
            elif conflict == "cached_child":
                child = import_module(name + ".core")
                child.__spec__.origin = str(tmp_path / "core.py")
        with pytest.raises(sa.EngineError, match="Restart"):
            sa.engine()
        assert name + ".binding" not in sys.modules
        if conflict == "cold":
            assert name + ".core" not in sys.modules
        else:
            assert sys.modules[name] is parent
    finally:
        for key in (name + ".core", name + ".binding", name):
            sys.modules.pop(key, None)


@pytest.mark.parametrize(("status", "expected", "warnings", "errors"), [
    ("COMPLETE", "success", 0, 0), ("Mask", "success", 1, 0),
    ("PARTIAL", "success", 5, 0), ("Rejected", "error", 0, 1),
    ("All surfaces failed.", "error", 3, 1),
    ("Common terrain surface failed", "error", 2, 1),
    ("Unexpected downstream failure", "error", 1, 1),
])
def test_assessment_history(monkeypatch, tmp_path, status, expected, warnings, errors):
    from autogis.adapters import surface_accuracy as sa

    history = tmp_path / "runs.csv"
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(history))
    model = {"status": "PARTIAL" if status == "PARTIAL" else "COMPLETE",
             "warnings": ["mask conflict"] * (3 if status == "PARTIAL" else warnings),
             "errors": {"US": "unit mismatch", "BandMetres": "band Z unit"} if status == "PARTIAL" else {}}
    manifest = tmp_path / "manifest.json"
    params = [SimpleNamespace(name="surfaces", valueAsText="A;US;BandMetres", values=["A", "US", "BandMetres"]),
              SimpleNamespace(name="manifest", valueAsText=str(manifest))]

    emitted = []
    api = SimpleNamespace(AddWarning=emitted.append, AddError=emitted.append)
    pipeline = SimpleNamespace(a=api)
    monkeypatch.setattr(sa, "import_module", lambda name: pipeline)

    def execute(p, m):
        for i in range(warnings):
            pipeline.a.AddWarning(f"problem {i}")
        if errors:
            pipeline.a.AddError("bad units")
            raise ValueError(status + " bad units")
        manifest.write_text(json.dumps(model), encoding="utf-8")

    monkeypatch.setattr(sa, "engine", lambda: SimpleNamespace(execute=execute))
    monkeypatch.setattr(sa, "dependencies", lambda paths: None)
    tool = load_toolbox(monkeypatch).AssessSurfaceAccuracy()
    messages = SimpleNamespace(addMessage=lambda msg: None)
    if errors:
        with pytest.raises(ValueError):
            tool.execute(params, messages)
    else:
        tool.execute(params, messages)
    assert pipeline.a is api and len(emitted) == warnings + errors
    with history.open(newline="", encoding="utf-8") as f:
        row, = csv.DictReader(f)
    assert (row["status"], int(row["qa_count_warning"]), int(row["qa_count_error"])) == (
        expected, warnings, errors)
    if errors:
        assert "bad units" in row["message"]
        if warnings:
            assert json.loads(row["outputs"])["warnings"] == emitted[:-1]
    else:
        assert json.loads(row["outputs"])["assessment_status"] == model["status"]
        if status == "PARTIAL":
            assert "PARTIAL" in row["message"] and "US" in row["message"]


@pytest.mark.parametrize("suffix", [".las", ".lasd"])
@pytest.mark.parametrize("existing", [False, True])
def test_history_cannot_occupy_a_referenced_index(monkeypatch, tmp_path, suffix, existing):
    from autogis.adapters import surface_accuracy as sa

    cloud = tmp_path / "data" / "Points.las"
    cloud.parent.mkdir()
    cloud.touch()
    src = tmp_path / "Collection.lasd" if suffix == ".lasd" else cloud
    index = cloud.with_suffix(".LaSx")
    if existing:
        index.touch()
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(index))
    p = [SimpleNamespace(name="surfaces", values=[src])]
    with pytest.raises(sa.EngineError, match="AUTOGIS_RUN_HISTORY"):
        sa.protect_sources(lambda *args: pytest.fail("entered recorder"))(
            None, p, SimpleNamespace(addErrorMessage=lambda text: None))
    assert index.exists() == existing
    if existing:
        assert not index.read_bytes()


@pytest.mark.parametrize("output", ["folder", "report_dir"])
@pytest.mark.parametrize("kind", ["Tin", "Source.gdb", "raster_folder"])
@pytest.mark.parametrize("child", [False, True])
def test_output_container_checked_without_history(monkeypatch, tmp_path, output, kind, child):
    from autogis.adapters import surface_accuracy as sa

    container = tmp_path / kind
    folder = container / "nested" if child else container
    folder.mkdir(parents=True)
    src = container / "dataset" / "Survey" if kind.endswith(".gdb") else container
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    points = SimpleNamespace(name="checkpoints", valueAsText=str(src))
    surfaces = SimpleNamespace(name="surfaces", values=[tmp_path / "A.tif", src])
    p = [points, surfaces, SimpleNamespace(name=output, valueAsText=str(folder))]
    guarded = sa.protect_sources(lambda *args: "safe")
    messages = SimpleNamespace(addErrorMessage=lambda text: None)
    with pytest.raises(sa.EngineError, match=output):
        guarded(None, p, messages)
    p[-1].valueAsText = str(tmp_path)
    assert guarded(None, p, messages) == "safe"


def test_installer_rejects_previous_app(tmp_path):
    from tools.verify_surface_install import verify_payload
    from zipfile import ZipFile
    import hashlib

    wheel = tmp_path / "candidate.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("autogis/adapters/surface_accuracy.py", b"corrected")
    root = tmp_path / "installed"
    adapter = root / "autogis/adapters/surface_accuracy.py"
    adapter.parent.mkdir(parents=True)
    adapter.write_bytes(b"old")
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="surface_accuracy.py"):
        verify_payload(wheel, digest, root, "autogis")
    adapter.write_bytes(b"corrected")
    with pytest.raises(ValueError, match="SHA-256"):
        verify_payload(wheel, "0" * 64, root, "autogis")
    assert verify_payload(wheel, digest, root, "autogis") == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows extended-length drive paths")
@pytest.mark.parametrize("prefix_source", [False, True])
@pytest.mark.parametrize("destination", ["folder", "report_dir", "history"])
def test_extended_path_cannot_bypass_input_boundary(monkeypatch, tmp_path, prefix_source, destination):
    from autogis.adapters import surface_accuracy as sa

    tin = tmp_path / "tin"
    child = tin / "nested"
    child.mkdir(parents=True)
    extended = Path("\\\\?\\" + str(tin))
    assert extended.samefile(tin)
    source, alias = (extended, tin) if prefix_source else (tin, extended)
    history = tmp_path / "outside.csv"
    params = [SimpleNamespace(name="surfaces", values=[source], valueAsText=str(source))]
    if destination == "history":
        history = alias / "nested" / "history.csv"
    else:
        params.append(SimpleNamespace(name=destination, valueAsText=str(alias / "nested")))
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(history))

    def unavailable():
        raise sa.EngineError("No engine")

    monkeypatch.setattr(sa, "engine", unavailable)
    tool = load_toolbox(monkeypatch).AssessSurfaceAccuracy()
    with pytest.raises(sa.EngineError, match="Unsafe .*input dataset"):
        tool.execute(params, SimpleNamespace(addErrorMessage=lambda text: None))
    assert not history.exists() and not list(child.iterdir())


def test_unknown_file_identity_stops_destination_check(monkeypatch, tmp_path):
    from autogis.adapters import surface_accuracy as sa

    source = tmp_path / "tin"
    source.mkdir()
    stat = Path.stat
    monkeypatch.setattr(Path, "stat", lambda path, **kw: (
        SimpleNamespace(st_ino=0) if path == source else stat(path, **kw)))
    with pytest.raises(ValueError, match="cannot verify filesystem identity"):
        sa._destination(tmp_path, (source,))
