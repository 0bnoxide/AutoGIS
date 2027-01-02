"""cad_export_smoke.py — opt-in native smoke test for 8.9 Build CAD Export Package.

Issue #272. Re-runs the two CAD export scenarios that were checked by hand
(issue #238, docs/arcpy-qa-routine.md section 5) so they can be repeated after
refactors. It calls the real ``BuildCADExportPackage`` tool from THIS
checkout's ``autogis/adapters/toolbox.pyt`` through ``arcpy.ImportToolbox``.

Each run uses a fresh temp directory holding a scratch file GDB with
synthetic points (EPSG:2256), a JSON layer mapping, a scratch workspace and
one output folder per scenario:

* ``match`` — CRS parameter EPSG:2256 equals the layer CRS. The DXF is read
  back with a stdlib parser: one POINT entity per input point, on the mapped
  CAD layer, at the input coordinates.
* ``mismatch`` — CRS parameter EPSG:32100 differs from the layer CRS. The
  tool must fail with the CRS-mismatch diagnostic and leave its output
  folder empty (no CAD file, projection note or mapping report).
* ``--drawings`` adds DWG and DXF readback for nine points, five lines and
  a triangular polygon. It checks every XY vertex and mapped CAD style.

All scenarios check for added source fields and leftover staged
``autogis_cad_*`` datasets in the scratch GDB.

Windows + ArcGIS Pro only; ordinary CI never runs it (the pytest suite only
covers the reader and process protocol without arcpy). From the repo root:

    $Py = Join-Path $env:LOCALAPPDATA 'ESRI\\conda\\envs\\arcgispro-py3-autogis\\python.exe'
    & $Py docs/qa/cad_export_smoke.py --runs 2

Exit 0 = every check passed; 1 = a check failed; 2 = native runtime not
available, nothing ran (never a pass). Run folders are kept under the temp
directory (or --scratch-root) as evidence and are safe to delete.
"""
from __future__ import annotations

import argparse
import atexit
import json
import multiprocessing
import os
import signal
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLBOX = REPO / "autogis" / "adapters" / "toolbox.pyt"

LAYER_EPSG = 2256       # NAD83 Montana State Plane, international feet
WRONG_EPSG = 32100      # NAD83 Montana State Plane, meters
CAD_LAYER = "AUTOGIS-SMOKE-PT"
FC_NAME = "smoke_points"
# Distinct non-integer feet values; a coordinate swap or offset shows up.
POINTS = [
    (2500000.125, 700000.250),
    (2500100.500, 700050.750),
    (2500200.875, 699900.125),
    (2500300.0625, 700200.3125),
    (2500400.4375, 700100.6875),
]
TOLERANCE_FT = 0.001    # well above the default file-GDB XY resolution


def read_dxf_entities(path: Path) -> list[dict]:
    """Return model-space entities of an ASCII DXF as dicts.

    Each dict has ``type`` plus ``layer``/``x``/``y``/``z`` when present
    (group codes 8/10/20/30). Only the ENTITIES section is read, so block
    definitions are not counted.
    """
    raw = Path(path).read_bytes()
    if raw.startswith(b"AutoCAD Binary DXF"):
        raise ValueError(f"{path} is a binary DXF; only ASCII DXF is read.")
    lines = raw.decode("utf-8", errors="replace").splitlines()
    if len(lines) % 2:
        lines = lines[:-1]
    pairs = [(int(code), value.strip())
             for code, value in zip(lines[::2], lines[1::2])]

    entities, current, section, expect_name = [], None, None, False
    for code, value in pairs:
        if code == 0:
            if current is not None:
                entities.append(current)
                current = None
            if value == "SECTION":
                expect_name = True
            elif value == "ENDSEC":
                section = None
            elif section == "ENTITIES":
                current = {"type": value}
            continue
        if code == 2 and expect_name:
            section, expect_name = value, False
        elif current is not None:
            key = {8: "layer", 10: "x", 20: "y", 30: "z"}.get(code)
            if key and key not in current:
                current[key] = value if key == "layer" else float(value)
    if section == "ENTITIES":
        raise ValueError(f"{path}: ENTITIES section is not closed.")
    return entities


def unmatched_points(expected, actual, tol=TOLERANCE_FT):
    """Expected (x, y) pairs with no distinct actual point within ``tol``."""
    remaining = list(actual)
    missing = []
    for ex, ey in expected:
        hit = next((p for p in remaining
                    if abs(p[0] - ex) <= tol and abs(p[1] - ey) <= tol), None)
        if hit is None:
            missing.append((ex, ey))
        else:
            remaining.remove(hit)
    return missing


