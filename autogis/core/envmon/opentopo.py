"""opentopo.py — OpenTopography DEM downloader (DEM rasters only, v1).

Turns an AOI plus a dataset code into a GeoTIFF on disk via OpenTopography's
two single-GET raster endpoints (/API/globaldem, /API/usgsdem). One dataset
registry auto-routes each code to the right endpoint/param; every AOI form is
reduced to a WGS84 (W, S, E, N) bbox before the request.

Requires an OpenTopography API key: $OPENTOPOGRAPHY_API_KEY or an explicit
argument (the user has a paid subscription; the key is never stored by this
module). Design: docs/superpowers/specs/2026-07-09-opentopography-dem-download-design.md.

Out of scope (phase 2, deliberate): point cloud (LAZ) / otCatalog tile-index
acquisition, /v1/elevation lookups, batch/tiled downloads, caching, retry.

arcpy usage: NONE. This module is arcpy-free and stdlib-only.

Dependency note: `pyproj` is imported lazily inside the shapefile-reprojection
helper, never at module level, so this module stays importable with the
`opentopo` extra absent — it is needed only for a non-WGS84 shapefile AOI
(`pip install autogis[opentopo]`).
"""
from __future__ import annotations

import json
import math
import os
import struct
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Mapping, Optional

from ..common.qa import QACollector, SEV_ERROR, SEV_INFO, SEV_WARNING

BASE_URL = "https://portal.opentopography.org/API"

# Refuse-nothing heuristic: warn (never block) when the estimated raster
# exceeds ~250M pixels (~1 GB of float32) — big enough that the request is
# probably a mis-drawn AOI or will trip the API's own per-dataset area limit.
# ponytail: single global threshold, not per-dataset caps — the API 400 is
# the authoritative limit and stays the backstop.
PIXEL_WARN_THRESHOLD = 250_000_000

_FORMAT_EXT = {"GTiff": ".tif", "AAIGrid": ".asc", "HFA": ".img"}

# Progress callback: (bytes_written_so_far, total_bytes_or_None) -> None
ProgressFn = Callable[[int, Optional[int]], None]
# http_get seam: url -> (status_code, headers, byte-chunk iterator)
HttpGetFn = Callable[[str], "tuple[int, Mapping[str, str], Iterator[bytes]]"]


@dataclass(frozen=True)
class DemDataset:
    code: str          # e.g. "USGS10m", "COP30"
    endpoint: str      # "usgsdem" | "globaldem"
    param: str         # "datasetName" | "demtype"
    resolution: str    # human label, e.g. "~10 m (1/3 arc-sec)"
    res_m: float       # nominal resolution in meters (pixel estimator)
    coverage: str      # "United States" | "Global" | ...


# Codes + endpoint/param mapping from the live OpenTopography OpenAPI spec
# (/apidocs/openapi.json, retrieved 2026-07-09). /usgsdem takes datasetName;
# /globaldem takes demtype. This registry is the auto-routing source of truth
# and the backing data for --list-datasets.
_DATASETS = [
    DemDataset("USGS1m",  "usgsdem", "datasetName", "~1 m (3DEP lidar)", 1.0,
               "United States (partial 3DEP coverage)"),
    DemDataset("USGS10m", "usgsdem", "datasetName", "~10 m (1/3 arc-sec)", 10.0,
               "United States"),
    DemDataset("USGS30m", "usgsdem", "datasetName", "~30 m (1 arc-sec)", 30.0,
               "United States"),
    DemDataset("SRTMGL1", "globaldem", "demtype", "~30 m (1 arc-sec)", 30.0,
               "Global (60N-56S)"),
    DemDataset("SRTMGL3", "globaldem", "demtype", "~90 m (3 arc-sec)", 90.0,
               "Global (60N-56S)"),
    DemDataset("AW3D30", "globaldem", "demtype", "~30 m (ALOS World 3D)", 30.0,
               "Global"),
    DemDataset("NASADEM", "globaldem", "demtype", "~30 m (SRTM reprocess)", 30.0,
               "Global (60N-56S)"),
    DemDataset("COP30", "globaldem", "demtype", "~30 m (Copernicus GLO-30)", 30.0,
               "Global"),
    DemDataset("COP90", "globaldem", "demtype", "~90 m (Copernicus GLO-90)", 90.0,
               "Global"),
    DemDataset("EU_DTM", "globaldem", "demtype", "~30 m (DTM)", 30.0, "Europe"),
    DemDataset("GEDTM30", "globaldem", "demtype", "~30 m (global DTM)", 30.0,
               "Global"),
    DemDataset("SRTM15Plus", "globaldem", "demtype",
               "~450 m (15 arc-sec, topobathy)", 450.0, "Global"),
    DemDataset("GEBCOIceTopo", "globaldem", "demtype",
               "~450 m (topobathy, ice surface)", 450.0, "Global"),
    DemDataset("GEBCOSubIceTopo", "globaldem", "demtype",
               "~450 m (topobathy, sub-ice)", 450.0, "Global"),
    DemDataset("CA_MRDEM_DSM", "globaldem", "demtype", "~30 m (DSM)", 30.0,
               "Canada"),
    DemDataset("CA_MRDEM_DTM", "globaldem", "demtype", "~30 m (DTM)", 30.0,
               "Canada"),
    DemDataset("ANADEM", "globaldem", "demtype", "~30 m (DTM)", 30.0,
               "South America"),
]

