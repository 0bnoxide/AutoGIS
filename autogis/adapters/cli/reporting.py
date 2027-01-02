"""Commands whose tool-registry domain is ``reporting``
(``autogis envmon list-tools --domain reporting``); see ADR-0143.
"""

import math
import os
import uuid
from pathlib import Path

import click

from autogis.core.common.tabular import InputError
from autogis.adapters.cli._shared import (
    _check_report_writable,
    _guard,
    _read_csv_rows,
    _read_records,
    _read_tracker_or_fail,
    _read_yaml,
    _reject_report_path_in_artifact,
    _render_qa,
    _resolve_or_fail,
    envmon,
    qa_report_options,
)


@envmon.command("export-summary")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV export of Env_AnalyticalResults.")
@click.option("--samples-csv", default=None, type=click.Path(exists=True),
              help="CSV export of Env_Samples (optional; adds a 'Samples' sheet).")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output .xlsx path.")
@click.option("--site-id", default="", help="Site ID label added to a 'Metadata' sheet.")
@click.option("--event-id", default="", help="Event ID label added to a 'Metadata' sheet.")
def export_summary_cmd(results_csv, samples_csv, output, site_id, event_id):
    """Tool: export Env_AnalyticalResults to an Excel summary workbook."""
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord, SampleRecord
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.export_summary import export_analytical_summary

    qa = QACollector()
    results = _read_records(results_csv, AnalyticalResultRecord, qa=qa)
    samples = (_read_records(samples_csv, SampleRecord, qa=qa)
               if samples_csv else [])
    if not site_id and results:
        site_id = results[0].SiteID
    out = export_analytical_summary(samples, results, Path(output), site_id,
                                    event_id, qa=qa)
    click.echo(f"Written: {out}  ({len(results)} result(s))")
    for rec in qa.records:
        if rec.category in ("qc_rows_excluded", "fraction_resolved"):
            click.echo(f"  [canonical-read] {rec.message}")
        elif rec.category == "input_encoding":
            click.echo(f"Warning: {rec.category}: {rec.message}", err=True)


@envmon.command("export-report-format-summary-tables")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV export of Env_AnalyticalResults.")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output .xlsx path.")
@click.option("--site-id", default="",
              help="Site ID filter + label (default: first record's SiteID).")
@click.option("--no-current-event", is_flag=True, default=False,
              help="Drop the 'Current Event' sheet.")
@click.option("--no-gw-by-event", is_flag=True, default=False,
              help="Drop the 'GW by Event' sheet.")
@click.option("--no-soil-by-depth", is_flag=True, default=False,
              help="Drop the 'Soil by Depth' sheet.")
@click.option("--report", default=None, type=click.Path(),
              help="Write QA report to PATH (.md/.json/.csv by extension).")
