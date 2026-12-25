"""Local optional dependency boundary. No ArcPy, SciPy or report imports on load."""
from functools import wraps
from hashlib import sha256
from importlib import import_module, metadata, util
from importlib.machinery import PathFinder
import json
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


def _input_component(history: Path, source: Path) -> bool:
    # Feature classes can be virtual paths inside a file geodatabase.
    if history == source or history.is_relative_to(source):
        return True
    for folder in source.parents:
        if folder.suffix.lower() == ".gdb" and history.is_relative_to(folder):
            return True
    # Components may use the stem (A.tfw), the whole filename (A.tif.aux.xml)
    # or a field-qualified name (survey.field.atx). Protect future files too.
    return (history.parent == source.parent
            and history.name.casefold().startswith(source.stem.casefold() + ".")
            and history.suffix.lower() not in {".csv", ".log"})


def _check_history(history, parameters):
    from autogis.core.common.run_history import has_history_header

    target = history.resolve()
    if target.exists():
        # A hard link can disguise even an empty DBF as an empty CSV.
        if not target.is_file() or target.stat().st_nlink > 1:
            raise ValueError("unsafe or multiply linked destination")
        if target.stat().st_size:
            with target.open(encoding="utf-8", newline="") as stream:
                if not has_history_header(stream):
                    raise ValueError("existing file is not a run-history CSV")
    for p in parameters:
        if p.name not in {"surfaces", "checkpoints", "config"}:
            continue
        sources = p.values if p.name == "surfaces" else [p.valueAsText]
        for src in sources or ():
            if src and _input_component(target, Path(str(src)).resolve()):
                raise ValueError("destination belongs to an input dataset")


def protect_sources(recorded_execute):
    """Reject an audit alias before entering the recorder, including on failure."""
    @wraps(recorded_execute)
    def checked(self, parameters, messages):
        from autogis.adapters.toolbox_core import _pyt_run_history_path

        history = _pyt_run_history_path(None)
        if history:
            try:
                _check_history(history, parameters)
            except (OSError, ValueError, RuntimeError) as exc:
                msg = f"Unsafe run history ({exc}). Choose a separate AUTOGIS_RUN_HISTORY or off."
                messages.addErrorMessage(msg)
                raise EngineError(msg) from exc
        return recorded_execute(self, parameters, messages)

    return checked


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
        tool.execute(parameters, messages)
        manifest = Path(parameters[-1].valueAsText)
        model = json.loads(manifest.read_text(encoding="utf-8"))
    except Exception as exc:
        messages.counts["ERROR"] += 1
        if str(exc).startswith("All surfaces failed."):
            messages.counts["WARNING"] += len(paths)
        raise

    failed = model["errors"]
    # v0.9.1 emits one AddWarning per failed surface and one per model warning.
    # The recorder retains success for warnings (ADR-0068). Store the distinct
    # completeness status and reasons in the audit even for a successful GP call.
    messages.counts["WARNING"] += len(failed) + len(model["warnings"])
    messages.counts["INFO"] += len(paths) + 2  # work folder, sampling, reports
    messages.audit["outputs"] = {"manifest": str(manifest), "assessment_status": model["status"],
                                 "failed_surfaces": failed}
    if failed:
        messages.audit["message"] = model["status"] + " | " + " | ".join(
            f"{key}: {reason}" for key, reason in failed.items())
    elif model["warnings"]:
        messages.audit["message"] = model["status"] + " | " + model["warnings"][0]
