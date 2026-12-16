"""Commands whose tool-registry domain is ``qa``
(``autogis envmon list-tools --domain qa``); see ADR-0143.
"""

import json
import os
import uuid
from datetime import datetime as _dt
from pathlib import Path

import click

from autogis.adapters.param_types import IsoDate, SuggestedChoice, XorOption
from autogis.runtime.capabilities import TOOL_REGISTRY
from autogis.adapters.cli._shared import (
    _guard,
    _load_json_option,
    _read_csv_rows,
    _read_records,
    _read_tracker_or_fail,
    _read_yaml,
    _render_qa,
    envmon,
    qa_report_options,
)


@envmon.command("validate-units")
@click.option("--analytes", required=True, type=click.Path(exists=True),
              help="Analyte dictionary (provides default_units_by_matrix).")
@click.option("--screening", required=True, type=click.Path(exists=True),
              help="Screening levels file.")
@click.option("--report", default=None, type=click.Path(),
              help="Write report to PATH (.md/.json/.csv by extension).")
@click.option("--fail-on", type=click.Choice(["error", "warning"]), default="error")
def validate_units_cmd(analytes, screening, report, fail_on):
    """Tool: validate analyte/screening units for convertibility (headless)."""
    from autogis.core.envmon.validate_units import validate_units_config

    qa = validate_units_config(Path(analytes), Path(screening))
    _render_qa(qa, report, fail_on)


@envmon.command("reconcile-locations")
@click.argument("site_config", type=click.Path(exists=True))
@click.argument("workbook", type=click.Path(exists=True))
@click.option("--profile", "profile_path", required=True,
              type=click.Path(exists=True), help="Parser profile for the workbook.")
@click.option("--wells-csv", default=None, type=click.Path(exists=True),
              cls=XorOption, xor_with="gdb",
              help="CSV of well IDs (headless). Mutually exclusive with --gdb.")
@click.option("--gdb", is_flag=True, default=False,
              cls=XorOption, xor_with="wells_csv",
              help="Read wells from the site GDB (ArcGIS Pro only; use the .pyt).")
@click.option("--threshold", type=click.FloatRange(min=0.0, max=1.0),
              default=0.8, show_default=True)
@qa_report_options
def reconcile_locations_cmd(site_config, workbook, profile_path, wells_csv, gdb,
                            threshold, report, fail_on):
    """Tool: pre-flight check that workbook location IDs match the well layer.

    SITE_CONFIG is not read by the headless (--wells-csv) check itself: it
    supplies run-history site identity (ADR-0076), and the .pyt twin reads it
    for the GDB well layer.
    """
    from autogis.core.common.config import ConfigError, ParserProfile
    from autogis.core.envmon.excel_profile_reader import ProfileWorkbookReader
    from autogis.core.envmon.reconcile_locations import (
        extract_location_ids, read_well_ids_csv, reconcile, reconcile_to_qa)

    if gdb:
        _guard("reconcile-locations")
        raise click.ClickException(
            "reconcile-locations --gdb runs inside ArcGIS Pro only. Use the "
            "ReconcileSampleLocations tool in the .pyt toolbox, or pass "
            "--wells-csv for a headless check.")
    if not wells_csv:
        raise click.ClickException("provide --wells-csv PATH (headless) or "
                                   "--gdb (ArcGIS Pro).")

    try:
        profile = ParserProfile.load(Path(profile_path))
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    try:
        reader = ProfileWorkbookReader(Path(workbook), profile)
    except Exception as exc:  # the reader's own open guard is this broad too
        raise click.ClickException(f"cannot open workbook {workbook}: {exc}")
    workbook_ids = extract_location_ids(reader, profile)
    try:
        well_ids = read_well_ids_csv(Path(wells_csv))
    except (OSError, UnicodeDecodeError) as exc:
        raise click.ClickException(f"cannot read {wells_csv}: {exc}")

    result = reconcile(workbook_ids, well_ids, threshold=threshold)
    qa = reconcile_to_qa(result)
    # expected_sheet_missing lives on the reader's QA; dropping it let a
    # workbook without the profile's sheets report PASS.
    qa.records = reader.qa.records + qa.records
    _render_qa(qa, report, fail_on)


@envmon.command("evaluate-rpd-qa")
@click.option("--samples-csv", required=True, type=click.Path(exists=True),
              help="CSV export of Env_Samples.")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV export of Env_AnalyticalResults.")
@click.option("--batch-id", default="MANUAL", show_default=True,
              help="Import batch ID label for output records.")
