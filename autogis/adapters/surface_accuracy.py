"""Local optional dependency boundary. No ArcPy, SciPy or report imports on load."""
from functools import wraps
from hashlib import sha256
from importlib import import_module, metadata, util
from pathlib import Path
import sys

VERSION = "0.9.1"
REVISION = "d36620c5821530938ae565ee767412e5a48e593b"
DIGEST = "42f873329b2f882c8476b56f1aa10e72c99f28572d5f2f813cc949ce4005339c"
PACKAGE = "autogis_surface_accuracy_091"
DIST = "autogis-surface-accuracy-engine"
INSTALL = (f"Install the approved {DIST} {VERSION} wheel in a cloned Pro environment. "
           "Restart Pro. See docs/pro-install.md.")


class EngineError(RuntimeError):
    """The local installation is absent, stale or incomplete."""


def digest(root: Path) -> str:
    """Cover every Python source and the generated native binding in name order."""
    value = sha256()
    for path in sorted(root.glob("*.py"), key=lambda p: p.name):
        value.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return value.hexdigest()


def engine():
    """Resolve from the installed distribution only, including on dialog refresh."""
    try:
        dist = metadata.distribution(DIST)
        if dist.version != VERSION:
            raise EngineError(f"Found {dist.version}. {INSTALL}")
        root = Path(dist.locate_file(PACKAGE)).resolve()
        if digest(root) != DIGEST:
            raise EngineError(f"Surface Accuracy source digest mismatch. {INSTALL}")
        for name, module in tuple(sys.modules.items()):
            if name == PACKAGE or name.startswith(PACKAGE + "."):
                filename = "__init__.py" if name == PACKAGE else name.split(".")[-1] + ".py"
                if Path(getattr(module, "__file__", None) or "").resolve() != root / filename:
                    raise EngineError(f"Stale module {name}. {INSTALL}")
        spec = util.find_spec(PACKAGE)
        if not spec or not spec.origin or Path(spec.origin).resolve() != root / "__init__.py":
            raise EngineError(f"Another module shadows the approved engine. {INSTALL}")
        package = import_module(PACKAGE)
        if package.VERSION != VERSION:
            raise EngineError(f"Stale Surface Accuracy version. {INSTALL}")
        return import_module(PACKAGE + ".binding").Assess()
    except (ImportError, OSError, ValueError, AttributeError) as exc:
        raise EngineError(f"{INSTALL} {exc}") from exc


def dependencies(paths):
    """Fail before output creation if the requested processing stack is absent."""
    modules = ["numpy", "scipy", "matplotlib", "openpyxl"]
    suffixes = {Path(str(path)).suffix.lower() for path in paths}
    if suffixes & {".las", ".laz", ".lasd"}:
        modules.extend(["pdal", "pyproj"])
    if any(Path(str(path)).is_file() and Path(str(path)).suffix.lower()
           not in {".las", ".laz", ".lasd"} for path in paths):
        modules.append("osgeo.gdal")
    for name in modules:
        try:
            import_module(name)
        except (ImportError, OSError) as exc:
            raise EngineError(f"Missing or incompatible {name} in the selected Pro clone. "
                              f"See docs/pro-install.md. {exc}") from exc


def protect_sources(recorded_execute):
    """Reject an audit file alias before the recorder opens it, even on failure."""
    @wraps(recorded_execute)
    def checked(self, parameters, messages):
        from autogis.adapters.toolbox_core import _pyt_run_history_path

        history = _pyt_run_history_path(None)
        if history and history.is_file():
            for p in parameters:
                if p.name not in {"surfaces", "checkpoints", "config"}:
                    continue
                sources = p.values if p.name == "surfaces" else [p.valueAsText]
                for src in sources or ():
                    if src and Path(str(src)).is_file() and history.samefile(str(src)):
                        msg = ("Run history refers to an input file. Choose a separate "
                               "AUTOGIS_RUN_HISTORY path or set it to off.")
                        messages.addErrorMessage(msg)
                        raise EngineError(msg)
        return recorded_execute(self, parameters, messages)

    return checked
