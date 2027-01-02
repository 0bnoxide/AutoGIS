"""Commands whose tool-registry domain is ``cartography``
(``autogis envmon list-tools --domain cartography``); see ADR-0143.
"""

import os
from pathlib import Path

import click

from autogis.adapters.param_types import CommaList
from autogis.core.envmon.soil_interval_selector import IntervalTier
from autogis.adapters.cli._shared import (
    _check_expanded_report,
    _check_report_writable,
    _guard,
    _render_qa,
    autogis,
    envmon,
    qa_report_options,
)


def _reject_out_overwriting_input(out_path, inputs):
    """Fail before any write if ``out_path`` is the same file as an input.

    ``realpath`` collapses ``..`` through folders the writer will create and
    follows symlinks; ``samefile`` then covers hard links and case-insensitive
    filesystems. ``Path.resolve()`` is avoided: it raises on a symlink loop
    before Python 3.13 (#741).
    """
    target = os.path.realpath(out_path)
    if os.path.exists(target):
        for src in filter(None, inputs):
            if os.path.samefile(target, src):
                raise click.ClickException(
                    f"--out must not overwrite an input file: {src}")


@autogis.command("handoff")
@click.option("--input", "input_path", required=True,
              type=click.Path(exists=True, dir_okay=False),
              help="Source LandXML file containing the TIN surface.")
@click.option("--output", "output_path", required=True,
              type=click.Path(dir_okay=False),
              help="Contract-v1 package ZIP to write.")
@click.option("--surface-name", default="",
              help="Surface to package when the source declares several; "
                   "default is the first surface.")
@click.option("--vertical-unit", required=True,
              type=click.Choice(
                  ["metre", "international_foot", "us_survey_foot"]),
              help="Manifest vertical unit; always explicit, checked "
                   "against the surface's elevation-unit family "
                   "(ADR-0128, never inferred).")
@click.option("--vertical-datum-authority", default=None,
              help="Vertical datum authority; with code and name this "
                   "declares a known datum.")
@click.option("--vertical-datum-code", type=int, default=None,
              help="Vertical datum authority code (positive integer).")
@click.option("--vertical-datum-name", default=None,
              help="Vertical datum name, e.g. 'NAVD88 height'.")
@click.option("--vertical-datum-note", default=None,
              help="Optional note recorded with an unknown datum only.")
@click.option("--source-commit", default=None,
              help="Producing commit (7-64 lowercase hex), recorded "
                   "verbatim in the manifest.")
@click.option("--overwrite", is_flag=True, default=False,
              help="Replace an existing output package.")
def handoff_cmd(input_path, output_path, surface_name, vertical_unit,
                vertical_datum_authority, vertical_datum_code,
                vertical_datum_name, vertical_datum_note, source_commit,
                overwrite):
    """Emit a contract-v1 Civil 3D handoff package ZIP (ADR-0128)."""
    from autogis.core.handoff import build_handoff_package
    try:
        manifest = build_handoff_package(
            input_path, output_path,
            vertical_unit=vertical_unit,
            surface_name=surface_name,
            datum_authority=vertical_datum_authority,
            datum_code=vertical_datum_code,
            datum_name=vertical_datum_name,
            datum_note=vertical_datum_note,
            source_commit=source_commit,
            overwrite=overwrite)
    except (ValueError, FileExistsError) as exc:
        raise click.ClickException(str(exc)) from exc
    surface = manifest["surface"]
    datum = manifest["coordinate_reference"]["vertical"]["datum"]
    click.echo(
        f"handoff package -> {output_path} "
        f"({surface['point_count']} points, {surface['face_count']} faces, "
        f"datum {datum['status']})")


@envmon.command("figure-spec")
@click.argument("spec", type=click.Path(exists=True))
def figure_spec_cmd(spec):
    """Tool 10: load and validate a figure spec (headless)."""
    from autogis.core.common.config import FigureSpec

    fs = FigureSpec.load(Path(spec))
    click.echo(f"Figure spec '{fs.figure_spec_id}' loaded.")


@envmon.command("build-analytical-key")
@click.option("--analyte-dict", required=True, type=click.Path(exists=True),
              help="Analyte dictionary YAML.")
@click.option("--screening-levels", required=True, type=click.Path(exists=True),
              help="Screening levels YAML.")
@click.option("--matrix", required=True, type=click.Choice(["GW", "SOIL"]),
              help="Matrix — units and screening are keyed by it.")
@click.option("--out", "out_path", default=None, type=click.Path(),
              help="Output path; format by extension (.csv/.xlsx/.md). "
                   "Omitted -> markdown to stdout.")
@click.option("--analyte-filter", default=None,
              help="Comma-separated canonical names to include.")
@click.option("--site-id", default="", help="Site id for the markdown title.")
def build_analytical_key_cmd(analyte_dict, screening_levels, matrix, out_path,
                             analyte_filter, site_id):
    """Tool 5.5: build the analytical key/legend table (analyte, units, screening, NE)."""
    from autogis.core.common.config import (
        ConfigError, load_analyte_dictionary, load_screening_levels)
    from autogis.core.envmon.build_analytical_key import (
        build_analytical_key, format_key_markdown, write_key_csv, write_key_xlsx)

    try:
        analytes = load_analyte_dictionary(Path(analyte_dict))
        screening = load_screening_levels(Path(screening_levels))
        flt = ([s.strip() for s in analyte_filter.split(",") if s.strip()]
               if analyte_filter else None)
        rows = build_analytical_key(analytes, screening, matrix=matrix,
                                    analyte_filter=flt)
    except ConfigError as exc:
        raise click.ClickException(str(exc))
    if not out_path:
        click.echo(format_key_markdown(rows, matrix=matrix, site_id=site_id))
        return
    _reject_out_overwriting_input(out_path, (analyte_dict, screening_levels))
    suffix = Path(out_path).suffix.lower()
    try:
        if suffix == ".csv":
            write_key_csv(rows, Path(out_path))
        elif suffix == ".xlsx":
            write_key_xlsx(rows, Path(out_path), matrix=matrix)
        else:
            Path(out_path).write_text(
                format_key_markdown(rows, matrix=matrix, site_id=site_id),
                encoding="utf-8")
    except OSError as exc:
        raise click.ClickException(f"cannot write {out_path}: {exc}")
    click.echo(f"Written: {out_path}  ({len(rows)} analytes, matrix={matrix})")


