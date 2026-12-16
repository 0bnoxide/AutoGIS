"""Commands whose tool-registry domain is ``agol``
(``autogis envmon list-tools --domain agol``); see ADR-0143.

Named ``agol_tools`` because a submodule named ``agol`` would replace the
``agol`` group on the package when imported.
"""

import dataclasses
from pathlib import Path

import click

from autogis.adapters.param_types import IsoDate, XorOption
from autogis.runtime.sessions import agol_from_profile
from autogis.adapters.cli._shared import (
    _check_report_writable,
    _guard,
    _read_yaml,
    _render_qa,
    _write_qa_report,
    agol,
    connection_profile_option,
    envmon,
    qa_report_options,
)


@agol.command("publish-layer")
@connection_profile_option
@click.option("--title", required=True, help="Hosted service title")
@click.option("--source", required=True, type=click.Path(exists=True),
              help="Zip of FGDB or shapefiles, or GeoJSON, to publish")
@click.option("--tags", default="autogis", help="Comma-separated AGOL tags")
@click.option("--folder", default=None, help="AGOL content folder (default: root)")
@click.option("--share-with", default="org",
              type=click.Choice(["private", "org", "everyone"]),
              help="Sharing level after publish")
@click.option("--no-overwrite", is_flag=True, default=False,
              help="Fail if a service with this title already exists")
def publish_layer(profile, title, source, tags, folder, share_with, no_overwrite):
    """Publish or overwrite a hosted AGOL feature service."""
    from autogis.core.agol.publish import PublishConfig, publish_or_overwrite_layer
    from autogis.core.common.qa import QACollector
    gis = agol_from_profile(profile)
    cfg = PublishConfig(
        title=title,
        tags=[t.strip() for t in tags.split(",")],
        folder=folder,
        share_with=share_with,
        overwrite=not no_overwrite,
    )
    qa = QACollector()
    result = publish_or_overwrite_layer(gis, cfg, source, qa)
    for rec in qa.records:
        click.echo(f"[{rec.severity}] {rec.message}")
    if result is None:
        raise SystemExit(1)


@agol.command("audit-schema")
@click.option("--spec", "spec_path", required=True, type=click.Path(exists=True),
              help="Path to local layer schema spec (YAML/JSON).")
@click.option("--layer-url", default=None,
              help="Full AGOL FeatureLayer REST URL.")
@click.option("--item-id", default=None,
              help="AGOL item ID (use with --layer-index when item has multiple layers).")
@click.option("--layer-index", type=click.IntRange(min=0), default=0, show_default=True,
              help="Layer index within the item (0-based).")
@connection_profile_option
@click.option("--output", default=None, type=click.Path(dir_okay=False),
              help="Write report to this file path (stdout if omitted).")
@click.option("--format", "fmt",
              type=click.Choice(["text", "csv", "json"]), default="text",
              show_default=True, help="Output format.")
@click.option("--fail-on-drift", is_flag=True, default=False,
              help="Exit with status 1 if any drift is detected.")
def audit_schema_cmd(spec_path, layer_url, item_id, layer_index, profile,
                     output, fmt, fail_on_drift):
    """Tool 6.6: compare a hosted AGOL feature layer schema against a local spec (HYBRID)."""
    import csv as _csv
    import io
    import json as _json

    from autogis.core.agol.audit_schema import (
        DriftItem,
        diff_schema,
        fetch_layer_schema,
        format_drift_report,
    )
    from autogis.core.common.config import load_config

    if not layer_url and not item_id:
        raise click.UsageError("Provide --layer-url or --item-id.")

    local_spec = load_config(Path(spec_path))
    gis = agol_from_profile(profile)
    fetched_schema = fetch_layer_schema(
        gis, layer_url=layer_url, item_id=item_id, layer_index=layer_index)
    report = diff_schema(fetched_schema, local_spec)

    if fmt == "text":
        content = format_drift_report(report)
    elif fmt == "json":
        content = _json.dumps({
            "layer_name": report.layer_name,
            "total_agol_fields": report.total_agol_fields,
            "total_spec_fields": report.total_spec_fields,
            "has_drift": report.has_drift,
            "drift_items": [dataclasses.asdict(d) for d in report.drift_items],
        }, indent=2)
    else:  # csv
        buf = io.StringIO()
        cols = [f.name for f in dataclasses.fields(DriftItem)]
        w = _csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")  # text-mode write adds the CRLF (#722)
        w.writeheader()
        for d in report.drift_items:
            w.writerow(dataclasses.asdict(d))
        content = buf.getvalue()

    if output:
        Path(output).write_text(content, encoding="utf-8")
        click.echo(f"Report written: {output}  "
                   f"({'DRIFT' if report.has_drift else 'CLEAN'})")
    else:
        click.echo(content)

    if fail_on_drift and report.has_drift:
        raise SystemExit(1)


