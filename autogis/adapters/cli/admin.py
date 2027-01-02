"""Commands whose tool-registry domain is ``admin``
(``autogis envmon list-tools --domain admin``); see ADR-0143.
"""

import os
from pathlib import Path

import click

from autogis.adapters.param_types import CommaList, IsoDate, SuggestedChoice
from autogis.core.envmon.synthetic_workbook import MESSINESS
from autogis.runtime.capabilities import RUNTIME_CLASSES, TOOL_REGISTRY
from autogis.adapters.cli._shared import (
    _guard,
    _history_destination,
    _read_records,
    _read_yaml,
    _render_qa,
    envmon,
    qa_report_options,
)


@envmon.command("parser-profile")
@click.argument("profile", type=click.Path(exists=True))
@click.argument("workbook", type=click.Path(exists=True))
def parser_profile_cmd(profile, workbook):
    """Tool 9: load a parser profile and open it against a workbook (headless)."""
    from autogis.core.common.config import ConfigError, ParserProfile
    from autogis.core.envmon.excel_profile_reader import ProfileWorkbookReader

    try:
        parser = ParserProfile.load(Path(profile))
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    try:
        reader = ProfileWorkbookReader(Path(workbook), parser)
    except Exception as exc:  # the reader's own open guard is this broad too
        raise click.ClickException(f"cannot open workbook {workbook}: {exc}")
    click.echo(f"Profile '{parser.profile_id}' opened against "
               f"{len(reader.sheet_names())} sheet(s).")


def _validate_site_id(ctx, param, value):
    # Delegate to the core guard (single source of truth); it also protects
    # library callers of plan_site_skeleton.
    from autogis.core.envmon.init_site import check_site_id
    try:
        check_site_id(value)
    except ValueError as exc:
        raise click.BadParameter(str(exc))
    return value


def _validate_site_name(ctx, param, value):
    from autogis.core.envmon.init_site import check_site_name
    try:
        check_site_name(value)
    except ValueError as exc:
        raise click.BadParameter(str(exc))
    return value


@envmon.command("init-site")
@click.option("--site-id", required=True, callback=_validate_site_id,
              help="Site identifier, e.g. H281 (letters/digits, '-' and '_' only).")
@click.option("--site-name", required=True, callback=_validate_site_name,
              help="Human-readable site name (no double-quotes or backslashes).")
@click.option("--dest", type=click.Path(file_okay=False), default=None,
              help="Config root to write under (default: the packaged autogis/config).")
@click.option("--force", is_flag=True, default=False,
              help="Overwrite existing target files (default: refuse).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Render, validate and report without writing any file.")
def init_site_cmd(site_id, site_name, dest, force, dry_run):
    """Phase 3: scaffold a new site's config skeleton from versioned templates.

    Renders the site / event / parser / figure config-family skeletons with the
    site identity substituted, guards existing files against overwrite, lists
    every _TODO anchor to complete, and runs the existing loaders as structural
    validators. Headless (arcpy-free).
    """
    import autogis
    from autogis.core.envmon.init_site import (
        plan_site_skeleton, regulatory_gaps, scan_anchors, validate_skeleton,
        write_skeleton)

    config_root = (Path(dest) if dest
                   else Path(autogis.__file__).resolve().parent / "config")
    files = plan_site_skeleton(site_id, site_name, config_root)
    validation = validate_skeleton(files)   # validates rendered text; dry-run safe

    blocked = []
    if dry_run:
        click.echo(f"[dry-run] would scaffold {len(files)} file(s) under {config_root}:")
        for sf in files:
            click.echo(f"  ({sf.family}) {sf.target}")
    else:
        written, blocked = write_skeleton(files, force=force)
        for p in written:
            click.echo(f"wrote {p}")
        for p in blocked:
            click.echo(f"[ERROR] exists, not overwritten (use --force): {p}")

    for family, ok, msg in validation:
        click.echo(f"validate {family}: {'OK' if ok else 'FAIL — ' + msg}")

    click.echo("Anchors to complete before production use:")
    total = 0
    for sf in files:
        for line_no, line in scan_anchors(sf.text):
            total += 1
            click.echo(f"  {sf.target.name}:{line_no}: {line}")
    click.echo(f"{total} _TODO anchor(s) across {len(files)} file(s).")

    gaps = regulatory_gaps()
    if gaps:
        click.echo("Regulatory content to configure (NOT scaffolded):")
        for g in gaps:
            click.echo(f"  - {g}")

    if blocked or any(not ok for _, ok, _ in validation):
        raise SystemExit(1)


