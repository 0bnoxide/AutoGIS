"""Reports and automatic history must leave command files intact (#765, #766)."""
import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis
from autogis.adapters.workflow.executor import Decision, Step, run_step
from autogis.core.envmon import opentopo


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def _run(*args):
    return CliRunner().invoke(autogis, ["envmon", *args], catch_exceptions=False)


def _files():
    return {p: p.read_bytes() for p in Path(".").rglob("*") if p.is_file()}


@pytest.mark.parametrize("refuse", [False, True])
def test_default_history_never_appends_to_points(monkeypatch, refuse):
    monkeypatch.delenv("AUTOGIS_RUN_HISTORY", raising=False)
    src = Path("run_history.csv")
    data = b"location_id,x,y,z\nA,0,0,1\nB,1,0,2\n"
    src.write_bytes(data)
    result = _run("export-civil3d", "--points", "./run_history.csv", "--crs", "EPSG:2256",
                  "--out-dir", "o", "--units", "foot",
                  *(["--report", str(src)] if refuse else []))
    assert result.exit_code == int(refuse), result.output
    assert src.read_bytes() == data


@pytest.mark.parametrize("target", ["second.csv", "merged.csv", "history.csv"])
def test_history_skips_output_and_repeated_input_aliases(monkeypatch, target):
    Path("a.csv").write_bytes(b"SampleID\nA\n")
    Path("second.csv").write_bytes(b"SampleID\nB\n")
    os.link("second.csv", "history.csv")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", target)
    result = _run("merge-event-results", "--results", "a.csv", "--results", "second.csv",
                  "--out", "merged.csv")
    assert result.exit_code == 0, result.output
    assert Path("second.csv").read_bytes() == b"SampleID\nB\n"
    assert len(Path("merged.csv").read_bytes().splitlines()) == 3


@pytest.mark.parametrize("command,args,src", [
    ("merge-event-results", ["--results-dir", "src", "--out", "merged.csv"], "src/b.csv"),
    ("validate-boring-logs", ["src"], "src/lithology.csv"),
    ("import-boring-logs", ["src", "--gdb", "example.gdb"], "src/samples.csv"),
    ("batch-import-workbooks", ["--manifest", "list.csv", "--output-dir", "out"], "src/b.csv"),
    ("batch-import-workbooks", ["--manifest", "list.csv", "--output-dir", "out"], "src/p.yaml"),
    ("batch-import-workbooks", ["--edd-dir", "src", "--profile", "src/p.yaml",
                                "--site", "S", "--output-dir", "out"], "src/b.csv"),
    ("batch-import-workbooks", ["--manifest", "list.csv", "--output-dir", "out"],
     "out/result_records.csv"),
])
def test_report_never_replaces_expanded_file(monkeypatch, command, args, src):
    from autogis.adapters.cli import intake

    monkeypatch.setattr(intake, "_guard", lambda name: None)
    Path("src").mkdir()
    Path("src/a.csv").write_bytes(b"SampleID\nA\n")
    Path("src/b.csv").write_bytes(b"SampleID\nB\n")
    Path("src/p.yaml").write_bytes(b"{}\n")
    Path("list.csv").write_bytes(
        b"workbook_path,profile_path,site_id\nsrc/a.csv,src/p.yaml,A\nsrc/b.csv,src/p.yaml,B\n")
    Path(src).parent.mkdir(exist_ok=True)
    Path(src).write_bytes(b"SampleID\nB\n")
    os.link(src, "qa.csv")
    before = _files()

    result = _run(command, *args, "--report", "qa.csv")

    assert result.exit_code == 1 and "--report must not overwrite" in result.output, result.output
    assert _files() == before


@pytest.mark.parametrize("fmt, out, target", [
    ("GTiff", ["--out", "dem"], "dem.tif"),
    ("HFA", ["--out", "dem"], "dem.img.json"),
    ("AAIGrid", ["--out", "dem.asc"], "dem.asc.json"),
    ("GTiff", [], "USGS10m_W0.0000_S0.0000_E1.0000_N1.0000.tif.json"),
])
def test_dem_report_checked_before_download(monkeypatch, fmt, out, target):
    fetched = []

    def fake_get(url):
        fetched.append(True)
        return 200, {}, iter([b"raster"])

    monkeypatch.setattr(opentopo, "_default_http_get", fake_get)
    Path(target).write_bytes(b"previous")
    result = _run("download-dem", "--bbox", "0", "0", "1", "1", *out, "--format", fmt,
                  "--api-key", "synthetic", "--overwrite", "--report", target)

    assert result.exit_code == 1 and "--report must not overwrite" in result.output, result.output
    assert not fetched
    assert _files() == {Path(target): b"previous"}