DEM_DATASETS: dict[str, DemDataset] = {ds.code: ds for ds in _DATASETS}
_BY_CASEFOLD: dict[str, DemDataset] = {ds.code.casefold(): ds for ds in _DATASETS}
DEFAULT_DATASET = "USGS10m"

# OpenTopography's terms require citing the dataset used. The dataset-specific
# citation/DOI lives on each dataset's OpenTopography page; the sidecar points
# there and names the dataset so the analyst can cite precisely.
CITATION = (
    "DEM downloaded via OpenTopography (https://opentopography.org). "
    "OpenTopography's terms of use require citing the source dataset; see "
    "https://portal.opentopography.org/datasets for this dataset's "
    "citation/DOI."
)


@dataclass
class DownloadResult:
    out_path: Path
    dataset: str
    bbox: tuple[float, float, float, float]  # (W, S, E, N) WGS84
    bytes_written: int
    qa: QACollector


def list_datasets() -> list[DemDataset]:
    """Registry entries in declaration order (US datasets first)."""
    return list(_DATASETS)


def get_dataset(code: str) -> DemDataset:
    """Case-insensitive registry lookup; unknown codes get a difflib
    "did you mean" suggestion plus the full valid list."""
    key = (code or "").strip()
    hit = _BY_CASEFOLD.get(key.casefold())
    if hit is not None:
        return hit
    import difflib
    close = difflib.get_close_matches(key.casefold(), list(_BY_CASEFOLD),
                                      n=1, cutoff=0.6)
    hint = (f"; did you mean {_BY_CASEFOLD[close[0]].code!r}?" if close else "")
    raise ValueError(
        f"unknown dataset {code!r}{hint} "
        f"(valid: {', '.join(sorted(DEM_DATASETS))})")


def resolve_api_key(explicit: Optional[str] = None) -> str:
    """Explicit arg, else $OPENTOPOGRAPHY_API_KEY, else ValueError."""
    key = (explicit or "").strip() or \
        os.environ.get("OPENTOPOGRAPHY_API_KEY", "").strip()
    if not key:
        raise ValueError(
            "no OpenTopography API key: set $OPENTOPOGRAPHY_API_KEY "
            "or pass --api-key")
    return key


def build_url(dataset: DemDataset,
              bbox: tuple[float, float, float, float],
              api_key: str,
              output_format: str = "GTiff") -> str:
    """Assemble the endpoint URL. Pass api_key="REDACTED" for loggable URLs."""
    from urllib.parse import urlencode
    west, south, east, north = bbox
    params = {
        dataset.param: dataset.code,
        "south": south, "north": north, "west": west, "east": east,
        "outputFormat": output_format,
        "API_Key": api_key,
    }
    return f"{BASE_URL}/{dataset.endpoint}?{urlencode(params)}"


def derive_out_name(dataset: DemDataset,
                    bbox: tuple[float, float, float, float],
                    output_format: str = "GTiff") -> str:
    west, south, east, north = bbox
    ext = _FORMAT_EXT[output_format]
    return (f"{dataset.code}_W{west:.4f}_S{south:.4f}"
            f"_E{east:.4f}_N{north:.4f}{ext}")


