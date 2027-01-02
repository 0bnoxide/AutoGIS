"""Commands whose tool-registry domain is ``analysis``
(``autogis envmon list-tools --domain analysis``); see ADR-0143.
"""

from pathlib import Path

import click

from autogis.adapters.param_types import IsoDate, SuggestedChoice
from autogis.core.common.config_validation import KNOWN_MATRICES
from autogis.core.common.units import UNIT_REGISTRY
from autogis.adapters.cli._shared import (
    _guard,
    _read_csv_rows,
    _read_id_list,
    _read_records,
    _read_yaml,
    _render_qa,
    envmon,
    qa_report_options,
)


@envmon.command("compare-events")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV export of Env_AnalyticalResults.")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output comparison CSV path.")
@click.option("--current-event-date", default=None, type=IsoDate(),
              help="ISO date (YYYY-MM-DD) to force as the current event.")
@click.option("--stable-threshold", default=10.0, type=click.FloatRange(min=0),
              help="abs(%% change) <= this is STABLE (default 10).")
@click.option("--report", default=None, type=click.Path(),
              help="Write QA report to PATH (.md/.json/.csv by extension).")
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def compare_events_cmd(results_csv, output, current_event_date,
                       stable_threshold, report, fail_on):
    """Tool 4.7: compare current vs previous monitoring event per location/analyte."""
    from datetime import date as _date
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord
    from autogis.core.envmon.compare_events import compare_events, ComparisonRecord

    qa = QACollector()
    results = _read_records(results_csv, AnalyticalResultRecord, qa=qa)
    ced = _date.fromisoformat(current_event_date) if current_event_date else None
    rows = compare_events(results, qa, current_event_date=ced,
                          stable_threshold=stable_threshold)
    out = write_records_csv(rows, Path(output), record_class=ComparisonRecord)
    click.echo(f"Written: {out}  ({len(rows)} comparison rows)")
    _render_qa(qa, report, fail_on)


@envmon.command("gw-level-summary")
@click.option("--elevations-csv", required=True, type=click.Path(exists=True),
              help="CSV of ElevationHistory rows.")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output GW level summary CSV path.")
@click.option("--event-date", required=True, type=IsoDate(),
              help="ISO date YYYY-MM-DD.")
@click.option("--toc-csv", default=None, type=click.Path(exists=True),
              help="Optional CSV with location_id,toc_elevation columns.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def gw_level_summary_cmd(elevations_csv, output, event_date, toc_csv,
                         report, fail_on):
    """Per-well GW level/DTW/trend summary from elevation history."""
    import csv as _csv
    from datetime import date as _date
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.common.schema.survey import ElevationHistory
    from autogis.core.envmon.gw_level_summary import (
        build_gw_level_summary, GWLevelRow)

    qa = QACollector()
    elevations = _read_records(elevations_csv, ElevationHistory, qa=qa)
    toc: dict = {}
    if toc_csv:
        with Path(toc_csv).open(newline="", encoding="utf-8-sig") as fh:
            for row in _csv.DictReader(fh):
                loc = (row.get("location_id") or "").strip()
                raw = (row.get("toc_elevation") or "").strip()
                # Empty -> no TOC for this well; "0" is a real datum, kept.
                if loc and raw != "":
                    try:
                        toc[loc] = float(raw)
                    except ValueError:
                        from autogis.core.common.qa import SEV_WARNING
                        qa.add(SEV_WARNING, "bad_toc_value",
                               f"{loc}: non-numeric toc_elevation {raw!r} "
                               f"ignored", location_id=loc)
    rows = build_gw_level_summary(
        elevations, toc, event_date=_date.fromisoformat(event_date), qa=qa)
    out = write_records_csv(rows, Path(output), record_class=GWLevelRow)
    click.echo(f"Written: {out}  ({len(rows)} well summary rows)")
    _render_qa(qa, report, fail_on)


@envmon.command("build-gwe-event")
@click.option("--water-levels", required=True, type=click.Path(exists=True),
              help="CSV of water-level rows (location_id,gwe_ft,dtw_ft,status,...).")
@click.option("--event-date", required=True, type=IsoDate(),
              help="ISO date YYYY-MM-DD.")
@click.option("--out", "out_path", required=True, type=click.Path(dir_okay=False),
              help="Output EnvWaterLevelEvent CSV path.")
