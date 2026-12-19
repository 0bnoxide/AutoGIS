"""Commands whose tool-registry domain is ``field``
(``autogis envmon list-tools --domain field``); see ADR-0143.
"""

import contextlib
import dataclasses
import json
import math
import os
import stat
import uuid
from pathlib import Path

import click

from autogis.adapters.param_types import CommaList, IsoDate, XorOption
from autogis.core.common.config import HarvestConfig
from autogis.core.envmon.import_rtk_survey import _EXTRA_COLUMN_VOCAB
from autogis.runtime.sessions import agol_from_profile
from autogis.adapters.cli._shared import (
    _guard,
    _load_json_option,
    _load_survey_yaml,
    _read_records,
    _read_yaml,
    _render_qa,
    agol,
    autogis,
    connection_profile_option,
    envmon,
    qa_report_options,
)


def run(config_path, where, out, incremental, *, harvest_fn=None):
    if harvest_fn is None:
        from autogis.core.harvest.harvester import harvest as harvest_fn

    raw = _read_yaml(config_path)
    profile = (raw.get("connection") or {}).get("profile")

    config = HarvestConfig.load(Path(config_path))

    overrides = {k: v for k, v in
                 {"where": where, "directory": out, "incremental": incremental}.items()
                 if v is not None}
    if overrides:
        config = dataclasses.replace(config, **overrides)

    gis = agol_from_profile(profile)
    summary = harvest_fn(gis, config)
    click.echo(
        f"Downloaded: {summary.downloaded}  "
        f"Skipped: {summary.skipped}  Failed: {summary.failed}")
    return summary


@autogis.command("harvest")
@click.option("--config", "config_path", required=True, type=click.Path(exists=True))
@click.option("--where", default=None)
@click.option("--out", default=None)
@click.option(
    "--incremental/--no-incremental",
    default=None,
    help=(
        "Override the config's incremental setting: only fetch attachments for "
        "features edited since the last successful run (requires editor tracking "
        "on the layer)."
    ),
)
def harvest_cmd(config_path, where, out, incremental):
    run(config_path, where, out, incremental)


@envmon.command("process-level-loop")
@click.option("--observations-csv", required=True, type=click.Path(exists=True),
              help="CSV of LevelLoopObservation rows (ordered).")
@click.option("--run-id", required=True)
@click.option("--site-id", required=True)
@click.option("--survey-date", required=True, type=IsoDate(),
              help="ISO date YYYY-MM-DD.")
@click.option("--benchmark-id", required=True, help="point_id of the benchmark.")
@click.option("--known-elevation", required=True, type=float)
@click.option("--tolerance", default=None, type=click.FloatRange(min=0),
              help="Closure tolerance ft; default 0.05*sqrt(n_setups).")
@click.option("--run-output", required=True, type=click.Path(dir_okay=False),
              help="Output LevelLoopRun CSV path.")
@click.option("--observations-output", required=True, type=click.Path(dir_okay=False),
              help="Output adjusted-observations CSV path.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def process_level_loop_cmd(observations_csv, run_id, site_id, survey_date,
                           benchmark_id, known_elevation, tolerance, run_output,
                           observations_output, report, fail_on):
    """Tool 8.1: differential leveling — adjusted elevations + misclosure QA."""
    from datetime import date as _date
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.common.schema.survey import (
        LevelLoopObservation, LevelLoopRun)
    from autogis.core.envmon.level_loop import process_level_loop

    if not math.isfinite(known_elevation):
        raise click.BadParameter("must be finite", param_hint="--known-elevation")
    if tolerance is not None and not math.isfinite(tolerance):
        raise click.BadParameter("must be finite", param_hint="--tolerance")

    qa = QACollector()
    obs = _read_records(observations_csv, LevelLoopObservation, qa=qa)
    run, rows = process_level_loop(
        obs, run_id=run_id, site_id=site_id,
        survey_date=_date.fromisoformat(survey_date),
        benchmark_id=benchmark_id, known_elevation=known_elevation,
        tolerance=tolerance, qa=qa)

    write_records_csv([run], Path(run_output), record_class=LevelLoopRun)
    write_records_csv(rows, Path(observations_output),
                      record_class=LevelLoopObservation)
    click.echo(f"Misclosure: {run.misclosure_ft} ft  "
               f"Tolerance: {run.closure_tolerance_ft} ft  "
               f"Adjusted: {run.adjusted}")
    _render_qa(qa, report, fail_on)


@envmon.command("drone-checkpoint-qa")
@click.option("--checkpoints", "checkpoints_csv", required=True,
              type=click.Path(exists=True),
              help="Checkpoint CSV (gcp_id, expected_x/y/z, measured_x/y/z).")
@click.option("--hrms-threshold", type=click.FloatRange(min=0), default=0.05, show_default=True,
              help="Horizontal RMSE threshold in metres.")
@click.option("--vrms-threshold", type=click.FloatRange(min=0), default=0.10, show_default=True,
              help="Vertical RMSE threshold in metres.")
@click.option("--output", default=None, type=click.Path(dir_okay=False),
              help="Optional CSV path for per-point results.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]), default="error",
              show_default=True)