@envmon.command("generate-arcade-labels")
@click.option(
    "--analytes", "analytes_str", required=True,
    help="Comma-separated analyte names (e.g. 'Benzene,PCE,Toluene').",
)
@click.option(
    "--field-prefix", default="",
    help="Optional field name prefix (e.g. 'Env_').",
)
@click.option(
    "--out", required=True, type=click.Path(dir_okay=False),
    help="Output JSON file path.",
)
@click.option(
    "--report", default=None, type=click.Path(),
    help="Optional QA report output path.",
)
def generate_arcade_labels_cmd(analytes_str, field_prefix, out, report):
    """Tool 5.4: generate Arcade label expressions for ArcGIS Pro layers (headless)."""
    from autogis.core.common.qa import QACollector, SEV_INFO
    from autogis.core.envmon.arcade_label_generator import (
        generate_arcade_labels, write_label_expressions,
    )

    analytes = [a.strip() for a in analytes_str.split(",") if a.strip()]
    if not analytes:
        raise click.UsageError("--analytes must contain at least one analyte name.")

    specs = generate_arcade_labels(analytes, field_prefix=field_prefix)
    write_label_expressions(specs, Path(out))

    qa = QACollector()
    qa.add(
        SEV_INFO, "arcade_labels_written",
        f"{len(specs)} expression(s) for {len(analytes)} analyte(s) → {out}",
    )
    click.echo(
        f"Written {len(specs)} Arcade expression(s) for {len(analytes)} "
        f"analyte(s) to: {out}"
    )
    _render_qa(qa, report, "error")


@envmon.command("generate-python-labels")
@click.option(
    "--analytes", "analytes_str", required=True,
    help="Comma-separated analyte names (e.g. 'Benzene,PCE,Toluene').",
)
@click.option(
    "--field-prefix", default="",
    help="Optional field name prefix (e.g. 'Env_').",
)
@click.option(
    "--out", required=True, type=click.Path(dir_okay=False),
    help="Output JSON file path.",
)
@click.option(
    "--report", default=None, type=click.Path(),
    help="Optional QA report output path.",
)
def generate_python_labels_cmd(analytes_str, field_prefix, out, report):
    """Tool 5.4b: generate Python label expressions for ArcGIS Pro layers (headless)."""
    from autogis.core.common.qa import QACollector, SEV_INFO
    from autogis.core.envmon.python_label_generator import (
        generate_python_labels, write_label_expressions,
    )

    analytes = [a.strip() for a in analytes_str.split(",") if a.strip()]
    if not analytes:
        raise click.UsageError("--analytes must contain at least one analyte name.")

    specs = generate_python_labels(analytes, field_prefix=field_prefix)
    write_label_expressions(specs, Path(out))

    qa = QACollector()
    qa.add(
        SEV_INFO, "python_labels_written",
        f"{len(specs)} expression(s) for {len(analytes)} analyte(s) → {out}",
    )
    click.echo(
        f"Written {len(specs)} Python expression(s) for {len(analytes)} "
        f"analyte(s) to: {out}"
    )
    _render_qa(qa, report, "error")


@envmon.command("build-event")
@click.argument("site_config", type=click.Path(exists=True))
def build_event_cmd(site_config):
    """Tool 3: build the current-event feature data (ArcGIS Pro)."""
    _guard("build-event")
    from autogis.core.envmon import build_current_event  # noqa: F401
    raise click.ClickException(
        "build-event runs inside ArcGIS Pro only. Use the BuildCurrentEvent "
        "tool in the .pyt toolbox."
    )


@envmon.command("build-callouts")
@click.argument("site_config", type=click.Path(exists=True))
@click.argument("figure_spec", type=click.Path(exists=True))
@click.option("--use-hull-collision", is_flag=True, default=False,
              help="Use convex-hull (numpy) callout collision detection "
                   "(Tool 5.2, ADR-0020). Mirrors the BuildCallouts .pyt "
                   "parameter of the same name.")
def build_callouts_cmd(site_config, figure_spec, use_hull_collision):
    """Tool 4: generate callout feature classes (ArcGIS Pro)."""
    _guard("build-callouts")
    from autogis.core.envmon import build_figure_dataset  # noqa: F401
    raise click.ClickException(
        "build-callouts runs inside ArcGIS Pro only. Use the BuildCallouts "
        "tool in the .pyt toolbox"
        + (" with 'Use hull collision (numpy)' enabled."
           if use_hull_collision else ".")
    )


@envmon.command("optimize-callouts")
@click.argument("site_config", type=click.Path(exists=True))
@click.argument("figure_spec", type=click.Path(exists=True))
def optimize_callouts_cmd(site_config, figure_spec):
    """Tool 5.2: hull-collision callout placement (see build-callouts)."""
    _guard("optimize-callouts")
    raise click.ClickException(
        "optimize-callouts (Tool 5.2) was folded into build-callouts as its "
        "--use-hull-collision flag (ADR-0020). Use the BuildCallouts tool "
        "in the .pyt toolbox with 'Use hull collision (numpy)' enabled."
    )


