"""Run control for the GUI window (G4a): one run's ``WorkflowRunner``, the
``QThread`` worker that advances it, and the shared job dir.

``WorkflowRunner.advance()`` blocks for the length of one child process.
``_StepWorker`` runs it off the UI thread and reports back via Qt signals --
signals are the one thread-safe way to touch widgets from another thread in
Qt, which is why ``runner.py`` (ADR-0055) exposes a lock-guarded
``advance()``/``.status`` surface. ``RunController`` lives on the UI thread
and re-emits a step's outcome only once the worker is joined and the run is
still live, so the window never sees a delivery for a run that a cancel or
close already finished.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from ..workflow.executor import Step, StepResult
from ..workflow.runner import Workflow, WorkflowRunner


class _StepWorker(QThread):
    """Runs one WorkflowRunner.advance() off the UI thread."""

    finished_result = Signal(object)  # StepResult
    failed = Signal(str)

    def __init__(self, runner: WorkflowRunner, parent=None):
        super().__init__(parent)
        self._runner = runner

    def run(self) -> None:
        try:
            result = self._runner.advance()
        except Exception as exc:  # noqa: BLE001 -- report, don't crash the thread
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.finished_result.emit(result)


class RunController(QObject):
    """Owns the current run. ``runner``/``worker``/``job_root`` are UI-thread
    fields: ``None`` when idle, and ``worker`` is ``None`` between steps
    (including while PAUSED)."""

    step_finished = Signal(object)  # StepResult, after the worker is joined
    step_failed = Signal(str)
    # One line of the running step's output (G3). Emitted from the step's
    # reader threads; Qt queues it to the UI thread.
    line = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.runner: WorkflowRunner | None = None
        self.worker: _StepWorker | None = None
        self.job_root: Path | None = None

    def start(self, steps: tuple[Step, ...], name: str,
              local_python) -> None:
        """Make the runner and its job dir; the caller then calls advance()."""
        self.job_root = Path(tempfile.mkdtemp(prefix="autogis-gui-"))
        self.runner = WorkflowRunner(Workflow(name, steps), self.job_root,
                                     local_python=local_python,
                                     on_line=self.line.emit)

    def advance(self) -> None:
        """Run the runner's next step off the UI thread on a fresh worker."""
        self.worker = _StepWorker(self.runner)
        self.worker.finished_result.connect(self._on_result)
        self.worker.failed.connect(self._on_failure)
        self.worker.start()

    def thread_running(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def join(self) -> None:
        # Thread-join ONLY (job-dir cleanup is in finish()). A multi-step
        # workflow shares one job dir across its steps, so cleanup must wait
        # until the whole run ends, not fire after each step.
        #
        # finished_result/failed are emitted from inside run(), an instant
        # before the underlying OS thread actually terminates -- so by the
        # time this queued-connection handler runs on the main thread, the
        # thread is *usually* done but not provably so yet. wait() blocks
        # until it truly is (near-instant in practice). Skipping this is
        # undefined behavior: a QThread destroyed while its OS thread hasn't
        # fully settled can crash the process (0xC0000005; connecting Qt's own
        # `finished` signal to .wait() instead was NOT enough -- that queued
        # delivery isn't guaranteed to land before a caller drops the ref).
        if self.worker is not None:
            self.worker.wait()
            self.worker = None

    def finish(self) -> None:
        """Drop the runner and remove the shared job dir. Safe when idle."""
        self.runner = None
        if self.job_root is not None:
            shutil.rmtree(self.job_root, ignore_errors=True)
            self.job_root = None

    def _on_result(self, result: StepResult) -> None:
        self.join()
        if self.runner is not None:  # else a cancel/close finished the run
            self.step_finished.emit(result)  # while this delivery queued

    def _on_failure(self, message: str) -> None:
        self.join()
        if self.runner is not None:
            self.step_failed.emit(message)