def drone_checkpoint_qa_cmd(
    checkpoints_csv, hrms_threshold, vrms_threshold, output, report, fail_on
):
    """Tool 8.7: evaluate GCP checkpoint accuracy (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.drone_checkpoint_qa import (
        evaluate_gcp_checkpoints,
        read_checkpoint_csv,
        write_results_csv,
    )

    qa = QACollector()
    checkpoints = read_checkpoint_csv(Path(checkpoints_csv), qa=qa)   # bad input: the CLI error seam names the file
    summary = evaluate_gcp_checkpoints(
        checkpoints,
        hrms_threshold=hrms_threshold,
        vrms_threshold=vrms_threshold,
        qa=qa,
    )

    click.echo(f"Checkpoints: {summary.n_points}")
    click.echo(f"HRMS: {summary.hrms:.4f} m  (threshold: {hrms_threshold} m)"
               f"  -> {'PASS' if summary.hrms_pass else 'FAIL'}")
    click.echo(f"VRMS: {summary.vrms:.4f} m  (threshold: {vrms_threshold} m)"
               f"  -> {'PASS' if summary.vrms_pass else 'FAIL'}")
    click.echo(f"Overall: {'PASS' if summary.overall_pass else 'FAIL'}")

    if output:
        write_results_csv(summary, Path(output))
        click.echo(f"Results written: {output}")

    # _render_qa exits non-zero when a SEV_ERROR is present; evaluate_gcp_checkpoints
    # emits SEV_ERROR for every overall failure, so a FAIL already exits there.
    _render_qa(qa, report, fail_on)


@envmon.command("rtk-control-check")
@click.option("--control-points", "control_csv", required=True,
              type=click.Path(exists=True),
              help="Control-check CSV (control_id, published_x/y/z, surveyed_x/y/z).")
@click.option("--horizontal-tolerance-ft", type=click.FloatRange(min=0), default=0.05,
              show_default=True,
              help="Max allowed horizontal distance per point, in feet.")
@click.option("--vertical-tolerance-ft", type=click.FloatRange(min=0), default=0.10,
              show_default=True,
              help="Max allowed vertical distance per point, in feet.")
@click.option("--output", default=None, type=click.Path(dir_okay=False),
              help="Optional CSV path for per-point results.")
@qa_report_options
def rtk_control_check_cmd(
    control_csv, horizontal_tolerance_ft, vertical_tolerance_ft, output,
    report, fail_on,
):
    """Compare RTK-surveyed control shots to published benchmarks (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.rtk_control_check import (
        evaluate_control_check,
        read_control_check_csv,
        write_results_csv,
    )

    qa = QACollector()
    points = read_control_check_csv(Path(control_csv), qa=qa)   # bad input: the CLI error seam names the file
    summary = evaluate_control_check(
        points,
        horizontal_tolerance_ft=horizontal_tolerance_ft,
        vertical_tolerance_ft=vertical_tolerance_ft,
        qa=qa,
    )

    click.echo(f"Control points: {summary.n_points}")
    click.echo(f"Pass: {summary.n_pass}  Fail: {summary.n_fail}")
    click.echo(f"RMSE horizontal: {summary.rmse_horizontal:.4f} ft  "
               f"RMSE vertical: {summary.rmse_vertical:.4f} ft")
    click.echo(f"Overall: {'PASS' if summary.overall_pass else 'FAIL'}")

    if output:
        write_results_csv(summary, Path(output))
        click.echo(f"Results written: {output}")

    _render_qa(qa, report, fail_on)


@envmon.command("build-survey-form")
@click.option("--site", "site_path", required=True,
              type=click.Path(exists=True), help="Site config YAML.")
@click.option("--analytes", "analytes_path", required=True,
              type=click.Path(exists=True), help="Analyte dictionary YAML.")
@click.option("--event", "event_path", required=True,
              type=click.Path(exists=True), help="Event config YAML.")
@click.option("--out", "out_path", required=True,
              type=click.Path(dir_okay=False, readable=False), help="Output .xlsx path.")
def build_survey_form_cmd(site_path, analytes_path, event_path, out_path):
    """Tool 7.1a: generate a Survey123 XLSForm from site/event/analyte config."""
    out = Path(out_path)
    output_fields = ("st_dev", "st_ino", "st_mode", "st_nlink", "st_uid", "st_gid",
                     "st_size", "st_mtime_ns", "st_ctime_ns")

    def output_snapshot():
        try:
            info = out.lstat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as exc:
            raise click.BadParameter(
                f"cannot inspect output {out_path}: {exc}", param_hint="--out") from exc
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise click.BadParameter(
                "output must be a single-link regular file; symbolic links and "
                f"other destinations are not supported: {out_path}", param_hint="--out")
        return {name: getattr(info, name) for name in output_fields}

    initial_output = output_snapshot()
    if initial_output is not None:
        try:
            flags = os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(out, flags)  # Check actual write authority without truncation.
            try:
                info = os.fstat(fd)
                if (info.st_dev, info.st_ino) != (initial_output["st_dev"], initial_output["st_ino"]):
                    raise OSError("output changed before write check; retry")
            finally:
                os.close(fd)
        except OSError as exc:
            raise click.BadParameter(f"cannot write {out_path}: {exc}", param_hint="--out") from exc
    from autogis.core.envmon.survey123_form_builder import build_xlsform
    site_cfg = _load_survey_yaml(site_path)
    analytes = _load_survey_yaml(analytes_path)
    event_cfg = _load_survey_yaml(event_path)
    wb = build_xlsform(site_cfg, event_cfg, analytes)
    # Save beside the target and publish with os.replace: a save that dies
    # partway (disk full) must not truncate an existing form (#551).
    tmp = None
    stage_identity = None
    stage_keepalive = None

    def owns_stage():
        if tmp is None or stage_identity is None:
            return False
        info = tmp.lstat()
        return (info.st_dev, info.st_ino) == stage_identity

    try:
        # A missing --out directory is created, not an error (#550).
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            candidate = out.with_name(f"{uuid.uuid4().hex}.tmp")
            with candidate.open("xb") as fh:
                tmp = candidate
                if os.name == "posix":
                    # Pin the inode after write-handle close, even if its name is removed (#571).
                    stage_keepalive = os.dup(fh.fileno())
                # Failed/unknown descriptor identity leaves the unproven path intact.
                stage_stat = os.fstat(fh.fileno())
                if not stage_stat.st_ino:
                    raise OSError("cannot establish staging file identity")
                stage_identity = (stage_stat.st_dev, stage_stat.st_ino)
                if os.name == "posix" and initial_output is not None:
                    owner = (initial_output["st_uid"], initial_output["st_gid"])
                    if (stage_stat.st_uid, stage_stat.st_gid) != owner:
                        os.fchown(fh.fileno(), *owner)
                    # Keep initially accepted access before workbook content.
                    os.fchmod(fh.fileno(), stat.S_IMODE(initial_output["st_mode"]))
                wb.save(fh)
            if not owns_stage():
                raise click.ClickException(f"cannot write {out_path}: staging file changed during build; retry")
            if output_snapshot() != initial_output:
                raise click.ClickException(f"cannot write {out_path}: output changed during build; retry")
            # shortcut: checks before replace/unlink are observational, not atomic CAS;
            # stronger coordination only if required.
            os.replace(tmp, out)
            tmp = None
        finally:
            # Close our handle before Windows publication or failure cleanup.
            try:
                if tmp is not None:
                    with contextlib.suppress(OSError):
                        if owns_stage():
                            tmp.unlink(missing_ok=True)
            finally:
                if stage_keepalive is not None:
                    with contextlib.suppress(OSError):
                        os.close(stage_keepalive)
    except OSError as exc:  # permission denied, parent is a file, ...
        raise click.ClickException(f"cannot write {out_path}: {exc}")
    click.echo(f"XLSForm written to {out_path}")


@envmon.command("validate-survey-form")
@click.argument("form_xlsx", type=click.Path(exists=True))
@click.option("--site-config", "site_path", default=None,
              type=click.Path(exists=True), help="Site config YAML.")
@click.option("--event-config", "event_path", default=None,
              type=click.Path(exists=True), help="Event config YAML.")
@click.option("--analyte-dict", "analytes_path", default=None,
              type=click.Path(exists=True), help="Analyte dictionary YAML.")
@qa_report_options
def validate_survey_form_cmd(form_xlsx, site_path, event_path, analytes_path,
                             report, fail_on):
    """S123-1.1: static XLSForm validation — structure, choices, references,
    the ADR-0113 SampleID contract, and config cross-checks."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.survey_schema import read_xlsform, validate_form
    try:
        schema = read_xlsform(form_xlsx)
    except Exception as exc:
        raise click.ClickException(f"cannot read XLSForm: {exc}")

    qa = QACollector()
    validate_form(schema, qa,
                  event_config=_load_survey_yaml(event_path, allow_empty=True),
                  site_config=_load_survey_yaml(site_path, allow_empty=True),
                  analyte_dict=_load_survey_yaml(analytes_path,
                                                 allow_empty=True))
    _render_qa(qa, report, fail_on)


_DIFF_REVIEW_EXIT = 2
_DIFF_DESTRUCTIVE_EXIT = 3


@envmon.command("diff-survey-schema")
@click.argument("form_xlsx", type=click.Path())
@click.option("--baseline-form", "baseline_path", default=None,
              type=click.Path(),
              help="Previous XLSForm .xlsx to diff against.")
@click.option("--layer-spec", "spec_path", default=None,
              type=click.Path(),
              help="Saved feature-layer spec YAML/JSON (audit-schema format).")
@click.option("--report", default=None, type=click.Path(),
              help="Write the change list to PATH (.json or .md).")
def diff_survey_schema_cmd(form_xlsx, baseline_path, spec_path, report):
    """S123-1.2: classify XLSForm changes as safe / review-required /
    destructive. Exit 0 none-or-safe, 2 review-required, 3 destructive."""
    import dataclasses
    import json
    from autogis.core.envmon.survey_schema import (
        CLASS_DESTRUCTIVE, CLASS_REVIEW, diff_forms, diff_form_vs_layer,
        read_xlsform, worst_classification,
    )
    # ClickException (exit 1), not UsageError (exit 2): 2 is reserved for
    # the review-required semantic exit and must never mean "typo".
    if not baseline_path and not spec_path:
        raise click.ClickException(
            "provide --baseline-form and/or --layer-spec to diff against")
    try:
        new = read_xlsform(form_xlsx)
        changes = []
        if baseline_path:
            changes += diff_forms(read_xlsform(baseline_path), new)
        if spec_path:
            spec = _read_yaml(spec_path)
            changes += diff_form_vs_layer(new, spec)
    except click.ClickException:
        raise
    except Exception as exc:
        raise click.ClickException(f"cannot diff: {exc}")

    for c in changes:
        click.echo(f"[{c.classification.upper():>15}] {c.kind}: {c.name} — "
                   f"{c.detail}")
    worst = worst_classification(changes)
    click.echo(f"Changes: {len(changes)}  Worst: {worst or 'none'}")
    if report:
        p = Path(report)
        rows = [dataclasses.asdict(c) for c in changes]
        if p.suffix == ".json":
            p.write_text(json.dumps(rows, indent=2), encoding="utf-8")
        else:
            lines = ["| class | kind | name | detail |", "|---|---|---|---|"]
            lines += [f"| {c.classification} | {c.kind} | {c.name} | "
                      f"{c.detail} |" for c in changes]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        click.echo(f"Wrote report: {p}")
    if worst == CLASS_DESTRUCTIVE:
        raise SystemExit(_DIFF_DESTRUCTIVE_EXIT)
    if worst == CLASS_REVIEW:
        raise SystemExit(_DIFF_REVIEW_EXIT)


@envmon.command("create-sampling-event")
@click.option("--site", "site_path", required=True, type=click.Path(exists=True),
              help="Path to site config YAML or JSON.")
@click.option("--event", "event_path", required=True, type=click.Path(exists=True),
              help="Path to event config YAML or JSON.")
@click.option("--analytes", "analytes_path", required=True,
              type=click.Path(exists=True),
              help="Path to analyte dictionary YAML or JSON.")
@click.option("--out-dir", "out_dir", required=True,
              type=click.Path(file_okay=False),
              help="Output directory for the sampling plan workbook.")
def create_sampling_event_cmd(site_path, event_path, analytes_path, out_dir):
    """Tool 2.7: generate pre-field sampling event plan (headless).

    Reads a well list + event metadata + analyte dict and writes a
    three-sheet planning workbook: expected samples, crew assignment,
    and COC draft.
    """
    import uuid
    from autogis.core.common.config import (
        SiteConfig, load_analyte_dictionary, ConfigError)
    from autogis.core.envmon.create_sampling_event import (
        build_sampling_event_plan, load_event_config)
    from autogis.core.envmon.sampling_event_writer import (
        write_sampling_event_workbook)

    try:
        site_cfg = SiteConfig.load(Path(site_path))
        event_cfg = load_event_config(Path(event_path))
        analyte_dict = load_analyte_dictionary(Path(analytes_path))
    except ConfigError as exc:
        raise click.ClickException(str(exc))

    try:
        plan = build_sampling_event_plan(
            site_cfg.data, event_cfg, analyte_dict,
            run_id=str(uuid.uuid4()),
        )
    except (ValueError, KeyError) as exc:
        raise click.ClickException(str(exc))

    out = Path(out_dir) / f"{plan.site_id}_{plan.event_name}_sampling_plan.xlsx"
    write_sampling_event_workbook(plan, out)
    click.echo(f"Sampling plan written: {out}")
    click.echo(f"  {len(plan.expected_samples)} expected sample rows "
               f"({sum(1 for r in plan.expected_samples if r.sample_type == 'Regular')} primary, "
               f"{sum(1 for r in plan.expected_samples if r.sample_type == 'Field Duplicate')} field dups)")
    click.echo(f"  {len(plan.crew_assignments)} wells assigned across "
               f"{len({r.assigned_to for r in plan.crew_assignments})} crew member(s)")


# ---------------------------------------------------------------------------
# Phase 6 — electronic chain-of-custody (COC) lifecycle
# ---------------------------------------------------------------------------

# Exit codes: 0 = ok / reconciled clean; 1 = usage/error (Click default);
# 2 = reconciliation found discrepancies (stable code for automation).
_COC_DISCREPANCY_EXIT = 2

# Targets reachable via `advance`. `reconciled` is deliberately excluded — it
# is only reachable through `reconcile`, so a COC cannot be marked reconciled
# without a recorded planned-vs-received comparison (the Phase 6 gate).
_COC_ADVANCE_TARGETS = [
    "generated", "released", "laboratory_received",
    "results_received", "exception",
]


def _coc_coerce(value: str):
    """Light-coerce a --set detail value: bool, int, float, else str."""
    low = value.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    for cast in (int, float):
        try:
            return cast(value)
        except ValueError:
            pass
    return value


def _coc_parse_details(pairs):
    """Parse repeated ``key=value`` --set options into a details dict."""
    details = {}
    for pair in pairs:
        if "=" not in pair:
            raise click.ClickException(f"--set expects key=value, got: {pair!r}")
        key, _, val = pair.partition("=")
        details[key.strip()] = _coc_coerce(val)
    return details


def _coc_select(store, coc, all_):
    """Resolve --coc / --all into the list of COC numbers to act on."""
    if all_:
        return sorted(store)
    if not coc:
        raise click.ClickException("Provide --coc <number> or --all")
    if coc not in store:
        raise click.ClickException(
            f"COC {coc!r} not in store (have: {', '.join(sorted(store)) or 'none'})")
    return [coc]


@envmon.group("coc")
def coc_group():
    """Phase 6: electronic chain-of-custody lifecycle (headless, arcpy-free).

    Advance a sampling event's COCs through generated → released →
    laboratory-received → results-received → reconciled/exception, recording a
    per-transition audit entry (timestamp, responsible party, details), and
    reconcile planned vs laboratory-received sample IDs — no manual comparison
    spreadsheet. State persists in one JSON store per event.
    """


@coc_group.command("generate")
@click.option("--site", "site_path", required=True, type=click.Path(exists=True),
              help="Site config YAML or JSON.")
@click.option("--event", "event_path", required=True, type=click.Path(exists=True),
              help="Event config YAML or JSON.")
@click.option("--analytes", "analytes_path", required=True,
              type=click.Path(exists=True), help="Analyte dictionary YAML or JSON.")
@click.option("--store", "store_path", required=True, type=click.Path(),
              help="Output custody store JSON (one file per event).")
@click.option("--by", "actor", required=True, help="Responsible party generating the COCs.")
def coc_generate_cmd(site_path, event_path, analytes_path, store_path, actor):
    """Generate custody records from a sampling event plan (draft → generated).

    Reuses the existing sampling-event planner: the plan's expected samples are
    grouped by COC number into custody records, created as draft then advanced
    to generated.
    """
    import uuid
    from datetime import datetime
    from autogis.core.common.config import (
        SiteConfig, load_analyte_dictionary, ConfigError)
    from autogis.core.envmon.create_sampling_event import (
        build_sampling_event_plan, load_event_config)
    from autogis.core.envmon import custody

    try:
        site_cfg = SiteConfig.load(Path(site_path))
        event_cfg = load_event_config(Path(event_path))
        analyte_dict = load_analyte_dictionary(Path(analytes_path))
    except ConfigError as exc:
        raise click.ClickException(str(exc))

    try:
        plan = build_sampling_event_plan(
            site_cfg.data, event_cfg, analyte_dict, run_id=str(uuid.uuid4()))
    except (ValueError, KeyError) as exc:
        raise click.ClickException(str(exc))

    now = datetime.now()
    store = custody.load_store(Path(store_path))
    try:
        records = custody.records_from_plan(plan, at=now, actor=actor)
    except custody.CustodyError as exc:
        raise click.ClickException(str(exc))
    # Refuse to clobber in-progress COCs: re-running generate on a store that
    # already holds these COC numbers would reset their state and discard their
    # audit trail — data loss on an audit tool. Use a fresh store to regenerate.
    conflicts = [r.coc_number for r in records if r.coc_number in store]
    if conflicts:
        raise click.ClickException(
            f"Custody store {store_path} already has {len(conflicts)} of these "
            f"COC(s): {', '.join(conflicts)}. Refusing to overwrite their state "
            f"and audit trail - generate into a fresh store.")
    for rec in records:
        custody.transition(rec, custody.GENERATED, actor=actor, at=now,
                           note="generated from sampling event plan")
        store[rec.coc_number] = rec
    custody.save_store(Path(store_path), store)
    click.echo(f"Generated {len(records)} COC record(s) -> {store_path}")
    for rec in records:
        click.echo(f"  {rec.coc_number}: {len(rec.sample_ids)} sample(s) [{rec.state}]")


@coc_group.command("advance")
@click.option("--store", "store_path", required=True, type=click.Path(exists=True),
              help="Custody store JSON.")
@click.option("--to", "to_state", required=True,
              type=click.Choice(_COC_ADVANCE_TARGETS),
              help="Target state.")
@click.option("--by", "actor", required=True, help="Responsible party.")
@click.option("--coc", "coc", default=None, help="COC number (omit for --all).")
@click.option("--all", "all_", is_flag=True, help="Advance every COC in the store.")
@click.option("--note", default="", help="Free-text note recorded in the audit entry.")
@click.option("--set", "set_pairs", multiple=True, metavar="KEY=VALUE",
              help="Detail to record (repeatable), e.g. --set temperature_c=4.0 "
                   "--set temperature_ok=true --set carrier=FedEx --set reason='cooler warm'.")
def coc_advance_cmd(store_path, to_state, actor, coc, all_, note, set_pairs):
    """Advance one or all COCs to a new state, recording an audit entry.

    Illegal transitions are rejected. Use --set to capture temperature checks,
    carrier, sample counts, or an exception reason.
    """
    from datetime import datetime
    from autogis.core.envmon import custody

    store = custody.load_store(Path(store_path))
    if not store:
        raise click.ClickException(f"Empty custody store: {store_path}")
    targets = _coc_select(store, coc, all_)
    details = _coc_parse_details(set_pairs)
    now = datetime.now()
    for number in targets:
        try:
            custody.transition(store[number], to_state, actor=actor, at=now,
                               note=note, details=details)
        except custody.CustodyError as exc:
            raise click.ClickException(str(exc))
    custody.save_store(Path(store_path), store)
    click.echo(f"Advanced {len(targets)} COC(s) -> {to_state}")


@coc_group.command("reconcile")
@click.option("--store", "store_path", required=True, type=click.Path(exists=True),
              help="Custody store JSON.")
@click.option("--coc", "coc", required=True, help="COC number to reconcile.")
@click.option("--by", "actor", required=True, help="Responsible party.")
@click.option("--received-ids", default=None,
              help="Comma-separated sample IDs the lab received.")
@click.option("--received-file", type=click.Path(exists=True), default=None,
              help="File with one received sample ID per line (alternative to --received-ids).")
def coc_reconcile_cmd(store_path, coc, actor, received_ids, received_file):
    """Reconcile a COC's planned vs laboratory-received sample IDs.

    A clean match advances the COC to reconciled; any missing or extra sample
    routes it to exception with the discrepancy recorded. Exit code 2 signals
    a discrepancy for automation.
    """
    from datetime import datetime
    from dataclasses import asdict
    from autogis.core.envmon import custody

    if bool(received_ids) == bool(received_file):
        raise click.ClickException("Provide exactly one of --received-ids or --received-file")
    if received_file:
        received = [ln.strip() for ln in Path(received_file).read_text(
            encoding="utf-8-sig").splitlines() if ln.strip()]
    else:
        received = [s.strip() for s in received_ids.split(",") if s.strip()]

    store = custody.load_store(Path(store_path))
    if coc not in store:
        raise click.ClickException(
            f"COC {coc!r} not in store (have: {', '.join(sorted(store)) or 'none'})")
    rec = store[coc]
    # Reconcile only makes sense once the lab has the samples. Guarding here
    # keeps clean and discrepancy outcomes consistent (without it, a clean
    # reconcile from an earlier state errors on the illegal →reconciled hop
    # while a discrepancy silently succeeds via →exception).
    if rec.state not in (custody.LAB_RECEIVED, custody.RESULTS_RECEIVED):
        raise click.ClickException(
            f"COC {coc} is {rec.state!r}; reconcile requires "
            f"{custody.LAB_RECEIVED!r} or {custody.RESULTS_RECEIVED!r}.")
    result = custody.reconcile(rec, received)

    click.echo(f"COC {coc}: {len(result.matched)} matched, "
               f"{len(result.missing)} missing, {len(result.extra)} extra")
    if result.missing:
        click.echo(f"  missing (planned, not received): {', '.join(result.missing)}")
    if result.extra:
        click.echo(f"  extra (received, not planned): {', '.join(result.extra)}")

    now = datetime.now()
    to_state = custody.RECONCILED if result.clean else custody.EXCEPTION
    note = "reconciled clean" if result.clean else "reconciliation discrepancy"
    try:
        custody.transition(rec, to_state, actor=actor, at=now, note=note,
                           details=asdict(result))
    except custody.CustodyError as exc:
        raise click.ClickException(str(exc))
    custody.save_store(Path(store_path), store)
    click.echo(f"COC {coc} -> {to_state}")
    if not result.clean:
        raise SystemExit(_COC_DISCREPANCY_EXIT)


@coc_group.command("status")
@click.option("--store", "store_path", required=True, type=click.Path(exists=True),
              help="Custody store JSON.")
@click.option("--coc", "coc", default=None, help="Show only this COC (default: all).")
def coc_status_cmd(store_path, coc):
    """Show current state and last audit entry for each COC in the store."""
    from autogis.core.envmon import custody

    store = custody.load_store(Path(store_path))
    numbers = [coc] if coc else sorted(store)
    if coc and coc not in store:
        raise click.ClickException(f"COC {coc!r} not in store")
    for number in numbers:
        rec = store[number]
        last = rec.audit[-1] if rec.audit else None
        tail = f" - last: {last.to_state} by {last.actor} at {last.at}" if last else ""
        click.echo(f"{number}: {rec.state} ({len(rec.sample_ids)} sample(s)){tail}")
    click.echo(f"{len(numbers)} COC(s).")


@envmon.command("build-fieldmaps")
@click.option("--site-config", "site_path", required=True,
              type=click.Path(exists=True), help="Site config YAML.")
@click.option("--event-config", "event_path", default=None,
              type=click.Path(exists=True),
              help="Optional event config YAML; its analyte_groups add one "
                   "Status_<group> field per group on SampleStatus.")
@click.option("--gdb", "gdb_path", default=None, type=click.Path(),
              help="Target file GDB to create/refresh the layers in "
                   "(ArcGIS Pro). Omit with --dry-run for a headless preview.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Print the layer/field plan without touching a GDB "
                   "(headless).")
@qa_report_options
def build_fieldmaps_cmd(site_path, event_path, gdb_path, dry_run, report,
                        fail_on):
    """Tool 7.1: create/refresh the Field Maps monitoring layers for field
    crews (ArcGIS Pro).

    Derives the six canonical layers (monitoring wells, sample status,
    water levels, access notes, photo points, issue flags) with the
    editable field schema RouteSurvey123Submission (7.1b) expects, then
    provisions them in --gdb. Publish the GDB to Field Maps with
    `agol publish-layer` (6.1).
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.fieldmaps_plan import (
        plan_fieldmaps_project, provision_fieldmaps_layers)

    if not gdb_path and not dry_run:
        raise click.UsageError(
            "Provide --gdb (ArcGIS Pro) or --dry-run for a headless "
            "plan preview.")

    cfg = _read_yaml(site_path, allow_empty=True) or {}
    if event_path:
        cfg.update(_read_yaml(event_path, allow_empty=True) or {})
    plans = plan_fieldmaps_project(cfg)
    for p in plans:
        click.echo(f"{p.name} ({p.geometry}): "
                   + ", ".join(f.name for f in p.fields))
    if dry_run:
        click.echo("[dry-run: no GDB touched]")
        return

    _guard("build-fieldmaps")
    qa = QACollector()
    srs = str(cfg.get("coordinate_system") or "")
    n = provision_fieldmaps_layers(
        Path(gdb_path), plans, qa,
        spatial_reference=srs if srs and not srs.startswith("_TODO") else None)
    click.echo(f"Provisioned {n} layer(s) in {gdb_path}")
    _render_qa(qa, report, fail_on)


@agol.command("fieldmaps-preflight")
@click.option("--item-id", required=True,
              help="AGOL item ID of the hosted feature service.")
@click.option("--layer-index", type=click.IntRange(min=0), default=0, show_default=True,
              help="Sublayer id within the item (REST id).")
@connection_profile_option
@click.option("--spec", "spec_path", default=None,
              type=click.Path(exists=True),
              help="Local layer schema spec (YAML/JSON) for the drift check.")
@click.option("--local-csv", default=None, type=click.Path(exists=True),
              help="Local snapshot CSV (e.g. from sync-to-gdb --out-csv) - "
                   "the local side of the conflict check.")
@click.option("--manifest", "manifest_path", default=None,
              type=click.Path(exists=True),
              help="Harvester manifest.csv for the attachment checks.")
@click.option("--since", default=None, type=IsoDate(),
              help="ISO date - hosted edits after this count as pending.")
@click.option("--key-field", default="GlobalID", show_default=True,
              help="Identity key for duplicate/conflict matching.")
@click.option("--max-replica-age-days", type=click.FloatRange(min=0), default=7.0,
              show_default=True,
              help="Replicas last synced longer ago than this are stale.")
@click.option("--output", default=None, type=click.Path(dir_okay=False),
              help="Write report to this file path (stdout if omitted).")
@click.option("--format", "fmt", type=click.Choice(["text", "json"]),
              default="text", show_default=True, help="Output format.")
@click.option("--fail-on-findings", is_flag=True, default=False,
              help="Exit with status 1 if any WARNING finding is present.")
def fieldmaps_preflight_cmd(item_id, layer_index, profile, spec_path,
                            local_csv, manifest_path, since, key_field,
                            max_replica_age_days, output, fmt,
                            fail_on_findings):
    """Read-only Field Maps sync preflight report (Production Phase 9).

    Reports pending hosted edits, replica/offline-area age, schema drift,
    attachment staleness, duplicate identities, and conflict candidates for
    a hosted service - without changing either side.  Slice 1 is headless:
    the local side comes from --local-csv / --manifest snapshots; the arcpy
    FGDB leg is a later slice (ADR-0111).
    """
    import csv as _csv
    import json as _json
    import time as _time
    from datetime import date as _date

    from autogis.core.agol import fieldmaps_preflight as fp
    from autogis.core.agol import sync_layer
    from autogis.core.agol.audit_schema import diff_schema
    from autogis.core.common.config import load_config

    gis = agol_from_profile(profile)
    service_props, layer_props, layer_url = fp.fetch_service_state(
        gis, item_id=item_id, layer_index=layer_index)
    layer_name = str(layer_props.get("name", ""))
    edate = fp.edit_date_field(layer_props)

    findings = list(fp.check_sync_config(service_props, layer_props))
    checks = ["sync_config", "hosted_edits", "replica_age", "duplicates"]

    since_d = _date.fromisoformat(since) if since else None
    records = sync_layer.fetch_layer_edits(
        gis, layer_url=layer_url,
        where=sync_layer.edits_where_clause(None, since_d, edit_field=edate))
    findings += fp.check_pending_hosted_edits(records, since=since)

    findings += fp.check_replica_age(
        fp.fetch_replicas(gis, item_id=item_id),
        now_ms=int(_time.time() * 1000),
        max_age_days=max_replica_age_days)

    if spec_path:
        checks.append("schema_drift")
        findings += fp.drift_findings(
            diff_schema(layer_props, load_config(Path(spec_path))))

    findings += fp.check_duplicate_identities(records, key_field=key_field)

    if local_csv:
        checks.append("conflicts")
        with open(local_csv, newline="", encoding="utf-8-sig") as fh:
            local_rows = list(_csv.DictReader(fh))
        tracking = layer_props.get("editFieldsInfo") or {}
        findings += fp.check_conflict_candidates(
            records, local_rows, key_field=key_field,
            exclude_fields={v for v in tracking.values() if v} | {edate})

    if manifest_path and layer_props.get("hasAttachments"):
        checks.append("attachments")
        with open(manifest_path, newline="", encoding="utf-8-sig") as fh:
            manifest_rows = list(_csv.DictReader(fh))
        findings += fp.check_attachments(
            fp.fetch_attachments(gis, layer_url=layer_url), manifest_rows,
            source_table=layer_name)

    report = fp.build_preflight_report(
        item_id=item_id, layer_name=layer_name, checks_run=checks,
        findings=findings)

    if fmt == "text":
        content = fp.format_preflight_report(report)
    else:
        content = _json.dumps({
            "item_id": report.item_id,
            "layer_name": report.layer_name,
            "checks_run": report.checks_run,
            "warning_count": len(report.warnings),
            "findings": [dataclasses.asdict(f) for f in report.findings],
        }, indent=2)

    if output:
        Path(output).write_text(content, encoding="utf-8")
        click.echo(f"Report written: {output}  "
                   f"({len(report.warnings)} warning(s))")
    else:
        click.echo(content)

    if fail_on_findings and report.has_warnings:
        raise SystemExit(1)


@envmon.command("validate-rtk-survey")
@click.argument("csv_path", metavar="CSV", type=click.Path(exists=True))
@click.option("--hrms-threshold", type=click.FloatRange(min=0), default=0.03, show_default=True)
@click.option("--vrms-threshold", type=click.FloatRange(min=0), default=0.05, show_default=True)
@click.option("--format", "coord_format", type=click.Choice(["auto", "pnezd", "penzd"]),
              default="auto", show_default=True,
              help="Coordinate column order for headerless input.")
@click.option("--extra-columns", default=None, type=CommaList(_EXTRA_COLUMN_VOCAB),
              help="Comma-separated field names for columns 6+ of a headerless file, "
                   "overriding the built-in 11-column layout. Vocabulary: hrms_ft, "
                   "vrms_ft, pdop, satellites, fix_type, collected_at, operator, "
                   "feature_code.")
@click.option("--report", default=None, type=click.Path())
# Deliberately NOT @qa_report_options: this command's --fail-on defaults to
# "warning" (not the shared contract's "error") because RTK precision
# warnings are routinely expected and shouldn't fail a pipeline by default.
# Exempted by name in tests/test_capabilities.py's QA-contract consistency
# test -- don't "fix" this default without updating that test too.
@click.option("--fail-on", type=click.Choice(["error", "warning"]), default="warning")
def validate_rtk_survey_cmd(csv_path, hrms_threshold, vrms_threshold, coord_format,
                           extra_columns, report, fail_on):
    """Validate an RTK survey CSV for precision and fix-type QA (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.import_rtk_survey import parse_rtk_csv
    from autogis.core.envmon.validate_rtk_survey import validate_rtk_points
    extra = [c.strip() for c in extra_columns.split(",")] if extra_columns else None
    qa = QACollector()
    try:
        points = parse_rtk_csv(Path(csv_path), coord_format=coord_format,
                               extra_columns=extra, qa=qa)
    except ValueError as exc:
        raise click.ClickException(str(exc))
    validate_rtk_points(points, hrms_threshold, vrms_threshold, qa=qa)
    _render_qa(qa, report, fail_on)


@envmon.command("export-survey-cad")
@click.argument("csv_path", metavar="CSV", type=click.Path(exists=True))
@click.option("--feature-code-map", "map_path", required=True, type=click.Path(exists=True),
              help="YAML feature-code -> layer-name mapping "
                   "(e.g. {MW: MonitoringWells, GCP: DroneControlPoints}).")
@click.option("--output-dir", required=True, type=click.Path(file_okay=False),
              help="Directory to write one CSV (+ manifest.json) per layer.")
@click.option("--geojson/--no-geojson", default=False,
              help="Also write a GeoJSON FeatureCollection per layer.")
@click.option("--landxml/--no-landxml", default=False,
              help="Also write a LandXML <CgPoints> file per layer (points only; "
                   "no surface/alignment data).")
@qa_report_options
def export_survey_cad_cmd(csv_path, map_path, output_dir, geojson, landxml, report, fail_on):
    """Export RTK survey points to feature-code-mapped CSV/GeoJSON/LandXML layers (headless).

    DWG/DXF CAD export is still out of scope for this tool.
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.import_rtk_survey import parse_rtk_csv
    from autogis.core.envmon.export_survey_cad import (
        export_survey_to_cad_gis,
        load_feature_code_map,
    )

    qa = QACollector()
    points = parse_rtk_csv(Path(csv_path), qa=qa)
    feature_code_map = load_feature_code_map(Path(map_path))
    manifest = export_survey_to_cad_gis(
        points, feature_code_map, Path(output_dir),
        write_geojson=geojson, write_landxml=landxml, qa=qa,
    )

    for entry in manifest:
        click.echo(f"  {entry.layer_name}: {entry.point_count} point(s) -> {entry.output_path}")

    _render_qa(qa, report, fail_on)


@envmon.command("import-rtk-survey")
@click.argument("csv_path", metavar="CSV", type=click.Path(exists=True))
@click.option("--site", "site_id", required=True)
@click.option("--gdb", required=True, type=click.Path())
@click.option("--batch-id", default=None)
@click.option("--hrms-threshold", type=click.FloatRange(min=0), default=0.03, show_default=True)
@click.option("--vrms-threshold", type=click.FloatRange(min=0), default=0.05, show_default=True)
@click.option("--format", "coord_format", type=click.Choice(["auto", "pnezd", "penzd"]),
              default="auto", show_default=True,
              help="Coordinate column order for headerless input.")
@click.option("--extra-columns", default=None, type=CommaList(_EXTRA_COLUMN_VOCAB),
              help="Comma-separated field names for columns 6+ of a headerless file, "
                   "overriding the built-in 11-column layout. Vocabulary: hrms_ft, "
                   "vrms_ft, pdop, satellites, fix_type, collected_at, operator, "
                   "feature_code.")
def import_rtk_survey_cmd(csv_path, site_id, gdb, batch_id, hrms_threshold, vrms_threshold,
                         coord_format, extra_columns):
    """Import RTK survey CSV into SurveyPoints_Raw/QA (ArcGIS Pro)."""
    import uuid
    _guard("import-rtk-survey")
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.import_rtk_survey import parse_rtk_csv, import_rtk_survey, assign_qa_flags
    bid = batch_id or f"RTK-{uuid.uuid4().hex[:8].upper()}"
    extra = [c.strip() for c in extra_columns.split(",")] if extra_columns else None
    qa = QACollector()
    try:
        points = parse_rtk_csv(Path(csv_path), coord_format=coord_format,
                               extra_columns=extra, qa=qa)
    except ValueError as exc:
        raise click.ClickException(str(exc))
    for rec in qa.records:
        click.echo(f"[{rec.severity}] {rec.category}: {rec.message}")
    try:
        import_rtk_survey(gdb, site_id, bid, points, hrms_threshold, vrms_threshold)
    except RuntimeError as exc:
        raise click.ClickException(str(exc))
    passes = sum(1 for p in points if not assign_qa_flags(p, hrms_threshold, vrms_threshold))
    click.echo(f"Imported {len(points)} points: {passes} QA pass, {len(points)-passes} QA fail.")


@envmon.command("register-drone-flight")
@click.argument("flight_yaml", metavar="FLIGHT_YAML", type=click.Path(exists=True))
@click.option("--gdb", required=True, type=click.Path(),
              help="File geodatabase path (ArcGIS Pro required for the write).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Validate the flight YAML only; do not write to the GDB.")
@qa_report_options
def register_drone_flight_cmd(flight_yaml, gdb, dry_run, report, fail_on):
    """Tool 8.6: register a drone flight from an inventory YAML (ArcGIS Pro)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.register_drone_flight import (
        load_flight_yaml, validate_flight_record, write_drone_flight)
    rec = load_flight_yaml(Path(flight_yaml))
    qa = QACollector()
    validate_flight_record(rec, qa)
    if not dry_run and qa.counts_by_severity().get("ERROR", 0) == 0:
        _guard("register-drone-flight")
        if write_drone_flight(gdb, rec):
            click.echo(f"Flight {rec.flight_id} registered in {gdb}.")
        else:
            click.echo(f"DroneFlights table not found in {gdb}; nothing written.")
    _render_qa(qa, report, fail_on)


@envmon.command("validate-drone-products")
@click.option("--manifest", "manifest_path", required=True, type=click.Path(exists=True),
              help="Product manifest CSV (product_type, path, crs, vertical_datum, resolution_m).")
@click.option("--flight-id", required=True, help="Drone flight ID to stamp on records.")
@click.option("--check-paths", is_flag=True, default=False,
              help="Verify that each product path exists on disk.")
@qa_report_options
def validate_drone_products_cmd(manifest_path, flight_id, check_paths, report, fail_on):
    """Tool 8.8: validate a drone product manifest CSV (headless)."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.import_drone_products import (
        parse_product_manifest, validate_drone_products)
    records = parse_product_manifest(Path(manifest_path), flight_id)
    qa = QACollector()
    validate_drone_products(records, qa, check_paths=check_paths)
    _render_qa(qa, report, fail_on)