@click.option("--exclude", default=None, type=click.Path(exists=True),
              help="Text file of location_ids to exclude from contouring.")
@click.option("--perched", default=None, type=click.Path(exists=True),
              help="Text file of perched/separate-zone location_ids.")
@click.option("--anomaly-stdev", default=3.0, type=click.FloatRange(min=0),
              help="Robust outlier threshold (modified z-score; default 3.0).")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def build_gwe_event_cmd(water_levels, event_date, out_path, exclude, perched,
                        anomaly_stdev, report, fail_on):
    """Tool 4.1: build the per-event GW-elevation contour layer with exclusion flags."""
    from autogis.core.envmon.build_gwe_event import (
        build_gwe_event, write_gwe_event)

    from autogis.core.common.qa import QACollector
    qa = QACollector()
    rows = _read_csv_rows(water_levels, qa=qa)
    result = build_gwe_event(
        rows, event_date=event_date,
        exclude_locations=_read_id_list(exclude),
        perched_locations=_read_id_list(perched),
        anomaly_stdev=anomaly_stdev, qa=qa)
    out = write_gwe_event(result, Path(out_path))
    click.echo(f"Written: {out}  ({result.contour_points} contour points, "
               f"{result.excluded} excluded, {result.anomalous} anomalous)")
    _render_qa(result.qa, report, fail_on)


@envmon.command("apply-screening")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV export of Env_AnalyticalResults.")
@click.option("--screening", "screening_path", required=True,
              type=click.Path(exists=True),
              help="Screening levels YAML: the canonical screening_levels.yaml, or "
                   "analyte -> matrix -> {unit, level, source}.")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output CSV path (updated records with ScreeningLevelUnits).")
@click.option("--site", "site_id", default="",
              help="Site ID stamped on the run-history record so event-status "
                   "can find this screening-evaluation run (without it the record "
                   "carries no site and the checker never matches it).")
@click.option("--event", "event_id", default="",
              help="Event ID label for event-status scoping. Matched verbatim "
                   "against `event-status --event-id`.")
@qa_report_options
def apply_screening_cmd(results_csv, screening_path, output, site_id, event_id,
                        report, fail_on):
    """Re-evaluate ExceedsScreeningLevel on result records (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord
    from autogis.core.common.config import ConfigError, load_raw_screening_levels
    from autogis.core.envmon.apply_screening import (
        ScreenedResultRecord, apply_screening_levels, from_canonical, is_canonical)

    qa = QACollector()
    results: list[AnalyticalResultRecord] = _read_records(results_csv, ScreenedResultRecord, qa=qa)
    screening = _read_yaml(screening_path)
    if is_canonical(screening):
        try:  # the shipped/canonical file shape, wrapped or not (#646)
            screening = from_canonical(load_raw_screening_levels(Path(screening_path)))
        except ConfigError as exc:
            raise click.ClickException(str(exc))
    updated = apply_screening_levels(results, screening, qa=qa)
    out = write_records_csv(updated, Path(output),
                            record_class=ScreenedResultRecord)
    click.echo(f"Written: {out}  ({len(updated)} record(s))")
    _render_qa(qa, report, fail_on)


@envmon.command("gw-contours")
@click.argument("site_config", type=click.Path(exists=True))
def gw_contours_cmd(site_config):
    """Tool 5: build groundwater contours (ArcGIS Pro)."""
    _guard("gw-contours")
    from autogis.core.envmon import groundwater_contours  # noqa: F401
    raise click.ClickException(
        "gw-contours runs inside ArcGIS Pro only. Use the GroundwaterContours "
        "tool in the .pyt toolbox."
    )


@envmon.command("run-gw-model-pipeline")
@click.argument("site_config", type=click.Path(exists=True))
def run_gw_model_pipeline_cmd(site_config):
    """RunFieldToGroundwaterModelPipeline: multi-model draft contours +
    leave-one-out cross-validation ranking (ArcGIS Pro)."""
    _guard("run-gw-model-pipeline")
    from autogis.core.envmon import gw_model_pipeline  # noqa: F401
    raise click.ClickException(
        "run-gw-model-pipeline runs inside ArcGIS Pro only. Use the "
        "RunGWModelPipeline tool in the .pyt toolbox."
    )


@envmon.command("approve-gw-model")
@click.option("--gdb", required=True, type=click.Path(),
              help="File geodatabase holding GW_ModelRun (schema >= 2.4).")
@click.option("--run-id", required=True, help="GW_ModelRun.RunID to approve.")
@click.option("--model", required=True,
              help="Model name to approve (must have been in the run; any "
                   "rank — hydro judgment trumps the metric).")
@click.option("--reviewer", required=True,
              help="Reviewer name or initials for the approval record.")
@click.option("--site", "site_id", default="",
              help="Site ID stamped on the run-history record so event-status "
                   "can match this approval to the site's groundwater-surface "
                   "artifact (run history is append-only — an untagged approval "
                   "is permanently unmatchable).")
@click.option("--event", "event_id", default="",
              help="Event ID label for event-status scoping. Matched verbatim "
                   "against `event-status --event-id`.")
def approve_gw_model_cmd(gdb, run_id, model, reviewer, site_id, event_id):
    """BuildGroundwaterSurfaceModel approval verb: record the
    hydrogeologist's model choice on a DRAFT run (ArcGIS Pro)."""
    _guard("approve-gw-model")
    from autogis.core.envmon.gw_model_pipeline import approve_gw_model
    if approve_gw_model(gdb, run_id, model, reviewer=reviewer):
        click.echo(f"Run {run_id}: ApprovedModel={model}, "
                   "ReviewStatus=APPROVED.")
    else:
        raise click.ClickException(
            f"Not approved: run {run_id!r} not found, {model!r} was not one "
            "of its models, or GW_ModelRun tables are missing (run "
            "upgrade-schema first).")


