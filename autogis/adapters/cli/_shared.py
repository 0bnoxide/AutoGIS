"""Shared plumbing for the ``autogis`` command-line interface.

The root ``autogis`` group and its ``envmon`` and ``agol`` subgroups, the
recording command classes, the input-error seam (ADR-0141), the runtime
guard, and the report and input helpers that commands across domains use.
Command modules import from here; this module imports no command module
(ADR-0143).
"""

import csv
import errno
import json
import os
import stat
import sys
import uuid
import zipfile
from datetime import datetime as _dt
from pathlib import Path

import click
import yaml
from openpyxl.utils.exceptions import InvalidFileException

from autogis.core.common.config import yaml_load
from autogis.adapters.guard import require_runtime, RuntimeUnavailable
from autogis.adapters.param_types import SuggestedChoice
from autogis.core.common.config import ConfigError, load_config
from autogis.core.common.tabular import InputError
from autogis.runtime.sessions import list_connection_profiles


def qa_report_options(func):
    """Attach the shared ``--report`` / ``--fail-on`` options to a headless
    QA-producing command.

    This is the one home for the headless reporting contract: a command that
    collects a ``QACollector`` and ends with ``_render_qa(qa, report, fail_on)``
    declares the two options once via this decorator instead of repeating them.
    Option order (``--report`` then ``--fail-on``) matches the historical
    hand-written declarations.
    """
    func = click.option(
        "--fail-on", type=click.Choice(["error", "warning"]), default="error",
    )(func)
    func = click.option(
        "--report", default=None, type=click.Path(),
        help="Write QA report to PATH (.md/.json/.csv by extension).",
    )(func)
    return func


# ponytail: profile names snapshotted once at import. A CLI run is a fresh
# process so it's always current; the long-running GUI won't see a profile
# added mid-session until restart -- acceptable for a rarely-changing store.
# ``None`` when the box has no profile store, so the option stays plain text
# rather than an empty dropdown (keeps introspect's "choice fields carry
# choices" guard intact).
_CONNECTION_PROFILE_TYPE = (SuggestedChoice(_names) if (_names := list_connection_profiles())
                            else None)


def connection_profile_option(func):
    """Attach the shared AGOL ``--profile`` option (an ArcGIS API for Python
    connection profile) to a command.

    One home for the connection-profile contract: ``default=None`` (anonymous
    ``GIS`` when omitted) plus a ``SuggestedChoice`` of the locally-registered
    profile names, so the GUI renders an editable dropdown while the CLI still
    accepts any typed name. With no profiles registered the type is ``None``
    (plain text) -- a headless box may have no profile store at all.
    """
    return click.option(
        "--profile", default=None, type=_CONNECTION_PROFILE_TYPE,
        help="ArcGIS API for Python profile name.",
    )(func)


def _resolve_or_fail(path) -> Path:
    """``Path.resolve``, but a symlink loop is a clean CLI error: before
    Python 3.13 ``resolve`` raises RuntimeError on one (#743)."""
    try:
        return Path(path).resolve(strict=False)
    except RuntimeError as exc:
        raise click.ClickException(f"cannot resolve: {exc}") from None


def _reject_report_path_in_artifact(report, artifact_dir) -> None:
    """Reject QA report paths that alias files inside an artifact directory."""
    if not report:
        return
    from autogis.core.envmon.report_figure_package import _is_link_or_reparse

    if ":" in Path(report).name:
        raise click.ClickException(
            "--report must not name an alternate data stream")
    # Before any artifact write and before resolve: a looping report fails the
    # same way on every Python (resolve raises on one only before 3.13) (#743).
    _check_report_writable(report)
    artifact_path = _resolve_or_fail(artifact_dir)
    report_path = _resolve_or_fail(report)
    conflicts = report_path.is_relative_to(artifact_path)
    if report_path.exists() and artifact_path.is_dir() and not conflicts:
        for current, dirnames, filenames in os.walk(
                artifact_path, followlinks=False):
            current_path = Path(current)
            for name in list(dirnames):
                try:
                    redirects = _is_link_or_reparse(current_path / name)
                except ValueError:
                    redirects = True
                if redirects:
                    dirnames.remove(name)
            for name in filenames:
                try:
                    conflicts = report_path.samefile(current_path / name)
                except OSError:
                    continue
                if conflicts:
                    break
            if conflicts:
                break
    if conflicts:
        raise click.ClickException(
            "--report must be outside the package directory")