def estimate_area_km2(bbox: tuple[float, float, float, float]) -> float:
    """Spherical-degree approximation — feeds --dry-run and the pre-flight
    warn only; never used as a hard gate."""
    west, south, east, north = bbox
    mid_lat = math.radians((south + north) / 2.0)
    width_km = abs(east - west) * 111.32 * math.cos(mid_lat)
    height_km = abs(north - south) * 110.57
    return width_km * height_km


def estimate_pixels(dataset: DemDataset,
                    bbox: tuple[float, float, float, float]) -> int:
    area_m2 = estimate_area_km2(bbox) * 1_000_000.0
    return int(area_m2 / (dataset.res_m ** 2))


# ---------------------------------------------------------------- AOI -> bbox
def _validate_wgs84_bbox(bbox: tuple[float, float, float, float],
                         source: str) -> tuple[float, float, float, float]:
    west, south, east, north = bbox
    if not (-180.0 <= west < east <= 180.0 and -90.0 <= south < north <= 90.0):
        raise ValueError(
            f"{source}: (W={west}, S={south}, E={east}, N={north}) is not a "
            f"valid WGS84 bbox — expected W < E in [-180, 180] and S < N in "
            f"[-90, 90] decimal degrees; check coordinate order and CRS "
            f"(an empty/degenerate AOI also fails this check)")
    return (float(west), float(south), float(east), float(north))


def _geojson_bounds(obj) -> tuple[float, float, float, float]:
    """Bounds of any GeoJSON object (GeoJSON is WGS84/CRS84 by spec)."""
    lons: list[float] = []
    lats: list[float] = []

    def collect(coords) -> None:
        if isinstance(coords, (list, tuple)):
            if (len(coords) >= 2
                    and isinstance(coords[0], (int, float))
                    and isinstance(coords[1], (int, float))):
                lons.append(float(coords[0]))
                lats.append(float(coords[1]))
            else:
                for item in coords:
                    collect(item)

    def walk(node) -> None:
        if not isinstance(node, dict):
            return
        if node.get("coordinates") is not None:
            collect(node["coordinates"])
        if isinstance(node.get("geometry"), dict):
            walk(node["geometry"])
        for key in ("features", "geometries"):
            for child in node.get(key) or []:
                walk(child)

    walk(obj)
    if not lons:
        raise ValueError("AOI GeoJSON contains no coordinates (empty AOI)")
    return (min(lons), min(lats), max(lons), max(lats))


def _read_shp_header_bbox(path: Path) -> tuple[float, float, float, float]:
    """Native-CRS bbox straight from the 100-byte .shp header (ESRI spec:
    file code 9994 big-endian at byte 0; xmin/ymin/xmax/ymax little-endian
    doubles at byte 36). No fiona/geopandas needed."""
    with path.open("rb") as fh:          # only the 100-byte header, not the whole .shp
        header = fh.read(100)
    if len(header) < 68 or struct.unpack(">i", header[:4])[0] != 9994:
        raise ValueError(f"{path} is not a shapefile (bad .shp header)")
    xmin, ymin, xmax, ymax = struct.unpack("<4d", header[36:68])
    return (xmin, ymin, xmax, ymax)


def _prj_is_wgs84(prj_text: str) -> bool:
    head = prj_text.strip().upper()
    return (head.startswith(("GEOGCS", "GEOGCRS"))
            and ("WGS_1984" in head or "WGS 84" in head or "WGS84" in head))


def _reproject_bbox_to_wgs84(
        native_bbox: tuple[float, float, float, float],
        prj_text: str,
        source: str) -> tuple[float, float, float, float]:
    try:
        from pyproj import CRS, Transformer
    except ImportError:
        raise RuntimeError(
            f"{source}: AOI shapefile is not WGS84 and reprojection needs "
            f"pyproj — install it with `pip install autogis[opentopo]`, or "
            f"pass --bbox W S E N in WGS84 instead") from None
    crs = CRS.from_wkt(prj_text)
    if crs.to_epsg() == 4326:
        return native_bbox
    transformer = Transformer.from_crs(crs, CRS.from_epsg(4326),
                                       always_xy=True)
    xmin, ymin, xmax, ymax = native_bbox
    xs = (xmin, (xmin + xmax) / 2.0, xmax)
    ys = (ymin, (ymin + ymax) / 2.0, ymax)
    # ponytail: 9-point (corners + edge midpoints) envelope, not true edge
    # densification — fine at AOI scale; densify if a polar/oblique CRS shows up.
    points = [transformer.transform(x, y) for x in xs for y in ys]
    lons = [p[0] for p in points]
    lats = [p[1] for p in points]
    return (min(lons), min(lats), max(lons), max(lats))