@envmon.group("manage-callout-overrides")
def manage_callout_overrides_group():
    """Tool 5.3: manage callout placement overrides (ArcGIS Pro)."""


_OV_GDB = click.argument("gdb", type=click.Path(exists=True))
_OV_SITE = click.option("--site", required=True, help="SiteID to scope the query.")
_OV_SPEC = click.option("--spec", required=True, help="FigureSpecID to scope the query.")


@manage_callout_overrides_group.command("list")
@_OV_GDB
@_OV_SITE
@_OV_SPEC
@click.option("--map-type", default="",
              help="MapType to scope the listing (default: blank). Overrides "
                   "are keyed per map type; list one at a time.")
def manage_overrides_list_cmd(gdb, site, spec, map_type):
    """List placement overrides for a site/figure spec/map type."""
    _guard("manage-callout-overrides")
    from autogis.core.envmon.manage_callout_overrides import load_overrides
    overrides = load_overrides(gdb, site, spec, map_type)
    if not overrides:
        click.echo(f"No overrides for {site}/{spec}"
                   f"/{map_type or 'blank'}.")
        return
    for loc, ov in sorted(overrides.items()):
        origin = ov["origin"]
        pos = (f"origin=({origin[0]:.2f}, {origin[1]:.2f})" if origin
               else "origin=auto")
        quad = ov["preferred_quadrant"] or "-"
        state = "LOCKED" if ov["locked"] else "unlocked"
        click.echo(f"{loc}: {pos} quadrant={quad} [{state}]")
    click.echo(f"{len(overrides)} override(s).")


@manage_callout_overrides_group.command("clear")
@_OV_GDB
@_OV_SITE
@_OV_SPEC
@click.option("--map-type", default="",
              help="MapType key of the rows to clear (default: blank).")
def manage_overrides_clear_cmd(gdb, site, spec, map_type):
    """Delete unlocked overrides for a site/figure spec/map type."""
    _guard("manage-callout-overrides")
    from autogis.core.envmon.manage_callout_overrides import (
        clear_unlocked_overrides,
    )
    n = clear_unlocked_overrides(gdb, site, spec, map_type)
    click.echo(f"Cleared {n} unlocked override(s) for {site}/{spec}"
               f"/{map_type or 'blank'}.")


@manage_callout_overrides_group.command("lock")
@_OV_GDB
@_OV_SITE
@_OV_SPEC
@click.option("--location", required=True, help="LocationID to lock.")
@click.option("--anchor-x", type=float, required=True,
              help="Box lower-left X in map units.")
@click.option("--anchor-y", type=float, required=True,
              help="Box lower-left Y in map units.")
@click.option("--map-type", default="",
              help="MapType key of the override row (default: blank).")
def manage_overrides_lock_cmd(gdb, site, spec, location,
                               anchor_x, anchor_y, map_type):
    """Lock a callout to a fixed position."""
    _guard("manage-callout-overrides")
    from autogis.core.envmon.manage_callout_overrides import (
        CalloutOverride, get_override, save_override,
    )
    ov = get_override(gdb, site, spec, location, map_type=map_type)
    if ov is None:
        ov = CalloutOverride(site_id=site, location_id=location,
                             figure_spec_id=spec, map_type=map_type)
    ov.anchor_x = anchor_x
    ov.anchor_y = anchor_y
    # The anchor IS the box lower-left; stale offsets would shift it.
    ov.offset_x = 0.0
    ov.offset_y = 0.0
    ov.locked = True
    save_override(gdb, ov)
    click.echo(f"Locked {location} at ({anchor_x}, {anchor_y}) "
               f"for {site}/{spec}.")


@manage_callout_overrides_group.command("unlock")
@_OV_GDB
@_OV_SITE
@_OV_SPEC
@click.option("--location", required=True, help="LocationID to unlock.")
@click.option("--map-type", default="",
              help="MapType key of the override row (default: blank).")
def manage_overrides_unlock_cmd(gdb, site, spec, location, map_type):
    """Clear a callout's lock; its position becomes an adjustable candidate."""
    _guard("manage-callout-overrides")
    from autogis.core.envmon.manage_callout_overrides import (
        get_override, save_override,
    )
    ov = get_override(gdb, site, spec, location, map_type=map_type)
    if ov is None:
        raise click.ClickException(
            f"No override found for {location} ({site}/{spec}, "
            f"map type {map_type or 'blank'}).")
    ov.locked = False
    save_override(gdb, ov)
    click.echo(f"Unlocked {location} for {site}/{spec}.")


@envmon.command("export-figures")
@click.argument("site_config", type=click.Path(exists=True))
@click.argument("figure_spec", type=click.Path(exists=True))
def export_figures_cmd(site_config, figure_spec):
    """Tool 6: export figure layouts (ArcGIS Pro)."""
    _guard("export-figures")
    from autogis.core.envmon import export_figures  # noqa: F401
    raise click.ClickException(
        "export-figures runs inside ArcGIS Pro only. Use the ExportFigures "
        "tool in the .pyt toolbox."
    )


@envmon.command("generate-subsurface-profile")
@click.argument("db_path", metavar="DB_PATH",
                 type=click.Path(exists=True, dir_okay=False))
@click.option("--out", "out_path", required=True, type=click.Path(dir_okay=False),
              help="Output image path (.png/.svg).")
@click.option("--boring-a", default=None, help="Profile start, by boring ID.")
@click.option("--boring-b", default=None, help="Profile end, by boring ID.")
@click.option("--start", nargs=2, type=float, default=None,
              metavar="NORTHING EASTING", help="Profile start, by coordinate.")