@click.option("--fail-on", type=click.Choice(["error", "warning"]), default="error")
def export_report_format_summary_tables_cmd(
        results_csv, output, site_id, no_current_event, no_gw_by_event,
        no_soil_by_depth, report, fail_on):
    """Tool: export Env_AnalyticalResults to formatted report-appendix tables.

    Produces the three cross-tab sheets (Current Event / GW by Event /
    Soil by Depth). Distinct from ``export-summary`` (flat QA sheets).
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord
    from autogis.core.envmon.export_summary_tables import export_summary_tables

    qa = QACollector()
    results = _read_records(results_csv, AnalyticalResultRecord, qa=qa)
    if not site_id and results:
        site_id = results[0].SiteID
    try:
        out = export_summary_tables(
            results, Path(output), site_id=site_id,
            include_current_event=not no_current_event,
            include_gw_by_event=not no_gw_by_event,
            include_soil_by_depth=not no_soil_by_depth,
            qa=qa)
    except OSError as exc:  # a path under a file, read-only location (#675)
        raise click.ClickException(f"cannot write {output}: {exc}")
    click.echo(f"Written: {out}")
    _render_qa(qa, report, fail_on)


@envmon.command("export-geojson")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV of AnalyticalResultRecord rows (e.g. apply-screening output).")
@click.option("--coords-csv", required=True, type=click.Path(exists=True),
              help="CSV with columns: location_id, x, y")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output GeoJSON file path (e.g. results.geojson).")
@click.option("--indent", type=click.IntRange(min=0), default=2, show_default=True,
              help="JSON indent level (0 = compact).")
@click.option("--report", default=None, type=click.Path(),
              help="Optional QA report output path.")
@click.option("--fail-on", type=click.Choice(["error", "warning"]), default="error",
              show_default=True)
def export_geojson_cmd(results_csv, coords_csv, output, indent, report, fail_on):
    """Export analytical results to GeoJSON FeatureCollection (headless)."""
    import json as _json

    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.export_geojson import build_geojson, load_well_coords
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord

    qa = QACollector()
    results = _read_records(results_csv, AnalyticalResultRecord, qa=qa)
    coords = load_well_coords(Path(coords_csv), qa=qa)
    fc = build_geojson(results, coords, qa=qa)

    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_json.dumps(fc, indent=indent or None), encoding="utf-8")
    click.echo(f"Written: {out}  ({len(fc['features'])} feature(s))")
    _render_qa(qa, report, fail_on)


@envmon.command("generate-event-changelog")
@click.option("--prior-csv", required=True, type=click.Path(exists=True),
              help="CSV of prior event analytical results (LocationID, AnalyteName, "
                   "ResultNumeric, ExceedsScreeningLevel columns required).")
@click.option("--current-csv", required=True, type=click.Path(exists=True),
              help="CSV of current event analytical results.")
@click.option("--prior-event-id", default="prior", show_default=True,
              help="Label for the prior event (e.g. 'E-2025-Q3').")
@click.option("--current-event-id", default="current", show_default=True,
              help="Label for the current event (e.g. 'E-2026-Q1').")
@click.option("--out", required=True, type=click.Path(dir_okay=False),
              help="Output changelog CSV path.")
@click.option("--out-xlsx", default=None, type=click.Path(dir_okay=False),
              help="Optional output Excel workbook (one sheet per change type).")
@click.option("--delta-pct-threshold", default=10.0, type=click.FloatRange(min=0),
              show_default=True,
              help="Minimum absolute %% change required to classify as VALUE_CHANGE.")
@click.option("--report", default=None, type=click.Path(),
              help="Write QA report to PATH (.md/.json/.csv by extension).")
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error", show_default=True)
def generate_event_changelog_cmd(
    prior_csv, current_csv, prior_event_id, current_event_id,
    out, out_xlsx, delta_pct_threshold, report, fail_on,
):
    """Tool 9.3: Generate structured changelog from two monitoring event CSVs.

    Diffs prior and current result CSVs, classifies every (LocationID, AnalyteName)
    pair as NEW_LOCATION, DROPPED_LOCATION, NEW_ANALYTE, DROPPED_ANALYTE,
    NEW_EXCEEDANCE, CLEARED_EXCEEDANCE, VALUE_CHANGE, or NO_CHANGE.
    Headless, no arcpy.
    """
    from autogis.core.envmon.event_changelog import (
        generate_event_changelog,
        write_changelog_csv,
        write_changelog_workbook,
    )

    from autogis.core.common.qa import QACollector
    read_qa = QACollector()   # input_encoding warnings, merged into the result's QA
    prior_rows = _read_csv_rows(prior_csv, qa=read_qa)
    current_rows = _read_csv_rows(current_csv, qa=read_qa)

    result = generate_event_changelog(
        prior_rows,
        current_rows,
        prior_event_id=prior_event_id,
        current_event_id=current_event_id,
        delta_pct_threshold=delta_pct_threshold,
    )
    result.qa.extend(read_qa.records)

    write_changelog_csv(result, Path(out))
    click.echo(f"Written: {out}  ({len(result.changes)} record(s))")
    click.echo(
        f"  NEW_LOCATION: {result.new_location_count}  "
        f"DROPPED_LOCATION: {result.dropped_location_count}  "
        f"NEW_EXCEEDANCE: {result.new_exceedance_count}  "
        f"CLEARED_EXCEEDANCE: {result.cleared_exceedance_count}"
    )

    if out_xlsx:
        write_changelog_workbook(result, Path(out_xlsx))
        # Only report the workbook when it was actually written; on a missing
        # openpyxl the writer records a QA error and returns without a file.
        if Path(out_xlsx).exists():
            click.echo(f"Workbook: {out_xlsx}")

    _render_qa(result.qa, report, fail_on)


@envmon.command("generate-event-report")
@click.option("--site", "site_id", required=True, help="Site ID.")
@click.option("--event", "event_id", required=True,
              help="Event identifier (e.g. 2026Q2).")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output file path (.md or .html per --format).")
@click.option("--results-csv", default=None, type=click.Path(),
              help="Analytical results CSV (absent file -> empty section).")
@click.option("--comparison-csv", default=None, type=click.Path(),
              help="compare-events output CSV (absent file -> empty section).")
@click.option("--history-csv", default=None, type=click.Path(),
              help="run-history-report output CSV (absent file -> empty section).")
@click.option("--gaps-csv", default=None, type=click.Path(),
              help="identify-data-gaps output CSV (absent file -> empty section).")
@click.option("--rpd-qa-csv", default=None, type=click.Path(),
              help="evaluate-rpd-qa output CSV (absent file -> empty section).")
@click.option("--format", "fmt", type=click.Choice(["md", "html"]),
              default="md", show_default=True, help="Output format.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]), default="error",
              show_default=True)
def generate_event_report_cmd(
    site_id, event_id, output, fmt,
    results_csv, comparison_csv, history_csv, gaps_csv, rpd_qa_csv,
    report, fail_on,
):
    """Assemble a monitoring event report (Markdown or HTML) from CSV tool outputs (post-roadmap extra; not a numbered roadmap tool)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.generate_event_report import (
        generate_event_report, generate_event_report_html,
    )

    qa = QACollector()
    render = generate_event_report_html if fmt == "html" else generate_event_report
    content = render(
        site_id, event_id,
        results_csv=Path(results_csv) if results_csv else None,
        comparison_csv=Path(comparison_csv) if comparison_csv else None,
        history_csv=Path(history_csv) if history_csv else None,
        gaps_csv=Path(gaps_csv) if gaps_csv else None,
        rpd_qa_csv=Path(rpd_qa_csv) if rpd_qa_csv else None,
        qa=qa,
    )
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(content, encoding="utf-8")
    click.echo(f"Written: {out}")
    _render_qa(qa, report, fail_on)


@envmon.command("well-inspection-report")
@click.option("--wells-csv", required=True, type=click.Path(exists=True),
              help="Wells CSV; must include a WellID column.")
@click.option("--site", "site_id", required=True, help="Site ID.")
@click.option("--output-dir", required=True, type=click.Path(file_okay=False),
              help="Directory to write one Markdown file per well + SiteSummary.md.")
@click.option("--maintenance-log-csv", default=None, type=click.Path(),
              help="Optional maintenance log CSV (WellID, InspectionDate, "
                   "Condition, Notes). Absent file -> no inspection history.")
@click.option("--format", "fmt", type=click.Choice(["md", "html"]),
              default="md", show_default=True,
              help="Output format for each per-well file + the site summary.")
@click.option("--manifest", "manifest_path", default=None, type=click.Path(),
              help="Attachment harvester manifest (.csv/.json); HTML only, enables photos.")
@click.option("--harvest-dir", default=None, type=click.Path(file_okay=False),
              help="Harvest output dir (photo saved_path root); HTML only, enables photos.")