# --------------------------------------------------------------------------
# Run-history recording at the CLI adapter seam (ADR-0054; corrects the
# "result callback" wording in ADR-0050 item 6 -- a result_callback fires
# only on clean returns and would miss every exception exit).
# Command.invoke runs *after* argument parsing (so --help and bad-argument
# UsageErrors never produce records) but wraps execution, catching every
# exit path: guard ClickExceptions, _render_qa's SystemExit(1), Abort,
# KeyboardInterrupt, and unhandled crashes. It covers every caller --
# console script, CliRunner tests, GUI subprocess launches.
# --------------------------------------------------------------------------
_QA_COUNTS_META_KEY = "autogis.qa_counts"
# Commands that self-log a richer RunRecord than the auto-recorder's empty
# outputs={}: `agol promote` (rows_copied etc. via promote.py's _log_promotion)
# and `event-status` (state counts + status='success' regardless of its semantic
# nonzero exit code, so a stale-finding read isn't mislogged as an error).
# `coc` uses its per-transition custody audit instead of run history (ADR-0107).
_SELF_LOGGING_COMMANDS = {"promote", "event-status", "coc"}
# Semantic nonzero exits that are findings, not failures (ADR-0115):
# diff-survey-schema exits 2 (review-required) / 3 (destructive drift).
# Without this, every drift finding would be mislogged as a tool error.
# reconcile-event exits 2 for a non-clean (residual/needs_review) event --
# also a finding, not a failure (not self-logging like `coc`, so it needs
# an explicit entry here or every discrepancy run-history record would be
# mislogged as status='error').
_SEMANTIC_EXIT_CODES = {"diff-survey-schema": {2, 3}, "reconcile-event": {2},
                        "trace-survey123": {2}}


def _reject_output_alias(option, out, inputs):
    for src in filter(None, inputs):
        if _same_file(out, src):
            raise click.ClickException(
                f"{option} must not overwrite an input file: {src}")


def _reject_result_overwrite(ctx):
    """Protect file inputs of single-source result and history reports (#776).

    merge-event-results checks its full source list after directory expansion.
    """
    if {"results_path", "results_csv", "history_csv"}.isdisjoint(ctx.params):
        return
    name = "out" if "out" in ctx.params else "output"
    if out := ctx.params.get(name):
        inputs = (ctx.params.get(p.name) for p in ctx.command.params
                  if isinstance(p.type, click.Path) and p.name not in (name, "report"))
        _reject_output_alias(f"--{name}", out, inputs)


def _record_tool_name(ctx) -> str:
    """Return the registry-level command name for a Click leaf context."""
    names = []
    current = ctx
    while current.parent is not None:
        if current.info_name:
            names.append(current.info_name)
        current = current.parent
    names.reverse()
    if names:
        return names[1] if len(names) > 1 else names[0]
    # No parent context: the command was invoked as its own console script
    # (the `autogis-harvest` legacy alias). ctx.info_name would be the script
    # name; the registry name is the command's own.
    return getattr(ctx.command, "name", "") or ""


def _record_site_id(params: dict) -> str:
    """Resolve the site's audit identity from common CLI parameter shapes."""
    site_id = params.get("site_id") or params.get("site")
    if site_id:
        return str(site_id)
    # Path-shaped site configs: `site_config` (build-fieldmaps uses the dest
    # `site_path`) and the `--site <path>` commands (build-survey-form,
    # create-sampling-event) that also land on `site_path`. Extract site_id
    # so readiness can match these runs too (ADR-0076).
    site_config = params.get("site_config") or params.get("site_path")
    if site_config:
        try:
            return str(load_config(Path(site_config)).get("site_id") or "")
        except Exception:
            pass
    return ""


def _classify_exit(exc):
    """Map an exit path to a RunRecord status; None means write no record."""
    if exc is None:
        return "success"
    if isinstance(exc, click.exceptions.Exit):
        return "success" if not exc.exit_code else "error"
    if isinstance(exc, click.UsageError):
        return None  # parse-time failure, not a run
    if isinstance(exc, (KeyboardInterrupt, click.Abort)):
        return "cancelled"
    if isinstance(exc, SystemExit):
        if exc.code == 130:      # 128 + SIGINT: a Ctrl-C cancellation
            return "cancelled"
        return "success" if not exc.code else "error"
    return "error"


