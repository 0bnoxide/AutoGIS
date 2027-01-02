"""Commands whose tool-registry domain is ``intake``
(``autogis envmon list-tools --domain intake``); see ADR-0143.
"""

import json
from pathlib import Path

import click

from autogis.adapters.param_types import IsoDate, SuggestedChoice, XorOption
from autogis.core.common.config_validation import KNOWN_MATRICES
from autogis.core.common.units import UNIT_REGISTRY
from autogis.core.envmon.opentopo import DEFAULT_DATASET, DEM_DATASETS
from autogis.runtime.capabilities import TOOL_REGISTRY
from autogis.adapters.cli._shared import (
    _batch_files,
    _check_expanded_report,
    _guard,
    _read_csv_rows,
    _read_yaml,
    _reject_output_alias,
    _reject_report_path_in_artifact,
    _same_file,
    _render_qa,
    envmon,
    qa_report_options,
)


def _reject_msl_report_collision(report, out_path, aoi, cache_dir):
    """Keep the optional QA report separate from DEM artifacts and inputs."""
    if not report:
        return
    target = Path(report).resolve(strict=False)
    out = Path(out_path).absolute()
    protected = [out, Path(str(out) + ".json")]
    if aoi:
        source = Path(aoi).absolute()
        protected.append(source)
        if source.suffix.lower() == ".shp":
            from glob import escape
            protected.extend(source.parent.glob(escape(source.stem) + ".*"))
    for path in protected:
        if (str(target).casefold() == str(path.resolve(strict=False)).casefold()
                or (target.exists() and path.exists() and target.samefile(path))):
            raise click.ClickException(
                "--report must not overwrite the DEM, provenance or AOI input")
    cache = Path(cache_dir) if cache_dir else Path(out_path).absolute().parent / ".msl-cache"
    _reject_report_path_in_artifact(report, cache)


# --------------------------------------------------------------------------
# Headless tools (1/9/10) — pure core, openpyxl only, no arcpy.
# --------------------------------------------------------------------------
@envmon.command("inspect")
@click.argument("workbook", type=click.Path(exists=True))
@click.option("--scan-rows", type=click.IntRange(min=0), default=40)
def inspect_cmd(workbook, scan_rows):
    """Tool 1: inspect an Excel workbook's structure (headless)."""
    from autogis.core.envmon.excel_workbook_inspector import (
        inspect_workbook_structure,
    )

    report = inspect_workbook_structure(Path(workbook), scan_rows=scan_rows)
    click.echo(f"Inspected {report.workbook}: "
               f"{len(report.sheets)} sheet(s).")


@envmon.command("import-gdb")
@click.argument("site_config", type=click.Path(exists=True))
@click.argument("workbook", type=click.Path(exists=True))
def import_gdb_cmd(site_config, workbook):
    """Tool 2: import a workbook into the file geodatabase (ArcGIS Pro)."""
    _guard("import-gdb")
    from autogis.core.envmon import import_to_gdb  # noqa: F401  (arcpy path)
    raise click.ClickException(
        "import-gdb runs inside ArcGIS Pro only. Use the ImportToGdb "
        "tool in the .pyt toolbox."
    )


@envmon.command("import-edd")
@click.option("--edd", "edd_path", required=True, type=click.Path(exists=True),
              help="Path to EDD CSV or XLSX file.")
@click.option("--profile-path", required=True, type=click.Path(exists=True),
              help="Path to lab profile YAML.")
@click.option("--site", "site_id", required=True,
              help="Site ID (e.g. H281).")
@click.option("--gdb", "gdb_path", required=True, type=click.Path(),
              help="Path to target file GDB.")
@click.option("--analytes", default=None, type=click.Path(exists=True),
              help="Analyte dictionary YAML (optional).")
@click.option("--screening", default=None, type=click.Path(exists=True),
              help="Screening levels YAML (optional).")
@click.option("--event-date", default=None, type=IsoDate(),
              help="Override event date ISO8601 (YYYY-MM-DD).")
@click.option("--event", "event_id", default="",
              help="Event ID label (e.g. 2026-Q2) stamped on the run-history "
                   "record for event-status scoping. Matched verbatim against "
                   "`event-status --event-id` (case/format-sensitive).")