@envmon.command("validate-recipe")
@click.argument("recipe", type=click.Path(exists=True, dir_okay=False))
def validate_recipe_cmd(recipe):
    """Phase 5: validate a saved linear workflow-recipe YAML (headless).

    Checks the recipe structure (name, ordered steps, each step's command /
    values / fail_on / pause_on_warning / message). The GUI workflow builder
    saves/loads this format; a recipe can also be hand-authored and checked here.
    """
    from autogis.core.common.config import ConfigError
    from autogis.core.common.workflow_recipe import load_recipe
    try:
        data = load_recipe(Path(recipe))
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    click.echo(f"Recipe '{data['name']}' OK — {len(data['steps'])} step(s).")


@envmon.command("run-recipe")
@click.argument("recipe", type=click.Path(exists=True, dir_okay=False))
@click.option("--job-root", type=click.Path(file_okay=False), default=None,
              help="Directory for per-step outputs (default: a fresh temp dir).")
@click.option("--local-python", type=click.Path(), default=None,
              help="Python interpreter for LOCAL (arcpy) steps.")
@click.option("--timeout", type=click.FloatRange(min=0), default=None,
              help="Per-step timeout in seconds.")
@click.option("--continue-through-review", is_flag=True, default=False,
              help="Auto-resume past review checkpoints instead of stopping.")
def run_recipe_cmd(recipe, job_root, local_python, timeout,
                   continue_through_review):
    """Phase 5: run a saved workflow recipe headlessly, one step at a time.

    Loads/validates the recipe, then drives each step through the shared
    WorkflowRunner, reporting each decision. Stops at a review checkpoint unless
    --continue-through-review is given. Exit code: 0 done, 1 halted/errored,
    2 paused-for-review, 130 cancelled.
    """
    import subprocess
    import tempfile

    from autogis.adapters.workflow.executor import recipe_paths
    from autogis.adapters.workflow.runner import RunState, WorkflowRunner
    from autogis.adapters.recipe_workflow import recipe_to_workflow
    from autogis.core.common.config import ConfigError
    from autogis.core.common.workflow_recipe import load_recipe

    try:
        workflow = recipe_to_workflow(load_recipe(Path(recipe)))
    except ConfigError as exc:
        raise click.ClickException(str(exc))

    root = (Path(job_root) if job_root
            else Path(tempfile.mkdtemp(prefix="autogis_recipe_")))
    # An early step or the recipe itself could append to a later step's file.
    ctx = click.get_current_context()
    try:
        history = _history_destination(ctx, recipe_paths(workflow, root))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        history = None  # e.g. a manifest that an earlier step has yet to create
    ctx.meta["autogis.skip_history"] = history is None
    runner = WorkflowRunner(workflow, root, local_python=local_python,
                            timeout=timeout)
    click.echo(f"Running recipe '{workflow.name}' "
               f"({len(workflow.steps)} step(s)) under {root}")

    terminal = {RunState.DONE, RunState.HALTED, RunState.CANCELLED}
    try:
        while runner.status not in terminal:
            if runner.status is RunState.PAUSED:
                if continue_through_review:
                    runner.resume()
                    continue
                break
            try:
                result = runner.advance()
            except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
                # run_step failed (timeout / missing local_python / bad command);
                # the runner is already HALTED. Report and stop.
                click.echo(f"[step {len(runner.results)}] ERROR: {exc}")
                break
            n = len(runner.results) - 1
            click.echo(f"[step {n}] {result.decision.value}: {result.reason}"
                       + (f" (exit {result.exit_code})"
                          if result.exit_code is not None else ""))
    except KeyboardInterrupt:
        # Ctrl-C during a step: the runner already left the step (HALTED). Report
        # the standard cancellation exit code rather than Click's Abort (exit 1).
        click.echo("Interrupted.")
        raise SystemExit(130)

    status = runner.status
    click.echo(f"Final: {status.value}")
    code = {RunState.DONE: 0, RunState.HALTED: 1, RunState.PAUSED: 2,
            RunState.CANCELLED: 130}.get(status, 1)
    if code:
        raise SystemExit(code)


