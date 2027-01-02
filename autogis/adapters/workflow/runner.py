"""Sequential multi-step workflow runner for the unified GUI adapter.

Drives an ordered :class:`Workflow` of :class:`~autogis.adapters.workflow.executor.Step`
objects through :func:`~autogis.adapters.workflow.executor.run_step`, one step at a
time — the generalized ``FullPipeline`` (ADR-0050 decision 4). Pure logic:
no GUI toolkit, no arcpy, same scoping as the ADR-0052 introspector and the
ADR-0053 executor.

``advance()`` is a single blocking call: it runs exactly one step (one child
process) and returns. That is a deliberate scope boundary, not an oversight.
Putting ``advance()`` on a background thread so a real GUI's event loop
doesn't freeze is the caller's job — the right mechanism (``QThread``, a
``concurrent.futures`` pool, an asyncio executor) depends on the toolkit the
caller is written against, a decision this framework-agnostic module
shouldn't make. What this module owns is everything that mechanism needs to
be correct: one call advances exactly one step, state is readable at any
time, and ``cancel()``/``resume()`` are plain thread-safe methods a UI thread
can call while a worker thread is blocked inside ``advance()``.

``cancel()`` during a running step stops its child process (ADR-0146,
decision D5): it asks the child to end, then kills it if it is still alive
``STOP_GRACE_S`` seconds later. On Windows the first request already ends
the process at once. A stopped step may leave partial output, and a stopped
arcpy step may leave a geodatabase lock; the GUI says so.
"""
from __future__ import annotations

import subprocess
import threading
from dataclasses import dataclass
from enum import Enum
from functools import cached_property
from pathlib import Path
from typing import Callable

from .executor import Decision, Step, StepResult, history_conflict, run_step

__all__ = ["RunState", "Workflow", "WorkflowRunner", "STOP_GRACE_S"]

STOP_GRACE_S = 10.0  # seconds between terminate() and kill() on cancel (D5)


class RunState(Enum):
    PENDING = "pending"      # advance() not yet called for the next step
    RUNNING = "running"      # a step's subprocess is in flight right now
    PAUSED = "paused"        # last step returned PAUSE_FOR_REVIEW; needs resume()
    DONE = "done"            # every step returned CONTINUE; nothing left to run
    HALTED = "halted"        # a step returned HALT; terminal
    CANCELLED = "cancelled"  # cancel() was called; terminal


_TERMINAL = {RunState.DONE, RunState.HALTED, RunState.CANCELLED}


@dataclass(frozen=True)
class Workflow:
    """An ordered, named sequence of steps."""

    name: str
    steps: tuple[Step, ...]