class _Run:
    def __init__(self):
        self.results = []

    def check(self, name, ok, detail=""):
        self.results.append((name, bool(ok)))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
        return bool(ok)

    @property
    def passed(self):
        return bool(self.results) and all(ok for _, ok in self.results)


def _staged_residue(arcpy):
    with arcpy.EnvManager(workspace=arcpy.env.scratchGDB):
        return arcpy.ListFeatureClasses("autogis_cad_*") or []


def _invoke(arcpy, tool, *args):
    """Run the tool; return (succeeded, all messages)."""
    try:
        result = tool(*args)
    except arcpy.ExecuteError:
        return False, arcpy.GetMessages()
    return True, result.getMessages()


def _scenario_match(arcpy, run, tool, fc, mapping, out_dir):
    dxf = out_dir / "smoke.dxf"
    fields_before = [f.name for f in arcpy.ListFields(fc)]
    ok, messages = _invoke(arcpy, tool, fc, str(mapping), f"EPSG:{LAYER_EPSG}",
                           "DXF_R2018", str(dxf), str(out_dir))
    if not run.check("match: tool succeeded", ok, "" if ok else messages):
        return
    run.check("match: DXF written", dxf.is_file(), str(dxf))
    for sidecar in ("projection_note.txt", "mapping_report.csv"):
        run.check(f"match: {sidecar} written", (out_dir / sidecar).is_file())
    if not dxf.is_file():
        return
    entities = read_dxf_entities(dxf)
    points = [e for e in entities if e["type"] == "POINT"]
    run.check("match: POINT count", len(points) == len(POINTS),
              f"{len(points)} read back, {len(POINTS)} expected; entity types "
              f"{dict(Counter(e['type'] for e in entities))}")
    layers = sorted({p.get("layer") for p in points})
    run.check("match: mapped CAD layer", layers == [CAD_LAYER], f"layers {layers}")
    missing = unmatched_points(POINTS, [(p.get("x", float("nan")),
                                         p.get("y", float("nan"))) for p in points])
    run.check(f"match: coordinates within {TOLERANCE_FT} ft", not missing,
              f"unmatched {missing}" if missing else "")
    run.check("match: source fields unchanged",
              [f.name for f in arcpy.ListFields(fc)] == fields_before)


def _scenario_mismatch(arcpy, run, tool, fc, mapping, out_dir):
    fields_before = [f.name for f in arcpy.ListFields(fc)]
    ok, messages = _invoke(arcpy, tool, fc, str(mapping), f"EPSG:{WRONG_EPSG}",
                           "DXF_R2018", str(out_dir / "smoke.dxf"), str(out_dir))
    run.check("mismatch: tool failed", not ok)
    diagnostic = (f"do not match EPSG:{WRONG_EPSG}" in messages
                  and f"EPSG:{LAYER_EPSG}" in messages)
    run.check("mismatch: CRS diagnostic names both codes", diagnostic,
              messages.replace("\n", " | ")[-400:])
    leftovers = sorted(p.name for p in out_dir.iterdir())
    run.check("mismatch: output folder left empty", not leftovers,
              f"found {leftovers}" if leftovers else "")
    run.check("mismatch: source fields unchanged",
              [f.name for f in arcpy.ListFields(fc)] == fields_before)


DRAWING_LAYERS = {
    "Point": ("fixture_points", "AUTOGIS-FIX-PT", 1),
    "Polyline": ("fixture_lines", "AUTOGIS-FIX-LN", 3),
    "Polygon": ("fixture_polygon", "AUTOGIS-FIX-PG", 5),
}


def _drawing_features():
    fixture = REPO / "tests" / "fixtures" / "civil3d_handoff"
    features = {}
    for kind, name, count in (("Point", "points", 9), ("Polyline", "lines", 5)):
        data = json.loads((fixture / f"{name}.json").read_text(encoding="utf-8"))
        if data["spatialReference"]["wkid"] != LAYER_EPSG or len(data["features"]) != count:
            raise ValueError(f"Unexpected {name} fixture CRS or count")
        features[kind] = [f["geometry"] for f in data["features"]]
    features["Polygon"] = [{"rings": [[[1968500, 500000], [1968500, 500200],
                                       [1968700, 500200], [1968500, 500000]]]}]
    return features