@qa_report_options
def import_edd_cmd(edd_path, profile_path, site_id, gdb_path,
                   analytes, screening, event_date, event_id, report, fail_on):
    """Tool 2.3: import a lab EDD CSV/XLSX into the envmon GDB (needs ArcGIS Pro)."""
    _guard("import-edd")
    from autogis.core.envmon.edd_profile import LabEDDProfile
    from autogis.core.envmon.edd_importer import run_edd_import
    from autogis.core.common.config import (
        ConfigError, load_analyte_dictionary, load_screening_levels)
    from autogis.core.common.qa import QACollector

    profile = LabEDDProfile.load(Path(profile_path))
    try:  # unwrap `analytes:` / `screening_levels:` (#638)
        analyte_dictionary = load_analyte_dictionary(Path(analytes)) if analytes else {}
        screening_levels = load_screening_levels(Path(screening)) if screening else {}
    except ConfigError as exc:
        raise click.ClickException(str(exc))

    override = None
    if event_date:
        from datetime import date as _date
        try:
            override = _date.fromisoformat(event_date)
        except ValueError:
            raise click.BadParameter(
                f"Invalid date '{event_date}'; use YYYY-MM-DD",
                param_hint="--event-date")

    qa = QACollector()
    batch_id = run_edd_import(
        edd_path=Path(edd_path),
        profile=profile,
        gdb_path=Path(gdb_path),
        site_id=site_id,
        analyte_dictionary=analyte_dictionary,
        screening_levels=screening_levels,
        event_date_override=override,
        qa=qa,
    )
    click.echo(f"Import complete. Batch ID: {batch_id}")
    _render_qa(qa, report, fail_on)


@envmon.command("register-source-doc")
@click.option("--file", "file_path", required=True, type=click.Path(exists=True),
              help="Path to the source file to register.")
@click.option("--site", "site_id", required=True, help="Site ID (e.g. H281).")
@click.option("--event", "event_id", required=True, help="Event ID (e.g. 2026-Q2).")
@click.option("--tool", "tool_name", required=True,
              type=SuggestedChoice(sorted(t.command for t in TOOL_REGISTRY)),
              help="Tool that ingested the file.")
@click.option("--registry", "registry_path", default="source_docs.csv",
              show_default=True, type=click.Path(),
              help="Path to the source-document registry CSV.")
@click.option("--notes", default="", help="Optional free-text notes.")
@click.option("--skip-if-registered", is_flag=True, default=False,
              help="Exit cleanly without writing if the file hash is already registered.")
def register_source_doc_cmd(file_path, site_id, event_id, tool_name,
                            registry_path, notes, skip_if_registered):
    """Tool 2.5: register a source document in the append-only registry (headless)."""
    from datetime import datetime, timezone
    from autogis.core.envmon.source_registry import (
        SourceDocRecord, SourceRegistry, compute_sha256,
    )

    p = Path(file_path)
    sha = compute_sha256(p)
    reg = SourceRegistry(Path(registry_path))

    if skip_if_registered and reg.is_registered(str(p), sha):
        click.echo("Already registered, skipped.")
        return

    reg.register(SourceDocRecord(
        registered_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
        file_path=str(p),
        sha256=sha,
        file_size_bytes=p.stat().st_size,
        site_id=site_id,
        event_id=event_id,
        tool=tool_name,
        notes=notes,
    ))
    click.echo(f"Registered: {sha[:8]} {p.name}")


@envmon.command("validate-boring-logs")
@click.argument("input_dir", metavar="INPUT_DIR",
                type=click.Path(exists=True, file_okay=False))
@qa_report_options
def validate_boring_logs_cmd(input_dir, report, fail_on):
    """Tool 8.0b: validate a boring-log CSV package (headless).

    INPUT_DIR holds boring_locations.csv, lithology.csv and samples.csv.
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.import_boring_logs import (
        load_boring_package, validate_boring_package)
    qa = QACollector()
    _check_expanded_report(report)
    locs, ivals, samps = load_boring_package(Path(input_dir), qa)
    validate_boring_package(locs, ivals, samps, qa)
    _render_qa(qa, report, fail_on)


@envmon.command("create-boring-log-db")
@click.argument("db_path", metavar="DB", type=click.Path())
@click.option("--overwrite", is_flag=True,
              help="Replace the database if it already exists.")
@click.option("--validate", "validate_only", is_flag=True,
              help="Validate an existing database against the expected "
                   "schema instead of creating one.")
@qa_report_options
def create_boring_log_db_cmd(db_path, overwrite, validate_only, report, fail_on):
    """Tool 8.0a: create (or --validate) the normalized boring-log SQLite
    database (headless).

    One table per schema/boring.py dataclass — columns are derived from the
    dataclass fields.
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.create_boring_log_database import (
        create_boring_log_database, validate_boring_log_database)
    qa = QACollector()
    if validate_only:
        validate_boring_log_database(Path(db_path), qa)
    else:
        try:
            create_boring_log_database(Path(db_path), overwrite=overwrite, qa=qa)
            click.echo(f"Created boring-log database: {db_path}")
        except FileExistsError:
            pass  # QA already carries the error; _render_qa exits 1.
    _render_qa(qa, report, fail_on)