# One error seam (S1, ADR-0141): an unhandled bad-input error from any leaf
# command becomes a clean one-line ClickException instead of a traceback.
# Only input/IO error types -- programming errors (TypeError, KeyError, ...)
# keep their traceback so real defects stay visible. AUTOGIS_DEBUG=1 re-raises
# the original for the full traceback.
# openpyxl parses workbook XML with lxml when installed, else ElementTree (#705).
from xml.etree.ElementTree import ParseError
try:
    from lxml.etree import XMLSyntaxError  # lxml is optional
except ImportError:
    XMLSyntaxError = ParseError
_INPUT_ERRORS = (OSError, UnicodeDecodeError, csv.Error, yaml.YAMLError,
                 json.JSONDecodeError, ConfigError, InputError,
                 zipfile.BadZipFile, InvalidFileException,  # not-an-xlsx workbook
                 ParseError, XMLSyntaxError)  # broken XML inside the workbook


def _is_input_error(exc) -> bool:
    """True for an input error, or a domain error raised ``from`` one
    (RunHistoryError, CustodyError: "Cannot read ... at <path>")."""
    if (not isinstance(exc, Exception)
            or isinstance(exc, (click.ClickException, click.exceptions.Exit,
                                click.Abort))):
        return False  # click's own exits already render cleanly
    if getattr(exc, "errno", None) == errno.EPIPE:
        return False  # click.main exits quietly on a closed stdout pipe
    return isinstance(exc, _INPUT_ERRORS) or isinstance(exc.__cause__, _INPUT_ERRORS)


def _input_error_message(exc) -> str:
    """One-line message for a mapped input error (YAML marks span lines)."""
    if isinstance(exc, OSError) and exc.filename and exc.strerror:
        # str(OSError) quotes the path with repr, doubling Windows backslashes.
        both = f" -> {exc.filename2}" if exc.filename2 else ""   # rename/replace
        return f"{exc.filename}{both}: {exc.strerror}"
    return " ".join(str(exc).split()) or type(exc).__name__


def _strip_paste_quotes(arg):
    """``'"C:\\x.csv"'`` -> ``'C:\\x.csv'``; a value with an interior quote is kept."""
    if (isinstance(arg, str) and (inner := arg.strip('"')) != arg and inner
            and '"' not in inner):
        return inner
    return arg


