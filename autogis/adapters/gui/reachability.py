"""Which LOCAL (arcpy) tools are *redirect-only* -- reachability policy for
the unified GUI adapter (ADR-0062).

A LOCAL tool needs arcpy, but that alone does NOT mean it runs via the CLI.
Two classes exist (verified by reading each command body in the ``autogis.adapters.cli`` package):

- **class-2, executable:** guard passes under an arcgispro-py3 ``local_python``,
  then the body actually calls the core tool (``import-edd``, ``validate-db``,
  ``sync-to-gdb``, ``survey-to-well-elevation``, ...). These become runnable
  from the GUI once ``local_python`` is set.
- **class-1, redirect-only:** the body guards, then *unconditionally* raises a
  ``ClickException`` telling the user to use the ``.pyt`` toolbox (or that no
  implementation exists). Running one via ``local_python`` only ever HALTs
  with that message -- so the GUI greys it out with the reason instead.

This map is the class-1 set: space-joined command label -> human reason. It is
policy (ADR-0006 Pro-fallback tools + ADR-0039 dead ends), deliberately kept
out of ``introspect.py`` (whose docstring says the same) so introspection stays
pure. ``introspect_cli(unreachable=UNREACHABLE)`` stamps the reason onto the
matching ``CommandForm``s; ``app.py`` greys them. A workflow builder wanting to
exclude never-runnable steps can reuse the same map.

# ponytail: a hand-curated 8-entry list, not derived -- the redirect-vs-execute
# split is encoded nowhere programmatic (both classes share the same LOCAL
# Runtime + _guard call), so a curated list cross-checked against the CLI bodies
# and ADR-0006/0039 is the honest source. test_gui_reachability guards drift.
#
# export-civil3d is deliberately NOT here: both its PNEZD-CSV and --landxml
# (CgPoints) paths run headless (ADR-0088); only a still-unbuilt contour/TIN
# leg would need arcpy, and no CLI flag exposes that yet, so the command
# stays reachable end-to-end.
"""
from __future__ import annotations

__all__ = ["UNREACHABLE"]

# ADR-0006: tools 2-7 are Pro-only; the CLI registers them but redirects to the
# .pyt toolbox, which is their primary UI.
_PRO_ONLY = (
    "import-gdb", "build-event", "build-callouts",
    "gw-contours", "export-figures", "full-pipeline",
)
_PRO_REASON = "Runs in ArcGIS Pro only; use the .pyt toolbox (ADR-0006)."

UNREACHABLE: dict[str, str] = {
    **{f"envmon {name}": _PRO_REASON for name in _PRO_ONLY},
    # ADR-0070: compatibility alias; the real implementation is the
    # BuildCallouts .pyt parameter, so this standalone leaf still redirects.
    "envmon optimize-callouts":
        "Folded into BuildCallouts 'Use hull collision (numpy)' (ADR-0070).",
    # ADR-0006 pattern: the .pyt BuildCADExportPackage tool (ADR-0088) is the
    # primary UI; the CLI always redirects, same as the tools 2-7 group above.
    "envmon build-cad-package":
        "Runs in ArcGIS Pro only; use the .pyt toolbox (ADR-0088).",
    # ADR-0006 pattern: three more class-1 redirect-only bodies that were
    # shipped without an UNREACHABLE entry, so the GUI offered a button that
    # always HALTs (each _guard()s then unconditionally raises "use the .pyt").
    # Verified against CLI command bodies: run-gw-model-pipeline (Spatial/Geostat,
    # Phase-5 draft), condition-dem, compare-drone-surfaces (Spatial Analyst
    # raster algebra). build-conc-surface is deliberately NOT here -- its
    # --dry-run path runs headless, same reachable-via-a-headless-leg rationale
    # as export-civil3d above.
    "envmon run-gw-model-pipeline":
        "Runs in ArcGIS Pro only; use the RunGWModelPipeline .pyt tool.",
    "envmon condition-dem":
        "Runs in ArcGIS Pro only; use the ConditionDEM .pyt tool.",
    "envmon compare-drone-surfaces":
        "Runs in ArcGIS Pro only; use the CompareDroneSurfaces .pyt tool.",
}