@envmon.command("import-drone-products")
@click.option("--manifest", "manifest_path", required=True, type=click.Path(exists=True),
              help="Product manifest CSV (product_type, path, crs, vertical_datum, resolution_m).")
@click.option("--flight-id", required=True,
              help="Drone flight ID. A matching DroneFlights row must already exist in the GDB.")
@click.option("--site-id", required=True,
              help="Site identifier stamped into run-history audit records "
                   "(ADR-0076); not read by the import itself.")
@click.option("--gdb", "gdb_path", required=True, type=click.Path(),
              help="File geodatabase path (ArcGIS Pro required).")
@click.option("--catalog-name", default="DroneMosaicDataset", show_default=True,
              help="Name of the existing mosaic dataset inside the GDB.")
@click.option("--gcp-csv", "gcp_csv_path", default=None, type=click.Path(exists=True),
              help="Optional GCP CSV (point_id, northing, easting, elevation, point_type).")
@qa_report_options
def import_drone_products_cmd(manifest_path, flight_id, site_id, gdb_path,
                              catalog_name, gcp_csv_path, report, fail_on):
    """Tool 8.8: import drone deliverables to raster catalog + GCP table (ArcGIS Pro)."""
    _guard("import-drone-products")
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.import_drone_products import (
        parse_product_manifest, validate_drone_products, classify_records,
        parse_gcp_csv, write_product_registry, add_rasters_to_catalog,
        write_gcp_features)
    records = parse_product_manifest(Path(manifest_path), flight_id)
    qa = QACollector()
    validate_drone_products(records, qa)
    if qa.has_blocking(allow_warnings=True, allow_errors=False):
        _render_qa(qa, report, fail_on)
        return
    rasters, others = classify_records(records)
    n_reg = write_product_registry(gdb_path, records)
    if n_reg:
        click.echo(f"Registered {n_reg} product(s) in DroneProductRegistry.")
    else:
        click.echo("DroneProductRegistry table not found; no products registered.")
    added = add_rasters_to_catalog(gdb_path, catalog_name, rasters)
    click.echo(f"Added {added} raster(s) to mosaic dataset '{catalog_name}'.")
    if others:
        click.echo(f"Path-registered {len(others)} non-raster product(s) "
                   f"(point cloud — no mosaic load in v1).")
    if gcp_csv_path:
        gcp_points = parse_gcp_csv(Path(gcp_csv_path), flight_id)
        n_gcp = write_gcp_features(gdb_path, gcp_points)
        click.echo(f"Wrote {n_gcp} GCP feature(s) to DroneControlPoints.")
    _render_qa(qa, report, fail_on)


