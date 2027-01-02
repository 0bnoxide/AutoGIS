"""Per-step QA-signal executor for the unified GUI adapter.

Given one workflow step — a leaf ``autogis`` CLI command plus user-supplied
values, or a bare review checkpoint — launch it as a child CLI process and
decide from its exit code plus an executor-injected ``qa.csv`` whether the
run HALTs, CONTINUEs, or PAUSEs for human review (ADR-0053). Pure logic +
``subprocess``: no GUI toolkit, no arcpy — same scoping as the ADR-0052
introspector. This module deliberately writes NO run-history records: the
child process goes through the CLI seam, which is the recording hook
(ADR-0050 decision 6).

Why the exit code alone can't gate:

- ``0`` = QA PASS *or* warnings-under-threshold (``_render_qa`` only raises
  on FAIL, via ``qa.status(allow_warnings=(fail_on != "warning"))``).
- ``1`` = QA FAIL, *or* a guard refusal (``ClickException``), *or* a
  business-logic failure, *or* an unhandled crash. Since the CLI error seam
  (ADR-0141) turns bad input into a one-line error, only a real crash still
  prints a traceback -- that is the one way to tell them apart.
- ``2`` = Click ``UsageError``: bad arguments, a pre-flight/config problem.

So the executor injects ``--report <job_dir>/qa.csv`` on every command that
declares the shared ``--report`` option and reads the CSV back: exit != 0
with blocking-capable rows is a QA-FAIL halt (the rows are the reason);
exit != 0 without them is a usage/crash/refusal halt (stderr is the reason);
exit 0 with WARNING+ rows can pause for review when the step asks for it.

The QA **JSON summary's ``"status"`` field is banned as a gating signal**:
``QACollector.write_json_summary`` computes it via ``self.status()`` with
*default* thresholds (``allow_warnings=True``), while the process exit code
comes from ``_render_qa``'s ``status(allow_warnings=(fail_on !=
"warning"))`` — under ``--fail-on warning`` the JSON says ``PASS`` while the
process exits 1. It also carries only counts, no per-record detail. stdout
is likewise never parsed (fragile, human-facing); the CSV report is the one
per-record detail source.
"""
from __future__ import annotations

import csv
import dataclasses
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Mapping, Sequence

import click

from autogis.runtime.capabilities import TOOLS, requires_arcpy

__all__ = [
    "Decision", "Step", "StepResult",
    "needs_arcpy_env", "build_argv", "decide", "run_step",
]

_SEV_ORDER = {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3}
_BLOCKING = ("WARNING", "ERROR", "CRITICAL")
_MAX_REASON_ROWS = 5


class Decision(Enum):
    CONTINUE = "continue"
    PAUSE_FOR_REVIEW = "pause_for_review"
    HALT = "halt"


@dataclass(frozen=True)
class Step:
    """One workflow step.

    ``command=None`` declares a bare review checkpoint: no child process,
    always PAUSE_FOR_REVIEW — the FullPipeline precedent (``toolbox.pyt``
    deliberately stops before export, telling the user to review layouts and
    run Tool 6 themselves).
    """

    command: tuple[str, ...] | None = None  # e.g. ("envmon", "reconcile-locations")
    values: Mapping[str, object] = field(default_factory=dict)  # param name -> value
    fail_on: str | None = None      # "error"|"warning"; passed through if the command has --fail-on
    pause_on_warning: bool = False  # exit-0 WARNING+ rows -> PAUSE_FOR_REVIEW
    message: str = ""               # checkpoint text / step annotation


@dataclass(frozen=True)
class StepResult:
    decision: Decision
    reason: str
    exit_code: int | None = None    # None for checkpoint steps
    qa_rows: tuple[dict, ...] = ()  # parsed qa.csv rows; () when no report
    stdout: str = ""
    stderr: str = ""
    report_out: str = ""    # where the qa.csv was copied for the user (#205)
    report_error: str = ""  # copy-out failure message; kept distinct from success


def _resolve_command(path: Sequence[str]) -> click.Command:
    from autogis.adapters.cli import autogis as node  # lazy: keeps import cheap
    for i, name in enumerate(path):
        if not isinstance(node, click.Group) or name not in node.commands:
            raise ValueError(
                f"Unknown CLI command path: {' '.join(path[:i + 1])!r}")
        node = node.commands[name]
    return node