def test_workflow_report_cannot_replace_directory_input(tmp_path):
    Path("src").mkdir()
    src = Path("src/a.csv")
    src.write_bytes(b"SampleID\nA\n")
    step = Step(("envmon", "merge-event-results"),
                {"results_dir": "src", "out": "merged.csv", "report": str(src)})
    result = run_step(step, job_dir=tmp_path / "job")
    assert result.decision is Decision.HALT and "--report" in result.reason
    assert not Path("job").exists()
    assert _files() == {src: b"SampleID\nA\n"}


def test_history_skips_expanded_input_on_report_refusal(monkeypatch):
    Path("src").mkdir()
    src = Path("src/a.csv")
    src.write_bytes(b"SampleID\nA\n")
    os.link(src, "history.csv")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "history.csv")
    result = _run("merge-event-results", "--results-dir", "src",
                  "--out", "merged.csv", "--report", str(src))
    assert result.exit_code == 1
    assert src.read_bytes() == b"SampleID\nA\n"
    assert not Path("merged.csv").exists()


def test_self_logged_event_status_leaves_workbook_alone(monkeypatch):
    book = Path("data.xlsx")
    book.write_bytes(b"source")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(book))
    result = _run("event-status", "--site-id", "S", "--event-id", "E",
                  "--workbook", str(book), "--accept")
    assert result.exit_code == 0, result.output
    assert book.read_bytes() == b"source"


def test_workflow_never_unlinks_an_input_named_like_previous_qa():
    Path("job").mkdir()
    src = Path("job/qa.csv")
    src.write_bytes(b"SampleID\nA\n")
    step = Step(("envmon", "merge-event-results"),
                {"results_dir": "job", "out": "merged.csv"})
    result = run_step(step, job_dir="job")
    assert result.decision is Decision.HALT
    assert _files() == {src: b"SampleID\nA\n"}


def test_workflow_manifest_profile_alias_preserves_previous_output():
    Path("list.csv").write_bytes(b"workbook_path,profile_path,site_id\nf.csv,p.yaml,S\n")
    Path("p.yaml").write_bytes(b"{}")
    Path("out").mkdir()
    Path("out/batch_manifest.csv").write_bytes(b"prior")
    before = _files()
    step = Step(("envmon", "batch-import-workbooks"),
                {"manifest": "list.csv", "output_dir": "out", "report": "p.yaml"})
    result = run_step(step, job_dir="job")
    assert result.decision is Decision.HALT and "--report" in result.reason
    assert _files() == before


def test_workflow_dem_uses_default_format_and_dataset(monkeypatch):
    from autogis.adapters.workflow import executor

    monkeypatch.setattr(executor, "_run_child", lambda *args: pytest.fail("download started"))
    step = Step(("envmon", "download-dem"),
                {"bbox": ["0", "0", "1", "1"], "report":
                 "USGS10m_W0.0000_S0.0000_E1.0000_N1.0000.tif.json"})
    result = run_step(step, job_dir="job")
    assert result.decision is Decision.HALT and "--report" in result.reason
    assert not Path("job").exists()


def test_event_status_default_and_explicit_ledger_are_audited(monkeypatch):
    monkeypatch.delenv("AUTOGIS_RUN_HISTORY", raising=False)
    args = ["event-status", "--site-id", "S", "--event-id", "E", "--accept"]
    assert _run(*args).exit_code == 0
    ledger = Path("run_history.csv")
    original = ledger.read_bytes()
    assert b"event-status" in original
    assert _run(*args, "--run-history", str(ledger)).exit_code == 0
    assert ledger.read_bytes().count(b"event-status") == 2
    assert ledger.read_bytes().startswith(original)