@envmon.command("survey-to-well-elevation")
@click.argument("csv_path", metavar="CSV", type=click.Path(exists=True))
@click.option("--site", "site_id", required=True,
              help="Site ID matching SiteID in MonitoringWells.")
@click.option("--batch-id", default=None,
              help="Override auto-generated batch ID (default: RTK-<hex>).")
@click.option("--hrms-threshold", type=click.FloatRange(min=0), default=0.03, show_default=True,
              help="Max horizontal RMS error (ft) for QA pass.")
@click.option("--vrms-threshold", type=click.FloatRange(min=0), default=0.05, show_default=True,
              help="Max vertical RMS error (ft) for QA pass.")
@click.option("--elevation-type", default="TOC", show_default=True,
              help="ElevationType tag for ElevationHistory (e.g. TOC, GS).")
@click.option("--survey-date", default=None, type=IsoDate(),
              help="ISO date YYYY-MM-DD; defaults to today.")
@click.option("--vertical-datum", default="NAVD88", show_default=True,
              help="Vertical datum label stored in ElevationHistory.")
@click.option("--wells-csv", default=None, type=click.Path(exists=True),
              cls=XorOption, xor_with="gdb",
              help="CSV with a LocationID column — headless well list. "
                   "Mutually exclusive with --gdb.")