def _drawing_key(layer, color, linetype, geometry):
    if "x" in geometry:
        vertices = [(geometry["x"], geometry["y"])]
    else:
        vertices, = geometry.get("paths") or geometry["rings"]
    # The source is 2D. ArcPy's CAD reader adds a zero Z.
    return layer, color, linetype, tuple(tuple(v[:2]) for v in vertices)


def _expected_rows(features):
    return {
        kind: Counter(_drawing_key(layer, color, "Continuous", geom)
                      for geom in features[kind])
        for kind, (_, layer, color) in DRAWING_LAYERS.items()
    }


def _matches_rows(kind, rows, expected):
    # ArcPy can expose the same closed CAD boundary in both virtual classes.
    return rows == expected[kind] or (
        kind == "Polyline" and rows == expected[kind] + expected["Polygon"])


def _drawings(arcpy, run, tool, root, gdb):
    features = _drawing_features()
    expected = _expected_rows(features)
    sources, styles = {}, {}
    for kind, (name, layer, color) in DRAWING_LAYERS.items():
        source = root / f"{name}.json"
        source.write_text(json.dumps({
            "geometryType": "esriGeometry" + kind,
            "spatialReference": {"wkid": LAYER_EPSG},
            "fields": [{"name": "name", "type": "esriFieldTypeString", "length": 16}],
            "features": [{"geometry": geom, "attributes": {"name": str(i)}}
                         for i, geom in enumerate(features[kind])],
        }), encoding="utf-8")
        fc = str(gdb / name)
        arcpy.conversion.JSONToFeatures(str(source), fc)
        sources[fc] = [f.name for f in arcpy.ListFields(fc)]
        styles[name] = {"cad_layer": layer, "color": color, "linetype": "Continuous"}
    mapping = root / "drawings.json"
    mapping.write_text(json.dumps(styles), encoding="utf-8")
    for ext in ("dwg", "dxf"):
        out = root / ext
        out.mkdir()
        drawing = out / f"shapes.{ext}"
        ok, messages = _invoke(arcpy, tool, ";".join(sources), str(mapping),
                               f"EPSG:{LAYER_EPSG}", ext.upper() + "_R2018",
                               str(drawing), str(out))
        run.check(f"{ext}: source fields unchanged", all(
            [f.name for f in arcpy.ListFields(fc)] == fields for fc, fields in sources.items()))
        run.check(f"{ext}: no staged scratch datasets", not _staged_residue(arcpy))
        if not run.check(f"{ext}: drawing written", ok and drawing.is_file(),
                         str(drawing) if ok else messages):
            continue
        for kind in DRAWING_LAYERS:
            fields = ["Layer", "LyrColor", "LyrLnType", "SHAPE@JSON"]
            with arcpy.da.SearchCursor(str(drawing / kind), fields) as cursor:
                rows = Counter(_drawing_key(layer, color, line, json.loads(shape))
                               for layer, color, line, shape in cursor)
            run.check(f"{ext}: {kind} XY, layer, color and linetype",
                      _matches_rows(kind, rows, expected), f"CAD rows read: {sum(rows.values())}")


def run_once(arcpy, tool, scratch_root: Path | None, drawings=False) -> bool:
    root = Path(tempfile.mkdtemp(prefix="autogis-cad-smoke-", dir=scratch_root))
    print(f"Run folder: {root}")
    run = _Run()
    gdb = root / "smoke.gdb"
    arcpy.management.CreateFileGDB(str(root), gdb.name)
    sr = arcpy.SpatialReference(LAYER_EPSG)
    arcpy.management.CreateFeatureclass(str(gdb), FC_NAME, "POINT",
                                        spatial_reference=sr)
    fc = str(gdb / FC_NAME)
    with arcpy.da.InsertCursor(fc, ["SHAPE@XY"]) as cursor:
        for xy in POINTS:
            cursor.insertRow((xy,))
    mapping = root / "mapping.json"
    mapping.write_text(json.dumps({FC_NAME: {
        "cad_layer": CAD_LAYER, "color": 1, "linetype": "Continuous"}}),
        encoding="utf-8")
    (root / "scratch").mkdir()
    # Run history goes beside the scenario folders, never inside them.
    os.environ["AUTOGIS_RUN_HISTORY"] = str(root / "run_history.csv")

    # Process-local environments only; restored on exit, nothing persisted.
    with arcpy.EnvManager(scratchWorkspace=str(root / "scratch")):
        for name, scenario in (("match", _scenario_match),
                               ("mismatch", _scenario_mismatch)):
            out_dir = root / f"{name}_out"
            out_dir.mkdir()
            try:
                scenario(arcpy, run, tool, fc, mapping, out_dir)
            except Exception as exc:  # report and keep going to the next check
                run.check(f"{name}: no unexpected exception", False,
                          f"{type(exc).__name__}: {exc}")
            residue = _staged_residue(arcpy)
            run.check(f"{name}: no staged scratch datasets", not residue,
                      f"found {residue}" if residue else "")
        if drawings:
            _drawings(arcpy, run, tool, root, gdb)
    print(f"Run {'PASS' if run.passed else 'FAIL'}: {root}")
    return run.passed