def _step_value(param, value):
    """Match build_argv and the child's paste-quote cleanup for file checks."""
    from autogis.adapters.cli._shared import _strip_paste_quotes

    if value is None:
        if isinstance(param.type, click.Path) and isinstance(param.default, (str, Path)):
            return param.default
        return None
    if getattr(param, "is_flag", False):
        return value
    if isinstance(value, (list, tuple)):
        if param.multiple or param.nargs != 1:
            return [_strip_paste_quotes(str(x)) for x in value]
        if isinstance(param, click.Argument):
            if len(value) != 1:
                raise ValueError(f"{param.name} needs exactly one argument")
            value = value[0]
    return _strip_paste_quotes(str(value))


def _step_values(step, leaf):
    return {p.name: _step_value(p, step.values.get(p.name)) for p in leaf.params}


def history_conflict(workflow, root, parent_paths):
    """Check every automatic ledger before the first step can change a file."""
    from autogis.adapters.cli._shared import (
        _directory_selects, _expanded_paths, _history_file, _path_options, _same_file)

    history = _history_file()
    if history is None:
        return True
    ledgers = {history}
    paths = list(parent_paths)
    outputs = []
    scans = []
    for index, step in enumerate(workflow.steps):
        if step.command is None:
            continue
        leaf = _resolve_command(step.command)
        if leaf.name == "run-recipe":
            return True  # nested paths cannot be preflighted
        values = _step_values(step, leaf)
        if leaf.name == "qualify":
            ledgers.add(Path(values["out_dir"]) / "run_history.csv")
        if leaf.name == "batch-import-workbooks" and values["manifest"]:
            if any(_same_file(values["manifest"], path) for path in outputs):
                return True  # earlier output can replace the manifest's current rows
        scans.append((leaf, values))
        outputs.append(root / f"step_{index:02d}" / "qa.csv")
        for what, path in _path_options(leaf, values, for_history=True):
            if what == "an input file":
                paths.append(path)
            else:
                outputs.append(path)
        outputs.extend(_expanded_paths(leaf, values))
    paths.extend(outputs)
    return any(_same_file(dest, path) for dest in ledgers for path in paths) or any(
        _directory_selects(dest, leaf, values)
        for dest in ledgers for leaf, values in scans)


def needs_arcpy_env(path: Sequence[str]) -> bool:
    """True when the tool is LOCAL (arcpy) per the capability registry.

    Leaf-first lookup so sub-subcommands resolve through their group entry
    (e.g. ``envmon manage-callout-overrides lock`` -> "manage-callout-overrides").
    Unknown names default to the headless env — the CLI's own runtime guard
    is the backstop and refuses cleanly (exit 1, no qa.csv -> HALT).
    """
    for name in reversed(tuple(path)):
        if name in TOOLS:
            return requires_arcpy(name)
    return False


def _opt_string(strings: Sequence[str]) -> str:
    longs = [s for s in strings if s.startswith("--")]
    return longs[0] if longs else strings[0]


