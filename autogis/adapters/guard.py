"""Runtime guard for the suite's adapters.

LOCAL tools (the arcpy-touching envmon tools) are *registered* in the CLI but
only *runnable* where ``arcpy`` is present (ArcGIS Pro) -- with one
exception: per ADR-0006, several of tools 2-8 (``import-gdb``,
``build-event``, ``build-callouts``, ``gw-contours``, ``export-figures``,
``full-pipeline``) guard then redirect to the ``.pyt`` toolbox and never
actually execute via the CLI, even with arcpy present -- the ``.pyt`` is their
primary UI by design, not a headless-only fallback. The redirect is *per
command*, not uniform across 2-8: ``validate-db``, for instance, guards and
then executes directly in the CLI (``cli/qa.py``'s ``validate_db_cmd``). See the
README's Runtime Matrix for the per-command breakdown.
``require_runtime(name)`` is the single gate: it consults the capability
tool table (``runtime.capabilities.requires_arcpy``) and, for a LOCAL tool with
no arcpy on the path, raises a clear ``RuntimeUnavailable`` naming the tool's
``.pyt`` class (``PYT_TOOLS``) or saying it has none, instead of letting
a deep ``import arcpy`` blow up with a traceback. CLOUD/HYBRID tools pass
through untouched.
"""
from autogis.runtime.capabilities import PYT_ONLY, PYT_TOOLS, requires_arcpy


class RuntimeUnavailable(RuntimeError):
    """A tool's required runtime (arcpy/ArcGIS Pro) is not available here."""


def _arcpy_present() -> bool:
    try:
        import arcpy  # noqa: F401
        return True
    except Exception:
        return False


def require_runtime(name: str) -> None:
    if requires_arcpy(name) and not _arcpy_present():
        pyt = PYT_TOOLS.get(name)
        if name in PYT_ONLY:
            raise RuntimeUnavailable(
                f"Tool '{name}' runs in ArcGIS Pro only: use the {pyt} tool "
                f"in the .pyt toolbox.")
        where = (f", or use the {pyt} tool in the .pyt toolbox inside Pro."
                 if pyt else
                 ". This tool has no .pyt toolbox entry (ADR-0039), so the "
                 "cloned env is the only way to run it.")
        raise RuntimeUnavailable(
            f"Tool '{name}' needs arcpy (ArcGIS Pro). Run this CLI command "
            f"inside a cloned arcgispro-py3 env{where}")
