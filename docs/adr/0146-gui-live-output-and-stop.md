# ADR-0146: The GUI streams a step's output and Cancel stops a running step

**Status:** Accepted

**Date:** 2026-12-16

## Context

`run_step` used `subprocess.run`, so a step's output appeared only when the
step ended, and `WorkflowRunner.cancel()` could not end a step in flight
(ADR-0055 recorded this as a known limit). A long or hung step, most often an
arcpy one, left the window saying "Running..." with no way out but killing
the app. Slice G3 of the architecture slice plan fixes both. Greg chose the
stop policy on 2026-12-16 (decision D5): Stop ends the step, forces it closed
after 10 seconds, and the GUI says the output may be partial.

## Decision

1. `run_step` starts the child with `Popen`. Two reader threads pass each
   stdout and stderr line to an optional `on_line` callback as it arrives,
   and collect the full text for `decide()` as before. The child gets
   `PYTHONUNBUFFERED=1` so its lines are not held in a pipe buffer. A
   `timeout` still kills the child and raises `TimeoutExpired`.
2. `run_step` hands the live `Popen` to an optional `on_process` callback.
   `WorkflowRunner` keeps it, and `cancel()` during a running step calls
   `terminate()`, then `kill()` if the child is still alive after
   `STOP_GRACE_S` (10 s). A cancel that lands before the child exists is
   applied as soon as it does. The run ends CANCELLED, as before.
3. On Windows `terminate()` already ends the process at once, so the grace
   period only matters on POSIX.
4. The window shows lines live, says "Stopping the running step..." while it
   waits, and after a stopped step says the output may be partial and to
   check an ArcGIS step's geodatabase for a leftover lock.
5. Closing the window mid-step asks first. On yes it stops the step and
   closes once the worker thread has finished; it never closes with the
   worker still running (the crash that RunController.join guards against).

## Consequences

### Positive consequences

- A long step shows progress, and a stuck one can be ended from the window.

### Negative consequences

- A stopped arcpy step can leave partial output or a stale geodatabase lock.
  Issue #698 is the live check on a PC with ArcGIS Pro.
- Only the step's own process is stopped. A process that step started itself
  is not tracked; arcpy steps run in the step's own Python, so this does not
  arise today.

## Alternatives considered

- **Ask before stopping.** Cancel is already an explicit button, and a second
  prompt slows the common case. Closing the window still asks, because there
  the stop is a side effect.
- **Merge stderr into stdout.** Simpler, but `decide()` reads stderr on its
  own to explain a halt.

## Related decisions

- [ADR-0053](0053-gui-executor-qa-signal.md) — the step executor.
- [ADR-0055](0055-gui-workflow-runner-thread-boundary.md) — the runner whose cancel limit this lifts.
- [ADR-0144](0144-gui-window-split.md) — the run controller and results panel.