def resolve_bbox(
    bbox: Optional[tuple[float, float, float, float]] = None,
    aoi_path: "str | Path | None" = None,
) -> tuple[float, float, float, float]:
    """Return a validated WGS84 (W, S, E, N) bbox from an explicit bbox or an
    AOI file (GeoJSON = WGS84 by spec; shapefile = .shp-header bbox,
    reprojected from .prj via pyproj only when the native CRS is not WGS84;
    a missing .prj is assumed WGS84)."""
    if bbox is not None and aoi_path is not None:
        raise ValueError("pass an explicit bbox or an AOI file, not both")
    if bbox is not None:
        return _validate_wgs84_bbox(tuple(bbox), "--bbox")
    if aoi_path is None:
        raise ValueError("an AOI is required: pass a bbox or an AOI file path")

    path = Path(aoi_path)
    suffix = path.suffix.lower()
    if suffix in (".geojson", ".json"):
        obj = json.loads(path.read_text(encoding="utf-8"))
        return _validate_wgs84_bbox(_geojson_bounds(obj), str(path))
    if suffix == ".shp":
        native = _read_shp_header_bbox(path)
        prj = path.with_suffix(".prj")
        if prj.exists():
            prj_text = prj.read_text(encoding="utf-8")
            if not _prj_is_wgs84(prj_text):
                native = _reproject_bbox_to_wgs84(native, prj_text, str(path))
        return _validate_wgs84_bbox(native, str(path))
    raise ValueError(
        f"unsupported AOI file {path.name!r}: expected a shapefile or GeoJSON "
        f"(.shp, .geojson, or .json)")


# ---------------------------------------------------------------- download
def _default_http_get(url: str):
    """The real fetch behind the injectable seam.

    Returns (status_code, headers, chunk_iterator). urllib raises HTTPError
    for 4xx/5xx; normalize that to the same tuple shape so download_dem has
    one code path. OpenTopography DEM jobs can take a while server-side —
    generous timeout."""
    import urllib.error
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "autogis"})
    try:
        response = urllib.request.urlopen(request, timeout=600)
    except urllib.error.HTTPError as err:
        body = err.read() or b""
        return err.code, dict(err.headers or {}), iter([body])

    def chunks(resp=response):
        with resp:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    return
                yield chunk

    return response.status, dict(response.headers), chunks()


def _map_http_error(qa: QACollector, status: int, dataset: DemDataset,
                    chunks: Iterator[bytes]) -> None:
    if status == 401:
        qa.add(SEV_ERROR, "unauthorized",
               "OpenTopography rejected the API key (401) — check "
               "$OPENTOPOGRAPHY_API_KEY / --api-key")
    elif status == 204:
        for _ in chunks:
            pass    # drain to close the underlying response (real path only)
        qa.add(SEV_ERROR, "no_data",
               f"no data for this AOI in dataset {dataset.code!r} (204) — "
               f"try a global dataset or check the bbox")
    elif status == 400:
        detail = b"".join(chunks)[:500].decode("utf-8", "replace").strip()
        qa.add(SEV_ERROR, "bad_request",
               f"OpenTopography rejected the request (400): "
               f"{detail or 'no detail'} — commonly the bbox exceeds the "
               f"dataset's area limit; shrink the AOI or use a coarser dataset")
    else:
        qa.add(SEV_ERROR, "server_error",
               f"OpenTopography returned HTTP {status} — server-side "
               f"failure, retry later")


def raster_path(out_path, output_format, ds, box) -> Path:
    """The actual destination, including the format suffix or automatic name."""
    expected_ext = _FORMAT_EXT[output_format]
    out = Path(out_path) if out_path else Path(derive_out_name(
        ds, box, output_format))
    if not out.suffix:
        out = out.with_suffix(expected_ext)
    elif out.suffix.lower() != expected_ext:
        raise ValueError(
            f"{output_format} output path must end in {expected_ext}; "
            f"got {out.name!r}")
    return out


def staging_path(out_path: Path) -> Path:
    return out_path.with_name(out_path.name + ".part")