@click.option("--end", nargs=2, type=float, default=None,
              metavar="NORTHING EASTING", help="Profile end, by coordinate.")
@click.option("--projection-tolerance-ft", type=click.FloatRange(min=0), default=50.0,
              show_default=True,
              help="Max perpendicular offset for a boring to be included.")
@click.option("--title", default="", help="Optional plot title.")
@qa_report_options
def generate_subsurface_profile_cmd(db_path, out_path, boring_a, boring_b,
                                    start, end, projection_tolerance_ft,
                                    title, report, fail_on):
    """Generate a subsurface profile figure from the boring-log database
    (headless).

    The profile line is exactly two endpoints — either --boring-a/--boring-b
    or --start/--end. Borings within --projection-tolerance-ft of the line
    are projected onto it and rendered as lithology columns; borings beyond
    tolerance are excluded with a QA warning naming them.

    Rendering requires matplotlib: pip install "autogis[profile]".
    """
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.subsurface_profile import build_profile, render_profile
    qa = QACollector()
    try:
        placements = build_profile(
            Path(db_path), boring_a=boring_a, boring_b=boring_b,
            start=start or None, end=end or None,
            tolerance_ft=projection_tolerance_ft, qa=qa)
    except ValueError as exc:
        raise click.ClickException(str(exc))
    try:
        render_profile(placements, Path(out_path), title=title, qa=qa)
    except ImportError as exc:
        raise click.ClickException(str(exc))
    click.echo(f"Wrote {out_path}: {len(placements)} boring(s) on the profile.")
    _render_qa(qa, report, fail_on)


@envmon.command("gen-sticklogs")
@click.option("--db", "db_path", required=True,
              type=click.Path(exists=True, dir_okay=False),
              help="Boring-log SQLite database (from create-boring-log-db).")
@click.option("--out-dir", "out_dir", required=True,
              type=click.Path(file_okay=False),
              help="Directory for the per-boring sticklog_<id>.png files.")
@click.option("--borings", default="",
              help="Comma-separated boring IDs (default: all).")
@click.option("--fmt", type=click.Choice(["png", "svg"]), default="png",
              show_default=True, help="Output image format.")
@qa_report_options
def gen_sticklogs_cmd(db_path, out_dir, borings, fmt, report, fail_on):
    """Render a 2D sticklog figure per boring from the boring database
    (headless).

    Each sticklog is a depth-indexed, USCS-hatched lithology column with
    sample brackets, a well-construction column, interval descriptions with
    PID and a water-level marker. Borings with no lithology are skipped
    with a QA warning.

    Rendering requires matplotlib: pip install "autogis[profile]".
    """
    from autogis.core.common.qa import QACollector, SEV_ERROR
    from autogis.core.envmon.create_boring_log_database import (
        validate_boring_log_database)
    from autogis.core.envmon.sticklog import generate_sticklogs
    qa = QACollector()
    validate_boring_log_database(Path(db_path), qa)
    if qa.has_blocking():
        _render_qa(qa, report, fail_on)
        return
    ids = [b.strip() for b in borings.split(",") if b.strip()] or None
    try:
        paths = generate_sticklogs(Path(db_path), Path(out_dir),
                                   boring_ids=ids, fmt=fmt, qa=qa)
    except ImportError as exc:
        raise click.ClickException(str(exc))
    if not paths:
        qa.add(SEV_ERROR, "no_sticklogs",
               f"No sticklogs rendered from {db_path} (no matching borings "
               f"with lithology).")
        _render_qa(qa, report, fail_on)
        return
    click.echo(f"Wrote {len(paths)} sticklog(s) -> {out_dir}")
    _render_qa(qa, report, fail_on)


@envmon.command("update-layout-text")
@click.option("--aprx", "aprx_path", required=True, type=click.Path(exists=True),
              help="Path to the .aprx project file (edited in place).")
@click.option("--layout", "layout_name", default=None,
              help="Layout name inside the APRX (default: all layouts).")
@click.option("--values", "values_path", required=True, type=click.Path(exists=True),
              help="YAML values file: flat {ElementName: text} mapping or a "
                   "list of {element_name, text} dicts.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Apply and report, but do not save the APRX.")
@qa_report_options
def update_layout_text_cmd(aprx_path, layout_name, values_path, dry_run,
                           report, fail_on):
    """Tool 5.8: update APRX layout text elements from a YAML values file
    (ArcGIS Pro).

    Runs layout_manager.update_layout_text — the same step the
    report-figure-package pipeline uses — standalone against an arbitrary
    APRX: sets named text elements, resolves {{placeholder}} tokens, and
    raises a QA warning for any placeholder left unresolved.
    """
    _guard("update-layout-text")
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.layout_manager import (
        load_layout_text_yaml, update_layout_text)

    values = load_layout_text_yaml(Path(values_path))
    qa = QACollector()
    update_layout_text(Path(aprx_path), layout_name, values, qa,
                       dry_run=dry_run)
    click.echo(f"Applied {len(values)} text value(s) to "
               f"{layout_name or 'all layouts'} in {aprx_path}"
               + ("  [dry-run: not saved]" if dry_run else ""))
    _render_qa(qa, report, fail_on)


def _ids_arg(value: str) -> list:
    """--sites/--events accept a comma-separated list or a path to a text
    file with one ID per line (blank lines and # comments ignored). Order
    is preserved (unlike _read_id_list's set) — it drives job ordering."""
    p = Path(value)
    if p.is_file():
        return [ln.strip() for ln in
                p.read_text(encoding="utf-8-sig").splitlines()
                if ln.strip() and not ln.strip().startswith("#")]
    return [v.strip() for v in value.split(",") if v.strip()]