def build_argv(path: Sequence[str], values: Mapping[str, object], *,
               python: str | Path | None = None,
               report_path: str | Path | None = None,
               fail_on: str | None = None) -> list[str]:
    """Assemble the child-process argv for one leaf CLI command.

    Invokes ``<python> -m autogis.adapters.cli`` — the same click group the
    ``autogis`` console script targets (pyproject ``[project.scripts]``) —
    so the interpreter, and therefore the environment (headless vs an
    arcgispro-py3 clone), is an explicit choice rather than a PATH lookup.

    ``values`` keys are click param names (``FormField.name``); the actual
    option strings come from the command's own ``param.opts``, never
    reconstructed from the name (``--config`` is named ``config_path``).
    ``report_path``/``fail_on`` are injected only when the command declares
    the shared ``--report``/``--fail-on`` options. ``report_path`` overrides
    any caller-supplied ``report`` value: the executor owns the QA channel
    during a workflow run (copy qa.csv out of the job dir if it is wanted
    elsewhere); a step-config ``fail_on`` never overrides an explicit value.
    """
    cmd = _resolve_command(path)
    params = {p.name: p for p in cmd.params}
    unknown = set(values) - set(params)
    if unknown:
        raise ValueError(
            f"{' '.join(path)}: unknown parameter(s) {sorted(unknown)}")

    vals = dict(values)
    if report_path is not None and "report" in params:
        vals["report"] = str(report_path)
    if fail_on is not None and "fail_on" in params and "fail_on" not in values:
        vals["fail_on"] = fail_on

    positional: list[str] = []
    options: list[str] = []
    for p in cmd.params:
        if p.name not in vals or vals[p.name] is None:
            continue
        v = vals[p.name]
        if isinstance(p, click.Argument):
            if isinstance(v, (list, tuple)):
                positional.extend(str(x) for x in v)
            else:
                positional.append(str(v))
        elif getattr(p, "is_flag", False):
            # Truthiness would read a recipe's ``landxml: "false"`` string as
            # True and emit --landxml (#400). A flag never reaches the child's
            # Click parser, so the usual "child refuses -> clean HALT" backstop
            # cannot catch it -- the run would succeed with the opposite of the
            # author's intent. Reject here instead: this is the one gate both
            # ``run-recipe`` and the GUI load path route through.
            if not isinstance(v, bool):
                raise ValueError(
                    f"{' '.join(path)}: {p.name} must be true or false, "
                    f"got {v!r}")
            if v:
                options.append(_opt_string(p.opts))
            elif p.secondary_opts:  # --flag/--no-flag pair
                options.append(_opt_string(p.secondary_opts))
        elif getattr(p, "multiple", False):
            for item in (v if isinstance(v, (list, tuple)) else (v,)):
                options += [_opt_string(p.opts), str(item)]
        elif getattr(p, "nargs", 1) > 1:
            # nargs>1 (e.g. --bbox W S E N, #351): one flag then N separate
            # value tokens -- Click's own nargs parser expects that shape,
            # not a single repr'd tuple. A hand-authored recipe's
            # ``bbox: "-105 39 -104 40"`` string is whitespace-split exactly
            # like ``forms._normalize`` does for GUI-typed text (#406), so
            # both consumers accept the same recipe; count/type enforcement
            # stays with the child's own Click parser.
            parts = v if isinstance(v, (list, tuple)) else str(v).split()
            options += [_opt_string(p.opts), *(str(x) for x in parts)]
        else:
            options += [_opt_string(p.opts), str(v)]

    exe = str(python) if python is not None else sys.executable
    return [exe, "-m", "autogis.adapters.cli", *path, *positional, *options]


def _read_qa_rows(qa_csv: str | Path | None) -> tuple[dict, ...]:
    if qa_csv is None or not Path(qa_csv).exists():
        return ()
    with Path(qa_csv).open(newline="", encoding="utf-8-sig") as fh:
        return tuple(csv.DictReader(fh))


def _export_report(qa_csv: str | Path, dest: object) -> tuple[str, str]:
    """Copy the executor-owned ``qa.csv`` out to a user-requested ``--report``
    path. Returns ``(destination, "")`` on success, ``("", error)`` on failure,
    and ``("", "")`` when no export was asked for or there is nothing to copy.

    ``build_argv`` redirects the child's ``--report`` to the job-dir qa.csv for
    gating, discarding the user's value (#205); this restores the user's intent
    by copying that qa.csv to the path they typed. Parents are created to match
    ``QACollector.write_csv`` (so the GUI path behaves like the CLI's own
    ``--report``). A failed copy never changes the QA verdict -- it is surfaced,
    not raised.
    """
    if not dest:
        return "", ""
    src, dest = Path(qa_csv), Path(str(dest))
    if dest == src or not src.exists():
        return "", ""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    except OSError as exc:
        return "", f"could not write report to {dest}: {exc}"
    return str(dest), ""