@agol.command("audit-dependencies")
@click.option("--item-id", required=True, help="AGOL item ID to audit.")
@connection_profile_option
@click.option("--max-depth", type=click.IntRange(min=0), default=2, show_default=True,
              help="Maximum dependency-walk depth.")
@click.option("--output", default=None, type=click.Path(dir_okay=False),
              help="Write report to this file path (stdout if omitted).")
@click.option("--format", "fmt", type=click.Choice(["csv", "json"]), default="csv",
              show_default=True, help="Output format.")
def audit_dependencies_cmd(item_id, profile, max_depth, output, fmt):
    """Tool 6.9: find items that reference/depend on an AGOL item (HYBRID)."""
    import csv as _csv
    import io
    import json as _json

    from autogis.core.agol.audit_dependencies import (
        DependencyRecord, audit_item_dependencies)
    from autogis.core.common.qa import QACollector

    gis = agol_from_profile(profile)
    qa = QACollector()
    records = audit_item_dependencies(gis, item_id, qa=qa, max_depth=max_depth)
    for rec in qa.records:
        click.echo(f"[{rec.severity}] {rec.message}")

    if fmt == "json":
        content = _json.dumps([dataclasses.asdict(r) for r in records], indent=2)
    else:
        buf = io.StringIO()
        cols = [f.name for f in dataclasses.fields(DependencyRecord)]
        w = _csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")  # text-mode write adds the CRLF (#722)
        w.writeheader()
        for r in records:
            w.writerow(dataclasses.asdict(r))
        content = buf.getvalue()

    if output:
        Path(output).write_text(content, encoding="utf-8")
        click.echo(f"Wrote {len(records)} dependency record(s) to {output}")
    else:
        click.echo(content)


@agol.command("refresh-dashboard")
@connection_profile_option
@click.option("--mart-dir", required=True, type=click.Path(exists=True, file_okay=False),
              help="Directory of per-table mart dumps, one <TableName>.json "
                   "(list of row dicts) per Dash_* table.")
@click.option("--layer-map", "layer_map_path", required=True, type=click.Path(exists=True),
              help="YAML mapping Dash_* table name -> hosted layer/table item id.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Validate row schema against hosted layers/tables; write nothing.")
@click.option("--report", default=None, type=click.Path())
def refresh_dashboard_cmd(profile, mart_dir, layer_map_path, dry_run, report):
    """Tool 6.4: push local Dash_* data-mart tables to hosted AGOL layers (HYBRID).

    ``envmon build-dashboard-data-mart --export-dir`` writes the per-table JSON
    files consumed by ``--mart-dir``.
    """
    import json
    from autogis.core.agol.dashboard_refresh import refresh_dashboard_data

    layer_map = _read_yaml(layer_map_path)
    mart_tables = {}
    mart_files = sorted(Path(mart_dir).glob("Dash_*.json"))
    for p in mart_files:
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:  # malformed / non-UTF-8 (#657)
            raise click.ClickException(f"cannot read {p}: {exc}")
        # a non-row item would fail only after the hosted table is truncated
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise click.ClickException(
                f"{p}: expected a JSON list of row objects")
        mart_tables[p.stem] = rows
    # Fail closed before authenticating: an empty mart directory used to
    # authenticate, refresh nothing and exit 0 (issue #424).
    if not mart_tables:
        raise click.ClickException(
            f"No Dash_*.json files found in --mart-dir {mart_dir}; run "
            f"`envmon build-dashboard-data-mart --export-dir {mart_dir}` first.")
    # a bad path must not surface only after the hosted push (#653, #662)
    _check_report_writable(report, [layer_map_path, *mart_files])

    gis = agol_from_profile(profile)
    result = refresh_dashboard_data(gis, mart_tables, layer_map, dry_run=dry_run)
    for rec in result.qa.records:
        click.echo(f"[{rec.severity}] {rec.message}")
    click.echo(f"tables_refreshed={result.tables_refreshed} "
               f"rows_pushed={result.rows_pushed} failures={result.failures}")
    if report:
        _write_qa_report(result.qa, report)
    # Exit code is driven solely by result.failures (not a generic
    # warning-level QA threshold) -- a benign WARNING should not fail this
    # command when nothing actually failed to push.
    if result.failures:
        raise SystemExit(1)