@envmon.command("import-boring-logs")
@click.argument("input_dir", metavar="INPUT_DIR",
                type=click.Path(exists=True, file_okay=False))
@click.option("--gdb", required=True, type=click.Path(),
              help="File geodatabase path (ArcGIS Pro required).")
@qa_report_options
def import_boring_logs_cmd(input_dir, gdb, report, fail_on):
    """Tool 8.0b: import a boring-log CSV package into the GDB (ArcGIS Pro)."""
    _guard("import-boring-logs")
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.import_boring_logs import (
        load_boring_package, validate_boring_package, import_boring_package)
    qa = QACollector()
    _check_expanded_report(report)
    locs, ivals, samps = load_boring_package(Path(input_dir), qa)
    validate_boring_package(locs, ivals, samps, qa)
    if not qa.has_blocking(allow_warnings=True, allow_errors=False):
        import_boring_package(gdb, locs, ivals, samps)
        click.echo(f"Imported {len(locs)} borings, {len(ivals)} intervals, "
                   f"{len(samps)} samples.")
    _render_qa(qa, report, fail_on)


def _require_ocr_extra() -> None:
    """Surface the missing `ocr` extra as a clean click error, not a
    mid-pipeline traceback. Checked via find_spec (no heavy import) so this
    guard doesn't itself require torch/transformers to be importable."""
    import importlib.util
    missing = [mod for mod in ("torch", "transformers", "PIL", "fitz")
               if importlib.util.find_spec(mod) is None]
    if missing:
        raise click.ClickException(
            f"Missing OCR dependencies: {', '.join(missing)}. "
            f"Install with: pip install autogis[ocr]")


@envmon.command("draft-lithology-from-scan")
@click.argument("scan_path", metavar="SCAN_PATH",
                type=click.Path(exists=True, dir_okay=False))
@click.option("--out-dir", "out_dir", required=True, type=click.Path(file_okay=False),
              help="Directory to write the draft lithology.csv into.")
@click.option("--handwritten", is_flag=True, default=False,
              help="Use the handwritten TrOCR model instead of the printed one.")
@qa_report_options
def draft_lithology_from_scan_cmd(scan_path, out_dir, handwritten, report, fail_on):
    """DRAFT: OCR a scanned/PDF boring log into a draft lithology.csv (headless).

    DRAFT TOOL: no real scanned sample has validated this pipeline. Output is
    an unreviewed draft, never authoritative — review every row against the
    original scan, then run 'autogis envmon validate-boring-logs OUT_DIR'
    before anything downstream uses it. Requires the ocr extra
    (pip install autogis[ocr]).
    """
    _require_ocr_extra()
    from autogis.core.envmon.draft_lithology_from_scan import (
        draft_lithology, write_draft_csv)
    result = draft_lithology(Path(scan_path), handwritten=handwritten)
    out_path = write_draft_csv(result.rows, Path(out_dir) / "lithology.csv")
    click.echo(f"DRAFT: wrote {out_path} ({len(result.rows)} row(s)). "
               f"Review against the scan before running validate-boring-logs.")
    _render_qa(result.qa, report, fail_on)