class WorkflowRunner:
    """Drive one :class:`Workflow` through ``run_step``, one step at a time.

    Every method takes an internal lock, so a UI thread can safely read
    ``.status``/``.results`` or call ``.cancel()``/``.resume()`` while a
    worker thread is blocked inside ``.advance()`` — the anticipated shape
    once a GUI wraps this runner in a background thread.
    """

    def __init__(self, workflow: Workflow, job_root: str | Path, *,
                 local_python: str | Path | None = None,
                 timeout: float | None = None,
                 history_inputs=(),
                 on_line: Callable[[str], None] | None = None):
        if not workflow.steps:
            raise ValueError("Workflow must have at least one step.")
        self.workflow = workflow
        self._job_root = Path(job_root)
        self._local_python = local_python
        self._timeout = timeout
        self._history_inputs = history_inputs
        self._on_line = on_line
        self._proc: subprocess.Popen | None = None  # in-flight child, if any
        self._lock = threading.Lock()
        self._index = 0
        self._results: list[StepResult] = []
        self._state = RunState.PENDING
        self._cancel_requested = False

    @cached_property
    def skip_history(self) -> bool:
        """Check once, on the GUI worker or before the CLI records its parent."""
        try:
            return history_conflict(self.workflow, self._job_root, self._history_inputs)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            return True  # e.g. a manifest whose contents are not yet available

    @property
    def status(self) -> RunState:
        with self._lock:
            return self._state

    @property
    def results(self) -> tuple[StepResult, ...]:
        with self._lock:
            return tuple(self._results)

    @property
    def next_step(self) -> Step | None:
        """The step ``advance()`` would run next, or the in-flight one
        during RUNNING; ``None`` once terminal."""
        with self._lock:
            if self._state in _TERMINAL or self._index >= len(self.workflow.steps):
                return None
            return self.workflow.steps[self._index]

    def cancel(self) -> None:
        """Stop the workflow. Safe from any thread, at any time.

        If no step is currently running, takes effect immediately. If a
        step's subprocess is in flight, it is stopped (see the module
        docstring) and the run ends CANCELLED once that step returns.
        """
        with self._lock:
            if self._state in _TERMINAL:
                return
            self._cancel_requested = True
            if self._state is not RunState.RUNNING:
                self._state = RunState.CANCELLED
            proc = self._proc
        if proc is not None:
            _stop(proc)

    def _track(self, proc: subprocess.Popen) -> None:
        """run_step's on_process hook: remember the child so cancel() can
        stop it, and stop it at once if a cancel landed before it started."""
        with self._lock:
            self._proc = proc
            cancelled = self._cancel_requested
        if cancelled:
            _stop(proc)

    def resume(self) -> None:
        """Clear a PAUSE_FOR_REVIEW checkpoint so the next ``advance()``
        runs the following step. Only valid from PAUSED. A pause on the
        *last* step (a trailing checkpoint, or a warning-pause on the final
        command) has nothing left to advance to, so it resumes straight to
        DONE rather than PENDING -- otherwise the next ``advance()`` would
        index past the end of ``workflow.steps``."""
        with self._lock:
            if self._state is not RunState.PAUSED:
                raise RuntimeError(
                    f"resume() requires state PAUSED, not {self._state.value}")
            self._state = (RunState.DONE
                           if self._index >= len(self.workflow.steps)
                           else RunState.PENDING)

    def advance(self) -> StepResult:
        """Run exactly one step (one child process) and return its result.

        Call this from a background thread in a real GUI — it blocks for as
        long as the step's process runs. Raises ``RuntimeError`` if the
        workflow is already terminal, paused (call ``resume()`` first), or a
        step is already in flight (single-flight: only one ``advance()`` may
        run at a time).
        """
        with self._lock:
            if self._state in _TERMINAL:
                raise RuntimeError(
                    f"Workflow is {self._state.value}; no more steps to run.")
            if self._state is RunState.PAUSED:
                raise RuntimeError("Workflow is paused; call resume() first.")
            if self._state is RunState.RUNNING:
                raise RuntimeError("A step is already in flight.")
            index = self._index
            self._state = RunState.RUNNING

        step = self.workflow.steps[index]
        job_dir = self._job_root / f"step_{index:02d}"
        try:
            result = run_step(step, job_dir, local_python=self._local_python,
                              timeout=self._timeout, on_line=self._on_line,
                              on_process=self._track, skip_history=self.skip_history)
        except BaseException:
            # run_step can raise (subprocess.TimeoutExpired -- ADR-0053
            # explicitly says this propagates to the caller; ValueError for
            # a LOCAL step missing local_python or an unknown command/param;
            # OSError for a bad local_python path). No StepResult exists to
            # record, but the runner MUST leave RUNNING or every later call
            # (advance/cancel/resume) sees a step "in flight" forever.
            with self._lock:
                self._proc = None
                self._state = (RunState.CANCELLED if self._cancel_requested
                               else RunState.HALTED)
            raise

        with self._lock:
            self._proc = None
            self._results.append(result)
            self._index += 1
            if self._cancel_requested:
                self._state = RunState.CANCELLED
            elif result.decision is Decision.HALT:
                self._state = RunState.HALTED
            elif result.decision is Decision.PAUSE_FOR_REVIEW:
                self._state = RunState.PAUSED
            elif self._index >= len(self.workflow.steps):
                self._state = RunState.DONE
            else:
                self._state = RunState.PENDING
        return result


def _stop(proc: subprocess.Popen) -> None:
    """Ask ``proc`` to end now; kill it if it is still alive after
    ``STOP_GRACE_S``. Safe on a process that has already exited."""
    if proc.poll() is not None:
        return
    proc.terminate()
    timer = threading.Timer(
        STOP_GRACE_S, lambda: proc.poll() is None and proc.kill())
    timer.daemon = True
    timer.start()
