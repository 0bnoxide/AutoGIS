"""Local optional dependency boundary. No ArcPy, SciPy or report imports on load."""
from functools import wraps
from hashlib import sha256
from importlib import import_module, metadata, util
from importlib.machinery import PathFinder
import json
from pathlib import Path
import sys
from threading import Lock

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


def _check_origin(name, spec, expected, package=False):
    """Check import resolution before any lazy engine import can execute."""
    if (not spec or not spec.origin or Path(spec.origin).resolve() != expected
            or spec.name != name):
        raise EngineError(f"Unexpected resolution shadows {name}. {INSTALL}")
    paths = spec.submodule_search_locations
    if (package and (not paths or list(map(Path, paths)) != [expected.parent])
            or not package and paths is not None):
        raise EngineError(f"Unexpected search path for {name}. {INSTALL}")


def _verified_package(root):
    init = root / "__init__.py"
    _check_origin(PACKAGE, util.find_spec(PACKAGE), init, package=True)
    package = import_module(PACKAGE)
    if (package.VERSION != VERSION or Path(package.__file__).resolve() != init
            or package.__name__ != PACKAGE or list(map(Path, package.__path__)) != [root]):
        raise EngineError(f"Stale Surface Accuracy package. {INSTALL}")
    modules = {p.stem: p for p in root.glob("*.py") if p != init}
    prefix = PACKAGE + "."
    for name in tuple(sys.modules):
        if name.startswith(prefix) and name[len(prefix):] not in modules:
            raise EngineError(f"Unexpected loaded module {name}. {INSTALL}")
    for key, path in modules.items():
        name = prefix + key
        # find_spec returns a cached spec for loaded modules. Also check what
        # a fresh disk lookup would select, including sibling package folders.
        _check_origin(name, PathFinder.find_spec(name, package.__path__), path)
        _check_origin(name, util.find_spec(name), path)
        module = sys.modules.get(name)
        if (vars(package).get(key) is not module or module is not None and
                (module.__name__ != name or Path(module.__file__).resolve() != path
                 or hasattr(module, "__path__"))):
            raise EngineError(f"Stale module {name}. {INSTALL}")


def engine():
    """Resolve the complete pinned graph before importing the native binding."""
    try:
        dist = metadata.distribution(DIST)
        if dist.version != VERSION:
            raise EngineError(f"Found {dist.version}. {INSTALL}")
        root = Path(dist.locate_file(PACKAGE)).resolve()
        if digest(root) != DIGEST:
            raise EngineError(f"Surface Accuracy source digest mismatch. {INSTALL}")
        _verified_package(root)
        return import_module(PACKAGE + ".binding").Assess()
    except (ImportError, OSError, ValueError, TypeError, AttributeError) as exc:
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


def _sources(parameters):
    for p in parameters:
        if p.name in {"surfaces", "checkpoints", "config"}:
            paths = p.values if p.name == "surfaces" else [p.valueAsText]
            for path in paths or ():
                if path:
                    source = Path(str(path)).resolve()
                    # A feature class may be a virtual path inside a physical GDB.
                    yield next((p for p in source.parents if p.suffix.lower() == ".gdb"), source)


def _file_ids(paths):
    """Resolve aliases including Windows extended paths and mapped drives."""
    for path in paths:
        try:
            info = path.stat()
        except FileNotFoundError:
            continue  # A new history CSV has no ID yet. Check its ancestors.
        if not info.st_ino:
            raise ValueError(f"cannot verify filesystem identity of {path}")
        yield info.st_dev, info.st_ino