@click.option("--gdb", default=None, type=click.Path(),
              cls=XorOption, xor_with="wells_csv",
              help="File geodatabase: read well IDs from MonitoringWells and write "
                   "elevations (ArcGIS Pro). Mutually exclusive with --wells-csv.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Show the update plan without writing to the GDB (use with --gdb).")
@click.option("--approve", is_flag=True, default=False,
              help="Mark written ElevationHistory rows ApprovedForUse=1 "
                   "(default: pending — TOC_ft is updated, approval recorded as 0).")
@qa_report_options
def survey_to_well_elevation_cmd(csv_path, site_id, batch_id, hrms_threshold,
                                 vrms_threshold, elevation_type, survey_date,
                                 vertical_datum, wells_csv, gdb, dry_run, approve,
                                 report, fail_on):
    """Tool 8.5: push QA-passed RTK survey elevations to MonitoringWells.TOC_ft.

    Headless path (--wells-csv): parse RTK CSV, QA-filter, match to a known-wells
    CSV, print the plan — no arcpy. LOCAL path (--gdb): guard for arcpy, read well
    IDs from MonitoringWells, and (unless --dry-run) write TOC_ft + ElevationHistory.
    """
    import uuid
    from datetime import date as _date

    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.import_rtk_survey import parse_rtk_csv
    from autogis.core.envmon.reconcile_locations import read_well_ids_csv
    from autogis.core.envmon.survey_to_well_elevation import (
        build_elevation_history_records, select_rtk_elevations_for_wells,
        write_rtk_elevations_to_wells, sql_quote)

    if gdb and wells_csv:
        raise click.UsageError("--gdb and --wells-csv are mutually exclusive.")
    if not gdb and not wells_csv:
        raise click.UsageError(
            "Provide --wells-csv (headless well list) or --gdb (ArcGIS Pro).")
    if gdb:
        _guard("survey-to-well-elevation")

    bid = batch_id or f"RTK-{uuid.uuid4().hex[:8].upper()}"
    sdate = _date.fromisoformat(survey_date) if survey_date else _date.today()

    qa = QACollector()
    points = parse_rtk_csv(Path(csv_path), qa=qa)

    well_ids: set[str] = set()
    if wells_csv:
        well_ids = set(read_well_ids_csv(Path(wells_csv)))
    elif gdb:
        from autogis.runtime.sessions import arcpy_env as _arcpy
        _ax = _arcpy()
        wells_fc = str(Path(gdb) / "MonitoringWells")
        if _ax.Exists(wells_fc):
            with _ax.da.SearchCursor(wells_fc, ["LocationID"],
                                     f"SiteID='{sql_quote(site_id)}'") as cur:
                for row in cur:
                    if row[0]:
                        well_ids.add(str(row[0]).strip())

    plan = select_rtk_elevations_for_wells(
        points, well_ids, bid, qa,
        hrms_threshold_ft=hrms_threshold, vrms_threshold_ft=vrms_threshold,
        elevation_type=elevation_type)

    click.echo(f"Batch: {plan.batch_id}  Survey date: {sdate}  Site: {site_id}")
    click.echo(f"Updates: {len(plan.updates)}  Skipped: {len(plan.skipped)}  "
               f"Failed QA: {len(plan.failed_qa)}")
    for loc_id, elev in plan.updates.items():
        click.echo(f"  {loc_id}: {elev:.3f} ft ({plan.elevation_type})")

    if gdb and not dry_run and plan.updates:
        history_recs = build_elevation_history_records(
            plan, sdate, vertical_datum=vertical_datum, approved_for_use=approve)
        n = write_rtk_elevations_to_wells(gdb, site_id, plan, history_recs)
        click.echo(f"Updated {n} MonitoringWells records + "
                   f"{len(history_recs)} ElevationHistory rows.")

    _render_qa(qa, report, fail_on)