@envmon.command("condition-dem")
@click.option("--gdb", "gdb_path", required=True, type=click.Path(),
              help="File geodatabase path (ArcGIS Pro required).")
@click.option("--flight-id", required=True,
              help="Drone flight ID; its DroneFlights.DEMPath is conditioned.")
@click.option("--out-dir", required=True, type=click.Path(file_okay=False),
              help="Directory for the conditioned DEM and derived rasters.")
@click.option("--fill-voids", is_flag=False, flag_value=9, default=None,
              type=int, metavar="[MAX_PIXELS]",
              help="Void-fill nodata pixels. Bare flag = 9px kernel.")
@click.option("--smooth", is_flag=False, flag_value="median", default=None,
              type=click.Choice(["median"]),
              help="Smooth the DEM. Bare flag = median.")
@click.option("--with-slope", is_flag=True, default=False,
              help="Also derive a slope raster.")
@click.option("--with-contours", is_flag=True, default=False,
              help="Also derive a contour feature class.")
def condition_dem_cmd(gdb_path, flight_id, out_dir, fill_voids, smooth,
                      with_slope, with_contours):
    """DEMConditioningPipeline: void-fill/smooth a flight's DEM and derive
    hillshade/slope/contours (ArcGIS Pro)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.dem_conditioning import build_config, validate_config
    config = build_config(fill_voids=fill_voids, smooth=smooth,
                          with_slope=with_slope, with_contours=with_contours)
    qa = QACollector()
    validate_config(config, qa)
    if qa.records:
        raise click.ClickException("; ".join(r.message for r in qa.records))
    _guard("condition-dem")
    raise click.ClickException(
        "condition-dem runs inside ArcGIS Pro only. Use the ConditionDEM "
        "tool in the .pyt toolbox."
    )


@envmon.command("assess-surface-accuracy")
def assess_surface_accuracy_cmd():
    """Assess elevation surfaces at independent surveyed checkpoints in ArcGIS Pro."""
    _guard("assess-surface-accuracy")
    raise click.ClickException("Use AssessSurfaceAccuracy in the .pyt toolbox.")


@envmon.command("compare-drone-surfaces")
@click.option("--gdb", "gdb_path", required=True, type=click.Path(),
              help="File geodatabase path (ArcGIS Pro required).")
@click.option("--primary-product-id", required=True,
              help="DroneProductRegistry product ID of the DEM to evaluate.")
@click.option("--baseline-product-id", default=None,
              help="Baseline: another DroneProductRegistry product ID "
                   "(prior-flight DEM, raw or conditioned).")
@click.option("--baseline-landxml", default=None, type=click.Path(exists=True),
              help="Baseline: a LandXML design-surface file.")
@click.option("--lod-threshold-ft", type=click.FloatRange(min=0), default=0.2,
              show_default=True,
              help="Elevation diff magnitude above which a cell counts as change.")
@click.option("--diff-raster-out", "diff_raster_out", default=None,
              type=click.Path(),
              help="Optional: persist the (primary - baseline) diff raster "
                   "here so the change can be mapped. Two-DEM baseline only.")
def compare_drone_surfaces_cmd(gdb_path, primary_product_id,
                               baseline_product_id, baseline_landxml,
                               lod_threshold_ft, diff_raster_out):
    """CompareDroneSurfaces: raster-diff a drone DEM against a prior flight
    or a LandXML design surface (ArcGIS Pro)."""
    from autogis.core.envmon.compare_drone_surfaces import (
        validate_baseline_args, validate_diff_output)
    try:
        validate_baseline_args(baseline_product_id, baseline_landxml)
        validate_diff_output(diff_raster_out, baseline_landxml)
    except ValueError as exc:
        raise click.ClickException(str(exc))
    _guard("compare-drone-surfaces")
    from autogis.core.envmon import compare_drone_surfaces  # noqa: F401  (arcpy path)
    raise click.ClickException(
        "compare-drone-surfaces runs inside ArcGIS Pro only. Use the "
        "CompareDroneSurfaces tool in the .pyt toolbox."
    )


def _refuse_report_selection(qa, out, report, error):
    """Fail the requested QA report and leave any earlier output intact."""
    from autogis.core.common.qa import SEV_ERROR

    qa.add(SEV_ERROR, "report_selection_refused", str(error))
    if Path(out).is_file():
        qa.add(SEV_ERROR, "report_stale_output",
               f"{out} belongs to an earlier run and does not reflect this input. "
               "The file was left in place.")
    _render_qa(qa, report, "warning")


@envmon.command("build-max-result-dataset")
@click.option("--results", "results_path", required=True, type=click.Path(exists=True))
@click.option("--screening-levels", "sl_path", default=None, type=click.Path(exists=True))
@click.option("--analytes", default=None)
@click.option("--wells", default=None)
@click.option("--date-from", default=None)
@click.option("--date-to", default=None)
@click.option("--include-nd", is_flag=True, default=False)
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
def build_max_result_dataset_cmd(results_path, sl_path, analytes, wells,
                                  date_from, date_to, include_nd, out, report):
    """Build max-detected dataset across all events (headless)."""
    from autogis.core.envmon.max_result_dataset import (
        build_max_result_dataset, write_max_result_csv)
    from autogis.core.common.qa import QACollector
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    from autogis.core.envmon.report_input import SCREEN_UNIT

    qa = QACollector()
    rows = _read_csv_rows(results_path, qa=qa)
    try:
        sl = load_flat_screening_levels(
            Path(sl_path), unit=SCREEN_UNIT, preserve_precision=True) if sl_path else None
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    try:
        records = build_max_result_dataset(
            rows, screening_levels=sl,
            analytes=[a.strip() for a in analytes.split(",")] if analytes else None,
            wells=[w.strip() for w in wells.split(",")] if wells else None,
            date_from=date_from, date_to=date_to, include_nd=include_nd, qa=qa,
        )
    except ValueError as exc:
        return _refuse_report_selection(qa, out, report, exc)
    write_max_result_csv(records, Path(out))
    exceed = sum(1 for r in records if r.has_exceedance)
    click.echo(f"Records: {len(records)}  Exceedances: {exceed}  Output: {out}")
    _render_qa(qa, report, "warning")


@envmon.command("build-compliance-table")
@click.option("--results", "results_path", required=True, type=click.Path(exists=True))
@click.option("--screening-levels", "sl_path", default=None, type=click.Path(exists=True))
@click.option("--analytes", default=None)
@click.option("--date-from", default=None)
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
def build_compliance_table_cmd(results_path, sl_path, analytes, date_from, out, report):
    """Build cross-event compliance summary matrix + detail workbook (headless)."""
    from autogis.core.envmon.compliance_summary import (
        build_compliance_summary, write_compliance_workbook)
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    from autogis.core.envmon.report_input import SCREEN_UNIT

    from autogis.core.common.qa import QACollector
    qa = QACollector()
    rows = _read_csv_rows(results_path, qa=qa)
    try:
        sl = load_flat_screening_levels(
            Path(sl_path), unit=SCREEN_UNIT, preserve_precision=True) if sl_path else None
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    analyte_list = [a.strip() for a in analytes.split(",")] if analytes else None
    try:
        result = build_compliance_summary(rows, screening_levels=sl,
                                          analytes=analyte_list,
                                          date_from=date_from, qa=qa)
    except ValueError as exc:
        return _refuse_report_selection(qa, out, report, exc)
    write_compliance_workbook(result, Path(out))
    click.echo(f"Wells: {result.well_count}  Analytes: {result.analyte_count}  "
               f"With exceedances: {result.locations_with_exceedances}  Output: {out}")
    _render_qa(result.qa, report, "warning")


@envmon.command("estimate-gw-flow-direction")
@click.option("--wells-csv", required=True, type=click.Path(exists=True),
              help="CSV with columns: well_id, easting, northing, gwe_ft.")
@click.option("--site-id", required=True, help="Site identifier.")
@click.option("--event-date", required=True, type=IsoDate(),
              help="Event date YYYY-MM-DD (metadata only; not used in math).")
@click.option("--run-id", default=None,
              help="Run identifier; auto-generated UUID4 if omitted.")
@click.option("--output", default=None, type=click.Path(dir_okay=False),
              help="Write GWFlowResult to this CSV path (one-row output).")
@click.option("--report", default=None, type=click.Path(),
              help="Write QA report (.csv / .json / .md).")
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error", show_default=True)
def estimate_gw_flow_direction_cmd(wells_csv, site_id, event_date, run_id,
                                    output, report, fail_on):
    """Tool 4.3: estimate GW flow direction and gradient (DRAFT) from well GWEs.

    Fits a least-squares plane h = a·E + b·N + c to 3+ well water levels and
    derives hydraulic gradient magnitude and flow azimuth (degrees from N, CW).
    Outputs are always DRAFT_REVIEW_REQUIRED.
    """
    import csv as _csv
    from dataclasses import asdict
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.estimate_gw_flow_direction import (
        parse_wells_csv, estimate_gw_flow_direction,
    )

    try:
        wells = parse_wells_csv(Path(wells_csv))
    except (OSError, UnicodeDecodeError, _csv.Error) as exc:  # before ValueError
        raise click.ClickException(f"cannot read {wells_csv}: {exc}")
    except ValueError as exc:  # message already names the file and line
        raise click.ClickException(str(exc))
    qa = QACollector()
    result = estimate_gw_flow_direction(
        wells,
        run_id=run_id,
        site_id=site_id,
        event_date=event_date,
        qa=qa,
    )

    click.echo(
        f"Flow azimuth: {result.flow_azimuth_deg:.1f} deg  "
        f"Gradient: {result.gradient_magnitude:.6f} ft/ft  "
        f"Method: {result.method}  "
        f"Status: {result.qa_status}  [DRAFT_REVIEW_REQUIRED]"
    )

    if output:
        p = Path(output)
        p.parent.mkdir(parents=True, exist_ok=True)
        d = asdict(result)
        d["well_ids"] = ",".join(result.well_ids)
        with p.open("w", newline="", encoding="utf-8") as fh:
            w = _csv.DictWriter(fh, fieldnames=list(d.keys()))
            w.writeheader()
            w.writerow(d)
        click.echo(f"Result written: {output}")

    _render_qa(qa, report, fail_on)


@envmon.command("evaluate-gw-models")
@click.option("--observations", "observations_csv", required=True,
              type=click.Path(exists=True),
              help="Wide CSV: well_id, observed_ft, one column per model.")
@click.option("--tolerance-ft", type=click.FloatRange(min=0), default=0.5, show_default=True,
              help="Absolute error threshold for the percent-within-tolerance stat.")
@click.option("--output", default=None, type=click.Path(dir_okay=False),
              help="Optional CSV path for per-model ranked results.")
@qa_report_options
def evaluate_gw_models_cmd(observations_csv, tolerance_ft, output, report, fail_on):
    """Cross-validate interpolation model predictions against observed values."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.evaluate_gw_models import (
        evaluate_gw_models,
        read_gw_model_csv,
        write_model_stats_csv,
    )

    observations = read_gw_model_csv(Path(observations_csv))
    qa = QACollector()
    stats = evaluate_gw_models(observations, tolerance_ft=tolerance_ft, qa=qa)

    for s in stats:
        click.echo(f"  #{s.rank} {s.model_name}: RMSE={s.rmse:.4f} ft  "
                   f"MAE={s.mae:.4f} ft  bias={s.mean_error:+.4f} ft  "
                   f"{s.pct_within_tolerance:.1f}% within {tolerance_ft} ft")

    if output:
        write_model_stats_csv(stats, Path(output))
        click.echo(f"Results written: {output}")

    _render_qa(qa, report, fail_on)