@qa_report_options
def well_inspection_report_cmd(wells_csv, site_id, output_dir,
                               maintenance_log_csv, fmt, manifest_path,
                               harvest_dir, report, fail_on):
    """Generate well inspection reports + a site summary (Markdown or HTML) (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.well_inspection_report import build_well_inspection_reports

    # Guard against silently-ignored photo inputs (photos need both, HTML only).
    if (manifest_path or harvest_dir) and not (manifest_path and harvest_dir):
        raise click.UsageError("--manifest and --harvest-dir must be given together.")
    if (manifest_path or harvest_dir) and fmt != "html":
        raise click.UsageError("--manifest/--harvest-dir require --format html.")

    qa = QACollector()
    try:
        written = build_well_inspection_reports(
            Path(wells_csv), Path(output_dir),
            site_id=site_id,
            maintenance_log_csv=Path(maintenance_log_csv) if maintenance_log_csv else None,
            fmt=fmt,
            manifest_path=Path(manifest_path) if manifest_path else None,
            harvest_dir=Path(harvest_dir) if harvest_dir else None,
            qa=qa,
        )
    except (ValueError, ImportError) as exc:
        # malformed manifest (#496) or missing Pillow (#501) -> clean error
        raise click.ClickException(str(exc))
    click.echo(f"Written {len(written)} {fmt.upper()} file(s) to {output_dir}")
    _render_qa(qa, report, fail_on)


@envmon.command("export-snapshot")
@click.argument("gdb", type=click.Path())
@click.option("--site", "site_id", required=True)
@click.option("--event", "event_id", required=True)
@click.option("--out", "out_dir", required=True,
              type=click.Path(file_okay=False))
@click.option("--compress", is_flag=True, default=False,
              help="ZIP the output GDB after creation.")
def export_snapshot_cmd(gdb, site_id, event_id, out_dir, compress):
    """Freeze a GDB snapshot for a reporting event (ArcGIS Pro)."""
    _guard("export-snapshot")
    from autogis.core.envmon.export_snapshot import export_event_snapshot, format_manifest
    try:
        manifest = export_event_snapshot(gdb, site_id, event_id, out_dir, compress)
    except (ValueError, FileExistsError) as exc:
        # The point of validating the snapshot name up front is an actionable
        # message; a raw traceback in the Pro tool dialog is not one.
        raise click.ClickException(str(exc))
    click.echo(format_manifest(manifest))


@envmon.command("lab-qa-trends")
@click.option("--qc-results", "qc_paths", required=True, multiple=True,
              type=click.Path(exists=True),
              help="QC-results CSV (Env_QCResults export). Repeatable — pass "
                   "one per event for a longitudinal set.")
@click.option("--thresholds", "thresholds_path", default=None,
              type=click.Path(exists=True),
              help="Optional YAML/JSON overriding QA thresholds "
                   "(recovery window, blank_rl_multiple, blank_qc_types).")
@click.option("--out", "out_path", required=True, type=click.Path(dir_okay=False),
              help="Output trends CSV.")
@qa_report_options
def lab_qa_trends_cmd(qc_paths, thresholds_path, out_path, report, fail_on):
    """Phase 7: longitudinal laboratory-QA trends (headless, arcpy-free).

    Reads one or more Env_QCResults CSV exports and writes a per
    method/matrix/analyte trend summary: out-of-limit percent-recovery and
    blank-detection frequencies, each row carrying the configurable, cited
    threshold applied. Deterministic frequencies only — no professional
    data-validation conclusions.
    """
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.gdb_schema import QCResultRecord
    from autogis.core.envmon.lab_qa_trends import (
        LabQAThresholds, LabQATrendRow, compute_lab_qa_trends)

    rows = []
    qa = QACollector()
    for p in qc_paths:
        rows.extend(_read_records(p, QCResultRecord, qa=qa))
    thresholds = LabQAThresholds()
    if thresholds_path:
        from autogis.core.common.config import load_config
        try:
            thresholds = LabQAThresholds.from_dict(
                load_config(Path(thresholds_path)))
        except ValueError as exc:
            raise click.ClickException(str(exc))

    trends = compute_lab_qa_trends(rows, thresholds, qa)
    write_records_csv(trends, Path(out_path), record_class=LabQATrendRow)

    n_rec = sum(1 for t in trends if t.metric == "recovery")
    n_blank = sum(1 for t in trends if t.metric == "blank")
    flagged = sum(t.n_flagged for t in trends)
    click.echo(f"Lab-QA trends: {len(trends)} group(s) from {len(rows)} "
               f"QC result(s) -> {out_path}")
    click.echo(f"  {n_rec} recovery + {n_blank} blank group(s); "
               f"{flagged} flagged QC result(s)")
    _render_qa(qa, report, fail_on)


@envmon.command("export-wqx")
@click.option("--results", "results_paths", required=True, multiple=True,
              type=click.Path(exists=True),
              help="Canonical AnalyticalResultRecord CSV. Repeatable for "
                   "multiple events.")
@click.option("--locations", "locations_path", required=True,
              type=click.Path(exists=True),
              help="Monitoring-location metadata CSV (location_id, latitude, "
                   "longitude, horizontal_datum) — the coordinate source.")
@click.option("--config", "config_path", default=None, type=click.Path(exists=True),
              help="Optional YAML/JSON: allowed_qualifiers, default_datum.")
@click.option("--out-dir", "out_dir", required=True,
              type=click.Path(file_okay=False),
              help="Output dir for wqx_submission.csv, wqx_rejections.csv, "
                   "wqx_provenance.json.")
@qa_report_options
def export_wqx_cmd(results_paths, locations_path, config_path, out_dir,
                   report, fail_on):
    """Phase 8: outbound WQX/regulatory submission mapping (headless).

    Maps canonical result rows to WQX submission columns, validating
    identifiers, coordinates, units, methods, and (optionally) qualifiers.
    Valid rows -> wqx_submission.csv; invalid rows -> wqx_rejections.csv with a
    reason; source/config provenance -> wqx_provenance.json. Mapping QA
    (unmapped matrix codes, rejection summary) goes to the QA report, so
    --fail-on can gate an outbound submission. DRAFT: not certified against
    the agency validator.
    """
    import csv as _csv
    import json as _json
    from datetime import datetime
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord
    from autogis.core.envmon.wqx_outbound import (
        MonitoringLocation, WqxExportConfig, map_to_wqx,
        source_row_from_analytical, SUBMISSION_COLUMNS)

    # Before any write: --report inside --out-dir would land on one of the
    # three artifacts below, and _render_qa picks its writer by extension --
    # so `--report <out-dir>/wqx_submission.csv` replaced the submission with
    # the QA report and still exited 0. Same guard the package-producing
    # commands use.
    _reject_report_path_in_artifact(report, out_dir)

    rows = []
    qa = QACollector()
    for p in results_paths:
        rows.extend(
            source_row_from_analytical(row)
            for row in _read_records(p, AnalyticalResultRecord, qa=qa))
    locations = _read_records(locations_path, MonitoringLocation, qa=qa)
    cfg = WqxExportConfig()
    if config_path:
        from autogis.core.common.config import load_config
        cfg = WqxExportConfig.from_dict(load_config(Path(config_path)))

    result = map_to_wqx(rows, locations, cfg, qa)

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sub_path = out / "wqx_submission.csv"
    with sub_path.open("w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=SUBMISSION_COLUMNS)
        w.writeheader()
        w.writerows(result.submission)
    rej_path = out / "wqx_rejections.csv"
    with rej_path.open("w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=["location_id", "sample_id",
                                            "analyte", "reason"])
        w.writeheader()
        w.writerows(result.rejections)
    prov = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "results_sources": [str(p) for p in results_paths],
        "locations_source": str(locations_path),
        "config_source": str(config_path) if config_path else None,
        "allowed_qualifiers": sorted(cfg.allowed_qualifiers),
        "default_datum": cfg.default_datum,
        "counts": {"input": len(rows), "submitted": len(result.submission),
                   "rejected": len(result.rejections)},
        "status": "DRAFT - not certified against the agency WQX validator",
    }
    (out / "wqx_provenance.json").write_text(
        _json.dumps(prov, indent=2), encoding="utf-8")

    click.echo(f"WQX export -> {out}")
    click.echo(f"  {len(result.submission)} submitted, "
               f"{len(result.rejections)} rejected of {len(rows)} row(s)")
    if result.rejections:
        click.echo(f"  see {rej_path.name} for rejection reasons")
    _render_qa(qa, report, fail_on)


@envmon.command("gen-boring-logs")
@click.option("--db", "db_path", required=True,
              type=click.Path(exists=True, dir_okay=False),
              help="Boring-log SQLite database (from create-boring-log-db).")
@click.option("--out-dir", "out_dir", required=True,
              type=click.Path(file_okay=False),
              help="Directory for the per-boring .md files, appendix, "
                   "photo log and sample-summary CSV.")
@click.option("--borings", default="",
              help="Comma-separated boring IDs (default: all).")
@qa_report_options
def gen_boring_logs_cmd(db_path, out_dir, borings, report, fail_on):
    """Tool 8.0c: assemble boring-log Markdown documents from the boring
    database (headless).

    Writes one .md per boring plus a combined appendix, photo log and
    sample-summary CSV. PDF conversion is an explicit downstream step.
    """
    from autogis.core.common.qa import QACollector, SEV_ERROR
    from autogis.core.envmon.boring_log_report import (
        build_boring_log, read_boring_records, write_outputs)
    from autogis.core.envmon.create_boring_log_database import (
        validate_boring_log_database)
    qa = QACollector()
    validate_boring_log_database(Path(db_path), qa)
    if qa.has_blocking():
        _render_qa(qa, report, fail_on)
        return
    ids = [b.strip() for b in borings.split(",") if b.strip()] or None
    bundles = read_boring_records(Path(db_path), boring_ids=ids, qa=qa)
    if not bundles:
        qa.add(SEV_ERROR, "no_borings",
               f"No matching borings found in {db_path}.")
        _render_qa(qa, report, fail_on)
        return
    docs = [build_boring_log(bid, qa=qa, **bundle)
            for bid, bundle in bundles.items()]
    paths = write_outputs(docs, Path(out_dir), qa=qa)
    click.echo(f"Wrote {len(paths)} file(s) for {len(docs)} boring(s) "
               f"-> {out_dir}")
    _render_qa(qa, report, fail_on)


@envmon.command("generate-inspection-report")
@click.option("--inspections", "inspections_csv", required=True,
              type=click.Path(exists=True, dir_okay=False),
              help="Inspection metadata CSV (WellID, InspectionDate, "
                   "Inspector, Condition, Notes; optional GPS_Lat, GPS_Lon, "
                   "DepthToWaterFt).")
@click.option("--manifest", "manifest_path", required=True,
              type=click.Path(exists=True, dir_okay=False),
              help="Harvester manifest.csv/.json written by "
                   "'autogis harvest'.")
@click.option("--harvest-dir", required=True,
              type=click.Path(exists=True, file_okay=False),
              help="Root directory of the harvested attachment tree "
                   "(photos grouped {harvest_dir}/{well_id}/...).")
@click.option("--site", "site_id", required=True, help="Site ID.")
@click.option("--out", "out_path", required=True, type=click.Path(dir_okay=False),
              help="Output .xlsx path.")
@click.option("--photo-width", type=click.IntRange(min=1), default=300, show_default=True,
              help="Embedded photo box width (px).")
@click.option("--photo-height", type=int, default=225, show_default=True,
              help="Embedded photo box height (px).")
@qa_report_options
def generate_inspection_report_cmd(inspections_csv, manifest_path,
                                   harvest_dir, site_id, out_path,
                                   photo_width, photo_height, report,
                                   fail_on):
    """Tool 7.4: per-well inspection photo workbook from harvested
    attachments + an inspection CSV (headless).

    Embedding photos requires Pillow: pip install "autogis[report]".
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.index_field_attachments import load_manifest
    from autogis.core.envmon.well_inspection_photo_report import (
        load_inspection_records, match_photos_to_wells, write_photo_report)
    qa = QACollector()
    records = load_inspection_records(Path(inspections_csv), qa=qa)
    try:
        manifest_rows = load_manifest(Path(manifest_path))
    except ValueError as exc:  # malformed manifest -> clean error (#496)
        raise click.ClickException(str(exc))
    photo_map = match_photos_to_wells(manifest_rows, Path(harvest_dir), qa=qa)
    try:
        result = write_photo_report(
            records, photo_map, Path(out_path), site_id=site_id,
            photo_width_px=photo_width, photo_height_px=photo_height, qa=qa)
    except ImportError as exc:  # missing Pillow -> clean error, no traceback
        raise click.ClickException(str(exc))
    click.echo(f"Wrote {result.workbook_path}: {result.well_count} well(s), "
               f"{result.photos_embedded} photo(s) embedded, "
               f"{result.photos_missing} missing")
    _render_qa(qa, report, fail_on)