class RecordingCommand(click.Command):
    """Leaf command that best-effort writes a RunRecord for every run."""

    def parse_args(self, ctx, args):
        # Windows "Copy as path" pastes '"C:\...\x.gdb"', and a trailing
        # backslash escapes the closing quote in PowerShell ('C:\x\' -> 'C:\x"').
        # Strip such quotes before click validates paths (2026-07-10 QA
        # session: CreateFileGDB crashed on a quote-prefixed folder) -- but
        # ONLY when the value has no interior quote, so SQL --where clauses
        # ('"EditDate" > ...') pass through untouched. ponytail: a --where
        # that is nothing but one quoted field name would still be stripped;
        # that's not a meaningful clause, ceiling accepted.
        return super().parse_args(ctx, [_strip_paste_quotes(a) for a in args])

    def invoke(self, ctx):
        # ponytail: `_dt` alias, not `datetime`. Under arcgispro-py3,
        # importing arcpy (via HarvestConfig -> arcgis -> arcpy ->
        # arcgisscripting) overwrites any `__main__` global literally named
        # `datetime` (or `math`/`numpy`/`time`) with the stdlib module --
        # ESRI's C extension pre-seeds `__main__` the way the ArcGIS Pro
        # Python window does. Since ADR-0143 `python -m autogis.adapters.cli`
        # runs `cli/__main__.py`, not this module, but the alias keeps any
        # code that ends up as `__main__` safe.
        started = _dt.now()
        try:
            _reject_report_collision(ctx)  # before the command reads or writes (#747)
            _reject_result_overwrite(ctx)
            rv = super().invoke(ctx)
        except BaseException as exc:
            self._record(ctx, started, exc)
            if _is_input_error(exc) and os.environ.get("AUTOGIS_DEBUG") != "1":
                raise click.ClickException(
                    f"{_input_error_message(exc)} "
                    "(set AUTOGIS_DEBUG=1 for the traceback)") from exc
            raise
        self._record(ctx, started, None)
        return rv

    def _record(self, ctx, started, exc):
        try:
            tool_name = _record_tool_name(ctx) or ctx.info_name or self.name or ""
            if tool_name in _SELF_LOGGING_COMMANDS:
                return
            status = _classify_exit(exc)
            if status is None:
                return
            if (isinstance(exc, SystemExit)
                    and exc.code in _SEMANTIC_EXIT_CODES.get(tool_name, ())):
                status = "success"
            history = _history_destination(ctx)
            if history is None:
                return
            from autogis.core.common.run_history import RunHistory, RunRecord

            counts = ctx.meta.get(_QA_COUNTS_META_KEY, {})
            RunHistory(history).write(
                RunRecord(
                    run_id=str(uuid.uuid4()),
                    tool_name=tool_name,
                    site_id=_record_site_id(ctx.params),
                    event_id=(str(ctx.params["event_id"])
                              if ctx.params.get("event_id") else None),
                    started_at=started,
                    finished_at=_dt.now(),
                    status=status,
                    # run_history._encode json.dumps()es inputs with no
                    # default=; one unserializable param (Path, date) would
                    # silently drop the whole record, so sanitize first.
                    inputs=json.loads(json.dumps(ctx.params, default=str)),
                    outputs={},
                    qa_count_error=counts.get("ERROR", 0),
                    qa_count_warning=counts.get("WARNING", 0),
                    qa_count_info=counts.get("INFO", 0),
                    message="" if exc is None else f"{type(exc).__name__}: {exc}",
                ))
        except Exception:
            # Observability must never break or alter the CLI itself.
            pass


class RecordingGroup(click.Group):
    command_class = RecordingCommand
    group_class = type  # self-propagating: @group.group() subgroups record too

    def main(self, *args, **kwargs):
        # Configure before Click parses arguments: eager --help output can
        # contain Unicode too. A stock Windows/redirected cp1252 stream cannot
        # encode characters such as → and would otherwise abort mid-command.
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8")
            except (AttributeError, OSError, ValueError):
                pass
        return super().main(*args, **kwargs)


@click.group(cls=RecordingGroup)
def autogis():
    """AutoGIS suite — harvest + envmon tools."""


@click.group("envmon", cls=RecordingGroup)
def envmon():
    """Environmental Monitoring tools (1, 9, 10 headless; 2-8 need ArcGIS Pro).

    Tools 2-8 are LOCAL (arcpy): they are registered here but error cleanly
    when arcpy is absent. The ``.pyt`` toolbox inside ArcGIS Pro is their
    primary UI. Tools 1/9/10 run headless (openpyxl only).
    """


def _guard(name: str) -> None:
    """Surface a missing-runtime as a clean click error, not a traceback."""
    try:
        require_runtime(name)
    except RuntimeUnavailable as exc:
        raise click.ClickException(str(exc))
    except KeyError as exc:
        raise click.ClickException(
            f"Internal error: tool {exc.args[0]!r} is not registered in the "
            f"capability registry. Report this as a bug.")


def _read_csv_rows(path, qa=None) -> list:
    """Read a CSV input as ``{column: text}`` rows through ``tabular.read_rows``;
    a bad file (a directory, ragged rows, a repeated header) reaches the error
    seam as one clean line (#573)."""
    from autogis.core.common.tabular import read_rows
    return read_rows(path, qa=qa)


def _read_records(path, record_class, qa=None) -> list:
    """``read_records_csv`` for a CLI input: a directory is a ClickException,
    not a raw traceback (#672). Bad CSV text, a header with none of the record's
    columns or a cell that is not a number is an InputError, which the CLI
    error seam prints with the file, row and column (S6)."""
    from autogis.core.common.records_csv import read_records_csv
    try:
        return read_records_csv(Path(path), record_class, qa=qa)
    except OSError as exc:
        raise click.ClickException(f"cannot read {path}: {exc}")


def _read_id_list(path) -> set:
    """One id per line; blanks and '#' comments ignored."""
    if not path:
        return set()
    out = set()
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            out.add(s)
    return out