@envmon.command("gen-map-series")
@click.option("--sites", required=True,
              help="Comma-separated site IDs, or path to a text file "
                   "(one per line).")
@click.option("--events", required=True,
              help="Comma-separated event IDs/dates, or path to a text file "
                   "(one per line).")
@click.option("--specs", "specs_dir", required=True,
              type=click.Path(exists=True, file_okay=False),
              help="Folder of figure-spec YAMLs (each loaded via FigureSpec).")
@click.option("--mode", type=click.Choice(["per_site", "per_map_type",
                                           "combined_appendix", "historical"]),
              default="per_site", show_default=True,
              help="Packet mode — grouping/naming selector over the same "
                   "site x event x spec matrix.")
@click.option("--format", "out_format", type=click.Choice(["pdf", "png"]),
              default="pdf", show_default=True)
@click.option("--out-dir", default=None, type=click.Path(file_okay=False),
              help="Export folder (required unless --dry-run).")
@click.option("--gdb", default=None, type=click.Path(),
              help="File geodatabase to repath layers to and register exports "
                   "in (required unless --dry-run).")
@click.option("--dpi", type=int, default=300, show_default=True)
@click.option("--overwrite", is_flag=True, default=False,
              help="Overwrite existing exports instead of versioning them "
                   "(_v2, _v3). Applies to the figures and the combined "
                   "appendix alike.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Print the planned job list without touching arcpy.")
@qa_report_options
def gen_map_series_cmd(sites, events, specs_dir, mode, out_format, out_dir,
                       gdb, dpi, overwrite, dry_run, report, fail_on):
    """Tool 5.6: batch figure-packet exporter across sites/events (ArcGIS Pro).

    Headless path (--dry-run): expand the site x event x figure-spec matrix
    via plan_map_series() and print the ordered job list — no arcpy. LOCAL
    path: guard for arcpy, then run the same preparation chain ExportFigures
    uses (layout_manager.prepare_figure_aprx: repath data sources, apply
    definition queries, set layer visibility, stamp layout text, zoom to the
    boundary), export the spec's layout, and register exports in
    Env_FigureRegistry.

    Output names come from the packet plan, not the spec's
    output_filename_pattern — the mode's grouping/ordering lives in the name.
    """
    from autogis.core.common.config import FigureSpec
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.map_series_plan import plan_map_series

    spec_files = sorted(Path(specs_dir).glob("*.y*ml"))
    if not spec_files:
        raise click.UsageError(
            f"No figure-spec YAMLs (*.yaml/*.yml) found in {specs_dir}.")
    specs = {}
    for f in spec_files:
        s = FigureSpec.load(f)
        if s.figure_spec_id in specs:
            # Refuse rather than let the last file win. Two specs copy-pasted
            # from one another with the id left unchanged are usually two
            # *different* figures, so the silent collapse dropped a real
            # deliverable from the packet AND reduced the job count that would
            # have revealed it (#470). A duplicate id would also collide
            # downstream in Env_FigureRegistry and the Env_CalloutBoxes
            # definition query, so there is no reading under which it is fine.
            raise click.UsageError(
                f"Two figure specs declare figure_spec_id "
                f"{s.figure_spec_id!r}: {specs[s.figure_spec_id].path} and {f}")
        specs[s.figure_spec_id] = s

    jobs = plan_map_series(_ids_arg(sites), _ids_arg(events),
                           list(specs), mode=mode, out_format=out_format)
    click.echo(f"Planned {len(jobs)} map job(s)  mode={mode}  "
               f"format={out_format}")
    for j in jobs:
        click.echo(f"  {j.out_name}  (site={j.site_id} event={j.event} "
                   f"spec={j.figure_spec})")
    if dry_run:
        return
    if not gdb or not out_dir:
        raise click.UsageError("--gdb and --out-dir are required to export "
                               "(or use --dry-run to preview the plan).")
    _guard("gen-map-series")
    from autogis.core.envmon.export_figures import (
        export_layouts, register_exports, versioned_path)
    from autogis.core.envmon.layout_manager import prepare_figure_aprx

    qa = QACollector()
    gdb_path = Path(gdb)
    export_dir = Path(out_dir)
    written_all = []
    for job in jobs:
        spec = specs[job.figure_spec]
        template = Path(spec.get("template_aprx")
                        or spec.get("aprx_template") or "")
        if not template.is_absolute():
            template = spec.path.parent / template
        stem = Path(job.out_name).stem
        work, layout_names = prepare_figure_aprx(
            template, export_dir / "_working", stem,
            gdb_path, job.site_id, job.event, spec, qa)
        written = export_layouts(
            work, export_dir, "{stem}", {"stem": stem}, qa,
            layout_names=layout_names,
            formats=[job.out_format.upper()], dpi=dpi,
            required_layers=spec.get("required_layers", []),
            overwrite=overwrite)
        register_exports(gdb_path, written, job.site_id, job.event,
                         job.figure_spec, qa)
        for w in written:
            click.echo(f"Exported {w}")
        written_all.extend(written)

    if mode == "combined_appendix" and out_format == "pdf" and written_all:
        # ponytail: cross-APRX combine — same PDFDocumentCreate primitive
        # export_layouts uses for its single-APRX combine_pdf.
        from autogis.runtime.sessions import arcpy_env as _arcpy
        arcpy = _arcpy()
        # versioned_path, not a bare fixed name: every individual figure above
        # lands as _v2/_v3 on a re-run, so overwriting the *combined* file was
        # protecting the intermediates and destroying the deliverable — and a
        # partial second run (fewer sites, a narrowed --events) silently
        # replaced the appendix with a shorter one under the same name (#471).
        # PDFDocumentCreate(pdf_path) takes the path it will write at
        # saveAndClose; Esri's own example os.remove()s an existing file first,
        # so the path must be free (verified against the Pro 3.5 floor and
        # latest tool reference, ADR-0077).
        combined = versioned_path(export_dir / "Appendix_Combined.pdf",
                                  overwrite)
        # Build beside the target, publish atomically with os.replace (same
        # pattern as dashboard_data_mart and export_layouts' combine).
        # PDFDocumentCreate needs a free path (Esri's example removes an
        # existing file first), but unlinking the live target before the
        # multi-step build meant one bad appendPages destroyed the previous
        # deliverable with --overwrite (#500). No-op difference when
        # versioning already chose a free name.
        tmp = combined.with_name(combined.name + ".tmp.pdf")
        tmp.unlink(missing_ok=True)
        try:
            pdoc = arcpy.mp.PDFDocumentCreate(str(tmp))
            for p in written_all:
                pdoc.appendPages(str(p))
            pdoc.saveAndClose()
            os.replace(tmp, combined)
        finally:
            tmp.unlink(missing_ok=True)
        click.echo(f"Combined appendix written: {combined} "
                   f"({len(written_all)} figures)")
    _render_qa(qa, report, fail_on)