@envmon.command("build-dashboard-data-mart")
@click.argument("gdb", type=click.Path())
@click.option("--site", "site_id", required=True)
@click.option("--event", "event_id", required=True)
@click.option("--prior-event", "prior_event_id", default=None)
@click.option("--export-dir", default=None, type=click.Path(file_okay=False),
              help="Also write one <TableName>.json file per Dash_* table for "
                   "'agol refresh-dashboard --mart-dir'.")
def build_dashboard_data_mart_cmd(gdb, site_id, event_id, prior_event_id,
                                  export_dir):
    """Tool 6.7: rebuild Dash_* tables and optionally export refresh JSON."""
    _guard("build-dashboard-data-mart")
    from autogis.core.envmon.dashboard_data_mart import build_dashboard_data_mart
    summary = build_dashboard_data_mart(gdb, site_id, event_id,
                                        prior_event_id=prior_event_id,
                                        export_dir=export_dir)
    for table, n in summary.row_counts.items():
        click.echo(f"{table}: {n} row(s)")
    click.echo(f"Updated {len(summary.tables_updated)} table(s) "
               f"for {site_id}/{event_id}.")
    if export_dir:
        click.echo(f"Exported {len(summary.tables_updated)} JSON file(s) "
                   f"to {export_dir}.")