@envmon.command("validate-config")
@click.argument("site_config", type=click.Path(exists=True))
@click.option("--profile", "profiles", multiple=True, type=click.Path(exists=True),
              help="Parser profile(s) to validate (repeatable).")
@click.option("--figure", "figures", multiple=True, type=click.Path(exists=True),
              help="Figure spec(s) to validate (repeatable).")
@click.option("--analytes", default=None, type=click.Path(exists=True),
              help="Analyte dictionary (default: none; cross-file checks skipped).")
@click.option("--screening", default=None, type=click.Path(exists=True),
              help="Screening levels file.")
@click.option("--report", default=None, type=click.Path(),
              help="Write report to PATH (.md/.json/.csv by extension).")
@click.option("--fail-on", type=click.Choice(["error", "warning"]), default="error")
def validate_config_cmd(site_config, profiles, figures, analytes, screening,
                        report, fail_on):
    """Tool: validate a per-site config bundle (headless)."""
    from autogis.core.envmon.validate_config import validate_env_config

    qa = validate_env_config(
        Path(site_config), [Path(p) for p in profiles],
        [Path(f) for f in figures],
        Path(analytes) if analytes else None,
        Path(screening) if screening else None)
    _render_qa(qa, report, fail_on)


@envmon.command("manage-analyte-dict")
@click.argument("analytes", type=click.Path(exists=True))
@click.option("--list", "do_list", is_flag=True, default=False,
              help="Print the resolved analyte table sorted by display_order.")
@click.option("--check", "do_check", is_flag=True, default=False,
              help="Run validation checks (default when --list is absent).")
@qa_report_options
def manage_analyte_dict_cmd(analytes, do_list, do_check, report, fail_on):
    """Tool: validate / inspect the analyte dictionary (read-only, headless)."""
    from autogis.core.common.config import ConfigError
    from autogis.core.envmon.manage_analyte_dict import (
        check_analyte_dictionary, list_analytes)

    if do_list:
        try:
            rows = list_analytes(Path(analytes))
        except ConfigError as exc:
            raise click.ClickException(str(exc))
        header = f"{'display':>7}  {'canonical':<24} {'abbr':<8} {'group':<14} aliases"
        click.echo(header)
        for row in rows:
            click.echo(f"{row['display_order']:>7}  {row['canonical']:<24} "
                       f"{row['abbreviation']:<8} {row['analytical_group']:<14} "
                       f"{row['alias_count']}")
        if not do_check:
            return
    # Default to check when --list was not requested, or when both given.
    try:
        qa = check_analyte_dictionary(Path(analytes))
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    _render_qa(qa, report, fail_on)


@envmon.command("manage-screening-levels")
@click.argument("screening", type=click.Path(exists=True))
@click.option("--analytes", default=None, type=click.Path(exists=True))
@click.option("--list", "do_list", is_flag=True, default=False,
              help="Print analyte/matrix/value table.")