@envmon.command("generate-reg-tables")
@click.option("--results", "results_path", required=True, type=click.Path(exists=True))
@click.option("--screening-levels", "sl_path", default=None, type=click.Path(exists=True))
@click.option("--group-map", "gm_path", default=None, type=click.Path(exists=True))
@click.option("--site", "site_id", default="")
@click.option("--event-label", default="")
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
def generate_reg_tables_cmd(results_path, sl_path, gm_path, site_id,
                             event_label, out, report):
    """Build regulatory submission pivot table workbook (headless, openpyxl)."""
    from autogis.core.envmon.regulatory_table_builder import (
        TABLE_UNIT, build_regulatory_table_specs, write_regulatory_workbook)
    from autogis.core.common.config import ConfigError, load_flat_screening_levels

    from autogis.core.common.qa import QACollector
    qa = QACollector()
    rows = _read_csv_rows(results_path, qa=qa)
    try:
        sl = load_flat_screening_levels(Path(sl_path), unit=TABLE_UNIT) if sl_path else None
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    gm = _read_yaml(gm_path) if gm_path else None
    specs = build_regulatory_table_specs(rows, group_map=gm, screening_levels=sl)
    result = write_regulatory_workbook(rows, specs, Path(out), site_id=site_id,
                                        event_label=event_label, screening_levels=sl,
                                        qa=qa)
    if result.workbook_path is not None:
        click.echo(f"Groups: {result.group_count}  Wells: {result.well_count}  "
                   f"Exceedances: {result.exceedance_count}  Output: {out}")
    _render_qa(result.qa, report, "warning")