@envmon.command("build-exceedance-event")
@click.option("--results", "results_path", required=True, type=click.Path(exists=True))
@click.option("--screening-levels", "sl_path", required=True, type=click.Path(exists=True))
@click.option("--rule", default="max_exceedance_per_location",
              type=click.Choice(["max_exceedance_per_location", "latest_per_location",
                                 "specific_event_date", "date_range_latest"]))
@click.option("--event-date", default=None)
@click.option("--date-from", default=None)
@click.option("--date-to", default=None)
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
def build_exceedance_event_cmd(results_path, sl_path, rule, event_date,
                               date_from, date_to, out, report):
    """Build exceedance event dataset with ratio/tier enrichment (headless)."""
    from autogis.core.envmon.build_exceedance_event import (
        build_exceedance_event, write_exceedance_event_csv)
    from autogis.core.common.qa import QACollector
    from autogis.core.common.config import ConfigError, load_flat_screening_levels
    from autogis.core.envmon.report_input import SCREEN_UNIT

    qa = QACollector()
    rows = _read_csv_rows(results_path, qa=qa)
    try:
        sl = load_flat_screening_levels(Path(sl_path), unit=SCREEN_UNIT, preserve_precision=True)
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    date_range = (date_from, date_to) if (date_from and date_to) else None
    try:
        records = build_exceedance_event(
            rows, sl, rule=rule, event_date=event_date,
            date_range=date_range, qa=qa)
    except ValueError as exc:
        return _refuse_report_selection(qa, out, report, exc)
    write_exceedance_event_csv(records, Path(out))
    exceed = sum(1 for r in records if r.has_exceedance)
    click.echo(f"Records: {len(records)}  Exceedances: {exceed}  Output: {out}")
    _render_qa(qa, report, "warning")