@envmon.command("update-well-elevations")
@click.option("--run-csv", "run_csv", required=True, type=click.Path(exists=True),
              help="CSV of the single LevelLoopRun row (Tool 8.1 --run-output).")
@click.option("--observations-csv", "observations_csv", required=True,
              type=click.Path(exists=True),
              help="CSV of adjusted LevelLoopObservation rows (Tool 8.1 --observations-output).")
@click.option("--site", "site_id", required=True,
              help="Site ID matching SiteID in MonitoringWells.")
@click.option("--wells-csv", default=None, type=click.Path(exists=True),
              cls=XorOption, xor_with="gdb",
              help="CSV with a LocationID column — headless well list. "
                   "Mutually exclusive with --gdb.")
@click.option("--gdb", default=None, type=click.Path(),
              cls=XorOption, xor_with="wells_csv",
              help="File geodatabase: read well IDs from MonitoringWells and write "
                   "TOC_ft + ElevationHistory (ArcGIS Pro). Mutually exclusive with --wells-csv.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Show the update plan without writing to the GDB (use with --gdb).")
def update_well_elevations_cmd(run_csv, observations_csv, site_id, wells_csv, gdb, dry_run):
    """Tool 8.2: push a closed level-loop run's elevations to MonitoringWells.TOC_ft.

    Headless path (--wells-csv): read the Tool 8.1 run + observations CSVs, filter to
    known wells, print the update plan -- no arcpy. LOCAL path (--gdb): guard for
    arcpy, read well IDs from MonitoringWells, and (unless --dry-run) write TOC_ft +
    ElevationHistory via update_well_elevations().
    """
    from autogis.core.common.schema.survey import LevelLoopObservation, LevelLoopRun
    from autogis.core.envmon.level_loop import (
        select_elevations_for_update, update_well_elevations)
    from autogis.core.envmon.reconcile_locations import read_well_ids_csv
    from autogis.core.envmon.survey_to_well_elevation import sql_quote

    if gdb and wells_csv:
        raise click.UsageError("--gdb and --wells-csv are mutually exclusive.")
    if not gdb and not wells_csv:
        raise click.UsageError(
            "Provide --wells-csv (headless well list) or --gdb (ArcGIS Pro).")
    if gdb:
        _guard("update-well-elevations")

    from autogis.core.common.qa import QACollector
    read_qa = QACollector()   # no QA report here: print encoding warnings
    runs = _read_records(run_csv, LevelLoopRun, qa=read_qa)
    observations = _read_records(observations_csv, LevelLoopObservation, qa=read_qa)
    for r in read_qa.records:
        click.echo(f"Warning: {r.category}: {r.message}", err=True)
    if len(runs) != 1:
        raise click.UsageError(f"Expected exactly one LevelLoopRun row, got {len(runs)}.")
    run = runs[0]

    well_ids: set[str] = set()
    if wells_csv:
        well_ids = set(read_well_ids_csv(Path(wells_csv)))
    elif gdb:
        from autogis.runtime.sessions import arcpy_env as _arcpy
        _ax = _arcpy()
        wells_fc = str(Path(gdb) / "MonitoringWells")
        if _ax.Exists(wells_fc):
            with _ax.da.SearchCursor(wells_fc, ["LocationID"],
                                     f"SiteID='{sql_quote(site_id)}'") as cur:
                for row in cur:
                    if row[0]:
                        well_ids.add(str(row[0]).strip())

    plan = select_elevations_for_update(run, observations, well_ids)

    if plan.blocked:
        raise click.ClickException(
            f"Update blocked: {plan.block_reason} "
            f"(misclosure={run.misclosure_ft} tolerance={run.closure_tolerance_ft} "
            f"adjusted={run.adjusted})")

    click.echo(f"Run: {plan.run_id}  Site: {site_id}")
    click.echo(f"Updates: {len(plan.updates)}  Skipped: {len(plan.skipped)}")
    for loc_id, elev in plan.updates.items():
        click.echo(f"  {loc_id}: {elev:.3f} ft (TOC)")

    if gdb and not dry_run and plan.updates:
        n = update_well_elevations(gdb, site_id, plan)
        click.echo(f"Updated {n} MonitoringWells records + "
                   f"{len(plan.updates)} ElevationHistory rows.")