@envmon.command("select-soil-intervals")
@click.option("--results-csv", "results_csv", required=True,
              type=click.Path(exists=True),
              help="Soil results CSV (LocationID, TopDepthFt, BottomDepthFt, "
                   "AnalyteName, ResultValue, ResultQualifier, ReportedUnits, "
                   "ScreeningLevel, ExceedsScreeningLevel).")
@click.option("--out", required=True, type=click.Path(dir_okay=False),
              help="Output CSV path for tiered intervals.")
@click.option("--analytes", default=None,
              help="Comma-separated analyte names to include (default: all).")
@click.option("--tiers", default=None,
              type=CommaList(
                  (IntervalTier.HOTSPOT, IntervalTier.DETECT, IntervalTier.ND,
                   IntervalTier.NO_DATA),
                  case_sensitive=False),
              help="Comma-separated tiers to include: HOTSPOT,DETECT,ND,NO_DATA "
                   "(default: all).")
@click.option("--max-depth-ft", "max_depth_ft", type=float, default=None,
              help="Exclude intervals with top_depth_ft greater than this value.")
@click.option("--report", default=None, type=click.Path())
@click.option("--fail-on", type=click.Choice(["error", "warning"]),
              default="error", show_default=True)
def select_soil_intervals_cmd(results_csv, out, analytes, tiers, max_depth_ft,
                              report, fail_on):
    """Assign display tiers to soil sample intervals and write a mapping CSV (headless)."""
    from autogis.core.envmon.soil_interval_selector import (
        IntervalTier, load_soil_results_csv, select_intervals,
        write_intervals_csv)
    from autogis.core.common.qa import QACollector

    analyte_list = [a.strip() for a in analytes.split(",")] if analytes else None
    tier_list = [t.strip().upper() for t in tiers.split(",")] if tiers else None
    unknown_tiers = sorted(set(tier_list or ()) - IntervalTier.ALL)
    if unknown_tiers:
        raise click.BadParameter(
            f"unknown tier(s): {', '.join(unknown_tiers)}; "
            f"valid: {', '.join(sorted(IntervalTier.ALL))}",
            param_hint="--tiers")
    qa = QACollector()
    intervals = load_soil_results_csv(results_csv, qa=qa)
    rows = select_intervals(intervals, analytes=analyte_list, tiers=tier_list,
                            max_depth_ft=max_depth_ft, qa=qa)
    write_intervals_csv(rows, Path(out))
    click.echo(f"Intervals selected: {len(rows)}  Output: {out}")
    _render_qa(qa, report, fail_on)


@envmon.command("draft-plume-boundary")
@click.option("--results", "results_csv", default=None, type=click.Path(exists=True),
              help="AnalyticalResultRecord CSV — filtered to ExceedsScreeningLevel=1 rows. "
                   "Mutually exclusive with --points.")
@click.option("--coords", "coords_csv", default=None, type=click.Path(exists=True),
              help="location_id,x,y CSV — required with --results.")
@click.option("--points", "points_csv", default=None, type=click.Path(exists=True),
              help="Pre-filtered location_id,x,y[,analyte,event_date] exceedance-point CSV. "
                   "Mutually exclusive with --results/--coords.")
@click.option("--site", "site_id", default="", help="Site ID stored for provenance.")
@click.option("--analyte", default=None,
              help="Filter to a single analyte (only used with --results).")
@click.option("--hull-method", type=click.Choice(["convex", "concave"]),
              default="convex", show_default=True)
@click.option("--k-neighbors", type=int, default=3, show_default=True,
              help="Starting k for --hull-method concave (npg enforces k>=3).")
@click.option("--out", "out_path", default=None, type=click.Path(dir_okay=False),
              help="Write GeoJSON to this path (stdout if omitted).")
@click.option("--gdb", default=None, type=click.Path(),
              help="File geodatabase: write the draft polygon to "
                   "Env_PlumeBoundary_Draft (ArcGIS Pro).")
@click.option("--boundary-fc", default=None,
              help="Site-boundary polygon feature class: clip the hull to it "
                   "before the GDB write (requires --gdb).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Compute and print the boundary without writing to --gdb.")