@envmon.command("download-msl-dem")
@click.option("--bbox", nargs=4, type=float, metavar="W S E N")
@click.option("--aoi", type=click.Path(exists=True, dir_okay=False), help="WGS84 GeoJSON or polygon shapefile; actual geometry is clipped.")
@click.option("--project", "projects", multiple=True, help="Exact inventory project name; repeat in overlap priority order.")
@click.option("--product", type=click.Choice(["HFDEM"]), default="HFDEM")
@click.option("--source", type=click.Choice(["quads", "projects"]), default="quads", show_default=True)
@click.option("--out", "out_path", required=True, type=click.Path(dir_okay=False))
@click.option("--cache-dir", type=click.Path(file_okay=False), help="Default: .msl-cache beside output; archives are retained.")
@click.option("--overwrite", is_flag=True)
@click.option("--dry-run", is_flag=True, help="Query inventory and archive sizes; do not download or write files.")
@click.option("--download-only", is_flag=True, help="Download validated archives, without claiming a clipped DEM.")
@click.option("--allow-large-download", is_flag=True, help="Authorize total downloads over threshold or with unknown sizes.")
@click.option("--large-download-gib", type=click.FloatRange(min=0, min_open=True), default=1.0, show_default=True)
@click.option("--output-crs", help="Horizontal CRS, e.g. EPSG:6514. Requires --resolution.")
@click.option("--resolution", type=click.FloatRange(min=0, min_open=True), help="Explicit output pixel size in output CRS units; otherwise native grid.")
@click.option("--z-units", type=click.Choice(["native", "m", "int-ft", "us-ft"]), default="native", show_default=True)
@qa_report_options
def download_msl_dem_cmd(bbox, aoi, projects, product, source, out_path, cache_dir,
                         overwrite, dry_run, download_only, allow_large_download,
                         large_download_gib, output_crs, resolution, z_units, report, fail_on):
    """Download MSL HFDEM archives and create one clipped GeoTIFF (no API key).

    Multiple inventory projects require explicit selection. Resolution is not
    elevation accuracy: provenance retains publisher claims and unknown values.
    Install autogis[msl] for headless processing, or use --download-only.
    """
    from autogis.core.envmon.msl_lidar import run_msl_download
    last=[-1]
    def progress(done,total):
        step=done//(10*1024**2)
        if step!=last[0]:
            last[0]=step
            click.echo(f"Downloaded {done:,} / {total if total is not None else 'unknown'} bytes")
    try:
        _reject_msl_report_collision(report, out_path, aoi, cache_dir)
        result=run_msl_download(bbox=bbox,aoi_path=aoi,projects=projects,product=product,
            source=source,out_path=out_path,cache_dir=cache_dir,overwrite=overwrite,
            dry_run=dry_run,download_only=download_only,allow_large_download=allow_large_download,
            threshold_bytes=large_download_gib*1024**3,output_crs=output_crs,
            resolution=resolution,z_units=z_units,on_progress=progress)
        # Recheck identities after processing before the report opens any file.
        _reject_msl_report_collision(report, out_path, aoi, cache_dir)
    except (ValueError,RuntimeError,OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    if dry_run:
        click.echo(json.dumps(result.plan.to_dict(),indent=2))
        click.echo("Dry run: no archives downloaded and no files written.")
        return
    if result.out_path:
        click.echo(f"Wrote {result.out_path} + {result.out_path}.json")
    else:
        click.echo(f"Downloaded {len(result.archives)} validated archives; no DEM produced.")
    _render_qa(result.qa,report,fail_on)


@envmon.command("download-dem")
@click.option("--dataset", default=DEFAULT_DATASET, show_default=True,
              metavar="CODE",
              type=click.Choice(tuple(DEM_DATASETS), case_sensitive=False),
              help="DEM dataset code (case-insensitive); see --list-datasets.")
@click.option("--bbox", nargs=4, type=float, default=None,
              metavar="W S E N",
              help="WGS84 bounding box (mutually exclusive with --aoi).")
@click.option("--aoi", default=None,
              type=click.Path(exists=True, dir_okay=False),
              help="AOI shapefile (.shp) or GeoJSON; non-WGS84 shapefiles "
                   "need the opentopo extra (pip install autogis[opentopo]).")
@click.option("--out", "out_path", default=None, type=click.Path(),
              help="Output raster path; auto-derived from dataset+bbox if omitted.")
@click.option("--overwrite", is_flag=True, default=False,
              help="Allow overwriting an existing --out (refused otherwise).")
@click.option("--format", "output_format", default="GTiff", show_default=True,
              type=click.Choice(["GTiff", "AAIGrid", "HFA"]),
              help="OpenTopography output format.")
@click.option("--api-key", default=None,
              help="Overrides $OPENTOPOGRAPHY_API_KEY for this run.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Resolve AOI/routing, print a redacted URL + area estimate, "
                   "and exit without downloading.")
@click.option("--list-datasets", "list_datasets_flag", is_flag=True,
              default=False, help="Print the dataset registry and exit.")
@qa_report_options
def download_dem_cmd(dataset, bbox, aoi, out_path, overwrite, output_format,
                     api_key, dry_run, list_datasets_flag, report, fail_on):
    """Download an OpenTopography DEM GeoTIFF for an AOI (headless).

    Auto-routes the dataset code to /API/globaldem or /API/usgsdem, resolves
    the AOI to a WGS84 bbox, streams the raster to disk, and writes a
    provenance/citation .json sidecar. Requires an OpenTopography API key
    ($OPENTOPOGRAPHY_API_KEY or --api-key) except for --dry-run and
    --list-datasets.
    """
    from autogis.core.envmon import opentopo

    if list_datasets_flag:
        for ds in opentopo.list_datasets():
            click.echo(f"{ds.code:<16} {ds.endpoint:<9} "
                       f"{ds.resolution:<32} {ds.coverage}")
        return
    if bbox and aoi:
        raise click.UsageError("--bbox and --aoi are mutually exclusive.")
    if not bbox and not aoi:
        raise click.UsageError(
            "an AOI is required: pass --bbox W S E N or --aoi PATH "
            "(or use --list-datasets).")

    try:
        if dry_run:
            ds = opentopo.get_dataset(dataset)
            box = opentopo.resolve_bbox(bbox=bbox or None, aoi_path=aoi)
            click.echo(f"dataset : {ds.code} -> /API/{ds.endpoint} "
                       f"({ds.param}) [{ds.resolution}, {ds.coverage}]")
            click.echo(f"bbox    : W={box[0]} S={box[1]} E={box[2]} N={box[3]} "
                       f"(WGS84)")
            click.echo(f"area    : ~{opentopo.estimate_area_km2(box):,.1f} km2 "
                       f"(~{opentopo.estimate_pixels(ds, box):,} px "
                       f"at {ds.res_m:g} m)")
            click.echo(f"url     : "
                       f"{opentopo.build_url(ds, box, 'REDACTED', output_format)}")
            click.echo("dry run: nothing downloaded.")
            return

        _check_expanded_report(report)
        last_step = [0]

        def on_progress(done, total):
            step = done // (10 * 2 ** 20)      # one line per 10 MiB
            if step != last_step[0]:
                last_step[0] = step
                suffix = (f" / {total / 2 ** 20:,.0f} MiB" if total
                          else " MiB")
                click.echo(f"  downloaded {done / 2 ** 20:,.0f}{suffix}")

        result = opentopo.download_dem(
            dataset, bbox=bbox or None, aoi_path=aoi, out_path=out_path,
            api_key=api_key, output_format=output_format,
            overwrite=overwrite, on_progress=on_progress)
    except (ValueError, RuntimeError, OSError) as err:  # OSError covers FileExistsError
        raise click.ClickException(str(err))

    if result.bytes_written:
        click.echo(f"Wrote {result.out_path} ({result.bytes_written:,} bytes) "
                   f"+ provenance sidecar {result.out_path.name}.json")
    _render_qa(result.qa, report, fail_on)


# ---------------------------------------------------------------------------
# Headless envmon batch (2026-06-28): max-result, merge, QC, compliance,
# regulatory tables, field completeness, GW flow direction, GeoPackage export,
# site narrative, report package. All arcpy-free.
# ---------------------------------------------------------------------------


@envmon.command("merge-event-results")
@click.option("--results", "result_paths", multiple=True, type=click.Path(exists=True),
              help="Result CSV file(s). Repeatable.")
@click.option("--results-dir", default=None,
              type=click.Path(exists=True, file_okay=False),
              help="Directory to scan for result CSVs.")
@click.option("--event-labels", default=None,
              help="Comma-separated event labels (parallel to --results).")
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--manifest", "manifest_path", default=None, type=click.Path(dir_okay=False))
@click.option("--no-dedup", is_flag=True, default=False)
@qa_report_options
def merge_event_results_cmd(result_paths, results_dir, event_labels,
                             out, manifest_path, no_dedup, report, fail_on):
    """Merge multiple event result CSVs into one long-format file (headless)."""
    from autogis.core.envmon.event_results_merger import merge_event_results

    paths = [Path(p) for p in result_paths]
    if results_dir:
        paths += sorted(Path(results_dir).glob("*.csv"))
    _reject_output_alias("--out", out, paths)
    if manifest_path:
        _reject_output_alias("--manifest", manifest_path, paths)
        if _same_file(manifest_path, out):
            raise click.ClickException("--manifest must not overwrite --out")
    labels = [l.strip() for l in event_labels.split(",")] if event_labels else None
    _check_expanded_report(report, paths)
    from autogis.core.envmon.event_results_merger import _DEFAULT_DEDUP_KEY
    result = merge_event_results(
        paths, Path(out),
        event_labels=labels,
        dedup_key=() if no_dedup else _DEFAULT_DEDUP_KEY,
        manifest_path=Path(manifest_path) if manifest_path else None,
    )
    click.echo(f"Sources: {len(result.source_files)}  Rows: {result.total_rows}  "
               f"Duplicates dropped: {result.duplicate_rows_dropped}  Output: {out}")
    _render_qa(result.qa, report, fail_on)


@envmon.command("export-lab-request")
@click.option("--plan", "plan_path", required=True, type=click.Path(exists=True))
@click.option("--analyte-groups", "groups_path", required=True, type=click.Path(exists=True))
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--project-code", default="")
@click.option("--turnaround", type=int, default=5, show_default=True)
@click.option("--site", "site_id", default="")
@click.option("--csv-also", "csv_path", default=None, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
def export_lab_request_cmd(plan_path, groups_path, out, project_code,
                            turnaround, site_id, csv_path, report):
    """Generate lab analytical request workbook from sampling event plan (headless)."""
    from autogis.core.envmon.lab_request_exporter import (
        build_lab_request_rows, write_lab_request_workbook, write_lab_request_csv)

    from autogis.core.common.qa import QACollector
    read_qa = QACollector()   # input_encoding warnings, merged into the result's QA
    plan = _read_csv_rows(plan_path, qa=read_qa)
    groups = _read_yaml(groups_path)
    rows = build_lab_request_rows(plan, groups, project_code=project_code,
                                   turnaround_days=turnaround)
    result = write_lab_request_workbook(rows, Path(out), site_id=site_id)
    result.qa.extend(read_qa.records)
    if csv_path:
        write_lab_request_csv(rows, Path(csv_path))
    click.echo(f"Samples: {result.sample_count}  Groups: {result.analyte_group_count}  "
               f"Output: {out}")
    _render_qa(result.qa, report, "warning")


@envmon.command("batch-import-workbooks")
@click.option("--manifest", default=None, type=click.Path(exists=True),
              cls=XorOption, xor_with="edd_dir",
              help="CSV with columns: workbook_path, profile_path, site_id. "
                   "Mutually exclusive with --edd-dir.")
@click.option("--edd-dir", default=None,
              type=click.Path(exists=True, file_okay=False),
              cls=XorOption, xor_with="manifest",
              help="Directory of EDD files to import with one shared "
                   "--profile/--site. Mutually exclusive with --manifest.")
@click.option("--profile", default=None, type=click.Path(exists=True),
              help="LabEDD profile YAML/JSON applied to every file "
                   "(--edd-dir mode only).")
@click.option("--site", default=None,
              help="Site ID applied to every file (--edd-dir mode only).")
@click.option("--pattern", default=None,
              help="Glob for --edd-dir (default *.csv, falling back to "
                   "*.xlsx if no CSV matches).")
@click.option("--output-dir", required=True, type=click.Path(file_okay=False),
              help="Directory to write sample_records.csv, result_records.csv, "
                   "and batch_manifest.csv.")
@click.option("--analytes", default=None, type=click.Path(exists=True),
              help="Analyte dictionary YAML (optional).")
@click.option("--screening", default=None, type=click.Path(exists=True),
              help="Screening levels YAML (optional).")
@click.option("--event-date", default=None, type=IsoDate(),
              help="Force event date for all workbooks (YYYY-MM-DD).")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def batch_import_workbooks_cmd(manifest, edd_dir, profile, site, pattern,
                               output_dir, analytes, screening,
                               event_date, report, fail_on):
    """Tool 2.2: batch-import EDD workbooks from a manifest CSV or a directory (headless)."""
    from datetime import date as _date
    from autogis.core.common.config import ConfigError, load_analyte_dictionary, load_screening_levels
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.batch_workbook_importer import (
        read_manifest_csv, manifest_rows_from_dir, run_batch_import,
        BatchManifestRow)

    if (manifest is None) == (edd_dir is None):
        raise click.UsageError(
            "Provide exactly one input mode: --manifest OR --edd-dir.")
    if manifest and (profile or site or pattern):
        raise click.UsageError(
            "--profile/--site/--pattern apply only with --edd-dir.")
    qa = QACollector()
    if edd_dir:
        if not (profile and site):
            raise click.UsageError("--edd-dir requires --profile and --site.")
        manifest_rows = manifest_rows_from_dir(
            Path(edd_dir), Path(profile), site, pattern)
        if not manifest_rows:
            raise click.ClickException(
                "No EDD files matching %s in %s"
                % (pattern or "*.csv (or *.xlsx)", edd_dir))
    else:
        manifest_rows = read_manifest_csv(Path(manifest), qa=qa)   # seam names the file
    _check_expanded_report(report, _batch_files(manifest_rows, output_dir))
    try:
        analyte_dict = load_analyte_dictionary(Path(analytes)) if analytes else {}
        screening_lvls = load_screening_levels(Path(screening)) if screening else {}
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    ev_date = _date.fromisoformat(event_date) if event_date else None

    result = run_batch_import(
        manifest_rows,
        analyte_dictionary=analyte_dict,
        screening_levels=screening_lvls,
        event_date_override=ev_date,
        qa=qa,
    )
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    write_records_csv(result.manifest,
                      out_dir / "batch_manifest.csv",
                      record_class=BatchManifestRow)
    for name, recs in (("sample_records.csv", result.all_samples),
                       ("result_records.csv", result.all_results)):
        if recs:
            write_records_csv(recs, out_dir / name, record_class=type(recs[0]))
        else:  # don't leave a previous run's records beside this manifest (#631)
            (out_dir / name).unlink(missing_ok=True)

    ok = sum(1 for m in result.manifest if m.Status == "OK")
    click.echo(f"Batch import: {ok}/{len(result.manifest)} OK  "
               f"→ {len(result.all_samples)} samples, "
               f"{len(result.all_results)} results  "
               f"[{out_dir}]")
    _render_qa(qa, report, fail_on)


@envmon.command("migrate-legacy-data")
@click.option("--input-csv", required=True, type=click.Path(exists=True),
              help="Wide-format legacy CSV (rows = samples, columns = analytes).")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output long-format result CSV path.")
@click.option("--location-col", default="LocationID", show_default=True)
@click.option("--date-col", default="SampleDate", show_default=True)
@click.option("--matrix-col", default=None,
              help="Column name for matrix (omit to use --default-matrix).")
@click.option("--sample-id-col", default=None,
              help="Column for sample ID (auto-generated if omitted).")
@click.option("--site-id", default="", help="Site ID to embed in output rows.")
@click.option("--default-matrix", default="GW", show_default=True,
              type=SuggestedChoice(sorted(KNOWN_MATRICES) + ["SED", "SW"]))
@click.option("--default-units", default="ug/L", show_default=True,
              type=SuggestedChoice(sorted(UNIT_REGISTRY)))
@click.option("--nondetect-prefix", default="<", show_default=True,
              help="String prefix indicating a non-detect result.")
@click.option("--units-yaml", default=None, type=click.Path(exists=True),
              help="YAML mapping analyte_name -> units override.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def migrate_legacy_data_cmd(input_csv, output, location_col, date_col,
                             matrix_col, sample_id_col, site_id,
                             default_matrix, default_units, nondetect_prefix,
                             units_yaml, report, fail_on):
    """Tool 2.4: convert wide-format legacy CSV to long-format result records (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.legacy_migrator import (
        MigrationConfig, migrate_wide_csv, LegacyResultRow)

    cfg = MigrationConfig(
        location_col=location_col, date_col=date_col,
        matrix_col=matrix_col, sample_id_col=sample_id_col,
        site_id=site_id, default_matrix=default_matrix,
        default_units=default_units, nondetect_prefix=nondetect_prefix,
    )
    units_map = _read_yaml(units_yaml) \
        if units_yaml else {}
    qa = QACollector()

    rows = migrate_wide_csv(Path(input_csv), cfg, units_map=units_map, qa=qa)
    write_records_csv(rows, Path(output), record_class=LegacyResultRow)
    click.echo(f"Migrated: {len(rows)} result rows → {output}")
    _render_qa(qa, report, fail_on)