@envmon.command("export-geopackage")
@click.option("--wells", "wells_path", required=True, type=click.Path(exists=True))
@click.option("--results", "results_path", required=True, type=click.Path(exists=True))
@click.option("--water-levels", "wl_path", default=None, type=click.Path(exists=True))
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--overwrite", is_flag=True, default=False)
@click.option("--report", default=None, type=click.Path())
def export_geopackage_cmd(wells_path, results_path, wl_path, out,
                           overwrite, report):
    """Export envmon data to OGC GeoPackage (stdlib sqlite3, headless)."""
    from autogis.core.envmon.geopackage_exporter import export_env_data_geopackage

    from autogis.core.common.qa import QACollector
    qa = QACollector()
    wells = _read_csv_rows(wells_path, qa=qa)
    results = _read_csv_rows(results_path, qa=qa)
    wl_rows = None
    if wl_path:
        wl_rows = _read_csv_rows(wl_path, qa=qa)
    result = export_env_data_geopackage(wells, results, Path(out),
                                         water_level_rows=wl_rows,
                                         overwrite=overwrite, qa=qa)
    click.echo(f"Wells: {result.well_count}  Results: {result.result_count}  "
               f"Layers: {result.layers}  Output: {out}")
    _render_qa(result.qa, report, "warning")


@envmon.command("generate-site-narrative")
@click.option("--site", "site_id", required=True)
@click.option("--event-label", required=True)
@click.option("--max-results", "max_results_path", default=None,
              type=click.Path(exists=True))
@click.option("--change-log", "change_log_path", default=None,
              type=click.Path(exists=True))
@click.option("--plan", "plan_path", default=None, type=click.Path(exists=True))
@click.option("--results", "results_path", default=None, type=click.Path(exists=True))
@click.option("--screening-levels", "sl_path", default=None, type=click.Path(exists=True))
@click.option("--top-n", type=click.IntRange(min=0), default=5, show_default=True)
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
def generate_site_narrative_cmd(site_id, event_label, max_results_path,
                                 change_log_path, plan_path, results_path,
                                 sl_path, top_n, out, report):
    """Generate template-driven site monitoring narrative (headless)."""
    from autogis.core.envmon.site_narrative_generator import generate_site_narrative
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    from autogis.core.envmon.report_input import SCREEN_UNIT

    try:
        sl = load_flat_screening_levels(Path(sl_path), unit=SCREEN_UNIT) if sl_path else None
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    result = generate_site_narrative(
        site_id, event_label,
        max_result_path=Path(max_results_path) if max_results_path else None,
        change_log_path=Path(change_log_path) if change_log_path else None,
        plan_path=Path(plan_path) if plan_path else None,
        result_path=Path(results_path) if results_path else None,
        screening_levels=sl, top_n=top_n,
    )
    Path(out).write_text(result.full_text, encoding="utf-8")
    click.echo(f"Sections: {len(result.sections)}  Output: {out}")
    _render_qa(result.qa, report, "warning")