@qa_report_options
def manage_screening_levels_cmd(screening, analytes, do_list, report, fail_on):
    """Validate and inspect the screening levels YAML (headless)."""
    from autogis.core.common.config import ConfigError
    from autogis.core.envmon.manage_screening_levels import (
        check_screening_levels, load_screening_entries)
    if do_list:
        try:
            entries = load_screening_entries(Path(screening))
        except ConfigError as exc:
            raise click.ClickException(str(exc))
        click.echo(f"{'analyte':<28} {'matrix':<6} {'value':>10}  units")
        for e in sorted(entries, key=lambda x: (x.matrix, x.analyte)):
            v = str(e.value) if e.value is not None else "null"
            click.echo(f"{e.analyte:<28} {e.matrix:<6} {v:>10}  {e.units}")
        if not analytes:
            return
    try:
        qa = check_screening_levels(Path(screening), Path(analytes) if analytes else None)
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    _render_qa(qa, report, fail_on)


@envmon.command("portfolio-metrics")
@click.option("--run-history", required=True, type=click.Path(),
              help="run_history.csv path (need not exist; treated as empty if absent).")
@click.option("--required-tool", "required_tools", multiple=True,
              type=SuggestedChoice(sorted(t.command for t in TOOL_REGISTRY)),
              help="Tool name that must have succeeded per site (repeatable).")
@click.option("--site", "site_ids", multiple=True,
              help="Restrict to this site ID (repeatable). Default: every site "
                   "found in the run history.")
@click.option("--output", default=None, type=click.Path(dir_okay=False),
              help="Optional CSV path for the per-site rollup.")
@qa_report_options
def portfolio_metrics_cmd(run_history, required_tools, site_ids, output,
                          report, fail_on):
    """Roll up per-site report readiness across a multi-site run history."""
    from autogis.core.common.qa import QACollector
    from autogis.core.common.run_history import RunHistory
    from autogis.core.envmon.portfolio_metrics import (
        build_portfolio_metrics,
        write_portfolio_csv,
    )

    history = RunHistory(Path(run_history))
    qa = QACollector()
    statuses = build_portfolio_metrics(
        history, list(required_tools),
        site_ids=list(site_ids) or None,
        qa=qa,
    )

    n_ready = sum(1 for s in statuses if s.ready)
    click.echo(f"Sites: {len(statuses)}  Ready: {n_ready}  Not ready: {len(statuses) - n_ready}")
    for s in statuses:
        click.echo(f"  {s.site_id}: {'READY' if s.ready else 'NOT READY'}"
                   + (f" (missing: {s.missing_tools})" if s.missing_tools else ""))

    if output:
        write_portfolio_csv(statuses, Path(output))
        click.echo(f"Results written: {output}")

    _render_qa(qa, report, fail_on)


@envmon.command("gen-synthetic-workbook")
@click.option("--site-id", default="TEST01", help="Synthetic site_id.")
@click.option("--wells", default=10, type=click.IntRange(min=0), help="Number of wells.")
@click.option("--events", default=4, type=click.IntRange(min=0), help="Number of events.")
@click.option("--features", default="", type=CommaList(MESSINESS),
              help="Comma-separated messiness features (e.g. 'nondetects,rpd_sheet').")
@click.option("--seed", default=0, type=int, help="Deterministic seed.")
@click.option("--out", "out_path", required=True, type=click.Path(dir_okay=False),
              help="Output .xlsx path.")
def gen_synthetic_workbook_cmd(site_id, wells, events, features, seed, out_path):
    """Tool 10.6: write a seeded synthetic environmental workbook for parser hardening."""
    from autogis.core.envmon.synthetic_workbook import (
        MESSINESS, generate_workbook, WorkbookScenario)

    feats = {f.strip() for f in features.split(",") if f.strip()}
    scenario = WorkbookScenario(site_id=site_id, n_wells=wells, n_events=events,
                                features=feats, seed=seed)
    try:
        out = generate_workbook(scenario, Path(out_path))
    except ValueError as exc:
        raise click.BadParameter(
            f"{exc}; valid: {', '.join(sorted(MESSINESS))}",
            param_hint="--features")
    click.echo(f"Written: {out}  (wells={wells}, events={events}, "
               f"features={sorted(feats) or 'clean'}, seed={seed})")