def _row_lines(rows: Sequence[dict]) -> list[str]:
    ordered = sorted(rows, key=lambda r: _SEV_ORDER.get(r.get("severity", ""), 9))
    lines = [f"[{r.get('severity', '?')}] {r.get('category', '')}: "
             f"{r.get('message', '')}" for r in ordered[:_MAX_REASON_ROWS]]
    if len(ordered) > _MAX_REASON_ROWS:
        lines.append(f"... and {len(ordered) - _MAX_REASON_ROWS} more")
    return lines


def _stderr_tail(stderr: str, n: int = 3) -> str:
    lines = [ln for ln in stderr.strip().splitlines() if ln.strip()]
    return " | ".join(lines[-n:]) if lines else "(no stderr)"


def decide(exit_code: int, qa_csv: str | Path | None = None, *,
           pause_on_warning: bool = False,
           stdout: str = "", stderr: str = "") -> StepResult:
    """Map (exit code, qa.csv-if-present) to HALT / PAUSE_FOR_REVIEW / CONTINUE.

    The QA-FAIL branch requires *blocking-capable* rows (WARNING+), not just
    a non-empty file: ``_render_qa`` writes the report immediately before
    computing status, and only WARNING+ rows can flip it to FAIL, so an
    exit != 0 with INFO-only rows is some other failure — stderr is the
    truthful reason there.
    """
    rows = _read_qa_rows(qa_csv)
    flagged = [r for r in rows if r.get("severity", "") in _BLOCKING]
    common = dict(exit_code=exit_code, qa_rows=rows,
                  stdout=stdout, stderr=stderr)
    if exit_code != 0:
        if flagged:
            reason = "QA FAIL: " + "; ".join(_row_lines(flagged))
        elif exit_code == 2:
            reason = f"Bad arguments (usage error): {_stderr_tail(stderr)}"
        else:
            # Bad input exits 1 with a one-line error (ADR-0141); calling that a
            # crash sent users hunting for a bug. A traceback, or any other
            # code (a native crash such as -11 or 0xC0000005 prints none),
            # keeps the old wording.
            if exit_code == 1:
                what = ("Crashed" if "Traceback (most recent call last)" in stderr
                        else "Stopped with an error")
            else:
                what = "Crashed or refused"
            reason = f"{what} (exit {exit_code}): {_stderr_tail(stderr)}"
        return StepResult(Decision.HALT, reason, **common)
    if flagged and pause_on_warning:
        return StepResult(
            Decision.PAUSE_FOR_REVIEW,
            "QA warnings need review: " + "; ".join(_row_lines(flagged)),
            **common)
    if flagged:
        reason = f"exit 0; {len(flagged)} QA warning(s) noted (pause_on_warning off)"
    elif qa_csv is not None and Path(qa_csv).exists():
        reason = "exit 0, QA clean"
    else:
        reason = "exit 0 (no QA report)"
    return StepResult(Decision.CONTINUE, reason, **common)


def _run_child(argv: Sequence[str], env: Mapping[str, str],
               timeout: float | None,
               on_line: Callable[[str], None] | None,
               on_process: Callable[[subprocess.Popen], None] | None,
               ) -> tuple[int, str, str]:
    """Run ``argv`` and return ``(returncode, stdout, stderr)``, passing each
    output line to ``on_line`` as it arrives (G3) and the live ``Popen`` to
    ``on_process`` so a caller can stop it. Stdout and stderr each get a
    reader thread so neither pipe can fill and stall the child. On a timeout
    (or any other exception, e.g. Ctrl-C) the child is killed and the
    exception re-raised, as ``subprocess.run`` did before."""
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, encoding="utf-8",
                            errors="replace", env=dict(env))
    chunks: dict[str, list[str]] = {"out": [], "err": []}

    def pump(stream, key: str) -> None:
        for line in stream:
            chunks[key].append(line)
            if on_line is not None:
                on_line(line.rstrip("\r\n"))

    readers = [threading.Thread(target=pump, args=(proc.stdout, "out"),
                                daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, "err"),
                                daemon=True)]
    # Everything after Popen is inside the try, so a timeout or Ctrl-C at any
    # point (even during on_process or reader startup) kills the child.
    try:
        if on_process is not None:
            on_process(proc)
        for t in readers:
            t.start()
        proc.wait(timeout=timeout)
    except BaseException:  # a timeout or Ctrl-C must not leave the child running
        proc.kill()
        proc.wait()
        raise
    finally:
        # A grandchild that inherited the pipes could hold them open after
        # the child dies; don't let that hang the step forever.
        for t, stream in zip(readers, (proc.stdout, proc.stderr)):
            if t.is_alive():
                t.join(timeout=5)
            if not t.is_alive():  # closing under a still-blocked reader could hang
                stream.close()
    return proc.returncode, "".join(chunks["out"]), "".join(chunks["err"])


