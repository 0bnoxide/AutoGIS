"""Export analytical results to GeoJSON FeatureCollection.

Post-roadmap extra tool — not a numbered roadmap tool. Roadmap 10.3 is the
unrelated "Schema Migration Tool" (UpgradeEnvMonitoringGDBSchema,
`envmon upgrade-schema`) — see issue #458.


No arcpy dependency. Pure stdlib: csv, collections. (The FeatureCollection is a
plain dict; JSON serialization happens at the CLI/caller boundary.)
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..common.qa import QACollector, SEV_INFO, SEV_WARNING
from ..common.tabular import InputError, parse_finite_float, read_rows
from .gdb_schema import AnalyticalResultRecord
from .canonical_read import canonical_records


class DuplicateLocationError(InputError):
    """A location_id appears twice in a coords CSV with different x/y."""


def read_xy_rows(path: Path, *, qa: Optional[QACollector] = None):
    """Rows of a ``location_id,x,y`` CSV with ``(location_id, x, y)`` parsed:
    a blank location_id or a blank, non-numeric, nan or inf x/y is an
    InputError naming the file and column (#686, #688)."""
    out = []
    for row in read_rows(path, required=("location_id", "x", "y"), qa=qa):
        loc = row["location_id"].strip()
        if not loc:
            raise InputError("blank location_id", path=path, column="location_id")
        xy = []
        for c in ("x", "y"):
            try:
                xy.append(parse_finite_float(row[c]))
            except InputError as exc:   # read_rows gives no line; name the row by its id
                raise InputError(f"location_id {loc!r}: {exc.reason}",
                                 path=path, column=c) from None
        xy = tuple(xy)
        out.append((row, loc, xy))
    return out


def load_well_coords(
    path: Path, *, qa: Optional[QACollector] = None,
) -> Dict[str, Tuple[float, float]]:
    """Load location_id -> (x, y) from a CSV with columns: location_id, x, y.

    A repeated location_id with the same x/y is kept once and, when ``qa`` is
    given, recorded as a WARNING. With different x/y it raises
    DuplicateLocationError: row order must not pick the coordinates (#686).
    """
    coords: Dict[str, Tuple[float, float]] = {}
    for _row, loc, xy in read_xy_rows(path, qa=qa):
        if loc in coords:
            if coords[loc] != xy:
                raise DuplicateLocationError(
                    f"location_id {loc!r} appears more than once with "
                    f"different coordinates {coords[loc]} and {xy}",
                    path=path, column="location_id")
            if qa is not None:
                qa.add(SEV_WARNING, "duplicate_location_id",
                       f"location_id {loc!r} appears more than once with "
                       "the same coordinates; kept once.",
                       location_id=loc)
        coords[loc] = xy
    return coords


def build_geojson(
    results: List[AnalyticalResultRecord],
    coords: Dict[str, Tuple[float, float]],
    *,
    qa: QACollector,
) -> dict:
    """Build a GeoJSON FeatureCollection from analytical results.

    One Feature per location. Properties include latest value, exceedance flag,
    and sample date for each analyte found at that location.

    Args:
        results: List of AnalyticalResultRecord (arcpy-free dataclass).
        coords: Mapping of location_id -> (x, y) in the CRS of your choice.
        qa: QACollector for warnings (e.g. missing coords).

    Returns:
        GeoJSON FeatureCollection dict (serialise with json.dumps).
    """
    results = canonical_records(results, qa)

    # Group by location
    by_loc: Dict[str, List[AnalyticalResultRecord]] = defaultdict(list)
    for r in results:
        if r.IsNotAnalyzed:
            continue
        by_loc[r.LocationID].append(r)

    features = []
    missing_coords: set = set()

    for loc_id, recs in sorted(by_loc.items()):
        if loc_id not in coords:
            missing_coords.add(loc_id)
            qa.add(
                SEV_WARNING, "missing_coords",
                f"Location {loc_id!r} has no coordinates; skipped.",
            )
            continue

        x, y = coords[loc_id]

        # Use the latest record per analyte (sort by SampleDate ascending; last wins)
        by_analyte: Dict[str, AnalyticalResultRecord] = {}
        for r in sorted(recs, key=lambda r: r.SampleDate or date.min):
            by_analyte[r.AnalyteCanonicalName] = r

        props: dict = {
            "location_id": loc_id,
            "site_id": recs[0].SiteID,
        }
        seen_keys: Dict[str, str] = {}
        for analyte, r in sorted(by_analyte.items()):
            safe_key = analyte.replace(" ", "_").replace(",", "").replace("/", "_")
            if safe_key in seen_keys:
                qa.add(
                    SEV_WARNING, "analyte_key_collision",
                    f"Location {loc_id!r}: analytes {seen_keys[safe_key]!r} and "
                    f"{analyte!r} map to the same property key {safe_key!r}; "
                    f"the latter overwrites the former.",
                )
            seen_keys[safe_key] = analyte
            props[f"{safe_key}_value"] = r.DisplayText or ""
            props[f"{safe_key}_exceeds"] = (
                bool(r.ExceedsScreeningLevel)
                if r.ExceedsScreeningLevel is not None
                else None
            )
            props[f"{safe_key}_date"] = (
                r.SampleDate.isoformat() if r.SampleDate else ""
            )

        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [x, y]},
            "properties": props,
        })

    qa.add(
        SEV_INFO, "export_geojson_complete",
        f"build_geojson: {len(features)} features from {len(by_loc)} locations; "
        f"{len(missing_coords)} location(s) skipped (no coords)",
    )
    return {"type": "FeatureCollection", "features": features}