def sidecar_path(out_path: Path) -> Path:
    return out_path.with_name(out_path.name + ".json")


def _write_sidecar(out_path: Path, dataset: DemDataset,
                   bbox: tuple[float, float, float, float],
                   redacted_url: str) -> Path:
    """Provenance + citation sidecar (<out>.json). Written only after the
    downloaded raster has been renamed into place."""
    west, south, east, north = bbox
    sidecar = sidecar_path(out_path)
    sidecar.write_text(json.dumps({
        "dataset": dataset.code,
        "endpoint": dataset.endpoint,
        "resolution": dataset.resolution,
        "bbox_wgs84": {"west": west, "south": south,
                       "east": east, "north": north},
        "downloaded_utc": datetime.now(timezone.utc).isoformat(),
        "source_url": redacted_url,
        "citation": CITATION,
    }, indent=2), encoding="utf-8")
    return sidecar


def download_dem(
    dataset: str = DEFAULT_DATASET,
    *,
    bbox: Optional[tuple[float, float, float, float]] = None,
    aoi_path: "str | Path | None" = None,
    out_path: "str | Path | None" = None,
    api_key: Optional[str] = None,
    output_format: str = "GTiff",
    overwrite: bool = False,
    http_get: Optional[HttpGetFn] = None,
    on_progress: Optional[ProgressFn] = None,
) -> DownloadResult:
    """Resolve dataset/AOI/key, fetch the DEM, stream to a temp file, rename
    on success, write the provenance sidecar. HTTP failures become QA errors
    (bytes_written == 0); input problems raise before any request is made."""
    qa = QACollector()
    ds = get_dataset(dataset)
    box = resolve_bbox(bbox=bbox, aoi_path=aoi_path)
    key = resolve_api_key(api_key)
    out = raster_path(out_path, output_format, ds, box)
    if out.exists() and not overwrite:
        raise FileExistsError(
            f"{out} already exists; pass --overwrite to replace it")

    estimated_px = estimate_pixels(ds, box)
    if estimated_px > PIXEL_WARN_THRESHOLD:
        qa.add(SEV_WARNING, "large_aoi",
               f"AOI is ~{estimate_area_km2(box):,.0f} km2 "
               f"(~{estimated_px:,} px at {ds.res_m:g} m) — this may exceed "
               f"the dataset's area limit; proceeding (the API will reject "
               f"with 400 if so)")

    url = build_url(ds, box, key, output_format)
    fetch = http_get or _default_http_get
    status, headers, chunks = fetch(url)
    if status != 200:
        _map_http_error(qa, status, ds, chunks)
        return DownloadResult(out_path=out, dataset=ds.code, bbox=box,
                              bytes_written=0, qa=qa)

    total = int(headers.get("Content-Length") or 0) or None
    out.parent.mkdir(parents=True, exist_ok=True)
    part = staging_path(out)
    written = 0
    try:
        with part.open("wb") as fh:
            for chunk in chunks:
                fh.write(chunk)
                written += len(chunk)
                if on_progress is not None:
                    on_progress(written, total)
    except BaseException:
        part.unlink(missing_ok=True)   # never leave a truncated raster
        raise

    if total is not None and written != total:
        part.unlink(missing_ok=True)
        qa.add(SEV_ERROR, "truncated",
               f"download stopped at {written:,}/{total:,} bytes for {out} "
               f"— server closed the connection early; retry the download")
        return DownloadResult(out_path=out, dataset=ds.code, bbox=box,
                              bytes_written=0, qa=qa)

    try:
        os.replace(part, out)
    except OSError as err:
        part.unlink(missing_ok=True)
        qa.add(SEV_ERROR, "write_failed",
               f"could not finalize {out} ({err}) — is the file open in "
               f"ArcGIS Pro or another program? close it and retry")
        return DownloadResult(out_path=out, dataset=ds.code, bbox=box,
                              bytes_written=0, qa=qa)
    sidecar = _write_sidecar(out, ds, box,
                             build_url(ds, box, "REDACTED", output_format))
    qa.add(SEV_INFO, "download_dem",
           f"wrote {out} ({written:,} bytes, dataset {ds.code}); "
           f"provenance sidecar {sidecar.name}")
    return DownloadResult(out_path=out, dataset=ds.code, bbox=box,
                          bytes_written=written, qa=qa)