def _write_qa_report(qa, report):
    """Write ``qa`` to ``report`` by suffix (.json/.csv/else markdown)."""
    p = Path(report)
    try:
        if p.suffix == ".json":
            qa.write_json_summary(p)
        elif p.suffix == ".csv":
            qa.write_csv(p)
        else:
            qa.write_markdown(p)
    except OSError as exc:  # a directory, a path under a file, read-only (#651, #653)
        raise click.ClickException(f"cannot write {p}: {exc}")
    click.echo(f"Wrote report: {p}")


_IS_WINDOWS = os.name == "nt"
# Characters Win32 refuses in a file or directory name. ":" outside the drive
# would name an NTFS alternate stream, not the file asked for.
_WINDOWS_BAD_NAME_CHARS = frozenset('<>:"|?*').union(map(chr, range(32)))


def _windows_bad_name_part(report):
    """Return the first component of ``report`` Windows can't create, else None."""
    from pathlib import PureWindowsPath
    path = PureWindowsPath(report)
    parts = path.parts[1:] if path.anchor else path.parts
    return next((part for part in parts
                 if not _WINDOWS_BAD_NAME_CHARS.isdisjoint(part)), None)


# Errors that mean "not there", as pathlib treated them through Python 3.13:
# missing, under a file, bad fd, symlink loop; on Windows also device not
# ready (unmapped drive), invalid name and unresolvable link. Python 3.14's
# Path.exists()/is_dir() return False for *every* OSError, so a locked report
# path read as missing and the precheck let it through (#682).
_MISSING_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
_MISSING_WINERRORS = frozenset({21, 123, 1921})


def _stat_or_none(path, *, follow_symlinks=True):
    """``os.stat_result`` for ``path``, or None if it doesn't exist.

    Any other stat error (EACCES, ENAMETOOLONG, ...) is raised, so callers can
    tell an inaccessible path from a missing one on every Python version.
    """
    try:
        return path.stat() if follow_symlinks else path.lstat()
    except OSError as exc:
        if (exc.errno in _MISSING_ERRNOS
                or getattr(exc, "winerror", None) in _MISSING_WINERRORS):
            return None
        raise


def _path_key(value):
    path = os.path.normcase(os.path.realpath(value))
    if not _IS_WINDOWS:
        return path
    # Win32 strips trailing dots/spaces on components and accepts the default stream.
    return "\\".join(part.rstrip(". ") for part in path.removesuffix("::$data").split("\\"))


def _same_file(a, b) -> bool:
    """True if paths ``a`` and ``b`` name one file, existing or not.

    When both exist and the volume gives real file IDs, the IDs decide: hard
    links and case-insensitive volumes match, case-sensitive folders don't.
    Otherwise the names decide, with ``normcase`` (not ``casefold``): it folds
    only what Windows folds, so ``Straße``/``Strasse`` stay different (#754).
    Some Windows shares report inode 0 for every file, so 0 is not an ID.
    ``realpath``, not ``resolve``: no RuntimeError on a symlink loop before
    Python 3.13 (#741, #743). A stat error other than "missing" is raised.
    """
    sa, sb = _stat_or_none(Path(a)), _stat_or_none(Path(b))
    if sa is not None and sb is not None and sa.st_ino and sb.st_ino:
        return os.path.samestat(sa, sb)
    return _path_key(a) == _path_key(b)


# Text options that take a file or something else (a layer name, a list), so
# they aren't click.Path; any other text (--title) is never a file input.
_FILE_TEXT_OPTIONS = frozenset({"boundary_fc", "sites", "events"})


def _history_file():
    dest = os.environ.get("AUTOGIS_RUN_HISTORY", "")
    if dest.lower() == "off":
        return None
    return Path(dest) if dest else Path.cwd() / "run_history.csv"


def _matches_parent(folder, pattern, parent):
    if not any(c in str(pattern) for c in "*?["):
        return _same_file(parent, folder / pattern)
    if parent.exists():
        return any(_same_file(parent, p) for p in folder.glob(str(pattern)))
    # The recorder creates missing parents. Conservatively include possible
    # wildcard directories under the fixed prefix, even for recursive **.
    for part in pattern.parts:
        if any(c in part for c in "*?["):
            break
        folder /= part
    return ".." in pattern.parts or Path(_path_key(parent)).is_relative_to(_path_key(folder))