@envmon.command("route-survey123")
@click.argument("input_path", metavar="INPUT", type=click.Path(exists=True))
@click.option("--site", "site_id", required=True)
@click.option("--gdb", "gdb_path", required=True, type=click.Path())
@click.option("--batch-id", default=None, help="Override auto-generated batch ID.")
@click.option("--format", "input_format",
              type=click.Choice(["csv", "json"]), default="csv", show_default=True)
@qa_report_options
def route_survey123_cmd(input_path, site_id, gdb_path, batch_id, input_format,
                        report, fail_on):
    """Route Survey123 field submissions into the GDB (ArcGIS Pro)."""
    import uuid
    import datetime as dt
    _guard("route-survey123")
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.normalize_survey123 import (
        normalize_survey123_submission, load_survey123_csv_submissions)
    from autogis.core.envmon.import_to_gdb import (
        append_records_idempotent, finalize_batch, write_qa_to_gdb)
    from autogis.core.envmon.gdb_schema import create_or_update_gdb_schema
    from autogis.runtime.sessions import arcpy_env

    bid = batch_id or f"S123-{uuid.uuid4().hex[:8].upper()}"
    qa = QACollector()
    gdb = Path(gdb_path)

    if input_format == "json":
        payload = _load_json_option(input_path, "--input")  # clean error, not a traceback (#656)
        wl, samp = normalize_survey123_submission(payload, site_id, bid, qa)
    else:
        try:
            wl, samp = load_survey123_csv_submissions(
                Path(input_path), site_id, bid, qa)
        except ValueError as exc:
            # Decode/CSV/OS read failures arrive normalized from the loader
            # (issue #439) -- report them before touching the geodatabase.
            raise click.ClickException(f"--input: {exc}")

    arcpy = arcpy_env()
    # Self-heal the schema BEFORE the batch row, as run_import
    # (import_to_gdb.py) and the EDD path (edd_importer.py) do. Without it, a
    # pre-2.8 GDB raises inside append_records_idempotent on the new
    # Env_Samples / Env_WaterLevels columns -- after the IN_PROGRESS batch row
    # is already written, so finalize_batch and write_qa_to_gdb never run and
    # the operator is left with an orphan batch and no QA. Additive and
    # idempotent, so it is a no-op on a current GDB.
    #
    # No `qa=` -- deliberately the EDD path's contract, not run_import's.
    # Passing the collector routes create_or_update_gdb_schema's blocking
    # missing_required_map_layer ERROR into has_blocking() below, which would
    # discard an otherwise valid field submission because the GDB lacks a
    # placeholder map layer. Preventing the crash is this call's job; adding a
    # new gate is not.
    create_or_update_gdb_schema(gdb)
    batch_fields = ["ImportBatchID", "SiteID", "SiteName", "SourceWorkbook",
                    "SourceWorkbookHash", "ImportDateTime", "ImportedBy",
                    "ParserProfile", "ImportMode", "QAStatus", "SourceSheets"]
    batch_row = [bid, site_id, "", str(input_path)[:255], "",
                 dt.datetime.now(), "survey123_router",
                 "Survey123", "append", "IN_PROGRESS", "Survey123 JSON/CSV"]
    with arcpy.da.InsertCursor(str(gdb / "Env_ImportBatch"), batch_fields) as cur:
        cur.insertRow(batch_row)

    wl_inserted = samp_inserted = 0
    if not qa.has_blocking():
        wl_inserted, _ = append_records_idempotent(
            gdb, "Env_WaterLevels", wl, qa, bid)
        samp_inserted, _ = append_records_idempotent(
            gdb, "Env_Samples", samp, qa, bid)

    counts = {"water_levels": wl_inserted, "samples": samp_inserted}
    outcome = "BLOCKED_BY_QA" if qa.has_blocking() else "COMPLETE"
    finalize_batch(gdb, bid, qa, counts, outcome)
    write_qa_to_gdb(gdb, qa, bid)

    click.echo(f"Batch {bid}: {wl_inserted} water levels, {samp_inserted} samples imported.")
    _render_qa(qa, report, fail_on)


@envmon.command("trace-survey123")
@click.option("--device", "device_paths", multiple=True, required=True,
              type=click.Path(exists=True, dir_okay=False), help="Closed device SQLite export; repeat for multiple devices.")