@agol.command("publish-dashboard")
@connection_profile_option
@click.option("--spec", required=True, type=click.Path(exists=True),
              help="Dashboard spec YAML (title, web-map item, cards, charts, selectors, ...)")
@click.option("--dry-run", is_flag=True, default=False,
              help="Compile and print the dashboard JSON without publishing")
@click.option("--report", default=None, type=click.Path(),
              help="Write QA report to PATH (.md/.json/.csv by extension)")
def publish_dashboard_cmd(profile, spec, dry_run, report):
    """Tool 6.8: compile a YAML dashboard spec and create-or-update the AGOL Dashboard item."""
    import json
    from autogis.core.agol.dashboard_publish import publish_dashboard

    spec_dict = _read_yaml(spec)
    _check_report_writable(report, [spec])  # before the hosted write (#661)
    # dry_run never touches gis (see publish_dashboard), so skip session setup entirely
    gis = None if dry_run else agol_from_profile(profile)
    result = publish_dashboard(gis, spec_dict, dry_run=dry_run)

    for rec in result.qa.records:
        click.echo(f"[{rec.severity}] {rec.message}")
    if dry_run:
        click.echo(json.dumps(result.dashboard_json, indent=2))
    if report:
        _render_qa(result.qa, report, "warning")
    if not dry_run and not result.item_id:
        raise SystemExit(1)


@agol.command("promote")
@connection_profile_option
@click.option("--stage-map", "stage_map_path", required=True, type=click.Path(exists=True),
              help="YAML mapping: layer -> {dev,qa,prod: item_id}")
@click.option("--layer", required=True, help="Logical layer name (key in the stage map)")
@click.option("--from", "from_stage", required=True,
              type=click.Choice(["dev", "qa", "prod"]), help="Source stage")
@click.option("--to", "to_stage", required=True,
              type=click.Choice(["dev", "qa", "prod"]), help="Target stage")
@click.option("--approve", is_flag=True, default=False,
              help="Explicitly approve a qa->prod promotion")
@click.option("--approved-by", default=None, help="Approver name (required for qa->prod)")
@click.option("--run-history", "run_history_path", default="run_history.csv",
              show_default=True, type=click.Path(), help="Run-history CSV path")
def promote_cmd(profile, stage_map_path, layer, from_stage, to_stage,
                approve, approved_by, run_history_path):
    """Tool 6.10: promote an AGOL layer's data between DEV/QA/PROD stages."""
    from autogis.core.agol.promote import promote_layer
    from autogis.core.common.run_history import RunHistory

    if approved_by and not approve:
        raise click.UsageError(
            "--approved-by requires --approve (both gate a qa->prod promotion; "
            "--approved-by alone is silently ignored otherwise).")

    stage_map = _read_yaml(stage_map_path)
    gis = agol_from_profile(profile)
    result = promote_layer(
        gis, layer=layer, stage_map=stage_map,
        from_stage=from_stage, to_stage=to_stage,
        approved_by=(approved_by if approve else None),
        run_history=RunHistory(Path(run_history_path)),
    )
    for rec in result.qa.records:
        click.echo(f"[{rec.severity}] {rec.message}")
    if result.status != "promoted":
        raise SystemExit(1)


@agol.command("update-webmap")
@connection_profile_option
@click.option("--webmap-item", "webmap_item_id", required=True, help="Web map item ID")
@click.option("--figure-spec", "figure_spec_path", required=True,
              type=click.Path(exists=True), help="Figure spec YAML (canonical FigureSpec)")