@qa_report_options
def evaluate_rpd_qa_cmd(samples_csv, results_csv, batch_id, report, fail_on):
    """Tool: compute RPD for EDD duplicate samples and emit QA records."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.gdb_schema import SampleRecord, AnalyticalResultRecord
    from autogis.core.envmon.evaluate_rpd_qa import evaluate_duplicate_rpd

    qa = QACollector()
    samples = _read_records(samples_csv, SampleRecord, qa=qa)
    results = _read_records(results_csv, AnalyticalResultRecord, qa=qa)
    site_id = samples[0].SiteID if samples else "UNKNOWN"
    evaluate_duplicate_rpd(samples, results, site_id, batch_id, qa)
    _render_qa(qa, report, fail_on)


@envmon.command("evaluate-readiness")
@click.option("--site-id", required=True, help="Site ID to check.")
@click.option("--run-history", required=True, type=click.Path(),
              help="run_history.csv path (need not exist; treated as empty if absent).")
@click.option("--event-id", default=None, help="Event ID filter (optional).")
@click.option("--required-tool", "required_tools", multiple=True,
              type=SuggestedChoice(sorted(t.command for t in TOOL_REGISTRY)),
              help="Tool name that must have succeeded (repeatable).")
@click.option("--qa-report", default=None, type=click.Path(exists=False),
              help="QA CSV from a previous import (checked for ERROR rows).")
@click.option("--figure-spec", default=None, type=click.Path(exists=False),
              help="Figure spec YAML to validate.")
@qa_report_options
def evaluate_readiness_cmd(site_id, run_history, event_id, required_tools,
                           qa_report, figure_spec, report, fail_on):
    """Tool: report-readiness gate — checks required tools ran successfully."""
    from autogis.core.common.run_history import RunHistory
    from autogis.core.envmon.evaluate_readiness import evaluate_readiness

    history = RunHistory(Path(run_history))
    qa = evaluate_readiness(
        site_id=site_id,
        event_id=event_id,
        run_history=history,
        required_tools=list(required_tools),
        qa_csv=Path(qa_report) if qa_report else None,
        figure_spec_path=Path(figure_spec) if figure_spec else None)
    _render_qa(qa, report, fail_on)


@envmon.command("identify-data-gaps")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV export of Env_AnalyticalResults.")
@click.option("--schedule", required=True, type=click.Path(exists=True),
              help="Expected-schedule YAML (wells + required_analytes).")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output data-gap CSV path.")
@click.option("--event-date", default=None, type=IsoDate(),
              help="ISO date YYYY-MM-DD.")
@click.option("--event-window-days", default=30, type=click.IntRange(min=0))
@click.option("--dry-wells", default=None, type=click.Path(exists=True),
              help="Optional CSV: location_id,reason.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def identify_data_gaps_cmd(results_csv, schedule, output, event_date,
                           event_window_days, dry_wells, report, fail_on):
    """Tool 4.10: report missing wells/analytes vs an expected schedule."""
    import csv as _csv
    from datetime import date as _date
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord
    from autogis.core.envmon.data_gaps import identify_data_gaps, DataGapRecord

    qa = QACollector()
    results = _read_records(results_csv, AnalyticalResultRecord, qa=qa)
    sched = _read_yaml(schedule)
    dry: dict = {}
    if dry_wells:
        with Path(dry_wells).open(newline="", encoding="utf-8-sig") as fh:
            for row in _csv.DictReader(fh):
                dry[row["location_id"]] = row.get("reason", "")
    gaps = identify_data_gaps(
        results, sched,
        event_date=_date.fromisoformat(event_date) if event_date else None,
        window_days=event_window_days, dry_wells=dry, qa=qa)
    out = write_records_csv(gaps, Path(output), record_class=DataGapRecord)
    click.echo(f"Written: {out}  ({len(gaps)} gap rows)")
    _render_qa(qa, report, fail_on)


@envmon.command("compare-schedule-vs-actual")
@click.option("--schedule", "schedule_path", required=True,
              type=click.Path(exists=True),
              help="Schedule YAML file (site_id, wells, required_analytes).")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV of AnalyticalResultRecord rows.")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output CSV path for gap/excess report.")
@click.option("--event-date", default=None, type=IsoDate(),
              help="Event date ISO (YYYY-MM-DD); inferred from results if omitted.")
@click.option("--window-days", type=click.IntRange(min=0), default=30, show_default=True,
              help="Include results within this many days before event-date.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]), default="error",
              show_default=True)
def compare_schedule_vs_actual_cmd(
    schedule_path, results_csv, output, event_date, window_days, report, fail_on
):
    """Compare scheduled monitoring wells/analytes vs actual results (headless)."""
    from datetime import date as _date
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord
    from autogis.core.envmon.schedule_vs_actual import (
        compare_schedule_vs_actual,
        load_schedule_yaml,
        write_gap_csv,
    )

    schedule = load_schedule_yaml(Path(schedule_path))
    qa = QACollector()
    results = _read_records(results_csv, AnalyticalResultRecord, qa=qa)
    event_dt = _date.fromisoformat(event_date) if event_date else None

    rows = compare_schedule_vs_actual(
        results, schedule,
        event_date=event_dt,
        window_days=window_days,
        qa=qa,
    )
    write_gap_csv(rows, Path(output))
    click.echo(f"Written: {output}  ({len(rows)} record(s))")

    n_missing = sum(1 for r in rows if r.Status == "MISSING")
    n_unexpected = sum(1 for r in rows if r.Status == "UNEXPECTED")
    click.echo(f"  MISSING: {n_missing}  UNEXPECTED: {n_unexpected}")

    _render_qa(qa, report, fail_on)


def _self_log_event_status(site_id, event_id, *, status, outputs, message):
    """Write event-status's own RunRecord (it is in _SELF_LOGGING_COMMANDS).

    A status check that *finds* stale artifacts did not *fail*, so classification
    completing records status='success' with the state counts as outputs
    regardless of the semantic exit code; a genuine crash records 'error' (ADR-
    0093), and --accept records its own run so the only mutating mode is audited.
    Best-effort; observability never alters the command. Honors the same
    AUTOGIS_RUN_HISTORY destination ('off' disables) the auto-recorder uses, so it
    stays independent of the --run-history read target.
    """
    try:
        dest = os.environ.get("AUTOGIS_RUN_HISTORY", "")
        if dest.lower() == "off":
            return
        from autogis.core.common.run_history import RunHistory, RunRecord
        now = _dt.now()
        RunHistory(Path(dest) if dest else Path.cwd() / "run_history.csv").write(
            RunRecord(
                run_id=str(uuid.uuid4()), tool_name="event-status",
                site_id=site_id, event_id=event_id, started_at=now,
                finished_at=now, status=status, inputs={}, outputs=outputs,
                qa_count_error=0, qa_count_warning=0, qa_count_info=0,
                message=message))
    except Exception:
        pass


@envmon.command("event-status")
@click.option("--site-id", required=True, help="Site ID.")
@click.option("--event-id", required=True, help="Event ID.")
@click.option("--run-history", "run_history_path", default="run_history.csv",
              show_default=True, type=click.Path(),
              help="run_history.csv the producers wrote (need not exist).")
@click.option("--source-registry", "registry_path", default="source_docs.csv",
              show_default=True, type=click.Path(),
              help="Source/baseline registry CSV (need not exist).")
@click.option("--workbook", default=None, type=click.Path(),
              help="Current input workbook path.")
@click.option("--site-config", default=None, type=click.Path(),
              help="Current site config YAML path.")
@click.option("--screening", "screening_path", default=None,
              type=click.Path(), help="Current screening levels YAML path.")
@click.option("--figure-spec", "figure_spec_path", default=None,
              type=click.Path(), help="Current figure spec YAML path.")
@click.option("--reviewer-tracker", "tracker_path", default=None,
              type=click.Path(exists=True, dir_okay=False),
              help="Reviewer-comment tracker CSV (awaiting-review signal). "
                   "Validated to exist: unlike the --workbook/--screening inputs "
                   "(a missing one is a classified 'stale' cause), a missing "
                   "tracker would silently read as zero open comments = approved, "
                   "so a bad path is a usage error (exit 2), not a false pass.")
@click.option("--accept", is_flag=True, default=False,
              help="Record current input hashes as the baseline, then exit. "
                   "Accept the blessed inputs, then (re)build; producers must "
                   "post-date the accept to read current. Classifies nothing.")
@click.option("--format", "fmt", type=click.Choice(["table", "json"]),
              default="table", show_default=True)
def event_status_cmd(site_id, event_id, run_history_path, registry_path,
                     workbook, site_config, screening_path, figure_spec_path,
                     tracker_path, accept, fmt):
    """Tool (roadmap Phase 2): classify each event artifact current/stale/
    missing/failed/awaiting-review, naming the upstream change (ADR-0093).

    Read-only w.r.t. production data. Compares current input hashes against
    accepted baselines plus the run/registry ledgers. Record the baseline with
    --accept, then (re)build: a producer run must post-date the latest --accept
    to read current; re-accept when an input changes and rebuild the affected
    artifacts. Exit codes: 0 current, 3 stale, 4 missing, 5 failed,
    6 awaiting-review (worst state wins by failed>missing>stale>awaiting>current).
    Closed-world: only declared inputs and registered instances are classified.
    Event scoping: producers that record no event id are matched by latest run at
    the site (ADR-0093 ceiling) — intended for the active event.
    """
    import json as _json
    from datetime import datetime
    from autogis.core.common.run_history import RunHistory
    from autogis.core.envmon.source_registry import SourceRegistry
    from autogis.core.envmon import event_status as es

    inputs = {
        "workbook": Path(workbook) if workbook else None,
        "site-config": Path(site_config) if site_config else None,
        "screening": Path(screening_path) if screening_path else None,
        "figure-spec": Path(figure_spec_path) if figure_spec_path else None,
    }
    registry = SourceRegistry(Path(registry_path))

    try:
        if accept:
            # --accept is a mutating path (it appends baseline rows), so it must
            # sit INSIDE this crash-logger too (codex PR#267 P2): a raise here
            # -- e.g. a registry path that is a directory -> PermissionError --
            # would otherwise return zero RunRecords, breaking ADR-0093's audit
            # contract. Partial appends need no rollback: the registry is
            # append-only and _latest_baseline is last-row-wins, so a re-`--accept`
            # after the fix fully supersedes, and the interim reads stale (safe).
            # Local naive stamp to match run_history's finished_at convention
            # (RecordingCommand uses _dt.now()); a UTC stamp would skew the
            # baseline-vs-build comparison in every non-UTC timezone.
            now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
            recorded = es.accept_baseline(site_id=site_id, event_id=event_id,
                                          inputs=inputs, source_registry=registry,
                                          now=now)
            click.echo(f"Accepted baseline for {site_id}/{event_id}: "
                       + (", ".join(recorded) or "(no input files supplied)"))
            _self_log_event_status(site_id, event_id, status="success",
                                   outputs={"accepted": recorded},
                                   message="baseline accepted")
            return

        history = RunHistory(Path(run_history_path))
        open_review = 0
        if tracker_path:  # existence validated at parse (click.Path(exists=True))
            from autogis.core.common.qa import QACollector
            tracker_qa = QACollector()   # a non-UTF-8 tracker is read with a warning
            open_review = sum(1 for c in _read_tracker_or_fail(tracker_path, tracker_qa)
                              if c.status in ("OPEN", "IN_REVIEW"))
            for r in tracker_qa.records:
                click.echo(f"Warning: {r.message}", err=True)
        report = es.classify_event(
            site_id=site_id, event_id=event_id, inputs=inputs,
            run_history=history, source_registry=registry,
            open_review_count=open_review)
        if fmt == "json":
            click.echo(_json.dumps(report.as_dict(), indent=2))
        else:
            click.echo(es.render_table(report))
    except BaseException as exc:  # self-log the crash, then let it propagate
        _self_log_event_status(site_id, event_id, status="error", outputs={},
                               message=f"{type(exc).__name__}: {exc}")
        raise

    _self_log_event_status(site_id, event_id, status="success",
                           outputs=report.summary,
                           message=f"worst={report.worst_state}")
    code = report.exit_code()
    if code:
        raise SystemExit(code)


@envmon.command("validate-db")
@click.argument("gdb", type=click.Path())
@click.option("--analytes", default=None, type=click.Path(exists=True),
              help="Analyte dictionary YAML (enables analyte-name QA checks).")
@qa_report_options
def validate_db_cmd(gdb, analytes, report, fail_on):
    """Tool 8: validate the GDB schema and cross-table integrity (ArcGIS Pro)."""
    _guard("validate-db")
    from autogis.core.common.config import ConfigError, load_analyte_dictionary
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.validate_database import validate_database

    analyte_dict = {}
    if analytes:
        try:
            analyte_dict = load_analyte_dictionary(Path(analytes)) or {}
        except ConfigError as exc:  # #639
            raise click.ClickException(str(exc))
    qa = QACollector()
    validate_database(Path(gdb), qa, analyte_dict)
    _render_qa(qa, report, fail_on)


@envmon.command("evaluate-rpd")
@click.argument("workbook", type=click.Path(exists=True))
@click.argument("profile", type=click.Path(exists=True))
@click.option("--site", "site_id", required=True)
@click.option("--batch-id", default="", show_default=True)
@click.option("--threshold", type=click.FloatRange(min=0), default=30.0, show_default=True,
              help="RPD exceedance threshold (pct, default 30).")
@qa_report_options
def evaluate_rpd_cmd(workbook, profile, site_id, batch_id, threshold, report, fail_on):
    """Evaluate field duplicate RPD values against a threshold (headless)."""
    from autogis.core.common.config import ConfigError, ParserProfile
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.normalize_rpd import normalize_rpd_table
    from autogis.core.envmon.evaluate_rpd import evaluate_rpd_records, rpd_to_qa
    try:
        parser = ParserProfile.load(Path(profile))
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    qa_import = QACollector()
    records = normalize_rpd_table(Path(workbook), parser, site_id, batch_id, qa_import)
    result = evaluate_rpd_records(records, rpd_threshold_pct=threshold)
    qa = rpd_to_qa(result)
    qa.records = qa_import.records + qa.records
    _render_qa(qa, report, fail_on)

# reconcile-event: exit 2 = event does not reconcile (residual/needs_review),
# distinct from exit 1 (QA fail-on breach) — same convention as _COC_DISCREPANCY_EXIT.
_RECONCILE_EVENT_DISCREPANCY_EXIT = 2


@envmon.command("reconcile-survey123-lab")
@click.option("--survey", "survey_csv", required=True, type=click.Path(exists=True),
              help="Survey123 export CSV.")
@click.option("--edd", "edd_path", required=True, type=click.Path(exists=True),
              help="Lab EDD CSV or XLSX.")
@click.option("--edd-profile", "profile_path", required=True, type=click.Path(exists=True),
              help="Lab EDD profile YAML.")
@click.option("--site", "site_id", required=True,
              help="Site identifier stamped into run-history audit records "
                   "(ADR-0076); not read by the reconciliation itself.")
@click.option("--threshold", type=click.FloatRange(min=0.0, max=1.0),
              default=0.85, show_default=True)
@qa_report_options
def reconcile_survey123_lab_cmd(survey_csv, edd_path, profile_path, site_id,
                                threshold, report, fail_on):
    """Pre-production: reconcile Survey123 field submissions vs lab EDD (headless)."""
    from autogis.core.envmon.reconcile_survey123_lab import (
        load_survey123_csv, reconcile_field_lab, reconcile_to_qa)
    from autogis.core.common.config import ConfigError, ParserProfile
    from autogis.core.envmon.edd_importer import extract_sample_roster

    field_samples = load_survey123_csv(Path(survey_csv))
    try:
        profile = ParserProfile.load(Path(profile_path))
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    lab_samples = extract_sample_roster(Path(edd_path), profile)

    # The profile declares its lab's duplicate markers per sheet (e.g.
    # "-DUP"/"-D"); the guard needs them to tell a lab duplicate from the
    # primary it would otherwise fuzzy-consume.
    markers = sorted({m for s in profile.sheets.values()
                      for m in (s.raw.get("duplicate_markers") or [])}) or None

    result = reconcile_field_lab(field_samples, lab_samples,
                                 threshold=threshold,
                                 duplicate_markers=markers)
    qa = reconcile_to_qa(result)
    _render_qa(qa, report, fail_on)


@envmon.command("reconcile-event")
@click.option("--site", "site_path", type=click.Path(exists=True),
              help="Site config (plan leg, with --event and --analytes).")
@click.option("--event", "event_path", type=click.Path(exists=True),
              help="Event config (plan leg).")
@click.option("--analytes", "analytes_path", type=click.Path(exists=True),
              help="Analyte dictionary (plan leg).")
@click.option("--site-id", "site_id", default="",
              help="Site id for field/lab/gdb legs when --site is not given.")
@click.option("--submissions-csv", type=click.Path(exists=True),
              help="Raw Survey123 submissions CSV (field leg; normalized in-process).")
@click.option("--custody-store", type=click.Path(exists=True),
              help="Custody store JSON (COC leg).")
@click.option("--lab-results-csv", type=click.Path(exists=True),
              help="Canonical AnalyticalResultRecord CSV (lab leg).")
@click.option("--gdb-samples-csv", type=click.Path(exists=True),
              help="CSV export of Env_Samples (GDB leg).")
@click.option("--dry-wells", type=click.Path(exists=True),
              help="Optional JSON {LocationID: reason} for dry/inactive wells.")
@click.option("--presence-overrides", type=click.Path(exists=True),
              help="Optional JSON {SampleID: {source: required|optional|forbidden}}.")
@click.option("--out-csv", required=True, type=click.Path(dir_okay=False))
@click.option("--out-json", required=True, type=click.Path(dir_okay=False))
@qa_report_options
def reconcile_event_cmd(site_path, event_path, analytes_path, site_id,
                        submissions_csv, custody_store, lab_results_csv,
                        gdb_samples_csv, dry_wells, presence_overrides,
                        out_csv, out_json, report, fail_on):
    """Reconcile one event's samples across plan/field/COC/lab/GDB.

    At least one of the five source legs (--site+--event+--analytes,
    --submissions-csv, --custody-store, --lab-results-csv,
    --gdb-samples-csv) must be given. Exit 2 signals the event does not
    reconcile cleanly (residual imbalance or a needs_review row) --
    distinct from exit 1, which is a QA --fail-on breach.
    """
    import csv as _csv_mod
    from autogis.core.common.qa import QACollector, SEV_INFO, SEV_WARNING
    from autogis.core.envmon import custody as custody_mod
    from autogis.core.envmon import reconcile_event as engine
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord, SampleRecord
    from autogis.core.envmon.normalize_survey123 import load_survey123_csv_submissions

    plan_given = [p for p in (site_path, event_path, analytes_path) if p]
    if plan_given and len(plan_given) != 3:
        raise click.UsageError("--site, --event and --analytes go together.")
    legs, garbled, observations = {}, [], {}
    qa = QACollector()

    if plan_given:
        from autogis.core.common.config import (
            SiteConfig, load_analyte_dictionary, ConfigError)
        from autogis.core.envmon.create_sampling_event import (
            build_sampling_event_plan, load_event_config)
        try:
            site_cfg = SiteConfig.load(Path(site_path))
            event_cfg = load_event_config(Path(event_path))
            analyte_dict = load_analyte_dictionary(Path(analytes_path))
        except ConfigError as exc:
            raise click.ClickException(str(exc))
        site_id = site_id or site_cfg.data.get("site_id", "")
        try:
            plan = build_sampling_event_plan(
                site_cfg.data, event_cfg, analyte_dict, run_id=str(uuid.uuid4()))
        except (ValueError, KeyError) as exc:
            raise click.ClickException(f"plan leg failed: {exc}")
        analyte_groups_cfg = event_cfg.get("analyte_groups", {})
        unresolved_groups: set = set()
        by_id = {}
        for row in plan.expected_samples:      # dedupe rows, union analyte groups
            # Planner output is canonical uppercase already, but normalize the
            # aggregation key anyway -- grouping by raw id here (like the lab
            # leg below) would silently drop a case-variant row's analytes
            # instead of union-ing them (F1).
            key = engine.normalize_key(row.sample_id)
            attrs = by_id.setdefault(key, {
                "location_id": row.location_id, "event_date": row.event_date,
                "matrix": row.matrix, "coc_number": row.coc_number,
                "analytes": set()})
            # Plan analytes must be canonical names (same vocabulary the lab
            # leg stores as AnalyteCanonicalName), not the group label --
            # expand via the same event_config["analyte_groups"] mapping
            # build_sampling_event_plan itself resolves groups from. A group
            # value that isn't a list (e.g. a YAML scalar) mirrors
            # build_sampling_event_plan's own `isinstance(names, list)` guard
            # on the validation side -- treat it the same as "no members".
            members = analyte_groups_cfg.get(row.analyte_group)
            if isinstance(members, list) and members:
                attrs["analytes"].update(members)
            else:
                # No member list for this group: fall back to the group name
                # so the set compare has something, but say so loudly --
                # silent group-vs-canonical mismatch is the bug this fixes.
                # One warning per group (not per row) keeps a 30-well event
                # from drowning --fail-on warning in duplicate records.
                attrs["analytes"].add(row.analyte_group)
                if row.analyte_group not in unresolved_groups:
                    unresolved_groups.add(row.analyte_group)
                    qa.add(SEV_WARNING, "analyte_group_unresolved",
                           f"analyte group '{row.analyte_group}' has no "
                           "member list in analyte_groups; using the group "
                           "name as a stand-in analyte (will not match lab "
                           "canonical names)")
        legs["plan"] = [engine.SourceRow(sid, attrs) for sid, attrs in by_id.items()]

    if submissions_csv:
        if not site_id:
            raise click.UsageError("--site-id (or the plan leg) is required "
                                   "with --submissions-csv.")
        try:
            water_levels, samples = load_survey123_csv_submissions(
                Path(submissions_csv), site_id, "reconcile", qa)
        except ValueError as exc:
            # The loader normalizes decode/CSV/OS read failures into a
            # ValueError naming the file (issue #439).
            raise click.ClickException(
                f"--submissions-csv: could not read {submissions_csv}: {exc}")
        observations["water_levels"] = len(water_levels)
        rows = []
        for s in samples:
            if not (s.get("SampleID") or "").strip():
                garbled.append(str(s))         # sample-form row, id-less: needs_review
            else:
                # build_sample_id output is canonical uppercase already;
                # normalize anyway (F1 audit) -- idempotent, engine normalizes
                # again in build_grid.
                rows.append(engine.SourceRow(engine.normalize_key(s["SampleID"]), s))
        legs["field"] = rows

    if custody_store:
        try:
            store = custody_mod.load_store(Path(custody_store))
        except custody_mod.CustodyError as exc:
            raise click.ClickException(f"custody store unreadable: {exc}")
        rows = []
        for rec in store.values():
            # Normalize before dedup (F1 audit): a case-variant sample_id
            # within the same COC record must collapse to one row too.
            for sid in dict.fromkeys(
                    engine.normalize_key(s) for s in rec.sample_ids):
                rows.append(engine.SourceRow(sid, {
                    "coc_number": rec.coc_number, "event_date": rec.event_date,
                    "state": rec.state}))
        legs["coc"] = rows

    if lab_results_csv:
        records = _read_records(lab_results_csv, AnalyticalResultRecord, qa=qa)
        n_empty = sum(1 for r in records if not (r.SampleID or "").strip())
        if records and n_empty == len(records):
            # Every row yielded a blank SampleID -- read_records_csv fills an
            # unmatched column with "", so this is a wrong-header file, not a
            # legitimately empty leg (F2b): fail loudly instead of silently
            # reconciling zero lab rows.
            raise click.ClickException(
                "--lab-results-csv: no usable SampleID column -- wrong header?")
        if n_empty:
            qa.add(SEV_WARNING, "lab_results_empty_sample_id",
                   f"--lab-results-csv: {n_empty} record(s) have an empty "
                   "SampleID and were skipped")
        by_id = {}
        for r in records:                       # QC rows included: presence needs them
            if not (r.SampleID or "").strip():
                continue
            # Group by the normalized key (F1), not the raw id -- otherwise a
            # case-variant SampleID across rows opens a second dict entry and
            # build_grid's first-observation-wins silently drops that row's
            # analytes instead of union-ing them.
            key = engine.normalize_key(r.SampleID)
            attrs = by_id.setdefault(key, {
                "location_id": r.LocationID, "sample_date": str(r.SampleDate or ""),
                "matrix": r.Matrix, "analytes": set()})
            if r.AnalyteCanonicalName:
                attrs["analytes"].add(r.AnalyteCanonicalName)
        legs["lab"] = [engine.SourceRow(sid, attrs) for sid, attrs in by_id.items()]

    if gdb_samples_csv:
        records = _read_records(gdb_samples_csv, SampleRecord, qa=qa)
        n_empty = sum(1 for r in records if not (r.SampleID or "").strip())
        if records and n_empty == len(records):
            raise click.ClickException(
                "--gdb-samples-csv: no usable SampleID column -- wrong header?")
        if n_empty:
            qa.add(SEV_WARNING, "gdb_samples_empty_sample_id",
                   f"--gdb-samples-csv: {n_empty} record(s) have an empty "
                   "SampleID and were skipped")
        legs["gdb"] = [engine.SourceRow(engine.normalize_key(r.SampleID), {
            "location_id": r.LocationID, "sample_date": str(r.SampleDate or ""),
            "matrix": r.Matrix})
            for r in records if (r.SampleID or "").strip()]

    if not legs:
        raise click.UsageError("Provide at least one source leg.")

    dry = _load_json_option(dry_wells, "--dry-wells")
    overrides = _load_json_option(presence_overrides, "--presence-overrides")
    if overrides is not None:
        normalized_overrides = {}
        for sid, per_source in overrides.items():
            if not isinstance(per_source, dict):
                raise click.UsageError(
                    f"--presence-overrides: value for {sid!r} must be an "
                    "object mapping source to required|optional|forbidden.")
            key = engine.normalize_key(str(sid))
            norm_source = {}
            for source, value in per_source.items():
                if source not in engine.SOURCES:
                    raise click.UsageError(
                        f"--presence-overrides: unknown source {source!r} for "
                        f"{sid!r} (expected one of {engine.SOURCES}).")
                v = str(value).strip().lower()
                if v not in (engine.REQUIRED, engine.OPTIONAL, engine.FORBIDDEN):
                    raise click.UsageError(
                        f"--presence-overrides: unknown value {value!r} for "
                        f"{sid!r}/{source!r} (expected required|optional|"
                        "forbidden).")
                norm_source[source] = v
            normalized_overrides[key] = norm_source
        overrides = normalized_overrides
    result = engine.reconcile_event(legs, overrides=overrides, dry_wells=dry,
                                    garbled=garbled, observations=observations)

    engine.rows_to_csv(result, Path(out_csv))
    Path(out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(out_json).write_text(
        json.dumps(engine.summary_dict(result), indent=2, sort_keys=True,
                   default=str) + "\n", encoding="utf-8")
    for row in result.rows:
        if row.outcome != engine.OUTCOME_RECONCILED:
            qa.add(SEV_WARNING, f"outcome_{row.outcome}",
                   f"{row.key}: {row.outcome} ({';'.join(row.codes)})")
    qa.add(SEV_INFO, "reconcile_summary",
           f"residual={result.residual} clean={result.clean} "
           f"legs={','.join(result.legs_run)}")
    _render_qa(qa, report, fail_on)
    if not result.clean:
        raise SystemExit(_RECONCILE_EVENT_DISCREPANCY_EXIT)


@envmon.command("generate-qc-summary")
@click.option("--results", "results_path", required=True, type=click.Path(exists=True))
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
def generate_qc_summary_cmd(results_path, out, report):
    """Generate QC data summary workbook (blanks, spikes, duplicates) (headless)."""
    from autogis.core.envmon.qc_sample_summary import (
        classify_qc_rows, write_qc_summary_workbook, QCSummaryResult)
    from autogis.core.common.qa import QACollector

    qa = QACollector()
    rows = _read_csv_rows(results_path, qa=qa)
    records = classify_qc_rows(rows)
    blank_types = frozenset({"method_blank", "field_blank", "trip_blank"})
    blank_dets = sum(1 for r in records
                     if r.qc_type in blank_types and r.result_value is not None)
    result = QCSummaryResult(records=records, blank_detections=blank_dets,
                              spike_failures=0, duplicate_failures=0, qa=qa)
    write_qc_summary_workbook(result, Path(out))
    click.echo(f"QC records: {len(records)}  Blank detections: {blank_dets}  Output: {out}")
    _render_qa(qa, report, "warning")


@envmon.command("validate-field-completeness")
@click.option("--plan", "plan_path", required=True, type=click.Path(exists=True))
@click.option("--results", "results_path", required=True, type=click.Path(exists=True))
@click.option("--out", required=True, type=click.Path(dir_okay=False))
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error", show_default=True)
def validate_field_completeness_cmd(plan_path, results_path, out, report, fail_on):
    """Compare sampling plan vs. lab results for completeness (headless)."""
    from autogis.core.envmon.field_completeness_validator import (
        validate_field_completeness, write_completeness_report)

    from autogis.core.common.qa import QACollector
    read_qa = QACollector()   # input_encoding warnings, merged into the result's QA
    plan = _read_csv_rows(plan_path, qa=read_qa)
    results = _read_csv_rows(results_path, qa=read_qa)
    result = validate_field_completeness(plan, results)
    result.qa.extend(read_qa.records)
    write_completeness_report(result, Path(out))
    click.echo(f"Planned: {result.planned_count}  Received: {result.received_count}  "
               f"Matched: {result.matched_count}  Issues: {len(result.issues)}  Out: {out}")
    _render_qa(result.qa, report, fail_on)


@envmon.command("validate-lab-profile")
@click.argument("profile_yaml", type=click.Path(exists=True))
@qa_report_options
def validate_lab_profile_cmd(profile_yaml, report, fail_on):
    """Validate a LabEDD profile YAML is well-formed (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.edd_profile import (
        LabEDDProfile,
        validate_edd_profile,
    )

    try:
        profile = LabEDDProfile.load(Path(profile_yaml))
    except Exception as exc:  # noqa: BLE001 — surface load failure cleanly
        raise click.ClickException(f"Cannot load profile: {exc}")
    qa = QACollector()
    validate_edd_profile(profile, qa)
    _render_qa(qa, report, fail_on)


@envmon.command("reconcile-field-lab")
@click.option("--field-csv", required=True, type=click.Path(exists=True),
              help="Field samples CSV (required: sample_id, location_id, "
                   "collection_date).")
@click.option("--lab-csv", required=True, type=click.Path(exists=True),
              help="Lab results CSV (required: sample_id, location_id, "
                   "analysis_date, analyte_name).")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output reconciliation flags CSV.")
@click.option("--date-tolerance", type=click.IntRange(min=0), default=1, show_default=True,
              help="Allowed date gap in days before DATE_MISMATCH flag.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def reconcile_field_lab_cmd(field_csv, lab_csv, output, date_tolerance,
                             report, fail_on):
    """Tool 7.3: compare field records to lab results, flag mismatches (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.field_lab_reconciler import (
        read_field_samples_csv, read_lab_results_csv,
        reconcile_field_and_lab, ReconciliationFlag)

    field_samples = read_field_samples_csv(Path(field_csv))
    lab_results = read_lab_results_csv(Path(lab_csv))
    qa = QACollector()

    flags = reconcile_field_and_lab(
        field_samples, lab_results,
        date_tolerance_days=date_tolerance, qa=qa)
    write_records_csv(flags, Path(output), record_class=ReconciliationFlag)
    errors = sum(1 for f in flags if f.Severity == "ERROR")
    click.echo(f"Reconciliation: {len(flags)} flag(s) "
               f"({errors} errors) → {output}")
    _render_qa(qa, report, fail_on)