def test_history_skips_derived_sidecar_and_records_distinct_retry(monkeypatch):
    monkeypatch.setattr(opentopo, "_default_http_get", lambda url: (200, {}, iter([b"DEM"])))
    args = ["download-dem", "--bbox", "0", "0", "1", "1", "--api-key", "synthetic",
            "--out", "dem", "--overwrite", "--report", "qa.md"]
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "dem.tif.json")
    assert _run(*args).exit_code == 0
    assert Path("dem.tif.json").read_bytes().endswith(b"}")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "history.csv")
    assert _run(*args).exit_code == 0
    assert Path("dem.tif").read_bytes() == b"DEM"
    assert b"download-dem" in Path("history.csv").read_bytes()


def test_workflow_guards_excel_fallback_with_no_csv():
    Path("src").mkdir()
    Path("src/a.xlsx").write_bytes(b"input workbook")
    Path("p.yaml").write_bytes(b"{}")
    before = _files()
    step = Step(("envmon", "batch-import-workbooks"),
                {"edd_dir": "src", "profile": "p.yaml", "site": "S",
                 "output_dir": "out", "report": "src/a.xlsx"})
    result = run_step(step, job_dir="job")
    assert result.decision is Decision.HALT and "--report" in result.reason
    assert _files() == before


def test_history_protects_directory_input_even_on_early_refusal(monkeypatch):
    Path("src").mkdir()
    Path("src/a.csv").write_bytes(b"SampleID\nA\n")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "src/a.csv")
    result = _run("merge-event-results", "--results-dir", "src",
                  "--out", "merged.csv", "--report", "merged.csv")
    assert result.exit_code == 1
    assert _files() == {Path("src/a.csv"): b"SampleID\nA\n"}


@pytest.mark.parametrize("refusal", [False, True])
def test_recipe_keeps_parent_and_other_steps_out_of_input(monkeypatch, refusal):
    Path("src").mkdir()
    src = Path("src/a.csv")
    src.write_bytes(b"SampleID\nA\n")
    values = {"results_dir": "src", "out": "merged.csv"}
    if refusal:
        values["report"] = str(src)
    recipe = {"name": "R", "steps": [
        {"command": ["envmon", "list-tools"]},
        {"command": ["envmon", "merge-event-results"], "values": values},
    ]}
    Path("r.json").write_text(json.dumps(recipe), encoding="utf-8")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(src))
    result = _run("run-recipe", "r.json", "--job-root", "jobs")
    assert result.exit_code == int(refusal), result.output
    assert src.read_bytes() == b"SampleID\nA\n"
    assert Path("merged.csv").exists() is not refusal


@pytest.mark.parametrize("directory", [0, False])
def test_workflow_checks_directory_as_passed_to_child(directory):
    Path(str(directory)).mkdir()
    src = Path(str(directory)) / "a.csv"
    src.write_bytes(b"SampleID\nA\n")
    step = Step(("envmon", "merge-event-results"),
                {"results_dir": directory, "out": "merged.csv", "report": str(src)})
    result = run_step(step, job_dir="job")
    assert result.decision is Decision.HALT
    assert _files() == {src: b"SampleID\nA\n"}


def test_workflow_accepts_whitespace_bbox_and_rejects_bad_dataset(monkeypatch):
    from autogis.adapters.workflow import executor

    calls = []

    def child(argv, *args):
        calls.append(argv)
        return 0, "", ""

    monkeypatch.setattr(executor, "_run_child", child)
    values = {"bbox": "-105 39 -104 40", "report": "safe.csv"}
    step = Step(("envmon", "download-dem"), values)
    assert run_step(step, job_dir="job").decision is Decision.CONTINUE
    invalid = Step(step.command, dict(values, dataset=123))
    assert run_step(invalid, job_dir="job").decision is Decision.HALT
    assert len(calls) == 1


@pytest.mark.parametrize("link", [True, pytest.param(False, marks=pytest.mark.skipif(
    os.name != "nt", reason="Win32 trailing dot alias"))])
def test_derived_alias_never_replaces_raster(monkeypatch, link):
    report = "original.csv" if link else "terrain.tif."
    if link:
        Path(report).write_bytes(b"old data")
        os.link(report, "terrain.tif.part")
    before = _files()
    monkeypatch.setattr(opentopo, "_default_http_get", lambda url: (200, {}, iter([b"raster"])))
    result = _run("download-dem", "--bbox", "0", "0", "1", "1", "--api-key", "synthetic",
                  "--out", "terrain", "--report", report)
    assert result.exit_code == 1, result.output
    assert _files() == before