def run_step(step: Step, job_dir: str | Path, *,
             local_python: str | Path | None = None,
             timeout: float | None = None,
             skip_history: bool = False,
             on_line: Callable[[str], None] | None = None,
             on_process: Callable[[subprocess.Popen], None] | None = None,
             ) -> StepResult:
    """Run one workflow step and decide its outcome.

    ``command=None`` -> checkpoint: no child process, PAUSE_FOR_REVIEW.
    LOCAL (arcpy) tools require ``local_python`` — the ``python.exe`` of an
    arcgispro-py3 clone, always caller-supplied, never hardcoded here.
    ``timeout`` (seconds): the child is killed and ``TimeoutExpired``
    propagates — hung-child policy belongs to the caller. ``on_line`` gets
    each stdout/stderr line live; ``on_process`` gets the child's ``Popen``
    so a caller can stop it (G3, ADR-0146).
    """
    if step.command is None:
        return StepResult(
            Decision.PAUSE_FOR_REVIEW,
            step.message or "Checkpoint: review before continuing.")
    command = tuple(step.command)
    python: str | Path | None = None
    if needs_arcpy_env(command):
        if local_python is None:
            raise ValueError(
                f"{' '.join(command)} is a LOCAL (arcpy) tool: pass "
                "local_python (python.exe of an arcgispro-py3 clone).")
        python = local_python
    # The child writes to the job-dir qa.csv, so it can't see the user's own
    # --report; check it here, before the copy-out could replace an input (#747).
    # Strip paste quotes as the child's parse_args will, or '"a.csv"' slips past.
    from autogis.adapters.cli._shared import _report_collision
    leaf = _resolve_command(command)
    values = _step_values(step, leaf)
    if (error := _report_collision(leaf, values, expand=True)):
        return StepResult(Decision.HALT, error)
    job_dir = Path(job_dir)
    qa_csv = job_dir / "qa.csv"
    if os.path.lexists(qa_csv):  # include dangling links before unlinking
        error = _report_collision(leaf, dict(values, report=qa_csv), expand=True)
        if error:
            return StepResult(Decision.HALT, error)
    job_dir.mkdir(parents=True, exist_ok=True)
    # A reused job_dir (retry-in-place) can leave a prior step's qa.csv on
    # disk. If the child dies before writing a fresh report (or never
    # declares --report at all), decide() would otherwise read the stale
    # file and misattribute the verdict to the wrong run.
    qa_csv.unlink(missing_ok=True)
    argv = build_argv(command, step.values, python=python,
                      report_path=qa_csv, fail_on=step.fail_on)
    # PYTHONIOENCODING: without it a Windows child encodes stdout as cp1252
    # and any non-ASCII character in a report (e.g. the '->' arrow in
    # upgrade-schema's) raises UnicodeEncodeError -> spurious HALT.
    # PYTHONUNBUFFERED: a piped child block-buffers stdout, so without it no
    # line would reach on_line until the step ended.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    if skip_history:
        env["AUTOGIS_RUN_HISTORY"] = "off"
    returncode, stdout, stderr = _run_child(argv, env, timeout, on_line, on_process)
    result = decide(returncode, qa_csv,
                    pause_on_warning=step.pause_on_warning,
                    stdout=stdout, stderr=stderr)
    # Honor a user-supplied --report: copy the gating qa.csv out to their path
    # before the caller removes the job dir (#205). Export failure is surfaced,
    # not raised -- it must not change the QA verdict just decided.
    report_out, report_error = _export_report(qa_csv, step.values.get("report"))
    if report_out or report_error:
        result = dataclasses.replace(
            result, report_out=report_out, report_error=report_error)
    return result