@qa_report_options
def draft_plume_boundary_cmd(results_csv, coords_csv, points_csv, site_id, analyte,
                             hull_method, k_neighbors, out_path, gdb, boundary_fc,
                             dry_run, report, fail_on):
    """Tool 4.5: draft plume-extent polygon (convex/concave hull) from exceedance points.

    DRAFT output for analyst review only — not a geostatistical model. Provide
    either --points (pre-filtered) or --results + --coords (filtered here).
    """
    import csv
    import json as _json

    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.draft_plume_boundary import (
        compute_draft_plume_boundary, filter_results_to_exceedance_points,
        load_exceedance_points_csv, result_to_geojson, result_to_wkt,
        write_plume_draft_to_gdb)
    from autogis.core.envmon.export_geojson import load_well_coords

    if points_csv and (results_csv or coords_csv):
        raise click.UsageError("--points is mutually exclusive with --results/--coords.")
    if not points_csv and not (results_csv and coords_csv):
        raise click.UsageError("Provide --points, or both --results and --coords.")
    if boundary_fc and not gdb:
        raise click.UsageError("--boundary-fc requires --gdb (the clip happens "
                               "during the GDB write).")
    if out_path:
        _reject_out_overwriting_input(out_path, (points_csv, coords_csv, results_csv))
    # Before any read or write: the report is written last, after the GeoJSON (#742).
    _check_report_writable(report, [p for p in (points_csv, coords_csv, results_csv,
                                                out_path) if p])
    if gdb:
        _guard("draft-plume-boundary")

    qa = QACollector()
    if points_csv:
        points = load_exceedance_points_csv(Path(points_csv), qa=qa)
    else:
        # Check --coords first so a read error below can only be --results.
        load_well_coords(Path(coords_csv))
        try:
            points = filter_results_to_exceedance_points(
                Path(results_csv), Path(coords_csv), analyte=analyte, qa=qa)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            raise click.ClickException(f"cannot read {results_csv}: {exc}")

    result = compute_draft_plume_boundary(
        points, hull_method=hull_method, k_neighbors=k_neighbors,
        site_id=site_id, analyte=analyte, qa=qa)

    if result is not None:
        click.echo(f"[DRAFT] {result.hull_method} hull, "
                   f"{len(result.hull_vertices)} vertices, "
                   f"{result.n_exceedance_points} exceedance point(s)")
        click.echo(f"[DRAFT] {result_to_wkt(result)}")
        geojson = _json.dumps(result_to_geojson(result), indent=2)
        if out_path:
            try:
                # A missing --out directory is created, not an error (#550, #689).
                Path(out_path).parent.mkdir(parents=True, exist_ok=True)
                Path(out_path).write_text(geojson, encoding="utf-8")
            except OSError as exc:
                raise click.BadParameter(f"cannot write {out_path}: {exc}",
                                         param_hint="--out") from exc
            click.echo(f"GeoJSON written to {out_path}")
        else:
            click.echo(geojson)

        if gdb and not dry_run:
            written = write_plume_draft_to_gdb(gdb, site_id, result,
                                               boundary_fc=boundary_fc)
            if written:
                click.echo(f"Written to {gdb}/Env_PlumeBoundary_Draft (ReviewStatus=DRAFT)")
            else:
                click.echo(
                    f"WARNING: nothing written to {gdb}/Env_PlumeBoundary_Draft "
                    "-- the feature class is missing (run the GDB schema tool "
                    "first), --boundary-fc does not exist, or the hull does "
                    "not overlap it.")

    _render_qa(qa, report, fail_on)


@envmon.command("build-cad-package")
@click.option("--layers", required=True, type=click.Path(exists=True),
              help="Text file listing selected GIS layers, one per line.")
@click.option("--mapping", required=True, type=click.Path(exists=True),
              help="YAML {gis_layer: {cad_layer, color, linetype}} mapping.")
@click.option("--crs", required=True, help="Output coordinate system, e.g. EPSG:2256.")
def build_cad_package_cmd(layers, mapping, crs):
    """Tool 8.9: export GIS layers to a CAD package (ArcGIS Pro)."""
    _guard("build-cad-package")
    from autogis.core.envmon import cad_layer_map  # noqa: F401
    raise click.ClickException(
        "build-cad-package runs inside ArcGIS Pro only. Use the "
        "BuildCADExportPackage tool in the .pyt toolbox."
    )


@envmon.command("export-civil3d")
@click.option("--points", "points_csv", required=True, type=click.Path(exists=True),
              help="CSV of elevation points: location_id,x,y,z[,description].")
@click.option("--crs", required=True, help="e.g. EPSG:2256; recorded in the projection note.")
@click.option("--out-dir", required=True, type=click.Path(file_okay=False),
              help="Directory for points_pnezd.csv + projection_note.txt.")
@click.option("--start-number", type=int, default=1, show_default=True,
              help="First PNEZD point number.")
@click.option("--landxml", is_flag=True, default=False,
              help="Also write points_pnezd.xml (LandXML CgPoints, headless). "
                   "Use the .pyt tool to export an existing Pro TIN surface.")
@click.option("--units", type=click.Choice(["foot", "USSurveyFoot", "meter"]),
              default=None,
              help="Required with --landxml. Must match the horizontal CRS "
                   "(EPSG:2256 uses foot). No coordinate conversion.")
