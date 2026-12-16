"""Command picker grouping (slice G5, ADR-0148): toolkit-free, so it is
tested without Qt.

The picker lists commands under their domain from the tool table
(``capabilities.TOOL_REGISTRY``), with the tool's name and description as the
tooltip. Commands with no table row (the root ``harvest`` and ``handoff``)
go under "Other". Type-to-search is unchanged: the window's completer still
matches any part of a command label.
"""
from __future__ import annotations

from typing import Iterable

from autogis.runtime.capabilities import TOOL_REGISTRY

__all__ = ["DOMAIN_TITLES", "command_groups"]

# Picker order roughly follows the work: data in, checks, analysis, maps,
# reports, field work, ArcGIS Online, then setup and housekeeping.
DOMAIN_TITLES: dict[str, str] = {
    "intake": "Intake",
    "qa": "QA",
    "analysis": "Analysis",
    "cartography": "Cartography",
    "reporting": "Reporting",
    "field": "Field",
    "agol": "ArcGIS Online",
    "admin": "Admin",
}
_OTHER = "Other"


def _row_key(label: str) -> str:
    """The tool-table command for a picker label: "agol x" stays "agol x",
    "envmon x [sub]" becomes "x", anything else has no row."""
    parts = label.split()
    if parts[0] == "agol":
        return " ".join(parts[:2])
    if parts[0] == "envmon" and len(parts) > 1:
        return parts[1]
    return ""


def command_groups(labels: Iterable[str]) -> list[tuple[str, list[tuple[str, str]]]]:
    """[(group title, [(label, tooltip), ...]), ...] in picker order.

    Empty groups are left out; labels are sorted within a group.
    """
    rows = {t.command: t for t in TOOL_REGISTRY}
    groups: dict[str, list[tuple[str, str]]] = {}
    for label in sorted(labels):
        row = rows.get(_row_key(label))
        title = DOMAIN_TITLES.get(row.domain, _OTHER) if row else _OTHER
        tip = (f"{row.name}: {row.description}" if row and row.name
               else (row.description if row else ""))
        groups.setdefault(title, []).append((label, tip))
    order = [*DOMAIN_TITLES.values(), _OTHER]
    return [(t, groups[t]) for t in order if t in groups]