@click.option("--device-root", required=True, help="Exact top-level root in Surveys.data JSON; selects one form.")
@click.option("--device-key", default="globalid", show_default=True, help="Stable identity field in the selected device root.")
@click.option("--hosted-json", type=click.Path(exists=True, dir_okay=False), help="Complete version-1 hosted snapshot (see operator guide).")
@click.option("--hosted-url", help="HTTPS FeatureServer/<layer-id> URL; mutually exclusive with --hosted-json.")
@click.option("--hosted-key", default="globalid", show_default=True)
@click.option("--client-json", type=click.Path(exists=True, dir_okay=False), help="Optional complete client snapshot.")
@click.option("--client-url", help="Optional client HTTPS layer URL; mutually exclusive with --client-json.")
@click.option("--client-key", default="globalid", show_default=True, help="Client field retaining the original stable identity.")
@connection_profile_option
@click.option("--client-profile", default=None, help="Separate named client login profile; omitted means anonymous.")
@click.option("--out", required=True, type=click.Path(file_okay=False), help="New report directory; existing directories are refused.")
def trace_survey123_cmd(device_paths, device_root, device_key, hosted_json,
                        hosted_url, hosted_key, client_json, client_url,
                        client_key, profile, client_profile, out):
    """Trace device-to-hosted-to-client presence and write JSON/CSV evidence.

    Base install supports SQLite + saved snapshots; URLs need the survey123
    extra. Read-only. Exit 2 means discrepancies/review items, 1 means failure.
    Counts exclude inbox copies, edits, drafts, and ambiguous IDs from new work.
    """
    import importlib.util
    import sqlite3
    from autogis.core.envmon import submission_provenance as sp

    if bool(hosted_json) == bool(hosted_url):
        raise click.UsageError('Provide exactly one of --hosted-json or --hosted-url.')
    if client_json and client_url:
        raise click.UsageError('Provide only one of --client-json or --client-url.')
    if (profile and not hosted_url) or (client_profile and not client_url):
        raise click.UsageError('Profiles require the corresponding live URL.')
    # Usage errors are not logged: credential-bearing URLs never reach history.
    try:
        for url in (hosted_url, client_url):
            if url:
                sp.validate_layer_url(url)
    except ValueError as exc:
        raise click.UsageError(str(exc)) from None
    if (hosted_url or client_url) and importlib.util.find_spec('arcgis') is None:
        raise click.ClickException('Live tracing needs the ArcGIS API for Python. '
                                   'Install it with: pip install "autogis[survey123]"')

    def endpoint(json_path, url, key, login):
        if json_path:
            return sp.read_snapshot(Path(json_path), key_field=key)
        from arcgis.features import FeatureLayer
        try:
            layer = FeatureLayer(url, gis=agol_from_profile(login))
            snapshot = sp.fetch_snapshot(layer, source=url, key_field=key)
        except Exception:
            # Provider exceptions can contain request URLs/tokens. No echo to
            # console or run history; failure is never an empty successful leg.
            raise click.ClickException('Live snapshot failed. Check access, field names, '
                                       'and service availability, then retry.') from None
        return sp.validate_snapshot(snapshot, key_field=key)

    try:
        if Path(out).exists():
            raise ValueError('Report directory already exists; choose a new --out directory.')
        paths = [Path(p).resolve() for p in device_paths]
        if len(set(paths)) != len(paths):
            raise ValueError('The same device export was supplied more than once.')
        observations, device_sources = [], []
        for path in paths:
            records, source = sp.read_device(path, root=device_root, key_field=device_key)
            observations.extend(records)
            device_sources.append(source)
        hosted, hosted_source = endpoint(hosted_json, hosted_url, hosted_key, profile)
        client, client_source = (endpoint(client_json, client_url, client_key, client_profile)
                                 if client_json or client_url else (None, None))
        report = sp.reconcile(observations, hosted, client, sources=dict(
            device=device_sources, hosted=hosted_source, client=client_source))
        sp.write_report(report, Path(out))
    except (ValueError, OSError, sqlite3.Error) as exc:
        raise click.ClickException(str(exc)) from None
    click.echo(json.dumps(report['counts'], sort_keys=True))
    click.echo(f"Evidence report: {Path(out) / 'provenance.json'}")
    if any(r['status'] in {'needs_review', 'device_only', 'client_only',
                           'hosted_not_visible_at_client'} for r in report['records']):
        raise SystemExit(2)


@envmon.command("sync-survey123")
@click.option("--item-id", required=True,
              help="AGOL item ID of the survey's feature service.")
@click.option("--out", "out_dir", required=True,
              type=click.Path(file_okay=False),
              help="Staging directory (also holds the sync checkpoint).")
@connection_profile_option
@click.option("--since", "since_date", default=None,
              type=IsoDate(allow_time=True),
              help="Bounded replay: re-pull edits since this UTC date/time "
                   "(YYYY-MM-DD[THH:MM]); the checkpoint is not advanced.")
@click.option("--no-attachments", is_flag=True, default=False,
              help="Skip attachment-metadata fetch.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Fetch and summarize only; write nothing.")
@qa_report_options
def sync_survey123_cmd(item_id, out_dir, profile, since_date, no_attachments,
                       dry_run, report, fail_on):
    """S123 Phase 2: pull new/changed submissions into staging (live, read-only)."""
    import importlib.util
    import time as _time
    from datetime import datetime as dt, timezone as tz

    # Live command: fail before any network work with the exact install hint
    # (ADR-0112 install contract). find_spec never imports arcgis.
    if importlib.util.find_spec("arcgis") is None:
        raise click.ClickException(
            "sync-survey123 is a live command and needs the ArcGIS API for "
            'Python. Install it with: pip install "autogis[survey123]"')

    from autogis.core.common.qa import QACollector
    from autogis.core.envmon import survey_sync as ss

    replay_ms = None
    if since_date:
        try:
            parsed = dt.fromisoformat(since_date)
        except ValueError:
            raise click.UsageError(
                f"--since: cannot parse {since_date!r} (use YYYY-MM-DD[THH:MM]).")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz.utc)
        replay_ms = int(parsed.timestamp() * 1000)

    qa = QACollector()
    out = Path(out_dir)
    checkpoint = ss.read_checkpoint(out)
    # A checkpoint from a different survey would silently apply its
    # watermarks and fabricate deletes from its known-ID set (review round 1).
    if checkpoint and checkpoint.get("item_id") not in (None, item_id):
        raise click.ClickException(
            f"Staging directory {out} holds a checkpoint for item "
            f"{checkpoint.get('item_id')!r}, not {item_id!r} — use a "
            f"separate --out per survey.")
    gis = agol_from_profile(profile)
    pulls = ss.fetch_item_pulls(
        gis, item_id, checkpoint=checkpoint, replay_since_ms=replay_ms,
        include_attachments=not no_attachments)
    pulled_at_ms = int(_time.time() * 1000)
    mode = "replay" if replay_ms is not None else "sync"
    envelopes, new_cp = ss.sync_item(
        pulls, checkpoint, item_id=item_id, pulled_at_ms=pulled_at_ms,
        mode=mode, profile=profile or "", replay_since_ms=replay_ms, qa=qa)

    ops = {op: sum(1 for e in envelopes if e.operation == op)
           for op in ("add", "update", "delete")}
    summary = (f"{len(envelopes)} envelope(s): {ops['add']} add, "
               f"{ops['update']} update, {ops['delete']} delete "
               f"across {len(pulls)} layer(s)")
    if dry_run:
        click.echo(f"[dry-run] {summary} — nothing written.")
        _render_qa(qa, report, fail_on)
        return
    if not envelopes and checkpoint is not None:
        click.echo(f"Up to date — {summary}." if mode == "sync" else
                   f"Replay window empty — {summary}; checkpoint not advanced.")
        _render_qa(qa, report, fail_on)
        return

    stamp = (dt.fromtimestamp(pulled_at_ms / 1000,
                              tz=tz.utc).strftime("%Y%m%dT%H%M%S")
             + f"{pulled_at_ms % 1000:03d}Z")
    jsonl = out / f"envelopes_{stamp}.jsonl"
    csv_path = out / f"submissions_{stamp}.csv"
    ss.write_envelopes_jsonl(envelopes, jsonl)
    n_rows = ss.write_submissions_csv(
        envelopes, csv_path,
        date_fields={f for p in pulls for f in p.date_fields})
    if mode == "sync":
        # checkpoint only advances after the staging artifacts are durable
        ss.write_checkpoint(out, new_cp)
    click.echo(f"{summary}\n  envelopes: {jsonl}\n  submissions CSV: "
               f"{csv_path} ({n_rows} row(s))"
               + ("" if mode == "sync"
                  else "\n  replay: checkpoint not advanced"))
    _render_qa(qa, report, fail_on)


@envmon.command("create-sampling-plan")
@click.option("--wells-csv", required=True, type=click.Path(exists=True),
              help="CSV of well network (required: location_id; optional: matrix, "
                   "analyte_groups).")
@click.option("--analyte-groups", required=True, type=click.Path(exists=True),
              help="YAML mapping group_name -> {bottles, bottle_size_ml, "
                   "preservation, matrix}.")
@click.option("--event-date", required=True, type=IsoDate(),
              help="Planned sampling date YYYY-MM-DD.")
@click.option("--site-id", default="", help="Site ID.")
@click.option("--prior-event-date", default=None, type=IsoDate(),
              help="Prior event date YYYY-MM-DD (optional).")
@click.option("--samples-output", required=True, type=click.Path(dir_okay=False),
              help="Path to write planned sample list CSV.")
@click.option("--bottles-output", required=True, type=click.Path(dir_okay=False),
              help="Path to write bottle count summary CSV.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error")
def create_sampling_plan_cmd(wells_csv, analyte_groups, event_date, site_id,
                              prior_event_date, samples_output, bottles_output,
                              report, fail_on):
    """Tool 7.2: generate planned sample list and bottle count for an event (headless)."""
    from datetime import date as _date
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.sampling_plan import (
        read_well_network_csv, create_sampling_plan,
        PlannedSample, BottleCountRow)

    wells = read_well_network_csv(Path(wells_csv))
    groups = _read_yaml(analyte_groups)
    ev_date = _date.fromisoformat(event_date)
    prior = _date.fromisoformat(prior_event_date) if prior_event_date else None
    qa = QACollector()

    plan = create_sampling_plan(
        wells, groups, site_id=site_id,
        event_date=ev_date, prior_event_date=prior, qa=qa)

    write_records_csv(plan.samples, Path(samples_output),
                      record_class=PlannedSample)
    write_records_csv(plan.bottle_summary, Path(bottles_output),
                      record_class=BottleCountRow)
    click.echo(f"Sampling plan: {len(plan.samples)} planned samples  "
               f"→ {samples_output}")
    click.echo(f"Bottle summary: {len(plan.bottle_summary)} groups  "
               f"→ {bottles_output}")
    _render_qa(qa, report, fail_on)