@envmon.command("build-conc-surface")
@click.option("--results", "results_csv", required=True,
              type=click.Path(exists=True),
              help="AnalyticalResultRecord CSV (canonical-read applied here).")
@click.option("--coords", "coords_csv", required=True,
              type=click.Path(exists=True),
              help="location_id,x,y CSV.")
@click.option("--analyte", required=True,
              help="AnalyteCanonicalName — one surface per analyte "
                   "(ADR-0085 decision 5).")
@click.option("--site", "site_id", required=True, help="Site ID.")
@click.option("--event-date", required=True, type=IsoDate(),
              help="Event date YYYY-MM-DD (raster naming + registry row).")
@click.option("--nondetect-rule",
              type=click.Choice(["exclude", "half_rl", "use_rl", "use_zero"]),
              default="exclude", show_default=True,
              help="Numeric substitution for nondetects (ADR-0085 "
                   "decision 4).")
@click.option("--unit", "surface_unit", default="ug/L", show_default=True,
              type=SuggestedChoice(sorted(UNIT_REGISTRY)),
              help="Declared surface unit (ADR-0022 registry); every "
                   "result/RL/DL is normalized into it, rows with unknown "
                   "or cross-dimension units are excluded with a warning.")
@click.option("--matrix", default=None,
              type=SuggestedChoice(sorted(KNOWN_MATRICES) + ["SED", "SW"]),
              help="Optional Matrix filter (e.g. GW); rows outside it are "
                   "excluded.")
