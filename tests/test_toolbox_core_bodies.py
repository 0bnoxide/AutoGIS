"""Headless tests for the .pyt execute() bodies S9 moved into toolbox_core.

The `.pyt` cannot be imported outside Pro, so these drive the moved bodies with
fake Pro parameters, a fake messages object and, where a body calls arcpy, a
fake arcpy module. The core functions they call are stubbed: what is under test
is the marshalling and the branching, not the core work. The arcpy calls are
the same ones Pro runs; issue #699 is the live check.
"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from autogis.adapters import guard, toolbox_core
from autogis.core.common.qa import QACollector


class _Param:
    def __init__(self, name, value=None):
        self.name = name
        self.value = value

    @property
    def valueAsText(self):
        return None if self.value is None else str(self.value)


def _params(**values):
    return [_Param(name, value) for name, value in values.items()]


def _messages():
    return SimpleNamespace(addMessage=Mock(), addWarningMessage=Mock(),
                           addErrorMessage=Mock())


def _texts(mock):
    return [call.args[0] for call in mock.call_args_list]


def test_emit_qa_routes_each_record_by_severity():
    qa = QACollector()
    qa.add("INFO", "a", "fine")
    qa.add("WARNING", "b", "careful")
    qa.add("ERROR", "c", "broken")
    messages = _messages()
    toolbox_core.emit_qa(messages, qa)
    assert _texts(messages.addMessage) == ["[INFO] a: fine"]
    assert _texts(messages.addWarningMessage) == ["[WARNING] b: careful"]
    assert _texts(messages.addErrorMessage) == ["[ERROR] c: broken"]


# ------------------------------------------------------------ FullPipeline
@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    from autogis.core.envmon import (
        build_current_event,
        build_figure_dataset,
        groundwater_contours,
        import_to_gdb,
    )
    monkeypatch.setattr(guard, "require_runtime", lambda name: None)
    site = SimpleNamespace(site_id="S1", get=lambda key, default=None: default)
    monkeypatch.setattr(toolbox_core.SiteConfig, "load", lambda path: site)
    monkeypatch.setattr(toolbox_core.ParserProfile, "load", lambda path: "profile")
    monkeypatch.setattr(toolbox_core, "load_analyte_dictionary", lambda path: {})
    spec = SimpleNamespace(get=lambda key, default=None: {
        "map_type": "GW_POTENTIOMETRIC"}.get(key, default))
    monkeypatch.setattr(toolbox_core.FigureSpec, "load", lambda path: spec)
    stubs = SimpleNamespace(
        run_import=Mock(return_value={"qa_status": "PASS"}),
        wide=Mock(return_value="wide"), callouts=Mock(), contours=Mock())
    monkeypatch.setattr(import_to_gdb, "run_import", stubs.run_import)
    monkeypatch.setattr(build_current_event, "build_current_event_wide", stubs.wide)
    monkeypatch.setattr(build_figure_dataset, "generate_callout_features",
                        stubs.callouts)
    monkeypatch.setattr(groundwater_contours, "build_groundwater_contours",
                        stubs.contours)
    monkeypatch.setattr(toolbox_core, "spec_contour_kwargs", lambda spec: {})
    params = _params(
        workbook=tmp_path / "w.xlsx", gdb=tmp_path / "x.gdb",
        site_config="site.yaml", parser_profile="p.yaml",
        analyte_dictionary="a.yaml", screening_levels="s.yaml",
        figure_specs="f1.yaml;f2.yaml", event_date="2026-05-01",
        qa_output_dir=tmp_path, import_mode="append", build_contours=True)
    return SimpleNamespace(params=params, stubs=stubs)


def test_full_pipeline_halts_before_figures_when_import_qa_fails(pipeline):
    pipeline.stubs.run_import.return_value = {"qa_status": "FAIL"}
    messages = _messages()
    toolbox_core.run_full_pipeline(pipeline.params, messages)
    assert "Pipeline halted" in _texts(messages.addErrorMessage)[0]
    pipeline.stubs.wide.assert_not_called()


def test_full_pipeline_runs_each_spec_and_contours_when_asked(pipeline):
    messages = _messages()
    toolbox_core.run_full_pipeline(pipeline.params, messages)
    assert pipeline.stubs.wide.call_count == 2           # one per figure spec
    assert pipeline.stubs.contours.call_count == 2       # potentiometric + flag
    assert pipeline.stubs.run_import.call_args.kwargs["mode"] == "append"
    assert "Run Tool 6" in _texts(messages.addMessage)[-1]


# ----------------------------------------------------------- ExportFigures
def test_export_figures_resolves_template_beside_spec_and_reads_options(
        monkeypatch, tmp_path):
    from autogis.core.envmon import export_figures, layout_manager
    monkeypatch.setattr(guard, "require_runtime", lambda name: None)
    site = SimpleNamespace(site_id="S1", get=lambda key, default=None: default)
    spec = SimpleNamespace(figure_spec_id="F1", get=lambda key, default=None: {
        "template_aprx": "t.aprx"}.get(key, default))
    monkeypatch.setattr(toolbox_core.SiteConfig, "load", lambda path: site)
    monkeypatch.setattr(toolbox_core.FigureSpec, "load", lambda path: spec)
    prepare = Mock(return_value=("work.aprx", ["L1"]))
    export = Mock(return_value=[tmp_path / "out.pdf"])
    register = Mock()
    monkeypatch.setattr(layout_manager, "prepare_figure_aprx", prepare)
    monkeypatch.setattr(export_figures, "export_layouts", export)
    monkeypatch.setattr(export_figures, "register_exports", register)
    spec_path = tmp_path / "specs" / "f.yaml"
    messages = _messages()
    toolbox_core.run_export_figures(_params(
        gdb=tmp_path / "x.gdb", site_config="site.yaml",
        figure_spec=spec_path, event_date="2026-05-01",
        export_dir=tmp_path / "exports", formats="PDF; PNG", dpi=150,
        dry_run=True), messages)
    assert prepare.call_args.args[0] == spec_path.parent / "t.aprx"
    kwargs = export.call_args.kwargs
    assert kwargs["formats"] == ["PDF", "PNG"]
    assert kwargs["dpi"] == 150 and kwargs["dry_run"] is True
    assert kwargs["layout_names"] == ["L1"]
    register.assert_called_once()
    assert _texts(messages.addMessage) == [f"Exported {tmp_path / 'out.pdf'}"]


# --------------------------------------------------- BuildCADExportPackage
def _cad_arcpy(codes):
    describe = {path: SimpleNamespace(
        name=Path(path).stem,
        spatialReference=SimpleNamespace(factoryCode=code))
        for path, code in codes.items()}
    return SimpleNamespace(
        Describe=lambda path: describe[path],
        conversion=SimpleNamespace(ExportCAD=Mock()))


@pytest.fixture
def cad(monkeypatch, tmp_path):
    from autogis.core.envmon import cad_layer_map
    plan = SimpleNamespace(qa=QACollector(), mappings={})
    monkeypatch.setattr(cad_layer_map, "load_cad_mapping", lambda path: {})
    monkeypatch.setattr(cad_layer_map, "resolve_cad_plan",
                        lambda names, config, crs: plan)
    return _params(layers="a.shp;b.shp", mapping="m.yaml", crs="EPSG:2256",
                   output_type=None, output_file=tmp_path / "out.dwg",
                   export_dir=tmp_path)


def test_cad_package_refuses_a_crs_that_is_not_an_epsg_code(cad):
    cad[2].value = "State Plane"            # crs
    arcpy = _cad_arcpy({"a.shp": 2256, "b.shp": 2256})
    messages = _messages()
    toolbox_core.run_build_cad_package(arcpy, cad, messages)
    assert "is not an EPSG code" in _texts(messages.addErrorMessage)[0]
    arcpy.conversion.ExportCAD.assert_not_called()


def test_cad_package_refuses_layers_in_another_crs(cad):
    arcpy = _cad_arcpy({"a.shp": 2256, "b.shp": 32612})
    messages = _messages()
    toolbox_core.run_build_cad_package(arcpy, cad, messages)
    error = _texts(messages.addErrorMessage)[0]
    assert "b.shp (EPSG:32612)" in error and "a.shp" not in error
    arcpy.conversion.ExportCAD.assert_not_called()


def test_cad_package_refuses_an_associated_projection_file(monkeypatch, cad):
    from autogis.core.envmon import cad_layer_map
    monkeypatch.setattr(cad_layer_map, "find_prj_conflicts",
                        lambda out: [out.with_suffix(".prj")])
    arcpy = _cad_arcpy({"a.shp": 2256, "b.shp": 2256})
    messages = _messages()
    toolbox_core.run_build_cad_package(arcpy, cad, messages)
    assert "out.prj" in _texts(messages.addErrorMessage)[0]
    arcpy.conversion.ExportCAD.assert_not_called()


def test_cad_package_exports_staged_layers_with_the_crs_pinned(
        monkeypatch, cad, tmp_path):
    from contextlib import contextmanager

    from autogis.core.envmon import cad_layer_map
    monkeypatch.setattr(cad_layer_map, "find_prj_conflicts", lambda out: [])
    monkeypatch.setattr(cad_layer_map, "write_projection_note", Mock())
    monkeypatch.setattr(cad_layer_map, "write_mapping_report",
                        Mock(return_value=tmp_path / "mapping_report.csv"))

    @contextmanager
    def staged(arcpy_module, paths, mappings):
        yield ["s0", "s1"]
    monkeypatch.setattr(toolbox_core, "staged_cad_layers", staged)
    arcpy = _cad_arcpy({"a.shp": 2256, "b.shp": 2256})
    env = Mock()
    env.return_value.__enter__ = Mock()
    env.return_value.__exit__ = Mock(return_value=False)
    arcpy.EnvManager = env
    arcpy.SpatialReference = lambda code: f"SR{code}"
    messages = _messages()
    toolbox_core.run_build_cad_package(arcpy, cad, messages)
    messages.addErrorMessage.assert_not_called()
    assert env.call_args.kwargs == {"outputCoordinateSystem": "SR2256"}
    arcpy.conversion.ExportCAD.assert_called_once_with(
        ["s0", "s1"], "DWG_R2018", str(tmp_path / "out.dwg"))
    assert _texts(messages.addMessage)[0].startswith("Exported 2 layer(s)")


# ------------------------------------------------- TransformLandXMLSurface
def test_transform_landxml_reports_a_core_error_and_stops(monkeypatch, tmp_path):
    from autogis.core.envmon import landxml_transform

    def boom(*args, **kwargs):
        raise ValueError("source CRS does not match the file")
    monkeypatch.setattr(landxml_transform, "transform_landxml_surface", boom)
    messages = _messages()
    toolbox_core.run_transform_landxml(_params(
        input_xml=tmp_path / "in.xml", output_file=tmp_path / "out.xml",
        source_crs="EPSG:2256", target_crs="EPSG:6514", source_unit=None,
        target_unit=None, source_z_unit=None, geographic_transformation=None,
        z_scale=None, surface_name=None, output_surface_name=None,
        override_source_metadata=False, overwrite=False), messages)
    assert _texts(messages.addErrorMessage) == [
        "source CRS does not match the file"]
    messages.addMessage.assert_not_called()


def test_transform_landxml_reports_the_surface_and_operation(
        monkeypatch, tmp_path):
    from autogis.core.envmon import landxml_transform
    result = SimpleNamespace(
        surface_name="EG", point_count=3, face_count=1,
        source_crs="EPSG:2256", source_unit="ft", target_crs="EPSG:6514",
        target_unit="m", source_z_unit=None, z_scale=0.3048,
        z_scale_mode="unit", operation_authority="EPSG",
        operation_code="1234", operation_accuracy=0.5,
        operation_name="NAD83 to NAD83(2011)", output_path=tmp_path / "o.xml")
    transform = Mock(return_value=result)
    monkeypatch.setattr(landxml_transform, "transform_landxml_surface",
                        transform)
    messages = _messages()
    toolbox_core.run_transform_landxml(_params(
        input_xml=tmp_path / "in.xml", output_file=tmp_path / "out.xml",
        source_crs="EPSG:2256", target_crs="EPSG:6514", source_unit=None,
        target_unit=None, source_z_unit=None, geographic_transformation=None,
        z_scale="0.3048", surface_name=None, output_surface_name=None,
        override_source_metadata=False, overwrite=True), messages)
    assert transform.call_args.kwargs["z_scale"] == 0.3048
    assert transform.call_args.kwargs["overwrite"] is True
    texts = _texts(messages.addMessage)
    assert "Z unspecified -> m x 0.3048 (unit)" in texts[0]
    assert texts[1] == ("Coordinate operation: NAD83 to NAD83(2011) "
                        "[EPSG:1234]; accuracy 0.5 m")


# ------------------------------------------------------ DownloadOpenTopoDEM
def test_opentopo_stops_on_an_unresolvable_aoi(tmp_path):
    def resolve(source, p):
        raise ValueError("No active map view")
    arcpy = SimpleNamespace(mp=SimpleNamespace(ArcGISProject=Mock()))
    messages = _messages()
    toolbox_core.run_download_opentopo_dem(
        arcpy, _params(aoi_source=None, out_raster=tmp_path / "d.tif"),
        messages, resolve)
    assert _texts(messages.addErrorMessage) == ["No active map view"]
    arcpy.mp.ArcGISProject.assert_not_called()


def test_opentopo_writes_and_adds_to_map_without_reprojecting(
        monkeypatch, tmp_path):
    from autogis.core.envmon import opentopo
    out = tmp_path / "d.tif"
    result = SimpleNamespace(qa=QACollector(), bytes_written=10, out_path=out)
    download = Mock(return_value=result)
    monkeypatch.setattr(opentopo, "download_dem", download)
    active_map = SimpleNamespace(name="Map", addDataFromPath=Mock(
        return_value="layer"))
    project = SimpleNamespace(activeMap=active_map, activeView=None)
    arcpy = SimpleNamespace(
        mp=SimpleNamespace(ArcGISProject=Mock(return_value=project)),
        management=SimpleNamespace(ProjectRaster=Mock()))
    params = _params(aoi_source="Manual bbox", out_raster=out,
                     dataset="COP30", api_key=None, reproject=False,
                     convert_elevation=False, elevation_conversion=None,
                     add_to_map=True)
    messages = _messages()
    toolbox_core.run_download_opentopo_dem(
        arcpy, params, messages, lambda source, p: (-112, 46, -111, 47))
    assert download.call_args.kwargs["bbox"] == (-112, 46, -111, 47)
    arcpy.management.ProjectRaster.assert_not_called()
    active_map.addDataFromPath.assert_called_once_with(str(out))
    assert _texts(messages.addMessage)[-1] == f"Added {out} to map 'Map'."


def test_opentopo_reports_a_download_error(monkeypatch, tmp_path):
    from autogis.core.envmon import opentopo

    def boom(*args, **kwargs):
        raise RuntimeError("OpenTopography returned 401")
    monkeypatch.setattr(opentopo, "download_dem", boom)
    arcpy = SimpleNamespace(mp=SimpleNamespace(ArcGISProject=Mock()))
    messages = _messages()
    toolbox_core.run_download_opentopo_dem(
        arcpy, _params(aoi_source="Manual bbox", out_raster=tmp_path / "d.tif",
                       dataset="COP30", api_key="k"),
        messages, lambda source, p: (0, 0, 1, 1))
    assert _texts(messages.addErrorMessage) == ["OpenTopography returned 401"]
    arcpy.mp.ArcGISProject.assert_not_called()


def test_opentopo_reprojects_converts_and_zooms(monkeypatch, tmp_path):
    from autogis.core.envmon import opentopo
    out = tmp_path / "d.tif"
    result = SimpleNamespace(qa=QACollector(), bytes_written=10, out_path=out)
    monkeypatch.setattr(opentopo, "download_dem", Mock(return_value=result))
    converted = tmp_path / "d_ft.tif"
    convert = Mock(return_value=converted)
    monkeypatch.setattr(toolbox_core, "convert_raster_elevation_units", convert)
    map_sr = SimpleNamespace(factoryCode=2256, name="NAD83 MT")
    active_map = SimpleNamespace(name="Map", spatialReference=map_sr,
                                 addDataFromPath=Mock(return_value="layer"))
    view = SimpleNamespace(camera=SimpleNamespace(setExtent=Mock()),
                           getLayerExtent=Mock(return_value="ext"))
    project = SimpleNamespace(activeMap=active_map, activeView=view)
    arcpy = SimpleNamespace(
        mp=SimpleNamespace(ArcGISProject=Mock(return_value=project)),
        management=SimpleNamespace(ProjectRaster=Mock()))
    params = _params(aoi_source="Manual bbox", out_raster=out,
                     dataset="COP30", api_key=None, reproject=True,
                     convert_elevation=True, elevation_conversion=None,
                     add_to_map=True)
    messages = _messages()
    toolbox_core.run_download_opentopo_dem(
        arcpy, params, messages, lambda source, p: (0, 0, 1, 1))
    projected = tmp_path / "d_epsg2256.tif"
    arcpy.management.ProjectRaster.assert_called_once_with(
        str(out), str(projected), map_sr, "BILINEAR")
    convert.assert_called_once_with(
        arcpy, projected, "Meters to international feet")
    active_map.addDataFromPath.assert_called_once_with(str(converted))
    view.camera.setExtent.assert_called_once_with("ext")
    assert messages.addWarningMessage.call_count == 1
    assert _texts(messages.addMessage)[-1].endswith("and zoomed to it.")


def test_opentopo_reports_a_bad_elevation_conversion(monkeypatch, tmp_path):
    from autogis.core.envmon import opentopo
    out = tmp_path / "d.tif"
    result = SimpleNamespace(qa=QACollector(), bytes_written=10, out_path=out)
    monkeypatch.setattr(opentopo, "download_dem", Mock(return_value=result))

    def bad(*args):
        raise ValueError("unknown conversion")
    monkeypatch.setattr(toolbox_core, "convert_raster_elevation_units", bad)
    active_map = SimpleNamespace(addDataFromPath=Mock())
    arcpy = SimpleNamespace(mp=SimpleNamespace(ArcGISProject=Mock(
        return_value=SimpleNamespace(activeMap=active_map, activeView=None))))
    messages = _messages()
    toolbox_core.run_download_opentopo_dem(arcpy, _params(
        aoi_source="Manual bbox", out_raster=out, dataset="COP30",
        api_key=None, reproject=False, convert_elevation=True,
        elevation_conversion="Feet to meters", add_to_map=True),
        messages, lambda source, p: (0, 0, 1, 1))
    assert _texts(messages.addErrorMessage) == ["unknown conversion"]
    active_map.addDataFromPath.assert_not_called()