@envmon.command("run-history-report")
@click.option("--results-csv", required=True, type=click.Path(exists=True),
              help="CSV export of Env_AnalyticalResults (all events).")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output summary CSV path.")
@qa_report_options
def run_history_report_cmd(results_csv, output, report, fail_on):
    """Per-location per-analyte history summary across events."""
    from autogis.core.common.qa import QACollector
    from autogis.core.common.records_csv import write_records_csv
    from autogis.core.envmon.gdb_schema import AnalyticalResultRecord
    from autogis.core.envmon.history_report import build_history_report, HistorySummaryRow

    qa = QACollector()
    results = _read_records(results_csv, AnalyticalResultRecord, qa=qa)
    rows = build_history_report(results, qa=qa)
    out = write_records_csv(rows, Path(output), record_class=HistorySummaryRow)
    click.echo(f"Written: {out}  ({len(rows)} history row(s))")
    _render_qa(qa, report, fail_on)


@envmon.command("validate-schedule")
@click.option("--schedule", "schedule_path", required=True,
              type=click.Path(exists=True),
              help="Monitoring schedule YAML.")
@click.option("--analyte-dict", default=None, type=click.Path(exists=True),
              help="CSV with AnalyteCanonicalName column; optional.")
@qa_report_options
def validate_schedule_cmd(schedule_path, analyte_dict, report, fail_on):
    """Validate monitoring schedule YAML structure and analyte names."""
    import csv as _csv
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.validate_schedule import validate_schedule

    schedule = _read_yaml(schedule_path)
    adict = None
    if analyte_dict:
        with Path(analyte_dict).open(newline="", encoding="utf-8-sig") as fh:
            adict = {row["AnalyteCanonicalName"]
                     for row in _csv.DictReader(fh)
                     if row.get("AnalyteCanonicalName")}
    qa = QACollector()
    validate_schedule(schedule, adict, qa=qa)
    _render_qa(qa, report, fail_on)


@envmon.command("run-history")
@click.option(
    "--run-history", "history_path", required=True, type=click.Path(),
    help="Path to run_history.csv (need not exist; treated as empty if absent).",
)
@click.option("--site", "site_id", default=None, help="Filter by site ID.")
@click.option("--tool", "tool_name", default=None,
              type=SuggestedChoice(sorted(t.command for t in TOOL_REGISTRY)),
              help="Filter by tool name.")
@click.option(
    "--status", default=None,
    type=click.Choice(["success", "warning", "error", "cancelled"]),
    help="Filter by run status.",
)
@click.option("--since", default=None, type=IsoDate(allow_time=True),
              help="Only runs since this ISO date (YYYY-MM-DD).")
@click.option("--limit", type=click.IntRange(min=0), default=0,
              help="Max records to show (0 = all).")
