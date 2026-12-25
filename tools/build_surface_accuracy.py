"""Build only from the approved standalone tag. No source checkout edits or uploads."""
import argparse
from pathlib import Path
import subprocess
import sys

from autogis.adapters.surface_accuracy import DIGEST, DIST, PACKAGE, REVISION, VERSION, digest


def build(source: Path, output: Path):
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", "-C", str(source), *args])

    tag = f"v{VERSION}^{{commit}}"
    if git("rev-parse", "--verify", tag).decode().strip() != REVISION:
        raise ValueError(f"Expected {tag} at {REVISION}")
    output = output.resolve()
    if output.is_relative_to(source.resolve()):
        raise ValueError("Keep the build outside the standalone project")
    output.mkdir(parents=True)
    stage = output / "stage"
    package = stage / PACKAGE
    package.mkdir(parents=True)
    for name in git("ls-tree", "--name-only", REVISION + ":accuracy").decode().splitlines():
        if name.endswith(".py"):
            (package / name).write_bytes(git("show", f"{REVISION}:accuracy/{name}"))
    # Reuse the native controls and callbacks, omitting the standalone sys.path bootstrap.
    pyt = git("show", REVISION + ":SurfaceAccuracy.pyt")
    body = pyt[pyt.index(b"class Assess:"):]
    (package / "binding.py").write_bytes(b"import arcpy\n\n" + body.replace(
        b"from accuracy.pipeline import run", b"from .pipeline import run"))
    if digest(package) != DIGEST:
        raise ValueError("Unexpected engine or binding contents")
    (stage / "pyproject.toml").write_text(f"""[build-system]
requires = ["setuptools>=61"]
build-backend = "setuptools.build_meta"
[project]
name = "{DIST}"
version = "{VERSION}"
requires-python = ">=3.11"
description = "Private Surface Accuracy build from {REVISION}"
[tool.setuptools]
packages = ["{PACKAGE}"]
""", encoding="utf-8")
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-index", "--no-deps",
                    "--no-build-isolation", "--no-cache-dir", "-w", str(output), str(stage)],
                   check=True)
    print(f"{REVISION} source SHA-256 {DIGEST}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.source, args.output)