@click.option("--event-date", default="", help="Value for {event_date} in definition-query templates")
@click.option("--dry-run", is_flag=True, default=False,
              help="Show the JSON changes without writing the web map")
@click.option("--report", default=None, type=click.Path())
def update_webmap_cmd(profile, webmap_item_id, figure_spec_path, event_date, dry_run, report):
    """Tool 6.3: push a figure spec's display config into an AGOL web map."""
    from autogis.core.agol.webmap import update_webmap_from_spec
    from autogis.core.common.config import FigureSpec
    spec = FigureSpec.load(Path(figure_spec_path))
    _check_report_writable(report, [figure_spec_path])  # before the hosted write (#661)
    gis = agol_from_profile(profile)
    result = update_webmap_from_spec(gis, webmap_item_id=webmap_item_id,
                                     figure_spec=spec.data, event_date=event_date,
                                     dry_run=dry_run)
    _render_qa(result.qa, report, "error")


@agol.command("create-views")
@connection_profile_option
@click.option("--view-spec", "view_spec_path", required=True, type=click.Path(exists=True),
              help="YAML: views: [{name, source_layer, allow_fields|deny_fields, "
                   "definition_query, sensitive_fields}]")
@click.option("--report", default=None, type=click.Path())
def create_views_cmd(profile, view_spec_path, report):
    """Tool 6.11: create/update audience-specific hosted views (sensitive-field leak is blocking)."""
    from autogis.core.agol.hosted_views import create_stakeholder_view, load_view_specs
    from autogis.core.common.qa import QACollector
    data = _read_yaml(view_spec_path)
    try:
        specs = load_view_specs(data)
    except ValueError as exc:
        raise click.UsageError(str(exc))
    _check_report_writable(report, [view_spec_path])  # before the hosted write (#661)
    gis = agol_from_profile(profile)
    combined = QACollector()
    for spec in specs:
        combined.extend(create_stakeholder_view(gis, spec).qa.records)
    _render_qa(combined, report, "error")


@agol.command("sync-to-gdb")
@connection_profile_option
@click.option("--layer-url", default=None,
              help="Full AGOL FeatureLayer REST URL.")
@click.option("--item-id", default=None,
              help="AGOL item ID (use with --layer-index when item has multiple layers).")
@click.option("--layer-index", type=click.IntRange(min=0), default=0, show_default=True,
              help="Layer index within the item (0-based).")
@click.option("--where", default=None,
              help="SQL where clause filtering the hosted layer.")
@click.option("--since", default=None, type=IsoDate(),
              help="ISO date YYYY-MM-DD — only records with EditDate after this "
                   "(hosted layer needs editor tracking).")
@click.option("--key-field", default="GlobalID", show_default=True,
              help="Field matching hosted records to local rows.")
@click.option("--fields", default=None,
              help="Comma-separated fields to sync (default: all non-system fields).")
@click.option("--out-csv", default=None, type=click.Path(dir_okay=False),
              cls=XorOption, xor_with="gdb",
              help="Headless: write fetched edit records to CSV. "
                   "Mutually exclusive with --gdb.")
@click.option("--gdb", default=None, type=click.Path(),
              cls=XorOption, xor_with="out_csv",
              help="File geodatabase: upsert records into --table (ArcGIS Pro). "
                   "Mutually exclusive with --out-csv.")
@click.option("--table", default=None,
              help="Target table/feature class name in the GDB (required with --gdb).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Show the upsert plan without writing to the GDB (use with --gdb).")