@click.option(
    "--format", "fmt",
    type=click.Choice(["table", "csv", "json"]),
    default="table", show_default=True,
)
def run_history_cmd(history_path, site_id, tool_name, status, since, limit, fmt):
    """Query the tool run history CSV (headless)."""
    import json as _json
    import csv as _csv
    import io
    from datetime import datetime as _dt
    from dataclasses import asdict
    from autogis.core.common.run_history import RunHistory

    history = RunHistory(Path(history_path))
    since_dt = _dt.fromisoformat(since) if since else None
    records = history.query(
        site_id=site_id,
        tool_name=tool_name,
        since=since_dt,
        status=status,
    )
    if limit and limit > 0:
        records = records[-limit:]

    # Each format handles the empty case itself so json/csv stay machine-parseable
    # ([] / header-only); the human-readable count is emitted only for `table`.
    if fmt == "json":
        payload = []
        for r in records:
            d = asdict(r)
            d["started_at"] = r.started_at.isoformat()
            d["finished_at"] = r.finished_at.isoformat()
            payload.append(d)
        click.echo(_json.dumps(payload, indent=2))
    elif fmt == "csv":
        buf = io.StringIO()
        cols = [
            "run_id", "tool_name", "site_id", "event_id",
            "started_at", "finished_at", "status",
            "qa_count_error", "qa_count_warning", "message",
        ]
        w = _csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore",
                            lineterminator="\n")  # stdout adds the CRLF on Windows (#723)
        w.writeheader()
        for r in records:
            row = asdict(r)
            row["started_at"] = r.started_at.isoformat()
            row["finished_at"] = r.finished_at.isoformat()
            w.writerow(row)
        click.echo(buf.getvalue().rstrip())
    else:  # table
        hdr = (
            f"{'tool_name':<28} {'site_id':<12} {'status':<10}"
            f" {'finished_at':<20} msg"
        )
        click.echo(hdr)
        click.echo("-" * len(hdr))
        for r in records:
            click.echo(
                f"{r.tool_name:<28} {r.site_id:<12} {r.status:<10} "
                f"{r.finished_at.isoformat():<20} {r.message[:40]}"
            )
        click.echo(f"\n{len(records)} record(s).")


# --------------------------------------------------------------------------
# LOCAL tools (2-8) — registered but runtime-guarded. The core call is only
# reached when arcpy is present (in ArcGIS Pro). No rich ergonomics here; the
# .pyt is their primary UI (Global Constraints).
# --------------------------------------------------------------------------
@envmon.command("qualify")
@click.option("--out", "out_dir", required=True,
              type=click.Path(file_okay=False),
              help="Directory for qualification.json/.md and run history.")
@click.option("--self-test", is_flag=True,
              help="Run only the two detector canaries.")