def test_workflow_uses_single_positional_directory():
    Path("boring").mkdir()
    src = Path("boring/lithology.csv")
    src.write_bytes(b"BoringID,Top,Bottom\n")
    step = Step(("envmon", "validate-boring-logs"),
                {"input_dir": ["boring"], "report": str(src)})
    result = run_step(step, job_dir="job")
    assert result.decision is Decision.HALT
    assert _files() == {src: b"BoringID,Top,Bottom\n"}


def test_recipe_protects_default_registry_from_parent_history(monkeypatch):
    Path("src.csv").write_bytes(b"source")
    step = {"command": ["envmon", "register-source-doc"],
            "values": {"file_path": "src.csv", "site_id": "S", "event_id": "E",
                       "tool_name": "register-source-doc"}}
    Path("r.json").write_text(json.dumps({"name": "R", "steps": [step]}), encoding="utf-8")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "source_docs.csv")
    result = _run("run-recipe", "r.json", "--job-root", "jobs")
    assert result.exit_code == 0, result.output
    registry = Path("source_docs.csv").read_bytes()
    assert b"src.csv" in registry and b"run-recipe" not in registry


@pytest.mark.skipif(os.name != "nt", reason="Win32 aliases")
@pytest.mark.parametrize("report", ["sub./m.csv", "sub/m.csv::$DATA"])
def test_workflow_checks_windows_alias_before_mkdir(report):
    Path("src.csv").write_bytes(b"SampleID\nA\n")
    step = Step(("envmon", "merge-event-results"),
                {"result_paths": ["src.csv"], "out": "sub/m.csv", "report": report})
    result = run_step(step, job_dir="job")
    assert result.decision is Decision.HALT
    assert not Path("sub").exists()


def test_nested_recipe_does_not_append_to_inner_source(monkeypatch):
    src = Path("a.csv")
    src.write_bytes(b"SampleID\nA\n")
    inner = {"command": ["envmon", "merge-event-results"],
             "values": {"result_paths": [str(src)], "out": "merged.csv"}}
    outer = {"command": ["envmon", "run-recipe"],
             "values": {"recipe": "inner.json", "job_root": "inner_jobs"}}
    for name, step in (("inner", inner), ("outer", outer)):
        Path(name + ".json").write_text(json.dumps({"name": name, "steps": [step]}),
                                        encoding="utf-8")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(src))
    result = _run("run-recipe", "outer.json", "--job-root", "jobs")
    assert result.exit_code == 0, result.output
    assert src.read_bytes() == b"SampleID\nA\n"


def test_workflow_rejects_multiple_values_for_one_directory():
    step = Step(("envmon", "validate-boring-logs"), {"input_dir": ["one", "two"]})
    with pytest.raises(ValueError, match="exactly one argument"):
        run_step(step, job_dir="job")
    assert not Path("job").exists()


@pytest.fixture
def no_history_write(monkeypatch):
    # Prove the preflight itself worked, independently of the writer's header guard.
    from autogis.core.common.run_history import RunHistory
    monkeypatch.setattr(RunHistory, "write", lambda *args: pytest.fail("unsafe append attempted"))


def test_history_remembers_replaced_dem_alias(monkeypatch, no_history_write):
    monkeypatch.setattr(opentopo, "_default_http_get", lambda url: (200, {}, iter([b"new"])))
    Path("dem.tif").write_bytes(b"old")
    os.link("dem.tif", "history.csv")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "history.csv")
    result = _run("download-dem", "--bbox", "0", "0", "1", "1", "--api-key", "synthetic",
                  "--out", "dem", "--overwrite")
    assert result.exit_code == 0, result.output
    assert Path("dem.tif").read_bytes() == b"new"
    assert Path("history.csv").read_bytes() == b"old"


