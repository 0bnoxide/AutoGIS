"""Check a locally built wheel pair in a new isolated Pro process before use."""
import argparse
from hashlib import sha256
from importlib import metadata, util
import inspect
import json
from pathlib import Path
import sys
import tomllib
from zipfile import ZipFile


def verify_payload(wheel: Path, expected: str, root: Path, package: str) -> int:
    """Compare every selected package file and reject additional importable code."""
    if sha256(wheel.read_bytes()).hexdigest() != expected.lower():
        raise ValueError(f"Unexpected SHA-256 for {wheel}")
    with ZipFile(wheel) as archive:
        names = {n for n in archive.namelist() if n.startswith(package + "/") and not n.endswith("/")}
        if not names:
            raise ValueError(f"{package} missing in {wheel}")
        for name in sorted(names):
            path = root / name
            if (not path.resolve().is_relative_to(root) or not path.is_file()
                    or path.read_bytes() != archive.read(name)):
                raise ValueError(f"Installed file differs from selected wheel: {name}")
    for path in (root / package).rglob("*"):
        if path.suffix.lower() in {".pyt", ".py", ".pyd"} and path.relative_to(root).as_posix() not in names:
            raise ValueError(f"Unexpected installed code: {path}")
    return len(names)


def check_install(dist_name, package, version, wheel, expected):
    dist = metadata.distribution(dist_name)
    root = Path(dist.locate_file("")).resolve()
    if dist.version != version:
        raise ValueError(f"Installed {dist_name} {dist.version}, expected {version}")
    count = verify_payload(wheel, expected, root, package)
    receipt = json.loads(dist.read_text("direct_url.json") or "{}")
    info = receipt.get("archive_info", {})
    if info.get("hashes", {}).get("sha256") != expected.lower():
        raise ValueError(f"{dist_name} pip receipt differs. Install the selected local wheel in a clean clone.")
    spec = util.find_spec(package)
    if not spec or not spec.origin or Path(spec.origin).resolve() != root / package / "__init__.py":
        raise ValueError(f"Import does not resolve to the verified {package} installation")
    print(dist_name, version, expected, count, "files", root / package)
    return root / package


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("application", type=Path)
    parser.add_argument("app_sha256")
    parser.add_argument("companion", type=Path)
    parser.add_argument("engine_sha256")
    args = parser.parse_args()
    if not sys.flags.isolated or "autogis" in sys.modules:
        raise ValueError("Use a fresh python -I process")
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    version = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["version"]
    app = check_install("autogis", "autogis", version, args.application, args.app_sha256)
    import autogis
    from autogis.adapters import surface_accuracy as sa

    if autogis.__version__ != version or Path(sa.__file__).resolve() != app / "adapters/surface_accuracy.py":
        raise ValueError("Stale AutoGIS module")
    engine = check_install(sa.DIST, sa.PACKAGE, sa.VERSION, args.companion, args.engine_sha256)
    tool = sa.engine()
    binding = Path(inspect.getfile(type(tool))).resolve()
    if binding != engine / "binding.py" or len(tool.getParameterInfo()) != 31:
        raise ValueError("Unexpected binding or parameter contract")
    import arcpy

    toolbox = app / "adapters/toolbox.pyt"
    api = arcpy.ImportToolbox(str(toolbox))
    if not callable(api.AssessSurfaceAccuracy) or not callable(api.CompareDroneSurfaces):
        raise ValueError("Toolbox registration failed")
    print("Verified", toolbox, binding, sa.REVISION, sa.DIGEST, "31 parameters")


if __name__ == "__main__":
    main()