def _glob_selects(folder, pattern, history):
    """Match the filename even if the ledger has not been created yet."""
    spec = Path(pattern)
    if any(dest.match(spec.name) and _matches_parent(folder, spec.parent, dest.parent)
           for dest in (history, Path(_path_key(history)))):
        return True
    # A matching dangling link can point out of the scanned directory.
    # Creating its target would make the importer include it on the next scan.
    return any(_same_file(history, entry) for entry in folder.glob(pattern))


def _directory_selects(history, command, params):
    """Could creating a ledger add an input to a later directory scan?"""
    if command.name == "merge-event-results" and params.get("results_dir"):
        return _glob_selects(Path(params["results_dir"]), "*.csv", history)
    if command.name == "batch-import-workbooks" and params.get("edd_dir"):
        folder, pattern = Path(params["edd_dir"]), params.get("pattern")
        # A later step can switch to or from the Excel fallback.
        return _glob_selects(folder, pattern or "*.csv", history) or (
            pattern is None and _glob_selects(folder, "*.xlsx", history))
    return False


def _history_destination(ctx):
    """Skip the best-effort append when it would modify a command file (#765)."""
    history = _history_file()
    if history is None or ctx.meta.get("autogis.skip_history"):
        return None
    if _directory_selects(history, ctx.command, ctx.params):
        return None
    for _, path in _path_options(ctx.command, ctx.params, for_history=True):
        if _same_file(history, path):
            return None
    # Even a refusal before expansion (e.g. a guard failure) can reach _record.
    paths = ctx.meta.get("autogis.expanded_paths")
    if paths is None:
        paths = _expanded_paths(ctx.command, ctx.params)
    return None if any(_same_file(history, p) for p in paths) else history


def _path_options(command, params, *, for_history=False):
    """Paths declared by Click, including repeated options and file arguments."""
    for param in command.params:
        # Ledger consumers (including readiness and event-status) must see the
        # producer records. Other inputs and the report still protect this path.
        if for_history and "--run-history" in param.opts:
            continue
        value = params.get(param.name)
        for path in value if isinstance(value, (list, tuple)) else (value,):
            if not path:
                continue
            if isinstance(param.type, click.Path):
                # an --out may not exist yet, so name the option
                yield ("an input file" if param.type.exists else param.opts[0]), path
            elif param.name in _FILE_TEXT_OPTIONS and os.path.isfile(path):
                yield param.opts[0], path


def _check_expanded_report(report, paths=None):
    # Reuse the exact list the command consumes, even if the directory changes.
    ctx = click.get_current_context()
    if paths is None:
        paths = _expanded_paths(ctx.command, ctx.params)
    files = tuple(paths)
    ctx.meta["autogis.expanded_paths"] = files
    # Replacement or cleanup can break a hard link before the final check.
    try:
        ctx.meta["autogis.skip_history"] = _history_destination(ctx) is None
    except (OSError, ValueError, RuntimeError):
        ctx.meta["autogis.skip_history"] = True
    _check_report_writable(report, files)


def _batch_files(rows, output_dir):
    for row in rows:
        yield row["workbook_path"]
        yield row["profile_path"]
    for name in ("batch_manifest.csv", "sample_records.csv", "result_records.csv"):
        yield Path(output_dir) / name


def _dem_files(params):
    from autogis.core.envmon import opentopo

    aoi = params.get("aoi")
    if aoi and Path(aoi).suffix.lower() == ".shp":
        yield Path(aoi).with_suffix(".prj")
    if params.get("dry_run") or params.get("list_datasets_flag"):
        return
    out = params.get("out_path")
    fmt = params.get("output_format") or "GTiff"
    ds = opentopo.get_dataset(params.get("dataset") or opentopo.DEFAULT_DATASET)
    box = None
    if not out:
        bbox = params.get("bbox")
        if isinstance(bbox, str):  # same whitespace spelling as build_argv (#406)
            bbox = bbox.split()
        box = opentopo.resolve_bbox(tuple(map(float, bbox)) if bbox else None, aoi)
    raster = opentopo.raster_path(out, fmt, ds, box)
    yield raster
    yield opentopo.sidecar_path(raster)
    yield opentopo.staging_path(raster)