def qualify_cmd(out_dir, self_test):
    """Qualify the installed ArcGIS Pro runtime and Python toolbox."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ["AUTOGIS_RUN_HISTORY"] = str(out_dir / "run_history.csv")
    try:
        _guard("qualify")
    except click.ClickException as exc:
        click.echo(f"Precondition failed: {exc.format_message()}", err=True)
        raise SystemExit(2)

    from autogis.adapters.qualification import (
        QualificationPreconditionError,
        run_qualification,
    )
    try:
        report, paths, exit_code = run_qualification(
            out_dir, self_test=self_test)
    except QualificationPreconditionError as exc:
        click.echo(f"Precondition failed: {exc}", err=True)
        raise SystemExit(2)

    click.echo(f"Wrote report: {paths[0]}")
    click.echo(f"Wrote report: {paths[1]}")
    summary = report.summary
    click.echo(
        f"Summary: {summary['pass']} pass, {summary['fail']} fail, "
        f"{summary['skip']} skip")
    if self_test:
        click.echo("Self-test: " + ("PASS" if exit_code == 0 else "FAIL"))
    if exit_code:
        raise SystemExit(exit_code)


@envmon.command("full-pipeline")
@click.argument("site_config", type=click.Path(exists=True))
@click.argument("workbook", type=click.Path(exists=True))
def full_pipeline_cmd(site_config, workbook):
    """Tool 7: run the full import-to-figures pipeline (ArcGIS Pro)."""
    _guard("full-pipeline")
    from autogis.core.envmon import import_to_gdb  # noqa: F401
    raise click.ClickException(
        "full-pipeline runs inside ArcGIS Pro only. Use the FullPipeline "
        "tool in the .pyt toolbox."
    )


@envmon.command("upgrade-schema")
@click.argument("gdb")
@click.option("--spatial-reference", "spatial_reference", type=int, default=4326,
              help="WKID for the output spatial reference (default: 4326 = GCS WGS 1984).")
def upgrade_schema_cmd(gdb, spatial_reference):
    """Upgrade a file GDB to the current envmon schema version (ArcGIS Pro)."""
    _guard("upgrade-schema")
    from autogis.core.envmon.upgrade_schema import upgrade_gdb_schema, format_report
    report = upgrade_gdb_schema(gdb, spatial_reference)
    click.echo(format_report(report))


@envmon.command("new-flight-yaml")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Path to write the drone flight inventory YAML.")
@click.option("--set", "overrides", multiple=True, metavar="KEY=VALUE",
              help="Pre-fill a field, e.g. --set site_id=H281_Glasgow. Repeatable.")
@click.option("--overwrite", is_flag=True, default=False,
              help="Overwrite --output if it already exists (default: refuse, so "
                   "a rerun can't clobber a filled inventory).")
def new_flight_yaml_cmd(output, overrides, overwrite):
    """Tool 8.6a: write a ready-to-edit drone flight inventory YAML (headless).

    Scaffolds the YAML that register-drone-flight consumes -- there was no
    generator, so a 1-off had to hand-author every key. Fill the required
    fields, then validate headlessly:
    `register-drone-flight <yaml> --gdb <gdb> --dry-run`.
    """
    import yaml as _yaml
    from autogis.core.envmon.register_drone_flight import (
        _FLIGHT_REQUIRED, flight_yaml_template)

    keys = flight_yaml_template()
    parsed: dict = {}
    for item in overrides:
        key, sep, val = item.partition("=")
        key = key.strip()
        if not sep:
            raise click.UsageError(f"--set expects KEY=VALUE, got {item!r}.")
        if key not in keys:
            raise click.UsageError(
                f"--set: unknown field {key!r}. Valid fields: "
                f"{', '.join(keys)}.")
        parsed[key] = val.strip()

    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    content = _yaml.dump(flight_yaml_template(parsed), allow_unicode=True,
                         sort_keys=False)
    if overwrite:
        out.write_text(content, encoding="utf-8")
    else:
        # Exclusive create ("x" = O_EXCL): atomically fails if the path exists,
        # closing the check-then-write race two concurrent runs would otherwise
        # share (both passing an exists() check, the later clobbering the first).
        try:
            with out.open("x", encoding="utf-8") as fh:
                fh.write(content)
        except FileExistsError:
            raise click.UsageError(
                f"{out} already exists; refusing to overwrite (a rerun would "
                f"replace a possibly-filled flight inventory with the blank "
                f"template). Pass --overwrite to replace it, or choose a "
                f"different --output.")
    click.echo(
        f"Flight YAML template written: {out}\n"
        f"Fill the required fields ({', '.join(_FLIGHT_REQUIRED)}), then "
        f"validate:\n"
        f"  autogis envmon register-drone-flight {out} --gdb <gdb> --dry-run")


@envmon.command("list-tools")
@click.option("--runtime", "runtime_filter", default=None,
              type=click.Choice(sorted(RUNTIME_CLASSES),
                                case_sensitive=False))
@click.option("--domain", default=None,
              type=click.Choice(sorted({t.domain for t in TOOL_REGISTRY}),
                                case_sensitive=False))
@click.option("--status", default=None,
              type=click.Choice(["stable", "draft", "planned", "deprecated"],
                                case_sensitive=False))
@click.option("--search", default=None)
@click.option("--verbose", is_flag=True, default=False)
def list_tools_cmd(runtime_filter, domain, status, search, verbose):
    """List available envmon + agol tools with capability metadata (headless)."""
    from autogis.core.envmon.tool_registry import (
        get_all_tools, filter_tools, format_tool_table)

    entries = filter_tools(get_all_tools(), runtime=runtime_filter,
                           domain=domain, status=status, search=search)
    if not entries:
        click.echo("No tools match the given filters.")
        return
    click.echo(format_tool_table(entries, verbose=verbose))
    click.echo(f"\n{len(entries)} tool(s).")


@envmon.command("generate-job-queue")
@click.option("--manifest", required=True, type=click.Path(exists=True),
              help="YAML with sites, tools, and optional per-tool args.")
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Output JSON queue file.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error", show_default=True)
def generate_job_queue_cmd(manifest, output, report, fail_on):
    """Tool 10.4: generate an ordered job-queue JSON from a manifest YAML (headless)."""
    import json as _json
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.job_queue import generate_job_queue

    spec = _read_yaml(manifest, allow_empty=True) or {}
    site_ids = spec.get("sites") or []
    tool_names = spec.get("tools") or []
    extra_args = spec.get("args") or {}
    qa = QACollector()
    entries = generate_job_queue(site_ids, tool_names, extra_args, qa=qa)
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_json.dumps([e.to_dict() for e in entries], indent=2),
                   encoding="utf-8")
    click.echo(f"Jobs: {len(entries)}  Output: {output}")
    _render_qa(qa, report, fail_on)


@envmon.command("draft-parser-profile")
@click.argument("workbook", type=click.Path(exists=True))
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Path to write the draft YAML profile.")
@click.option("--profile-id", default="DRAFT", show_default=True,
              help="Profile ID embedded in the output YAML.")
@click.option("--scan-rows", type=click.IntRange(min=0), default=40, show_default=True,
              help="Rows to scan per sheet for structure detection.")
def draft_parser_profile_cmd(workbook, output, profile_id, scan_rows):
    """Tool 2.1: inspect a workbook and write a draft parser profile YAML (headless)."""
    import yaml as _yaml
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.excel_workbook_inspector import (
        inspect_workbook_structure,
        propose_parser_profile,
    )

    qa = QACollector()
    report = inspect_workbook_structure(Path(workbook), scan_rows=scan_rows, qa=qa)
    profile_dict = propose_parser_profile(report, profile_id=profile_id)
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_yaml.dump(profile_dict, allow_unicode=True, sort_keys=False),
                   encoding="utf-8")
    click.echo(f"Draft profile written: {out}  "
               f"({len(report.sheets)} sheet(s) — REVIEW BEFORE USE)")
    if qa.records:
        _render_qa(qa, None, "error")


@envmon.command("draft-edd-profile")
@click.argument("sample_file", type=click.Path(exists=True))
@click.option("--output", required=True, type=click.Path(dir_okay=False),
              help="Path to write the draft LabEDD profile YAML.")
@click.option("--profile-id", default="DRAFT", show_default=True,
              help="Profile ID embedded in the output YAML.")
@click.option("--lab-name", default=None,
              help="Lab name for the profile (default: sample file stem).")
def draft_edd_profile_cmd(sample_file, output, profile_id, lab_name):
    """Tool 2.3a: inspect a sample lab EDD and write a draft LabEDD profile
    YAML (headless). Counterpart to draft-parser-profile for flat lab EDDs."""
    import yaml as _yaml
    from autogis.core.envmon.edd_profile_draft import (
        REQUIRED_FIELDS,
        draft_edd_profile,
        drafted_profile_to_yaml_dict,
    )

    try:
        drafted = draft_edd_profile(Path(sample_file))
    except ValueError as exc:
        raise click.ClickException(str(exc))
    profile_dict = drafted_profile_to_yaml_dict(
        drafted, profile_id=profile_id,
        lab_name=lab_name or Path(sample_file).stem)
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_yaml.dump(profile_dict, allow_unicode=True,
                              sort_keys=False),
                   encoding="utf-8")
    # count only actionable review items (required unmapped or ambiguous),
    # not optional fields simply absent from the export
    review = sum(1 for f in drafted.fields if f.status == "NEEDS_REVIEW"
                 and (f.candidates or f.canonical_name in REQUIRED_FIELDS))
    click.echo(f"Draft profile written: {out}  "
               f"({review} field(s) need review — REVIEW BEFORE USE)")
    click.echo("Next: edit the _TODO mappings, then test headlessly with "
               "'autogis envmon batch-import-workbooks' before import-edd.")