@click.option("--method", type=click.Choice(["IDW", "EBK"]), default="IDW",
              show_default=True,
              help="IDW needs Spatial Analyst; EBK needs Geostatistical "
                   "Analyst and also writes a standard-error raster.")
@click.option("--gdb", default=None, type=click.Path(),
              help="File geodatabase for the Draft_ raster(s) + "
                   "Env_SurfaceRegistry rows (ArcGIS Pro). Required unless "
                   "--dry-run.")
@click.option("--boundary-fc", default=None,
              help="Site-boundary polygon feature class: clip the surface "
                   "(requires --gdb).")
@click.option("--cell-size", type=float, default=None,
              help="Raster cell size (default: extent/250).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Collect and print the interpolation points headlessly; "
                   "no arcpy, no writes.")
@qa_report_options
def build_conc_surface_cmd(results_csv, coords_csv, analyte, site_id,
                           event_date, nondetect_rule, surface_unit, matrix,
                           method, gdb, boundary_fc, cell_size, dry_run,
                           report, fail_on):
    """BuildAnalyticalConcentrationSurface: DRAFT interpolated concentration
    raster for one analyte (Phase-5 slice 2, ADR-0085).

    Point collection (nondetect policy included) is headless; the
    interpolate/clip/write stage runs inside ArcGIS Pro only.
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.concentration_surface import (
        build_concentration_surface, collect_concentration_points,
    )

    if boundary_fc and not gdb:
        raise click.UsageError("--boundary-fc requires --gdb.")
    if not dry_run and not gdb:
        raise click.UsageError("Provide --gdb, or use --dry-run for the "
                               "headless point preview.")
    if gdb and not dry_run:
        _guard("build-conc-surface")

    # Validate the unit up front and narrowly: collect_concentration_points
    # also raises ValueError for malformed --coords rows, and a blanket
    # "Invalid value for --unit" would send the operator to fix the wrong
    # option (codex review). Same registry check the core function runs.
    from autogis.core.common.units import normalize_unit
    if normalize_unit(surface_unit) is None:
        raise click.BadParameter(
            f"not in the ADR-0022 unit registry: {surface_unit!r}",
            param_hint="--unit")

    qa = QACollector()
    try:
        points = collect_concentration_points(
            Path(results_csv), Path(coords_csv), site_id=site_id,
            event_date=event_date, analyte=analyte,
            nondetect_rule=nondetect_rule, surface_unit=surface_unit,
            matrix=matrix, qa=qa)
    except ValueError as exc:
        # remaining ValueErrors (coords parse, date shape) still get a clean
        # message instead of a traceback, just not blamed on --unit
        raise click.ClickException(str(exc))
    click.echo(f"[DRAFT] {len(points)} interpolation point(s) for {analyte} "
               f"({surface_unit}, nondetect_rule={nondetect_rule})")
    if dry_run:
        for loc, x, y, v in points:
            click.echo(f"  {loc}: ({x}, {y}) = {v}")
    else:
        summary = build_concentration_surface(
            Path(gdb), site_id, event_date, analyte, points, qa,
            method=method, nondetect_rule=nondetect_rule,
            surface_unit=surface_unit,
            cell_size=cell_size, boundary_fc=boundary_fc)
        if summary["skipped"]:
            click.echo("WARNING: surface skipped — see QA report.")
        else:
            for rtype, name in summary["rasters"].items():
                click.echo(f"Written {gdb}/{name} ({rtype}, DRAFT)")

    _render_qa(qa, report, fail_on)