def _expanded_paths(command, params):
    """Files behind a directory, manifest or derived output (#765, #766)."""
    if command.name == "merge-event-results" and params.get("results_dir"):
        yield from Path(params["results_dir"]).glob("*.csv")
    elif command.name in ("validate-boring-logs", "import-boring-logs"):
        for name in ("boring_locations.csv", "lithology.csv", "samples.csv"):
            yield Path(params["input_dir"]) / name
    elif command.name == "batch-import-workbooks":
        from autogis.core.envmon.batch_workbook_importer import (
            manifest_rows_from_dir, read_manifest_csv)
        if params.get("manifest"):
            rows = read_manifest_csv(Path(params["manifest"]))
        elif params.get("edd_dir") and params.get("profile"):
            rows = manifest_rows_from_dir(Path(params["edd_dir"]), Path(params["profile"]),
                                          params.get("site"), params.get("pattern"))
        else:
            return
        yield from _batch_files(rows, params["output_dir"])
    elif command.name == "download-dem":
        yield from _dem_files(params)
    elif command.name == "export-civil3d":
        out = Path(params["out_dir"])
        yield out / "points_pnezd.csv"
        yield out / "projection_note.txt"
        if params.get("landxml"):
            yield out / "points_pnezd.xml"


def _report_collision(command, params, *, expand=False):
    """The error for a ``--report`` that names the same file as another
    option of ``command`` (click param name -> value), else None (#747).

    The report is written last, so a collision would replace an input or an
    output with the QA report -- and the run could still print PASS. This
    compares every ``click.Path`` option (inputs, ``--out`` files,
    ``--out-dir`` folders), a ``_FILE_TEXT_OPTIONS`` value that names an
    existing file (``--boundary-fc a.shp``), and the run-history CSV the run
    appends to.
    """
    report = params.get("report")
    if not report:
        return None
    paths = [(what, path) for what, path in _path_options(command, params)
             if what != "--report"]
    history = os.environ.get("AUTOGIS_RUN_HISTORY", "")
    if history.lower() != "off":
        paths.append(("the run history", history or Path.cwd() / "run_history.csv"))
    try:
        for what, path in paths:
            if _same_file(report, path):
                return f"--report must not overwrite {what}: {path}"
        # The executor copies to the requested report after the child finishes.
        # CLI handlers check their actual expanded lists before using them.
        if expand:
            for path in _expanded_paths(command, params):
                if _same_file(report, path):
                    return f"--report must not overwrite an input file: {path}"
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        # Workflow values have not yet passed through Click's argument parser.
        return f"cannot write {report}: {exc}"
    return None


def _reject_report_collision(ctx) -> None:
    """Fail before the command reads or writes anything (#747)."""
    if (error := _report_collision(ctx.command, ctx.params)) is not None:
        raise click.ClickException(error)


def _check_report_writable(report, inputs=()):
    """Fail before side effects if ``report`` can't be written; creates nothing.

    Also rejects an empty ``--report`` (it used to skip the report silently)
    and one that resolves to any of ``inputs``, which the report would
    overwrite after the hosted change (#661, #662). On Windows it also rejects
    names Win32 can't create and broken directory junctions, which stat as
    simply missing and so used to pass.
    """
    if report is None:
        return
    if not report:
        raise click.UsageError("--report must not be empty")
    p = Path(report)
    if _IS_WINDOWS and (bad := _windows_bad_name_part(report)) is not None:
        raise click.ClickException(
            f"cannot write {p}: {bad!r} is not a valid Windows file name")
    try:
        st = _stat_or_none(p)
        # lstat, not is_symlink: a broken NTFS junction isn't a symlink to
        # Path.is_symlink() but still blocks the write (#743).
        if st is None and _stat_or_none(p, follow_symlinks=False) is not None:
            raise click.ClickException(  # writer opens the link itself
                f"cannot write {p}: dangling or looping symlink or junction")
        for src in inputs:
            if _same_file(p, src):
                raise click.ClickException(
                    f"--report must not overwrite an input file: {src}")
        if st is not None:
            if stat.S_ISDIR(st.st_mode):
                raise click.ClickException(f"cannot write {p}: is a directory")
            if not os.access(p, os.W_OK):
                raise click.ClickException(f"cannot write {p}: permission denied")
            return
        parent = p.parent
        # writers mkdir missing parents
        while (parent_st := _stat_or_none(parent)) is None:
            if _stat_or_none(parent, follow_symlinks=False) is not None:
                raise click.ClickException(f"cannot write {p}: {parent} is a "
                                           "dangling or looping symlink or junction")
            if parent == parent.parent:  # unmapped drive or unreachable share
                raise click.ClickException(f"cannot write {p}: {parent} does not exist")
            parent = parent.parent
        if not stat.S_ISDIR(parent_st.st_mode):
            raise click.ClickException(f"cannot write {p}: {parent} is not a directory")
        if not os.access(parent, os.W_OK | os.X_OK):
            raise click.ClickException(f"cannot write {p}: permission denied on {parent}")
    except (OSError, ValueError, RuntimeError) as exc:  # stat/resolve errors
        raise click.ClickException(f"cannot write {p}: {exc}")


