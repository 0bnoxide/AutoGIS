"""Opt-in Pro wheel parity. Use a fresh local scratch directory per reference run."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

import arcpy


def installed(target: Path):
    from autogis.adapters import surface_accuracy as sa

    toolbox = Path(sa.__file__).with_name("toolbox.pyt").resolve()
    assert toolbox.is_relative_to(target), toolbox
    print(sys.executable, arcpy.GetInstallInfo()["Version"], arcpy.ProductInfo(),
          arcpy.CheckExtension("3D"), toolbox)
    api = arcpy.ImportToolbox(str(toolbox))
    assert callable(api.AssessSurfaceAccuracy) and callable(api.CompareDroneSurfaces)
    print(api.AssessSurfaceAccuracy.__doc__.splitlines()[0])
    return sa, api


def snapshot(source: Path, root: Path, sa):
    """Read the same immutable blobs as the builder. Never run inside the source."""
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", "-C", str(source), *args])

    assert git("rev-parse", f"v{sa.VERSION}^{{commit}}").decode().strip() == sa.REVISION
    root.mkdir(parents=True)
    files = git("ls-tree", "-r", "--name-only", sa.REVISION, "accuracy", "tests",
                "SurfaceAccuracy.pyt", "examples/acceptance.json")
    for name in files.decode().splitlines():
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(git("show", f"{sa.REVISION}:{name}"))
    print("Standalone", root, sa.REVISION, hashlib.sha256(
        (root / "SurfaceAccuracy.pyt").read_bytes()).hexdigest())


def verify_named(model):
    # Excel reopens an empty text ID as None. Preserve the invalid row and its position.
    from openpyxl import load_workbook
    from pypdf import PdfReader

    book = load_workbook(model["outputs"]["xlsx"])
    try:
        values = list(book["Checkpoint Results"].values)[5:]
        rows = model["surfaces"]["Layout"]["rows"]
        assert [(r[2], r[3], r[4], r[9]) for r in values] == [
            (r["pid"] or None, r["status"], r["included"], r["decision"]) for r in rows]
    finally:
        book.close()
    pages = PdfReader(model["outputs"]["pdf"]).pages
    appendix = next(page.extract_text() for page in pages
                    if "Checkpoint appendix" in page.extract_text())
    assert appendix.count("INVALID") == 4 and "0001" in appendix and "0002" in appendix


def explicit_layouts(t):
    old = t.x, t.y
    t.x, t.y = 399999.5, 1199.5
    grid = t.grid("Layout", [[100, 100.2500001], [100.25, 100]])
    t.x, t.y = old
    for layout, text in [
        ("PNEZD", "P1,1200,400000,100,CHK\nP2,1201,400001,100,CHK\n"),
        ("PENZD", "P1,400000,1200,100,CHK\nP2,400001,1201,100,CHK\n"),
    ]:
        file = t.job / (layout + ".txt")
        file.write_text(text, encoding="utf-8")
        model = t.gp([grid], str(file), layout=layout, prefix=layout)
        a, b = model["surfaces"]["Layout"]["rows"]
        assert (a["pid"], a["x"], a["y"], a["dz"], a["decision"]) == (
            "P1", 400000, 1200, .25, "PASS")
        assert (b["pid"], b["x"], b["y"], b["decision"]) == ("P2", 400001, 1201, "FAIL")
        assert .25 < b["dz"] < .250001
    file = t.job / "Named.csv"
    file.write_text("Point,E,N,Elevation_ft\n0001,400000,1200,100\n"
                    "D,400000,1200,100\nD,400001,1201,100\nBad,NaN,1200,100\n"
                    ",400000,1200,100\n0002,400001,1201,100\n", encoding="utf-8")
    fields = "Point,E,N,Elevation_ft"
    verify = t.verify_reports
    try:
        t.verify_reports = verify_named
        data = t.gp([grid], str(file), fields=fields, prefix="Named")
    finally:
        t.verify_reports = verify
    s = data["surfaces"]["Layout"]
    assert s["counts"]["INVALID"] == 4 and s["included"]["n"] == 2
    assert [r["pid"] for r in s["rows"] if r["included"]] == ["0001", "0002"]
    assert all("missing/duplicate ID" in s["rows"][i]["warn"] for i in (1, 2, 4))
    assert "invalid x" in s["rows"][3]["warn"]
    for name, changes in [("NoXY", {"hcode": None}), ("BadZ", {"vcode": 5703}),
                          ("NoGuess", {"checkpoints": str(t.job / "PNEZD.txt")})]:
        args = dict(surfaces=[grid], checkpoints=str(file), layout="Header", fields=fields,
                    hcode=26915, vcode=8228, survey_unit="ft", svcode=8228, sunit="ft",
                    unit="ft", prefix=name, folder=str(t.job))
        try:
            t.tool.Assess(**(args | changes))
        except arcpy.ExecuteError:
            continue
        raise AssertionError(name)
    print("PASS unequal-digit layouts, typed IDs, rejection accounting, XY and Z guards")


def reference(sa, source, root):
    snapshot(source, root, sa)
    # The numerical tests also prove ArcPy was never imported in their process.
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-v", "-s", "tests"],
                   cwd=root, check=True)
    sys.path.insert(0, str(root / "tests"))
    import integration as t
    import accuracy
    import review_regressions
    import tin_void

    assert Path(accuracy.__file__).resolve().is_relative_to(root)
    assert accuracy.VERSION == sa.VERSION and sa.PACKAGE not in sys.modules
    print(accuracy.__file__, accuracy.VERSION)
    assess = t.tool.Assess
    cases = []

    def capture(**kwargs):
        case = dict(args=kwargs, manifest=None)
        cases.append(case)
        result = assess(**kwargs)
        case["manifest"] = str(result[0])
        return result

    t.tool = SimpleNamespace(Assess=capture)
    explicit_layouts(t)
    for test in [t.acceptance, t.advanced, t.safeguards, t.additional, tin_void.run]:
        test()
    suite = unittest.defaultTestLoader.loadTestsFromModule(review_regressions)
    assert unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    for name in ("accuracy.core", "accuracy.pipeline"):
        module = sys.modules[name]
        assert Path(module.__file__).resolve().is_relative_to(root)
        print(name, module.__file__)
    (root / "cases.json").write_text(json.dumps(cases, indent=2), encoding="utf-8")
    print("PASS standalone", len(cases), "cases")


def read_manifest(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    # These are the only intended run-specific differences.
    data.pop("utc")
    data["parameters"].pop("folder")
    return data


def compare(sa, api, root, target, out):
    assert not any(name == "accuracy" or name.startswith("accuracy.") for name in sys.modules)
    assert len(sa.engine().getParameterInfo()) == 31
    dist = sa.metadata.distribution(sa.DIST)
    package = Path(dist.locate_file(sa.PACKAGE)).resolve()
    assert package == target / sa.PACKAGE
    assert dist.version == sa.VERSION and sa.digest(package) == sa.DIGEST
    for source in (root / "accuracy").glob("*.py"):
        assert (package / source.name).read_bytes() == source.read_bytes(), source
    for name in ("excel.py", "pdf.py", "gis.py", "symbols.py", "binding.py"):
        assert (package / name).stat().st_size, name
    assert (target / "autogis/core/common/report_assets/report.css").stat().st_size
    print("Engine", package, dist.version, sa.REVISION, sa.digest(package))
    out.mkdir(parents=True)
    history = out / "history.csv"
    os.environ["AUTOGIS_RUN_HISTORY"] = str(history)
    cases = json.loads((root / "cases.json").read_text(encoding="utf-8"))
    recorded = 0

    def audit_row():
        nonlocal recorded
        with history.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        recorded += 1
        assert len(rows) == recorded
        assert rows[-1]["tool_name"] == "assess-surface-accuracy"
        return rows[-1]

    actual = []
    for i, case in enumerate(cases, 1):
        args = case["args"] | {"folder": str(out)}
        print(i, args["surfaces"], args["checkpoints"])
        try:
            result = api.AssessSurfaceAccuracy(**args)
        except arcpy.ExecuteError as exc:
            if case["manifest"]:
                raise
            runs = list(out.glob(args["prefix"] + "_*"))
            assert all(not any((d / f).exists() for f in
                       ("Accuracy.gdb", "manifest.json", args["prefix"] + ".pdf",
                        args["prefix"] + ".xlsx")) for d in runs)
            reason = {"NoXY": "horizontal WKID", "BadZ": "Z unit ft conflicts",
                      "NoGuess": "ambiguous mapping", "WrongFoot": "band Z unit"}[args["prefix"]]
            assert reason in str(exc), str(exc)
            if runs:
                assert reason in (runs[0] / "processing.log").read_text(encoding="utf-8")
            if args["prefix"] != "NoXY":  # NoXY fails native validation before execute.
                row = audit_row()
                assert row["status"] == "error" and int(row["qa_count_error"]) == 1
                assert int(row["qa_count_warning"]) == int(args["prefix"] == "WrongFoot")
                assert reason in row["message"], row
            print("PASS rejected", args["prefix"], reason)
            continue
        assert case["manifest"], args
        expected = read_manifest(case["manifest"])
        model = read_manifest(str(result[0]))
        row = audit_row()
        summary = json.loads(row["outputs"])
        assert row["status"] == "success" and int(row["qa_count_error"]) == 0
        assert int(row["qa_count_warning"]) == len(model["warnings"]) + len(model["errors"])
        assert summary["assessment_status"] == model["status"]
        assert summary["failed_surfaces"] == model["errors"]
        assert Path(summary["manifest"]) == Path(result[0])
        if model["errors"]:
            assert "PARTIAL" in row["message"] and all(k in row["message"] for k in model["errors"])
        print("PASS history", model["status"], row["qa_count_warning"], "warnings")
        print("Comparing", case["manifest"], result[0])
        outputs = model.pop("outputs")
        expected.pop("outputs")
        assert model == expected, [k for k in expected if expected[k] != model.get(k)]
        model["outputs"] = outputs
        table = str(Path(outputs["gdb"]) / "Assessments")
        keys = ["pid", "surface", "dz", "included", "common", "status", "outlier",
                "excluded", "decision", "abs_vs_limit"]
        rows = [tuple(r[k] for k in keys) for s in model["surfaces"].values() for r in s["rows"]]
        with arcpy.da.SearchCursor(table, ["sa_" + k for k in keys]) as cursor:
            assert list(cursor) == rows
        print("PASS exact manifest and GIS rows", len(rows))
        actual.append(model)
    assert "accuracy" not in sys.modules
    for name in ["", ".binding", ".pipeline", ".core"]:
        module = sys.modules[sa.PACKAGE + name]
        print(name, module.__file__, sa.VERSION, sa.DIGEST)
        assert Path(module.__file__).resolve().is_relative_to(target)
    sa.engine()  # Check every loaded module's origin again after execution.
    # Load the standalone test helpers only after every AutoGIS execution.
    sys.path.insert(0, str(root / "tests"))
    import integration as t
    for model in actual:
        if model["parameters"].get("prefix") == "Named":
            verify_named(model)
        else:
            t.verify_reports(model)
    print("PASS parity", len(actual), "assessments", len(cases) - len(actual), "rejections")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["base", "reference", "compare"])
    parser.add_argument("installed", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    target = args.installed.resolve()
    # -I still processes editable .pth hooks from the clone. Exclude those
    # fallback finders in this process only, before importing AutoGIS.
    assert "autogis" not in sys.modules
    sys.path[:] = [p for p in sys.path if not p.startswith("__editable__")]
    for hooks in (sys.meta_path, sys.path_hooks):
        hooks[:] = [h for h in hooks if not getattr(h, "__module__", "").startswith("__editable__")]
    print("CWD", Path.cwd(), "sys.path", sys.path)
    for checkout in (Path(__file__).resolve().parents[1], args.source.resolve()):
        for path in [Path.cwd(), target, *map(Path, sys.path)]:
            assert not path.resolve().is_relative_to(checkout), path
    if args.mode == "reference":
        from autogis.adapters import surface_accuracy as sa
        assert Path(sa.__file__).resolve().is_relative_to(target)
        reference(sa, args.source.resolve(), args.reference.resolve())
    else:
        sa, api = installed(target)
        if args.mode == "base":
            assert "installation" in api.AssessSurfaceAccuracy.__doc__.splitlines()[0]
            try:
                sa.engine()
            except sa.EngineError as exc:
                assert sa.INSTALL in str(exc)
                print("PASS actionable error", exc)
            else:
                raise AssertionError("Expected base-only installation")
        else:
            compare(sa, api, args.reference.resolve(), target, args.out.resolve())
    for name, module in tuple(sys.modules.items()):
        if name == "autogis" or name.startswith("autogis."):
            assert Path(module.__file__).resolve().is_relative_to(target), (name, module.__file__)
    print("PASS installed AutoGIS module origins", target)


if __name__ == "__main__":
    main()