def test_history_remembers_removed_batch_output_alias(monkeypatch, no_history_write):
    Path("list.csv").write_bytes(b"workbook_path,profile_path,site_id\nmissing.csv,p.yaml,S\n")
    Path("out").mkdir()
    Path("out/result_records.csv").write_bytes(b"prior")
    os.link("out/result_records.csv", "history.csv")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "history.csv")
    result = _run("batch-import-workbooks", "--manifest", "list.csv", "--output-dir", "out")
    assert result.exit_code == 1 and "no_workbooks_imported" in result.output
    assert not Path("out/result_records.csv").exists()
    assert Path("history.csv").read_bytes() == b"prior"


@pytest.mark.parametrize("target", ["points_pnezd.csv", "projection_note.txt", "points_pnezd.xml"])
def test_civil3d_artifacts_are_neither_ledger_nor_report(monkeypatch, no_history_write, target):
    Path("pts.csv").write_bytes(b"location_id,x,y,z\nA,0,0,1\nB,1,0,2\n")
    args = ["export-civil3d", "--points", "pts.csv", "--crs", "EPSG:2256",
            "--units", "foot", "--landxml", "--out-dir", "out"]
    artifact = Path("out") / target
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(artifact))
    assert _run(*args).exit_code == 0
    assert b"export-civil3d" not in artifact.read_bytes()
    before = _files()
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    assert _run(*args, "--report", str(artifact)).exit_code == 1
    assert _files() == before


def _recipe(*steps):
    import sys

    data = [{"command": ["envmon", name], "values": values} for name, values in steps]
    Path("recipe.json").write_text(json.dumps({"name": "R", "steps": data}), encoding="utf-8")
    return _run("run-recipe", "recipe.json", "--job-root", "jobs", "--local-python", sys.executable)


def test_recipe_readiness_sees_earlier_producer(monkeypatch):
    monkeypatch.delenv("AUTOGIS_RUN_HISTORY", raising=False)
    Path("pts.csv").write_bytes(b"location_id,x,y,z\nA,0,0,1\nB,1,0,2\n")
    result = _recipe(("export-civil3d", {"points_csv": "pts.csv", "crs": "EPSG:2256",
                                        "out_dir": "out"}),
                     ("evaluate-readiness", {"run_history": "run_history.csv", "site_id": "S",
                                             "required_tools": ["export-civil3d"]}))
    assert result.exit_code == 0, result.output
    records = Path("run_history.csv").read_bytes()
    assert b"evaluate-readiness" in records and b"run-recipe" in records


def test_recipe_manifest_rewritten_by_earlier_step(monkeypatch):
    header = b"workbook_path,profile_path,site_id\n"
    Path("list.csv").write_bytes(header + b"old.csv,p.yaml,S\n")
    Path("new.csv").write_bytes(header + b"future.csv,p.yaml,S\n")
    Path("future.csv").touch()
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "future.csv")
    result = _recipe(("merge-event-results", {"result_paths": ["new.csv"], "out": "list.csv"}),
                     ("batch-import-workbooks", {"manifest": "list.csv", "output_dir": "out"}))
    assert result.exit_code == 1 and "profile_not_found" in result.output
    assert b"future.csv" in Path("out/batch_manifest.csv").read_bytes()
    assert Path("future.csv").read_bytes() == b""


@pytest.mark.parametrize("pattern", [None, "*.csv", "h*.csv", "nested/*.csv", "**/*.csv"])
def test_future_directory_selection_never_picks_up_ledger(monkeypatch, pattern):
    Path("src").mkdir()
    history = Path("src/nested/history.csv" if pattern == "nested/*.csv" else "src/history.csv")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(history))
    if pattern == "*.csv":
        Path("src/a.csv").write_bytes(b"SampleID\nA\n")
        step = ("merge-event-results", {"results_dir": "src", "out": "merged.csv"})
    else:
        Path("src/a.xlsx").write_bytes(b"workbook")
        Path("profile.yaml").write_bytes(b"{}")
        step = ("batch-import-workbooks", {"edd_dir": "src", "profile": "profile.yaml",
                                           "pattern": pattern, "site": "S", "output_dir": "out"})
    result = _recipe(("list-tools", {}), step)
    assert "[step 0] continue" in result.output
    assert not history.exists()