@envmon.command("build-report-package")
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True))
@click.option("--out-dir", required=True, type=click.Path(file_okay=False))
@click.option("--site", "site_id", default="")
@click.option("--event-label", default="")
@click.option("--report", default=None, type=click.Path())
def build_report_package_cmd(spec_path, out_dir, site_id, event_label, report):
    """Assemble deliverable folder from YAML spec (headless)."""
    from autogis.core.envmon.report_figure_package import (
        load_deliverable_spec, assemble_figure_package)
    from autogis.core.common.qa import QACollector

    _reject_report_path_in_artifact(report, out_dir)
    entries = load_deliverable_spec(Path(spec_path))
    qa = QACollector()
    try:
        result = assemble_figure_package(
            entries, Path(out_dir), site_id=site_id,
            event_label=event_label, qa=qa)
    except ValueError as exc:
        raise click.ClickException(str(exc))
    click.echo(f"Copied: {result.copied_count}  Missing: {result.missing_count}  "
               f"Out: {out_dir}")
    _render_qa(qa, report, "warning")


@envmon.command("verify-report-package")
@click.argument("package_dir", type=click.Path(exists=True, file_okay=False))
@qa_report_options
def verify_report_package_cmd(package_dir, report, fail_on):
    """Verify a report package against its manifest and SHA-256 hashes."""
    from autogis.core.envmon.report_package_verifier import verify_report_package

    package_path = Path(package_dir)
    _reject_report_path_in_artifact(report, package_path)
    result = verify_report_package(package_path)
    click.echo(
        f"Manifest: {result.manifest_count}  Expected: {result.expected_count}  "
        f"Verified: {result.verified_count}  Extra: {result.extra_count}")
    _render_qa(result.qa, report, fail_on)


@envmon.command("build-report-appendix")
@click.option("--results", "results_path", required=True, type=click.Path(exists=True))
@click.option("--screening-levels", "sl_path", default=None, type=click.Path(exists=True))
@click.option("--group-map", "group_map_path", default=None, type=click.Path(exists=True))
@click.option("--site", "site_id", default="")
@click.option("--event-dates", default=None,
              help="Comma-separated calendar days (YYYY-MM-DD or M/D/YYYY). Default: all.")
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
def build_report_appendix_cmd(results_path, sl_path, group_map_path, site_id,
                              event_dates, out, report):
    """Build multi-sheet Excel analytical-data appendix (headless)."""
    from autogis.core.envmon.report_appendix_builder import (
        build_appendix_sheet_specs, write_appendix_workbook)
    from autogis.core.common.qa import QACollector
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    from autogis.core.envmon.report_input import SCREEN_UNIT

    qa = QACollector()
    rows = _read_csv_rows(results_path, qa=qa)
    try:
        sl = load_flat_screening_levels(Path(sl_path), unit=SCREEN_UNIT) if sl_path else None
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    group_map = (_read_yaml(group_map_path)
                 if group_map_path else None)
    dates = [d.strip() for d in event_dates.split(",")] if event_dates is not None else None
    specs = build_appendix_sheet_specs(rows, screening_levels=sl,
                                       group_map=group_map)
    result = write_appendix_workbook(rows, specs, Path(out), site_id=site_id,
                                     event_dates=dates, qa=qa)
    click.echo(f"Sheets: {result.sheet_count}  Wells: {result.well_count}  "
               f"Events: {result.event_count}  Output: {out}")
    _render_qa(qa, report, "warning")


@envmon.command("generate-trend-charts")
@click.option("--history-csv", required=True, type=click.Path(exists=True),
              help="History CSV (LocationID, AnalyteName, SampleDate, "
                   "ResultValue, ReportedUnits, ScreeningLevel).")
@click.option("--out", required=True, type=click.Path(dir_okay=False), help="Output .xlsx path.")
@click.option("--analytes", default=None,
              help="Comma-separated analytes to include (default: all).")
@click.option("--wells", default=None,
              help="Comma-separated location IDs to include (default: all).")
@click.option("--screening-levels", "sl_path", default=None,
              type=click.Path(exists=True),
              help="Optional YAML {AnalyteName: screening level} overriding the CSV.")