def _destination(path, sources, *, history=False):
    """Validate the actual write boundary, including junctions and virtual GDB paths."""
    target = path.resolve()
    boundary = (target, *target.parents)
    if (any(target.is_relative_to(src) for src in sources)
            or not set(_file_ids(sources)).isdisjoint(_file_ids(boundary))):
        raise ValueError("destination belongs to an input dataset")
    if any(p.suffix.lower() == ".gdb" for p in boundary):
        raise ValueError("choose a folder outside geodatabases")
    if any(":" in part for part in target.parts[1:]):
        raise ValueError("alternate data streams are not supported")
    if not history:
        if not target.is_dir():
            raise ValueError("choose an existing output folder")
        return

    # LASD members can be external. Never open them to discover reserved
    # names. Only a regular CSV in an existing folder is a history target.
    if (path.suffix.lower() != ".csv" or target.suffix.lower() != ".csv"
            or not target.parent.is_dir()):
        raise ValueError("use a .csv file in an existing folder")
    if target.exists():
        from autogis.core.common.run_history import has_history_header

        if not target.is_file() or target.stat().st_nlink > 1:
            raise ValueError("unsafe or multiply linked destination")
        if target.stat().st_size:
            with target.open(encoding="utf-8", newline="") as stream:
                if not has_history_header(stream):
                    raise ValueError("existing file is not a run-history CSV")


def protect_sources(recorded_execute):
    """Finish every destination check before entering the recorder or engine."""
    @wraps(recorded_execute)
    def checked(self, parameters, messages):
        from autogis.adapters.toolbox_core import _pyt_run_history_path

        label = "source path"
        try:
            sources = tuple(_sources(parameters))
            for p in parameters:
                if p.name in {"folder", "report_dir"} and p.valueAsText:
                    label = p.name
                    _destination(Path(p.valueAsText), sources)
            label = "run history (AUTOGIS_RUN_HISTORY, or set off)"
            history = _pyt_run_history_path(None)
            if history:
                _destination(history, sources, history=True)
        except (OSError, ValueError, RuntimeError) as exc:
            msg = f"Unsafe {label}: {exc}"
            messages.addErrorMessage(msg)
            raise EngineError(msg) from exc
        return recorded_execute(self, parameters, messages)

    return checked


class _RunMessages:
    """Observe the pinned pipeline's own GP calls and forward each exactly once."""
    def __init__(self, api, counts):
        self.api = api
        self.counts = counts
        self.warnings = []

    def __getattr__(self, name):
        return getattr(self.api, name)

    def AddWarning(self, message):
        self.counts["WARNING"] += 1
        self.warnings.append(str(message))
        return self.api.AddWarning(message)

    def AddError(self, message):
        self.counts["ERROR"] += 1
        return self.api.AddError(message)

    def AddMessage(self, message):
        self.counts["INFO"] += 1
        return self.api.AddMessage(message)


# Serialize access to the private, version-pinned pipeline's local API alias.
# Never patch ArcPy itself, change the companion files or replay GP messages.
_PIPELINE_LOCK = Lock()


def _run(tool, parameters, messages):
    pipeline = import_module(PACKAGE + ".pipeline")
    with _PIPELINE_LOCK:
        observed = _RunMessages(pipeline.a, messages.counts)
        pipeline.a = observed
        try:
            tool.execute(parameters, messages)
        except Exception:
            messages.audit["outputs"] = {"assessment_status": "FAILED",
                                         "warnings": observed.warnings}
            raise
        finally:
            pipeline.a = observed.api


def execute(parameters, messages):
    """Account for upstream ArcPy messages without emitting duplicates."""
    try:
        tool = engine()
        paths = [str(v) for v in parameters[0].values]
        dependencies(paths)
        messages.addMessage(f"Surface Accuracy {VERSION} ({REVISION})")
    except EngineError as exc:
        messages.addErrorMessage(str(exc))
        raise
    try:
        _run(tool, parameters, messages)
        manifest = Path(parameters[-1].valueAsText)
        model = json.loads(manifest.read_text(encoding="utf-8"))
    except Exception:
        messages.counts["ERROR"] = max(1, messages.counts["ERROR"])
        raise

    # Process success with warnings (ADR-0068) differs from completeness.
    failed = model["errors"]
    messages.audit["outputs"] = {"manifest": str(manifest), "assessment_status": model["status"],
                                 "failed_surfaces": failed}
    if failed:
        messages.audit["message"] = model["status"] + " | " + " | ".join(
            f"{key}: {reason}" for key, reason in failed.items())
    elif model["warnings"]:
        messages.audit["message"] = model["status"] + " | " + model["warnings"][0]