@qa_report_options
def export_civil3d_cmd(points_csv, crs, out_dir, start_number, landxml, units,
                       report, fail_on):
    """Tool 8.10: PNEZD point CSV + projection note for Civil 3D (headless);
    --landxml adds a headless LandXML CgPoints export. Existing Pro TINs use
    the ExportContoursForCivil3D tool in the .pyt toolbox."""
    from autogis.core.common.qa import QACollector
    from autogis.core.envmon.civil3d_points import (
        build_pnezd, load_gwe_points_csv, write_pnezd_csv, write_pnezd_landxml,
        write_projection_note)

    # Validate --landxml prerequisites before writing anything, so a usage
    # error can't leave a partial package behind (issue #238).
    if landxml:
        if not units:
            raise click.UsageError(
                "--landxml requires --units (foot / USSurveyFoot / meter): "
                "Civil 3D shifts or scales imports whose LandXML units are "
                "missing and differ from the drawing's.")
        from autogis.core.common.landxml import parse_epsg, validate_epsg_unit
        epsg = parse_epsg(crs)
        if epsg is None:
            raise click.UsageError(
                f"--landxml requires an EPSG-coded --crs (e.g. EPSG:2256): "
                f"{crs!r} cannot be written as a machine-readable "
                "<CoordinateSystem epsgCode>, so Civil 3D would silently "
                "fall back to the drawing's coordinate system.")
        try:
            validate_epsg_unit(epsg, units)
        except ValueError as exc:
            raise click.UsageError(f"--units: {exc}") from None

    qa = QACollector()
    _check_expanded_report(report)
    records = load_gwe_points_csv(Path(points_csv), qa=qa)
    pts = build_pnezd(records, crs=crs, start_number=start_number, qa=qa)
    out = Path(out_dir)
    csv_path = write_pnezd_csv(pts, out / "points_pnezd.csv")
    note_path = write_projection_note(crs, out / "projection_note.txt")
    click.echo(f"{len(pts)} PNEZD point(s) -> {csv_path}")
    click.echo(f"Projection note -> {note_path}")
    if landxml:
        xml_path = write_pnezd_landxml(pts, out / "points_pnezd.xml",
                                       crs=crs, linear_unit=units)
        click.echo(f"LandXML CgPoints -> {xml_path}")
    _render_qa(qa, report, fail_on)


@envmon.command("transform-landxml")
@click.option("--input", "input_path", required=True,
              type=click.Path(exists=True, dir_okay=False),
              help="Input LandXML file containing one or more TIN surfaces.")
@click.option("--output", "output_path", required=True,
              type=click.Path(dir_okay=False),
              help="Output single-surface LandXML file.")
@click.option("--source-crs", required=True,
              help="Authority-coded source CRS, e.g. EPSG:4326 or "
                   "ESRI:102700.")
@click.option("--target-crs", required=True,
              help="Projected target CRS, e.g. EPSG:2232.")
@click.option("--source-unit",
              type=click.Choice(["meter", "foot", "USSurveyFoot"]),
              default=None, hidden=True,
              help="Deprecated assertion for the source unit.")
@click.option("--target-unit",
              type=click.Choice(["meter", "foot", "USSurveyFoot"]),
              default=None, hidden=True,
              help="Deprecated assertion for the target unit.")
@click.option("--source-z-unit",
              type=click.Choice(["meter", "foot", "USSurveyFoot"]),
              default=None,
              help="Actual input elevation unit; default is inferred from "
                   "the source CRS or geographic LandXML <Units>.")
@click.option("--geographic-transformation", default=None,
              help="Exact geographic transformation name or authority code "
                   "(for example ESRI:108190); default selects the best "
                   "available operation for the surface extent.")
@click.option("--z-scale", type=float, default=None,
              help="Positive custom Z multiplier. Replaces automatic unit "
                   "conversion and cannot be combined with --source-z-unit.")
@click.option("--surface", "surface_name", default="",
              help="Surface name to transform; required when input has several.")
@click.option("--output-surface-name", default="",
              help="Optional renamed surface in the output LandXML.")
@click.option("--override-source-metadata", is_flag=True, default=False,
              help="Trust the explicit source CRS/unit interpretation when "
                   "input metadata differs.")
@click.option("--overwrite", is_flag=True, default=False,
              help="Replace an existing output file (never overwrites input).")
def transform_landxml_cmd(input_path, output_path, source_crs, target_crs,
                          source_unit, target_unit, source_z_unit,
                          geographic_transformation, z_scale, surface_name,
                          output_surface_name, override_source_metadata,
                          overwrite):
    """Project one LandXML TIN surface and scale its elevations."""
    from autogis.core.envmon.landxml_transform import transform_landxml_surface

    try:
        result = transform_landxml_surface(
            Path(input_path),
            Path(output_path),
            source_crs=source_crs,
            target_crs=target_crs,
            source_unit=source_unit,
            target_unit=target_unit,
            source_z_unit=source_z_unit,
            geographic_transformation=geographic_transformation,
            z_scale=z_scale,
            surface_name=surface_name,
            output_surface_name=output_surface_name,
            override_source_metadata=override_source_metadata,
            overwrite=overwrite,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise click.ClickException(str(exc))
    click.echo(
        f"{result.surface_name}: {result.point_count} points / "
        f"{result.face_count} faces; {result.source_crs} ({result.source_unit}) "
        f"-> {result.target_crs} ({result.target_unit}); Z "
        f"{result.source_z_unit or 'unspecified'} -> {result.target_unit} x "
        f"{result.z_scale:.15g} ({result.z_scale_mode})")
    operation_id = (
        f" [{result.operation_authority}:{result.operation_code}]"
        if result.operation_authority and result.operation_code else ""
    )
    accuracy = (
        f"; accuracy {result.operation_accuracy:g} m"
        if result.operation_accuracy is not None else ""
    )
    click.echo(
        f"Coordinate operation: {result.operation_name}{operation_id}"
        f"{accuracy}")
    click.echo(f"LandXML surface -> {result.output_path}")