def _worker(report, check, args):
    """Publish the verdict after the check, ArcPy cleanup and its exit hooks."""
    # Register before importing arcpy so its Python exit hooks run first.
    code = 1
    parked = False
    cleanup_failed = False
    previous_hook = sys.unraisablehook

    def failed_hook(exc):
        nonlocal cleanup_failed
        cleanup_failed = True
        previous_hook(exc)

    def isolate():
        nonlocal parked
        parked = True

    def finish():
        verdict = 1 if cleanup_failed else code
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            verdict = 1
        try:
            with report:
                report.send((verdict, parked))
        finally:
            # Never enter native DLL detach on 3.6.1, even on a broken pipe.
            if parked:
                multiprocessing.parent_process().join()

    sys.unraisablehook = failed_hook
    atexit.register(finish)
    code = check(args, isolate)
    raise SystemExit(code)


def _supervise(check, args, timeout):
    """Require both a private verdict and a signalled process handle."""
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_worker, args=(writer, check, args))
    child.start()
    writer.close()
    try:
        if not reader.poll(timeout):
            print("FAIL: CAD worker timed out.", file=sys.stderr)
            return 1
        code, parked = reader.recv()
        if parked:
            child.terminate()
        child.join(10)
        expected = -signal.SIGTERM if parked else code
        if type(code) is int and code in (0, 1, 2) and child.exitcode == expected:
            return code
        print(f"FAIL: CAD worker verdict {code}, exit {child.exitcode}.", file=sys.stderr)
        return 1
    except (EOFError, OSError) as exc:
        print(f"FAIL: CAD worker communication failed: {exc}", file=sys.stderr)
        return 1
    finally:
        reader.close()
        if child.is_alive():
            child.terminate()
            child.join(10)


def _check(args, isolate):
    try:
        import arcpy
    except (ImportError, RuntimeError) as exc:
        print(f"NATIVE CHECK NOT RUN: arcpy is not importable ({exc}). "
              "Run with the ArcGIS Pro python (arcgispro-py3-autogis); see "
              "docs/arcpy-environment.md. This is not a pass.")
        return 2

    sys.path.insert(0, str(REPO))
    import autogis.adapters.toolbox_core as toolbox_core
    if REPO not in Path(toolbox_core.__file__).resolve().parents:
        print(f"NATIVE CHECK NOT RUN: autogis resolves to {toolbox_core.__file__}, "
              f"not this checkout ({REPO}).")
        return 2
    sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    version = arcpy.GetInstallInfo().get("Version")
    print(f"Commit {sha or 'unknown'}; ArcGIS Pro {version}; license {arcpy.ProductInfo()}")

    if args.scratch_root is not None and not args.scratch_root.is_dir():
        print(f"FAIL: scratch root is not a directory: {args.scratch_root}", file=sys.stderr)
        return 1
    if sys.platform == "win32" and version == "3.6.1":
        isolate()
    try:
        tool = arcpy.ImportToolbox(str(TOOLBOX)).BuildCADExportPackage
        passed = [run_once(arcpy, tool, args.scratch_root, args.drawings)
                  for _ in range(args.runs)]
    finally:
        arcpy.management.ClearWorkspaceCache()
    print(f"\n{sum(passed)}/{len(passed)} run(s) passed.")
    return 0 if all(passed) else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=int, default=1,
                    help="repeat in fresh temp folders (default 1)")
    ap.add_argument("--drawings", action="store_true",
                    help="also check DWG/DXF points, polylines, polygons and layer properties")
    ap.add_argument("--scratch-root", type=Path, default=None,
                    help="parent for run folders (default: system temp)")
    args = ap.parse_args(argv)
    if args.runs < 1:
        ap.error("--runs must be at least 1")

    return _supervise(_check, args, timeout=60 + 120 * args.runs)


if __name__ == "__main__":
    sys.exit(main())