def _render_qa(qa, report, fail_on):
    """Shared rendering + exit-code helper for headless QA-producing commands."""
    ctx = click.get_current_context(silent=True)
    if ctx is not None:
        ctx.meta[_QA_COUNTS_META_KEY] = dict(qa.counts_by_severity())
    for rec in sorted(qa.records,
                      key=lambda r: {"CRITICAL": 0, "ERROR": 1, "WARNING": 2,
                                     "INFO": 3}.get(r.severity, 4)):
        click.echo(f"[{rec.severity}] {rec.category}: {rec.message}"
                   + (f" -> {rec.recommended_action}"
                      if rec.recommended_action else ""))
    if report:
        _write_qa_report(qa, report)
    allow_warnings = fail_on != "warning"
    status = qa.status(allow_warnings=allow_warnings, allow_errors=False)
    click.echo(f"Status: {status}")
    if status == "FAIL":
        raise SystemExit(1)


def _read_yaml(path, allow_empty=False):
    """Read a YAML input file that must hold a mapping. Unreadable or
    malformed YAML (#635) and a non-mapping document (#647) are a clean
    ClickException, not a raw traceback. An empty document is an error
    unless ``allow_empty`` (then None)."""
    import yaml
    try:
        data = yaml_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise click.ClickException(f"cannot read {path}: {exc}")
    if data is None and allow_empty:
        return None
    if not isinstance(data, dict):
        got = "an empty document" if data is None else type(data).__name__
        raise click.ClickException(
            f"{path}: expected a YAML mapping, got {got}")
    return data


def _load_survey_yaml(path, allow_empty=False):
    """Read a survey-form YAML input. ``click.Path(exists=True)`` admits a
    directory, and malformed YAML is a usage mistake -- report both as a
    ClickException, not a raw traceback (#545). The document must be a
    mapping; an empty one is only accepted with ``allow_empty`` (returns
    None), never coerced to {} -- that would build a form with no site,
    wells or analytes and still exit 0 (#549)."""
    if not path:
        return None
    return _read_yaml(path, allow_empty=allow_empty)


@click.group(cls=RecordingGroup)
def agol():
    """AGOL / cloud tools."""


def _load_json_option(path, option_name: str):
    """Load a JSON object option. Malformed JSON / an unreadable file / a
    non-object top-level value are usage mistakes at the CLI trust boundary,
    not crashes -- wrap them as ClickException instead of letting json.loads
    raise a raw traceback or a later TypeError."""
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:  # JSONDecodeError and UnicodeDecodeError (#656)
        raise click.ClickException(f"{option_name}: could not read/parse {path}: {exc}")
    if not isinstance(data, dict):
        raise click.ClickException(
            f"{option_name}: {path} must be a JSON object (got "
            f"{type(data).__name__}).")
    return data


def _read_tracker_or_fail(path, qa=None) -> list:
    """read_tracker_csv, with a directory reported as a ClickException, not a
    raw traceback (#585). Bad CSV text is an InputError for the error seam."""
    from autogis.core.envmon.ingest_reviewer_comments import read_tracker_csv
    try:
        return read_tracker_csv(Path(path), qa=qa)
    except OSError as exc:
        raise click.ClickException(f"cannot read {path}: {exc}")
