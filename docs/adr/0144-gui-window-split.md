# ADR-0144: The GUI window is split into panels and a run controller

**Status:** Accepted

**Date:** 2026-12-15

## Context

`autogis/adapters/gui/app.py` holds the whole window in one ~1,550-line
module: the form, the workflow list, the results pane and the thread code
that drives a run. The run code is the riskiest part (ADR-0055, ADR-0057,
ADR-0063: join every worker, never act on a delivery for a run that already
ended), and it is mixed in with widget layout. Slice G4a of the architecture
slice plan pulls the results pane and the run control out; G4b does the form
and workflow panels.

## Decision

1. `gui/results_panel.py` holds `ResultsPanel`, the RESULTS & QA widget
   (status line, QA table, colored output), with `show_result`,
   `show_failure`, `show_qa` and `start_run`. The colorizer and its color
   tables move with it unchanged.
2. `gui/run_controller.py` holds `_StepWorker` and `RunController`, which
   owns the current `WorkflowRunner`, its worker thread and its job dir:
   `start`, `advance`, `join`, `finish`, `thread_running`. It joins the
   worker and drops a delivery whose run already ended before it re-emits
   `step_finished` / `step_failed`, so the window's handlers no longer carry
   that guard.
3. `MainWindow` keeps every decision about what the user sees (button
   states, step-row glyphs, PAUSED and terminal messages). It reads run
   state through read-only `_runner`, `_worker` and `_job_root` properties,
   and keeps `_status`, `_qa_table` and `_output` as names for the panel's
   widgets, so the existing GUI tests run unchanged apart from three import
   paths.
4. (G4b) `gui/form_panel.py` holds `FormPanel`, the help text and the
   field widgets for the selected command (`rebuild`, `browse`,
   `raw_values`), with the field-widget helpers it uses.
   `gui/workflow_panel.py` holds `WorkflowPanel`, which owns the step list
   being built and its name, the edit buttons and recipe load/save. The
   window passes it callables for "is a run active", the status line and
   the current `local_python`, so the panel never reaches back into the
   window. `gui/style.py` holds the stylesheet and the shared minimum
   height of the scrolling panes.
5. The window still owns Run, Add to workflow, Cancel and Resume and every
   step of a run. It keeps `_steps`, `_step_list`, `_field_widgets` and the
   other names the tests use as aliases of the panels' objects (the same
   list and dict, edited in place). Tests that called the moved methods now
   call them on `win._form` or `win._workflow`.

## Consequences

### Positive consequences

- The thread and job-dir lifecycle is in one ~110-line module.
- `app.py` drops from ~1,550 to ~580 lines; what is left is the window
  layout and the run handlers. The plan's target was ~400 lines; the rest
  is the brand header, the command picker and the run handlers, which set
  the window's own buttons and stay with it.
- G3 (live output, stop a running step) changes `run_controller.py` rather
  than the window.

### Negative consequences

- Five more modules, and the window reaches the panels' widgets by name.

## Alternatives considered

- **Move the run handlers (`_on_result`, `_on_cancel`, ...) into the
  controller too.** They mostly set window widgets, so the controller would
  need the window's buttons and step list; the split would be in name only.

## Related decisions

- [ADR-0055](0055-gui-workflow-runner-thread-boundary.md) — the runner's
  thread boundary.
- [ADR-0057](0057-gui-walking-skeleton.md) — why every worker is joined.
- [ADR-0063](0063-gui-workflow-builder.md) — the run loop and job-dir
  lifecycle.
