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
derived from the tool table (``capabilities.PYT_ONLY`` and ``PYT_TOOLS``,
ADR-0147), so the guard and the GUI name the same .pyt tool, and it stays out
of ``introspect.py`` so introspection stays pure.
``introspect_cli(unreachable=UNREACHABLE)`` stamps the reason onto the matching
``CommandForm``s; the window greys them. ``test_gui_reachability`` checks
``PYT_ONLY`` against the CLI bodies in both directions.

export-civil3d and build-conc-surface are deliberately NOT here: each has a
headless leg (PNEZD-CSV/--landxml, ADR-0088; --dry-run), so they stay
reachable end-to-end.
"""
from __future__ import annotations

from autogis.runtime.capabilities import PYT_ONLY, PYT_TOOLS

__all__ = ["UNREACHABLE"]

UNREACHABLE: dict[str, str] = {
    f"envmon {name}":
        f"Runs in ArcGIS Pro only; use the {PYT_TOOLS[name]} .pyt tool."
    for name in sorted(PYT_ONLY)
}