def test_dangling_previous_qa_alias_stops_before_launch():
    Path("job").mkdir()
    qa = Path("job/qa.csv")
    try:
        qa.symlink_to("merged.csv")
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    Path("src.csv").write_bytes(b"SampleID\nA\n")
    step = Step(("envmon", "merge-event-results"),
                {"result_paths": ["src.csv"], "out": "job/merged.csv"})
    result = run_step(step, "job")
    assert result.decision is Decision.HALT
    assert qa.is_symlink()
    assert not Path("job/merged.csv").exists()


def test_gui_runner_protects_later_input_without_click_context(monkeypatch):
    from autogis.adapters.workflow.runner import Workflow, WorkflowRunner

    Path("input.csv").touch()
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "input.csv")
    steps = (Step(("envmon", "list-tools")),
             Step(("envmon", "merge-event-results"),
                  {"result_paths": ["input.csv"], "out": "merged.csv"}))
    runner = WorkflowRunner(Workflow("R", steps), "jobs")
    assert runner.advance().decision is Decision.CONTINUE
    assert Path("input.csv").read_bytes() == b""


@pytest.mark.parametrize("ledger", ["out/run_history.csv", "other.csv"])
def test_qualify_refusal_does_not_log_into_future_source(monkeypatch, ledger):
    Path("out").mkdir()
    src = Path("out/run_history.csv")
    src.touch()
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", ledger)
    result = _recipe(("qualify", {"out_dir": "out"}),
                     ("merge-event-results", {"result_paths": [str(src)], "out": "merged.csv"}))
    assert "[step 0] halt" in result.output
    assert src.read_bytes() == b""


def test_retry_with_new_alias_rechecks_history(monkeypatch, no_history_write):
    def fake_get(url):
        os.link("source.csv", "history.csv")
        return 200, {}, iter([b"new"])

    monkeypatch.setattr(opentopo, "_default_http_get", fake_get)
    Path("source.csv").write_bytes(b"source")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "history.csv")
    result = _run("download-dem", "--bbox", "0", "0", "1", "1", "--api-key", "synthetic",
                  "--out", "dem", "--report", "source.csv")
    assert result.exit_code == 0, result.output
    assert Path("source.csv").samefile("history.csv")


def test_explicit_ledger_does_not_exempt_other_inputs(monkeypatch):
    Path("ledger.csv").touch()
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "ledger.csv")
    result = _run("event-status", "--site-id", "S", "--event-id", "E", "--accept",
                  "--run-history", "ledger.csv", "--workbook", "ledger.csv")
    assert result.exit_code == 0, result.output
    assert Path("ledger.csv").read_bytes() == b""


@pytest.mark.parametrize("pattern", ["book*.csv", "books/**/*.csv"])
@pytest.mark.parametrize("ledger", ["src/history.csv", "logs/history.csv"])
def test_unrelated_batch_pattern_keeps_history(monkeypatch, pattern, ledger):
    Path("src").mkdir()
    Path("p.yaml").write_bytes(b"{}")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", ledger)
    result = _recipe(("list-tools", {}), ("batch-import-workbooks", {
        "edd_dir": "src", "profile": "p.yaml", "pattern": pattern, "site": "S", "output_dir": "out"}))
    assert "[step 1] halt" in result.output
    data = Path(ledger).read_bytes()
    assert b"list-tools" in data and b"run-recipe" in data


@pytest.mark.parametrize("ledger,link,pattern", [
    ("src/book.csv", "book.csv", None),
    ("audit.txt", "book.csv", None),
    ("audit.txt", "book.csv", "b*.csv"),
    ("audit.txt", "book.xlsx", None),
])
def test_dangling_ledger_symlink_would_introduce_batch_input(monkeypatch, ledger, link, pattern):
    Path("src").mkdir()
    Path("src/existing.xlsx").touch()
    Path("p.yaml").write_bytes(b"{}")
    target = Path("audit.txt").resolve()
    try:
        (Path("src") / link).symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", ledger)
    result = _recipe(("list-tools", {}), ("batch-import-workbooks", {
        "edd_dir": "src", "profile": "p.yaml", "site": "S", "pattern": pattern, "output_dir": "out"}))
    assert "[step 1] halt" in result.output
    assert not target.exists()
    if pattern is None:
        manifest = Path("out/batch_manifest.csv").read_bytes()
        assert b"existing.xlsx" in manifest and link.encode() not in manifest