@qa_report_options
def sync_to_gdb_cmd(profile, layer_url, item_id, layer_index, where, since,
                    key_field, fields, out_csv, gdb, table, dry_run,
                    report, fail_on):
    """Tool 6.2: download hosted feature layer edits into the local FGDB (HYBRID).

    Headless path (--out-csv): fetch attribute records via the arcgis REST API
    and dump them to CSV — no arcpy. LOCAL path (--gdb --table): guard for
    arcpy, read existing keys from the target table, and (unless --dry-run)
    upsert the fetched records. Attribute sync only — photo attachments are
    `autogis harvest` + `envmon index-field-attachments` (Tool 6.5).
    """
    import csv as _csv
    from datetime import date as _date

    from autogis.core.agol import sync_layer
    from autogis.core.common.qa import QACollector

    if gdb and out_csv:
        raise click.UsageError("--gdb and --out-csv are mutually exclusive.")
    if not gdb and not out_csv:
        raise click.UsageError(
            "Provide --out-csv (headless dump) or --gdb (ArcGIS Pro upsert).")
    if gdb and not table:
        raise click.UsageError("--gdb requires --table.")
    if not layer_url and not item_id:
        raise click.UsageError("Provide --layer-url or --item-id.")
    if gdb:
        _guard("sync-to-gdb")

    since_d = _date.fromisoformat(since) if since else None
    eff_where = sync_layer.edits_where_clause(where, since_d)

    gis = agol_from_profile(profile)
    records = sync_layer.fetch_layer_edits(
        gis, layer_url=layer_url, item_id=item_id, layer_index=layer_index,
        where=eff_where)
    click.echo(f"Fetched {len(records)} record(s)  where: {eff_where}")

    qa = QACollector()
    field_list = ([f.strip() for f in fields.split(",") if f.strip()]
                  if fields else None)

    if out_csv:
        # Headless deliverable: the keyed, field-filtered edit records.
        # Planning against local rows needs the GDB, so upsert is --gdb-only.
        plan = sync_layer.plan_sync(records, set(), key_field=key_field,
                                    fields=field_list, qa=qa)
        rows = list(plan.updates.values()) + plan.inserts
        with open(out_csv, "w", newline="", encoding="utf-8") as fh:
            w = _csv.DictWriter(fh, fieldnames=plan.field_names,
                                extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        click.echo(f"Wrote {len(rows)} record(s) to {out_csv}")
    else:
        from autogis.runtime.sessions import arcpy_env as _arcpy
        _ax = _arcpy()
        target = str(Path(gdb) / table)
        if not _ax.Exists(target):
            raise click.ClickException(f"Target table not found: {target}")
        existing = set()
        with _ax.da.SearchCursor(target, [key_field]) as cur:
            for row in cur:
                if row[0] is not None:
                    existing.add(str(row[0]))
        plan = sync_layer.plan_sync(records, existing, key_field=key_field,
                                    fields=field_list, qa=qa)
        click.echo(f"Plan: {len(plan.updates)} update(s), {len(plan.inserts)} "
                   f"insert(s), {plan.skipped_no_key} skipped (no {key_field}).")
        if not dry_run:
            updated, inserted = sync_layer.write_sync_to_gdb(gdb, table, plan)
            click.echo(f"Wrote {updated} update(s) + {inserted} insert(s) "
                       f"to {target}.")

    _render_qa(qa, report, fail_on)


@envmon.command("index-field-attachments")
@click.argument("manifest", metavar="MANIFEST",
                type=click.Path(exists=True, dir_okay=False))
@click.option("--db", "db_path", required=True, type=click.Path(),
              help="SQLite database to write the AttachmentIndex table into.")
@click.option("--related-table", default="",
              help="Fallback source table name for manifest rows without one.")
@click.option("--replace", is_flag=True,
              help="Clear existing AttachmentIndex rows before inserting.")
@qa_report_options
def index_field_attachments_cmd(manifest, db_path, related_table, replace,
                                report, fail_on):
    """Tool 6.5: index a harvester manifest into AttachmentIndex (headless).

    MANIFEST is the CSV or JSON manifest written by the attachment harvester;
    this is the envmon-side half of SyncFieldAttachments (no AGOL call).
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.index_field_attachments import (
        build_attachment_index, load_manifest, validate_attachment_index,
        write_attachment_index)
    qa = QACollector()
    try:
        rows = load_manifest(Path(manifest))
    except ValueError as exc:  # malformed manifest -> clean error (#496)
        raise click.ClickException(str(exc))
    records = build_attachment_index(rows, related_table=related_table, qa=qa)
    validate_attachment_index(records, qa)
    if not qa.has_blocking(allow_warnings=True, allow_errors=False):
        n = write_attachment_index(Path(db_path), records, replace=replace)
        click.echo(f"Indexed {n} attachment(s) -> {db_path}")
    _render_qa(qa, report, fail_on)