@click.option("--max-per-sheet", type=click.IntRange(min=1), default=20, show_default=True)
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error", show_default=True)
def generate_trend_charts_cmd(history_csv, out, analytes, wells, sl_path,
                              max_per_sheet, report, fail_on):
    """Tool 4.6: generate Excel trend-chart workbook from a history CSV (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.well_trend_charts import (
        load_history_csv, write_trend_charts)

    qa = QACollector()
    series_list = load_history_csv(
        Path(history_csv), qa=qa,
        analytes={a.strip() for a in analytes.split(",")} if analytes else None,
        wells={w.strip() for w in wells.split(",")} if wells else None)
    if sl_path:
        from autogis.core.common.config import (
            ConfigError, NoLevelsInUnit, load_flat_screening_levels)
        from autogis.core.envmon.well_trend_charts import CHART_UNITS

        # #771: load the file in each chart unit, up front even if no series
        # survives. It must load in at least one; a unit a series uses must
        # load, or hold no levels for that dimension (no pass/fail on a chart).
        sl_maps = {}
        for u in sorted(set(CHART_UNITS.values())):
            try:
                sl_maps[u] = load_flat_screening_levels(Path(sl_path), unit=u)
            except ConfigError as exc:
                sl_maps[u] = exc
        errors = [e for e in sl_maps.values() if isinstance(e, ConfigError)]
        hard = [e for e in errors if not isinstance(e, NoLevelsInUnit)]
        used = {s.units for s in series_list}
        if len(errors) == len(sl_maps):
            raise click.ClickException(str((hard or errors)[0]))
        for u in sorted(used):
            if isinstance(sl_maps.get(u), NoLevelsInUnit):  # don't do nothing silently
                qa.add("WARNING", "trend_no_levels_in_unit",
                       f"--screening-levels has no level in {u}; "
                       f"series in {u} get no override line ({sl_maps[u]})",
                       recommended_action="Check the levels file's units.")
            elif isinstance(sl_maps.get(u), ConfigError):
                raise click.ClickException(str(sl_maps[u]))
        sl_maps = {u: ({} if isinstance(m, ConfigError) else m) for u, m in sl_maps.items()}
        for s in series_list:
            if s.analyte_name in sl_maps.get(s.units, {}):
                s.screening_level = sl_maps[s.units][s.analyte_name]
    chart_count = write_trend_charts(series_list, Path(out),
                                     max_per_sheet=max_per_sheet)
    click.echo(f"Written: {out}  ({len(series_list)} series, "
               f"{chart_count} chart(s))")
    _render_qa(qa, report, fail_on)


@envmon.command("ingest-reviewer-comments")
@click.argument("input_file", metavar="INPUT", type=click.Path(exists=True))
@click.option("--out", "out_path", required=True,
              type=click.Path(dir_okay=False),
              help="Output tracker CSV path (created or overwritten).")
@click.option("--tracker", "tracker_path", default=None, type=click.Path(),
              help="Existing comment tracker CSV to merge into (optional).")
@click.option("--report", default=None, type=click.Path(),
              help="Write QA report to PATH (.md/.json/.csv by extension).")
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error", show_default=True)
def ingest_reviewer_comments_cmd(input_file, out_path, tracker_path, report, fail_on):
    """Tool 9.4: ingest reviewer map comments/redlines into a tracked table.

    INPUT may be a flat CSV, GeoJSON FeatureCollection (AGOL comment export),
    or XLSX spreadsheet; format is auto-detected from the extension. Pass a
    previous --out as --tracker to merge while preserving existing status.
    """
    from autogis.core.common.qa import QACollector
    import csv
    from zipfile import BadZipFile
    from autogis.core.envmon.ingest_reviewer_comments import (
        ingest_comments, merge_tracker, write_tracker_csv,
        format_comment_summary)

    qa = QACollector()
    try:
        incoming = ingest_comments(Path(input_file), qa=qa)
    except InputError:
        raise   # names the file and line already; the CLI error seam prints it
    except (OSError, ValueError, csv.Error, BadZipFile, KeyError) as exc:
        # ValueError covers JSONDecodeError and UnicodeDecodeError; BadZipFile
        # and KeyError are openpyxl on a file that is not a real .xlsx (#585).
        raise click.ClickException(f"cannot read {input_file}: {exc}")
    existing = _read_tracker_or_fail(tracker_path, qa) if tracker_path else []
    merged = merge_tracker(existing, incoming, qa=qa)
    out = Path(out_path)
    try:
        write_tracker_csv(merged, out)
    except OSError as exc:
        raise click.ClickException(f"cannot write {out}: {exc}")
    click.echo(f"Written: {out}  ({len(merged)} comment(s))")
    click.echo(format_comment_summary(merged))
    _render_qa(qa, report, fail_on)


@envmon.command("export-comparison-excel")
@click.option("--comparison-csv", required=True, type=click.Path(exists=True),
              help="ComparisonRecord CSV (output of compare-events).")
@click.option("--output", required=True, type=click.Path(dir_okay=False))
@click.option("--overwrite", is_flag=True, default=False)
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error", show_default=True)
def export_comparison_excel_cmd(comparison_csv, output, overwrite, report, fail_on):
    """Export comparison results to a formatted Excel workbook (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.export_comparison_excel import export_comparison_excel

    qa = QACollector()
    records = _read_csv_rows(comparison_csv, qa=qa)
    export_comparison_excel(records, Path(output), overwrite=overwrite, qa=qa)
    click.echo(f"Records: {len(records)}  Output: {output}")
    _render_qa(qa, report, fail_on)


@envmon.group("photos")
def photos_group():
    """Photo-metadata tools over a harvest output folder (EXIF-driven).

    All headless: they read the harvest manifest + the photo files' EXIF
    (GPS, compass heading, timestamp). Requires Pillow
    (pip install "autogis[report]").
    """


def _load_photo_records_or_fail(harvest_dir, qa):
    from autogis.core.envmon.photo_metadata import load_photo_records
    try:
        return load_photo_records(Path(harvest_dir), qa)
    except (FileNotFoundError, ImportError, ValueError) as exc:
        # ValueError also catches json.JSONDecodeError (its subclass) from a
        # malformed manifest.json -- a clean ClickException, not a traceback.
        raise click.ClickException(str(exc))


def _reject_harvest_input_overwrite(harvest_dir, *out_paths):
    """Refuse an output path that resolves onto any harvested input."""
    from autogis.core.envmon.photo_metadata import load_harvest_input_paths

    root = _resolve_or_fail(harvest_dir)
    manifest_paths = tuple(_resolve_or_fail(root / n)
                           for n in ("manifest.json", "manifest.csv"))
    def identity(value):
        return str(value).replace("\\", "/").casefold()

    input_paths = manifest_paths + load_harvest_input_paths(root)
    inputs = {identity(p) for p in input_paths}
    outputs = [(p, Path(p), identity(_resolve_or_fail(p)))
               for p in out_paths if p]
    if len({key for _, _, key in outputs}) != len(outputs):
        raise click.ClickException(
            "multiple outputs resolve to the same output path")
    checked_outputs = []
    for p, target, key in outputs:
        if key in inputs:
            raise click.ClickException(
                f"output path {p} would overwrite a harvest input")
        if target.exists() and not target.is_file():
            raise click.ClickException(
                f"output path {p} is not a writable file target")
        if target.exists():
            try:
                if any(candidate.exists()
                       and os.path.samefile(target, candidate)
                       for candidate in input_paths):
                    raise click.ClickException(
                        f"output path {p} would overwrite a harvest input")
                if any(os.path.samefile(target, candidate)
                       for candidate in checked_outputs):
                    raise click.ClickException(
                        "multiple outputs resolve to the same output file")
            except OSError as exc:
                raise click.ClickException(
                    f"cannot verify output path {p}: {exc}") from exc
            checked_outputs.append(target)
        else:
            # A sibling probe can succeed beside a dangling or looping link (#760).
            _check_report_writable(p)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                with target.open("r+b"):
                    pass
            else:
                probe = target.parent / f".autogis-probe-{uuid.uuid4().hex}"
                try:
                    with probe.open("xb"):
                        pass
                finally:
                    probe.unlink(missing_ok=True)
        except OSError as exc:
            raise click.ClickException(
                f"output path {p} is not writable: {exc}") from exc


@photos_group.command("points")
@click.option("--harvest-dir", required=True,
              type=click.Path(exists=True, file_okay=False),
              help="Harvest output directory (contains manifest.csv/json).")
@click.option("--out-csv", default=None, type=click.Path(),
              help="Write photo points CSV here.")
@click.option("--out-geojson", default=None, type=click.Path(),
              help="Write photo points GeoJSON here.")
@qa_report_options
def photos_points_cmd(harvest_dir, out_csv, out_geojson, report, fail_on):
    """One point per GPS-bearing photo (EXIF position + heading)."""
    if not out_csv and not out_geojson:
        raise click.UsageError("pass --out-csv and/or --out-geojson")
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.photo_points import (
        write_points_csv, write_points_geojson)
    qa = QACollector()
    records = _load_photo_records_or_fail(harvest_dir, qa)
    if report:
        _check_report_writable(report)  # a looping --report fails before any write (#743)
    _reject_harvest_input_overwrite(
        harvest_dir, out_csv, out_geojson, report)
    n = 0
    if out_csv:
        n = write_points_csv(records, Path(out_csv))
    if out_geojson:
        n = write_points_geojson(records, Path(out_geojson))
    skipped = len(records) - n
    click.echo(f"Photo points: {n} point(s) from {len(records)} photo(s)"
               + (f" ({skipped} without GPS)" if skipped else ""))
    _render_qa(qa, report, fail_on)


@photos_group.command("qa")
@click.option("--harvest-dir", required=True,
              type=click.Path(exists=True, file_okay=False),
              help="Harvest output directory (contains manifest.csv/json).")
@click.option("--max-offset-m", default=100.0, show_default=True,
              type=click.FloatRange(min=0.0),
              help="Flag photos whose EXIF GPS is farther than this from "
                   "their source feature.")
@qa_report_options
def photos_qa_cmd(harvest_dir, max_offset_m, report, fail_on):
    """Cross-check photo EXIF against the features they are attached to."""
    if not math.isfinite(max_offset_m):
        raise click.BadParameter(
            "must be finite", param_hint="--max-offset-m")
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.photo_metadata import evaluate_photo_qa
    qa = QACollector()
    records = _load_photo_records_or_fail(harvest_dir, qa)
    if report:
        _check_report_writable(report)  # a looping --report fails before any write (#743)
    _reject_harvest_input_overwrite(harvest_dir, report)
    s = evaluate_photo_qa(records, qa, max_offset_m=max_offset_m)
    click.echo(f"Photo QA: {s['n_photos']} photo(s); "
               f"offset {s['flagged_offset']}/{s['checked_offset']} flagged; "
               f"date {s['flagged_date']}/{s['checked_date']} flagged; "
               f"{s['missing_gps']} missing GPS; "
               f"{s['missing_datetime']} missing datetime; "
               f"{s['unreadable']} unreadable")
    _render_qa(qa, report, fail_on)


@photos_group.command("log")
@click.option("--harvest-dir", required=True,
              type=click.Path(exists=True, file_okay=False),
              help="Harvest output directory (contains manifest.csv/json).")
@click.option("--out", "out_path", required=True, type=click.Path(),
              help="Output file (extension need not match --format).")
@click.option("--format", "fmt", default="xlsx", show_default=True,
              type=click.Choice(["xlsx", "html", "docx"]))
@click.option("--title", default="Photographic Log", show_default=True)
@qa_report_options
def photos_log_cmd(harvest_dir, out_path, fmt, title, report, fail_on):
    """Photographic log appendix (thumbnail, date, direction, coordinates)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.photo_log import write_log
    qa = QACollector()
    records = _load_photo_records_or_fail(harvest_dir, qa)
    if report:
        _check_report_writable(report)  # a looping --report fails before any write (#743)
    _reject_harvest_input_overwrite(harvest_dir, out_path, report)
    try:
        n = write_log(records, Path(out_path), fmt=fmt, title=title)
    except ImportError as exc:
        raise click.ClickException(str(exc))
    click.echo(f"Photo log: {n} photo(s) -> {out_path} ({fmt})")
    _render_qa(qa, report, fail_on)


@photos_group.command("kmz")
@click.option("--harvest-dir", required=True,
              type=click.Path(exists=True, file_okay=False),
              help="Harvest output directory (contains manifest.csv/json).")
@click.option("--out", "out_path", required=True, type=click.Path(),
              help="Output .kmz path.")
@click.option("--thumb-px", default=800, show_default=True,
              type=click.IntRange(min=1),
              help="Max thumbnail edge (pixels) embedded in the KMZ.")
@qa_report_options
def photos_kmz_cmd(harvest_dir, out_path, thumb_px, report, fail_on):
    """Google Earth KMZ of GPS-bearing photos with view-direction styling."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.photo_points import write_kmz
    qa = QACollector()
    records = _load_photo_records_or_fail(harvest_dir, qa)
    if report:
        _check_report_writable(report)  # a looping --report fails before any write (#743)
    _reject_harvest_input_overwrite(harvest_dir, out_path, report)
    n = write_kmz(records, Path(out_path), thumb_px=thumb_px)
    click.echo(f"KMZ: {n} placemark(s) -> {out_path}")
    _render_qa(qa, report, fail_on)
