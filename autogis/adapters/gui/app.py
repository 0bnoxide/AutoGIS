"""PySide6 window for the unified GUI adapter (ADR-0057, ADR-0062, ADR-0063).

Pick a command from ``introspect_cli()``, fill its form, and either run it
(single **Run**) or add it to a multi-step **workflow** the ``WorkflowRunner``
drives end to end -- per-step QA, pause-on-warning, HALT, and Cancel (the
workflow builder, ADR-0063). Workflows can be saved to and reopened from the
Phase-5 recipe format. A single Run is just a 1-step workflow through the same
advance-until-terminal loop. Headless commands run under
``sys.executable``; LOCAL (arcpy) tools run under a user-set ``local_python``
(a cloned arcgispro-py3 ``python.exe``, persisted via ``settings.py`` --
ADR-0062), with the single-Run button gated until one is set, and class-1
redirect-only LOCAL tools (``reachability.UNREACHABLE``) shown greyed. A
workflow may include LOCAL steps too; the runner is handed the same
``local_python``. Exercises the full toolkit-free chain (``introspect`` ->
``forms`` -> ``runner`` -> ``executor``) through a real Qt event loop.

Threading and run state live in ``run_controller.py``; the RESULTS & QA
panel in ``results_panel.py`` (G4a); the command form in ``form_panel.py``,
the WORKFLOW panel in ``workflow_panel.py`` and the stylesheet in
``style.py`` (G4b).
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QCompleter, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPushButton, QSizePolicy, QSplitter, QVBoxLayout,
    QWidget,
)

from . import settings
from .config_builder_dialog import ConfigBuilderDialog
from ..workflow.executor import Step, StepResult, needs_arcpy_env
from ..workflow.forms import FormValidationError, build_step
from .form_panel import FormPanel, _pick_path, _window_forms
from .gw_model_approval_dialog import GWModelApprovalDialog
from .picker import command_groups
from ..workflow.introspect import CommandForm
from .results_panel import ResultsPanel
from .run_controller import RunController
from ..workflow.runner import RunState
from .style import APP_STYLE
from .workflow_panel import _LOCAL_PYTHON_REQUIRED, WorkflowPanel

__all__ = ["MainWindow", "main"]

class MainWindow(QMainWindow):
    def __init__(self, settings_store=None):
        super().__init__()
        self.setWindowTitle("AutoGIS - Geospatial Automation for ArcGIS")
        self.setStyleSheet(APP_STYLE)
        self._settings = settings_store  # None -> real per-user QSettings
        self._local_python = settings.get_local_python(settings_store)
        # Only offer commands that can actually run here: class-1 redirect-only
        # LOCAL tools (stamped unreachable_reason) always HALT with "use the
        # .pyt toolbox", so they are hidden from the picker rather than shown
        # disabled. Headless + class-2 (arcpy-executable, runnable once a
        # local_python is set) tools stay listed.
        self._forms = {
            f.label: f for f in _window_forms()
            if not f.unreachable_reason
            and f.label != "envmon approve-gw-model"
        }
        self._run = RunController(self)
        self._run.step_finished.connect(self._on_result)
        self._run.step_failed.connect(self._on_failure)
        self._run.line.connect(self._on_line)
        self._run_is_workflow = False  # True during Run workflow; marks list rows
        self._close_when_idle = False  # set when the user chose "stop and close"

        central = QWidget()
        central.setObjectName("appRoot")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(5)

        brand = QWidget()
        brand.setObjectName("brandHeader")
        brand.setMaximumHeight(82)
        brand_row = QHBoxLayout(brand)
        brand_row.setContentsMargins(14, 7, 14, 7)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        brand_title = QLabel("AutoGIS")
        brand_title.setObjectName("brandTitle")
        brand_subtitle = QLabel("GEOSPATIAL AUTOMATION FOR ARCGIS")
        brand_subtitle.setObjectName("brandSubtitle")
        brand_text.addWidget(brand_title)
        brand_text.addWidget(brand_subtitle)
        brand_row.addLayout(brand_text)
        brand_row.addSpacing(18)

        # local_python: the arcgispro-py3 python.exe LOCAL (arcpy) tools run
        # under. Persisted (settings.py) so it survives launches; editing or
        # browsing re-gates the Run button for the current command.
        runtime_layout = QVBoxLayout()
        runtime_layout.setSpacing(4)
        lp_row = QHBoxLayout()
        lp_row.addWidget(QLabel("LOCAL PYTHON"))
        self._local_python_edit = QLineEdit(self._local_python or "")
        self._local_python_edit.setPlaceholderText(
            "arcgispro-py3 python.exe -- needed to run LOCAL (arcpy) tools")
        self._local_python_edit.editingFinished.connect(
            self._on_local_python_changed)
        lp_row.addWidget(self._local_python_edit)
        lp_browse = QPushButton("Browse…")
        lp_browse.clicked.connect(self._browse_local_python)
        lp_row.addWidget(lp_browse)
        runtime_layout.addLayout(lp_row)

        action_row = QHBoxLayout()
        create_site_btn = QPushButton("New Site YAMLs…")
        create_site_btn.setObjectName("create-envmon-site")
        create_site_btn.setToolTip(
            "Open the envmon init-site form to generate site, event, parser, "
            "and figure-spec YAMLs from the versioned templates.")
        create_site_btn.clicked.connect(self._on_create_envmon_site)
        action_row.addWidget(create_site_btn)
        # Site Config Builder (ADR-0065): author a HARVEST config.yaml via a
        # guided form instead of hand-writing YAML / inspecting item.layers.
        self._config_dialog: ConfigBuilderDialog | None = None
        build_config_btn = QPushButton("Harvest Config…")
        build_config_btn.setObjectName("build-harvest-config")
        build_config_btn.clicked.connect(self._on_build_config)
        action_row.addWidget(build_config_btn)
        self._approval_dialog: GWModelApprovalDialog | None = None
        approve_model_btn = QPushButton("Approve GW…")
        approve_model_btn.setObjectName("approve-gw-model")
        approve_model_btn.clicked.connect(self._on_approve_gw_model)
        action_row.addWidget(approve_model_btn)
        action_row.addStretch()
        for button in (create_site_btn, build_config_btn, approve_model_btn):
            button.setProperty("role", "quick-action")
        runtime_layout.addLayout(action_row)
        brand_row.addLayout(runtime_layout, 1)
        outer.addWidget(brand)

        command_title = QLabel("COMMAND")
        command_title.setObjectName("sectionTitle")
        outer.addWidget(command_title)
        self._command_box = QComboBox()
        # G5 (D6): commands under domain headings from the tool table, with
        # the tool's name and description as the tooltip. A heading row has
        # no item flags, so it can't be picked or reached with the arrow
        # keys; item text stays the command label, so currentText() and
        # setCurrentText(label) work as before.
        model = QStandardItemModel(self._command_box)
        first_command = None
        for title, items in command_groups(self._forms):
            heading = QStandardItem(title)
            heading.setFlags(Qt.NoItemFlags)
            font = heading.font()
            font.setBold(True)
            heading.setFont(font)
            model.appendRow(heading)
            for label, tip in items:
                item = QStandardItem(label)
                item.setToolTip(tip)
                model.appendRow(item)
                if first_command is None:
                    first_command = model.rowCount() - 1
        self._command_box.setModel(model)
        if first_command is not None:
            self._command_box.setCurrentIndex(first_command)
        # Editable + a substring-matching completer so typing "sync" finds
        # "agol sync-to-gdb" without knowing which group it's under or
        # scrolling ~130 entries -- NoInsert keeps a typed non-match from
        # becoming a bogus new item. The completer lists command labels
        # only, never the domain headings.
        self._command_box.setEditable(True)
        self._command_box.setInsertPolicy(QComboBox.NoInsert)
        completer = QCompleter(sorted(self._forms), self._command_box)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        self._command_box.setCompleter(completer)
        self._command_box.currentTextChanged.connect(self._rebuild_form)
        outer.addWidget(QLabel("Command:"))
        outer.addWidget(self._command_box)

        # G7: the form, the workflow panel and the results share one vertical
        # splitter, form first. The form gets the room; the workflow panel
        # collapses to one row while it has no steps, and the user can drag
        # the form/results boundary.
        form_area = FormPanel()
        self._form = form_area
        form_area_layout = form_area.layout()
        self._help_label = form_area.help_label
        self._form_layout = form_area.form_layout
        self._form_scroll = form_area.form_scroll
        self._field_widgets = form_area.field_widgets
        self._field_browse_buttons = form_area.field_browse_buttons

        # Run, its block reason (e.g. the LOCAL-python hint) and Cancel/Resume
        # sit together, so the reason Run is greyed is next to it rather than
        # in the results pane. Cancel/Resume apply to a single Run too (#205).
        row = QHBoxLayout()
        self._run_button = QPushButton("Run")
        self._run_button.setObjectName("primaryButton")
        self._run_button.clicked.connect(self._on_run)
        row.addWidget(self._run_button)
        self._run_hint = QLabel("")
        self._run_hint.setObjectName("runHint")
        # One line that never sets the window's minimum size (#357): a wrapped
        # label would add lines of height at the minimum width. The full text
        # is also the tooltip, in case a narrow window clips it.
        self._run_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self._run_hint, 1)
        self._cancel_button = QPushButton("Cancel")
        self._cancel_button.setObjectName("dangerButton")
        self._cancel_button.clicked.connect(self._on_cancel)
        self._resume_button = QPushButton("Resume")
        self._resume_button.setObjectName("primaryButton")
        self._resume_button.clicked.connect(self._on_resume)
        # Nothing to cancel or resume until a run starts (_start_run).
        self._cancel_button.setEnabled(False)
        self._resume_button.setEnabled(False)
        row.addWidget(self._cancel_button)
        row.addWidget(self._resume_button)
        form_area_layout.addLayout(row)

        # --- workflow builder (v1, ADR-0063) -----------------------------
        # The same command + form above configures each step; Add appends it
        # to an in-memory workflow the WorkflowRunner drives as one sequence.
        add_row = QHBoxLayout()
        self._add_button = QPushButton("+ Add to workflow")
        self._add_button.clicked.connect(self._on_add_step)
        self._pause_on_warning = QCheckBox("pause on warning")
        add_row.addWidget(self._add_button)
        add_row.addWidget(self._pause_on_warning)
        add_row.addStretch()
        form_area_layout.addLayout(add_row)

        results_container = ResultsPanel()
        self._results = results_container
        self._status = results_container.status
        self._qa_table = results_container.qa_table
        self._output = results_container.output

        steps_container = WorkflowPanel(
            is_busy=lambda: self._runner is not None,
            set_status=self._status.setText,
            local_python=lambda: self._local_python,
            on_run=self._on_run_workflow)
        self._workflow = steps_container
        self._steps = steps_container.steps   # the same list, edited in place
        self._step_list = steps_container.step_list
        self._steps_body = steps_container.body
        self._steps_container = steps_container
        self._load_button = steps_container.load_button
        self._save_button = steps_container.save_button
        self._run_wf_button = steps_container.run_button
        # -----------------------------------------------------------------

        # Form and results compete for the same vertical space -- a splitter
        # lets the user reclaim it instead of a static allocation (#173). The
        # form is first and grows most. The workflow panel heads the lower pane
        # and is only as tall as its contents, so it costs one row when empty.
        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_layout.setSpacing(5)
        lower_layout.addWidget(steps_container, 0)
        lower_layout.addWidget(results_container, 1)
        splitter = QSplitter(Qt.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(form_area)
        splitter.addWidget(lower)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([420, 300])
        self._splitter = splitter
        outer.addWidget(splitter, 1)

        if self._command_box.count():
            self._rebuild_form(self._command_box.currentText())
        self._workflow.refresh()   # no steps yet -> step buttons disabled

    def _current_form(self) -> CommandForm | None:
        return self._forms.get(self._command_box.currentText())

    def _on_create_envmon_site(self) -> None:
        """Expose the existing safe ``envmon init-site`` path as a visible
        quick action. The generic form/runner remains the only execution seam;
        this shortcut adds discoverability without a second YAML writer or a
        divergent wizard schema."""
        label = "envmon init-site"
        if label not in self._forms:
            self._status.setText("envmon init-site is unavailable in this build.")
            return
        self._command_box.setCurrentText(label)
        site_id = self._field_widgets.get("site_id")
        if site_id is not None:
            site_id.setFocus()
        self._status.setText(
            "Enter Site Id and Site Name, choose a config root, optionally "
            "enable Dry Run, then Run to generate the four EnvMon YAMLs.")

    def _on_build_config(self) -> None:
        """Open the harvest Config Builder (window-modal, non-blocking --
        ``open()`` keeps the event loop free, unlike ``exec()``)."""
        self._config_dialog = ConfigBuilderDialog(self)
        self._config_dialog.open()

    def _on_approve_gw_model(self) -> None:
        """Open the dedicated review UI; the generic CLI form cannot list
        DRAFT runs or show ranked cross-validation statistics."""
        if not self._local_python:
            self._status.setText(
                "Set the arcgispro-py3 python.exe before approving a "
                "groundwater model.")
            return
        self._approval_dialog = GWModelApprovalDialog(
            self._local_python, self)
        self._approval_dialog.open()

    def _browse_local_python(self) -> None:
        path = _pick_path("open", self, "Select arcgispro-py3 python.exe",
                         self._local_python_edit.text())
        if path:
            self._local_python_edit.setText(path)
            self._on_local_python_changed()

    def _on_local_python_changed(self) -> None:
        text = self._local_python_edit.text().strip()
        self._local_python = text or None
        settings.set_local_python(self._local_python, self._settings)
        self._sync_run_availability(clear_status=True)
        self._workflow.refresh()

    def _run_blocked_reason(self) -> str | None:
        """Why the current command can't run here, or ``None`` if it can. A
        class-1 redirect-only tool carries an ``unreachable_reason``; a class-2
        LOCAL (arcpy) tool needs a ``local_python``; headless tools always
        run."""
        form = self._current_form()
        if form is None:
            return "No command selected."
        if form.unreachable_reason:
            return form.unreachable_reason
        if needs_arcpy_env(form.path) and not self._local_python:
            return _LOCAL_PYTHON_REQUIRED
        return None

    # Run state is owned by RunController; these read it for the window's
    # idle/active checks.
    @property
    def _runner(self):
        return self._run.runner

    @property
    def _worker(self):
        return self._run.worker

    @property
    def _job_root(self):
        return self._run.job_root

    @property
    def _workflow_name(self) -> str:
        return self._workflow.workflow_name

    def _sync_run_availability(self, *, clear_status: bool) -> None:
        """Enable Run only when the current command is runnable and no step is
        in flight, and show why not in the hint beside Run (G7).
        ``clear_status`` empties the results status (on a command switch or a
        local_python edit) -- kept False after a just-finished run so its
        decision text stays visible."""
        # "running" must count a live runner, not just a live worker: a PAUSED
        # workflow (introduced by ADR-0063) has _worker None while _runner is
        # still active, and the local_python row stays editable during a run --
        # so editing it while paused must NOT re-enable Run or wipe the pause
        # prompt. _finish_run nulls _runner before its own sync call, so this
        # stays correct at run end.
        running = self._runner is not None or (
            self._worker is not None and self._worker.isRunning())
        reason = self._run_blocked_reason()
        self._run_button.setEnabled(reason is None and not running)
        # The reason sits next to Run (G7); the results status is cleared on a
        # command switch so an old run's decision text doesn't linger there.
        self._run_hint.setText(reason or "")
        self._run_hint.setToolTip(reason or "")
        if clear_status and not running:
            self._status.setText("")

    def _rebuild_form(self, label: str) -> None:
        self._form.rebuild(self._forms.get(label))
        self._sync_run_availability(clear_status=True)

    def _raw_values(self) -> dict[str, object]:
        return self._form.raw_values()

    def _on_run(self) -> None:
        if self._runner is not None:
            return  # a run is already active
        form = self._current_form()
        if form is None:
            return
        blocked = self._run_blocked_reason()
        if blocked:  # defense in depth: Run is already disabled when blocked
            self._status.setText(blocked)
            return
        try:
            step = build_step(
                form, self._raw_values(),
                pause_on_warning=self._pause_on_warning.isChecked())
        except FormValidationError as exc:
            self._status.setText(f"Fix before running: {exc}")
            return
        self._run_is_workflow = False
        self._start_run((step,), form.label)

    def _start_run(self, steps: "tuple[Step, ...]", name: str) -> None:
        """Shared entry for single Run and Run workflow: kick off a
        WorkflowRunner over ``steps`` and advance the first step. The drive
        loop (``_on_result``) carries it to a terminal/paused stop."""
        self._results.start_run()
        self._set_authoring_enabled(False)
        # Cancel/Resume apply to any run, single Run included (#205): reset them
        # here so the pause branch can light Resume for a single Run too.
        self._cancel_button.setEnabled(True)
        self._resume_button.setEnabled(False)
        self._run.start(steps, name, self._local_python)
        self._repaint_run_widgets()
        self._run.advance()

    def _repaint_run_widgets(self) -> None:
        """Paint run state before a fast worker queues the next transition."""
        self._status.repaint()
        self._output.repaint()
        self._step_list.viewport().repaint()

    def _set_authoring_enabled(self, enabled: bool) -> None:
        """Toggle every control that authors or starts a run. Disabled for the
        duration of a run (including while PAUSED); re-enabled by _finish_run.
        Step-list buttons defer to WorkflowPanel.refresh so they only light up
        when there are actually steps to act on."""
        self._run_button.setEnabled(enabled)
        self._add_button.setEnabled(enabled)
        self._command_box.setEnabled(enabled)
        if enabled:
            self._workflow.refresh()
        else:
            self._workflow.disable_all()

    def _on_add_step(self) -> None:
        if self._runner is not None:
            return
        form = self._current_form()
        if form is None:
            return
        values = self._raw_values()
        try:
            step = build_step(
                form, values,
                pause_on_warning=self._pause_on_warning.isChecked())
        except FormValidationError as exc:
            self._status.setText(f"Fix before adding: {exc}")
            return
        self._workflow.add_step(step)

    def _on_run_workflow(self) -> None:
        if self._runner is not None or not self._steps:
            return
        reason = self._workflow.blocked_reason()
        if reason:
            self._status.setText(reason)
            return
        self._run_is_workflow = True
        self._workflow.clear_marks()
        self._start_run(
            tuple(self._steps), self._workflow_name)  # sets Cancel/Resume

    def _on_cancel(self) -> None:
        if self._runner is None:
            return
        self._runner.cancel()
        self._cancel_button.setEnabled(False)
        self._resume_button.setEnabled(False)
        if self._worker is None:
            # No worker in flight (idle/paused) -> no _on_result/_on_failure is
            # coming to finish the run, so finish it here. Deciding from
            # self._worker (a UI-thread-owned field), NOT runner.status: the
            # worker thread mutates the runner state, so a step that just
            # emitted its result is already non-RUNNING while its _on_result is
            # still queued -- reading status here would finish the run and null
            # self._runner out from under that pending _on_result.
            self._status.setText("Cancelled")
            self._finish_run()
        else:
            # A step is in flight: cancel() stopped its process (ADR-0146);
            # the worker's _on_result/_on_failure finishes the run.
            self._status.setText("Stopping the running step...")

    def _on_line(self, line: str) -> None:
        if self._worker is not None:  # ignore a straggler after the step ended
            self._results.append_line(line)

    def _on_resume(self) -> None:
        if self._runner is None or self._runner.status is not RunState.PAUSED:
            return
        self._runner.resume()
        self._resume_button.setEnabled(False)
        if self._runner.status is RunState.DONE:
            # Pause was on the LAST step -> resume() goes straight to DONE
            # (runner.resume docstring); nothing left to advance to.
            self._status.setText("Workflow complete")
            self._finish_run()
        else:
            self._run.advance()

    def _finish_run(self) -> None:
        """End the current run: clear the runner, re-enable authoring, and
        remove the shared job dir. Safe to call when already idle (guards on
        None) -- used by the terminal branches and by ``closeEvent``."""
        self._run.finish()
        self._set_authoring_enabled(True)
        # _set_authoring_enabled re-enables Run unconditionally; re-gate it for
        # the current command (a LOCAL tool with no local_python, or an
        # unreachable one, must stay blocked). clear_status=False so it doesn't
        # clobber the terminal status just set by the caller.
        self._sync_run_availability(clear_status=False)
        self._cancel_button.setEnabled(False)
        self._resume_button.setEnabled(False)
        if self._close_when_idle:
            QTimer.singleShot(0, self.close)  # the user chose "stop and close"

    def closeEvent(self, event) -> None:
        # Closing while a step's subprocess is in flight would destroy the
        # still-running _StepWorker underneath it -- the same undefined-
        # behavior crash class RunController.join exists to prevent, but that
        # guard only runs once the worker's own signal is delivered, which
        # never happens if the event loop is already tearing down. So never
        # close mid-step: ask, and on yes stop the step (ADR-0146) and close
        # from _finish_run once the worker is joined.
        if self._run.thread_running():
            event.ignore()
            if self._close_when_idle:
                return  # already stopping; _finish_run closes
            answer = QMessageBox.question(
                self, "A step is still running",
                "Stop the running step and close? Its output may be "
                "partial, and an ArcGIS step can leave a geodatabase lock.")
            # The dialog runs its own event loop, so the step may have ended
            # while it was open; then there is nothing left to stop.
            if not self._run.thread_running():
                if answer == QMessageBox.StandardButton.Yes:
                    QTimer.singleShot(0, self.close)
                return
            if answer != QMessageBox.StandardButton.Yes:
                self._status.setText(
                    "A step is still running -- wait for it to finish or "
                    "Cancel it before closing.")
                return
            self._close_when_idle = True
            self._on_cancel()
            return
        # Idle or PAUSED (no thread in flight): join (a no-op when _worker is
        # None) then finish, so the shared job dir is cleaned up even for a
        # PAUSED workflow -- whose _worker is already None but whose
        # _runner/_job_root are still live and would otherwise leak on close.
        self._run.join()
        self._finish_run()
        event.accept()

    def _render_result(self, result: StepResult, index: int, *,
                       cancelled: bool = False) -> None:
        """Show one step's result, and mark its row in a workflow's step list.
        ``index`` is the 0-based position of the step that just ran."""
        self._results.show_result(result, cancelled=cancelled)
        if self._run_is_workflow:
            self._workflow.mark(index, result.decision)

    def _terminal_message(self, state: RunState, index: int,
                          result: StepResult) -> str:
        if state is RunState.HALTED:
            return f"HALTED at step {index + 1}: {result.reason}"
        if state is RunState.CANCELLED:
            return "Cancelled"
        return "Workflow complete"  # DONE

    def _on_result(self, result: StepResult) -> None:
        index = len(self._runner.results) - 1  # the step that just ran
        state = self._runner.status
        # sets status to the decision label, or "Cancelled"
        self._render_result(result, index,
                            cancelled=state is RunState.CANCELLED)
        self._repaint_run_widgets()
        if state is RunState.PENDING:
            self._run.advance()                     # loop to the next step
        elif state is RunState.PAUSED:
            # A single Run pauses too now (#205): _start_run reset Resume, so
            # both paths get the same Resume/Cancel affordance here.
            self._status.setText(
                f"PAUSED after step {index + 1} -- Resume or Cancel")
            self._resume_button.setEnabled(True)
        else:                                   # DONE / HALTED / CANCELLED
            if self._run_is_workflow:
                self._status.setText(
                    self._terminal_message(state, index, result))
            # Otherwise a single Run keeps the label _render_result set:
            # "CONTINUE"/"HALT", or "Cancelled" for a deferred cancel (#205 C).
            self._finish_run()

    def _on_failure(self, message: str) -> None:
        if self._runner.status is RunState.CANCELLED:
            # advance() raised only because a cancel landed in the worker's
            # startup gap -- report the cancel it was, not a failure.
            self._status.setText("Cancelled")
        else:
            self._results.show_failure(message)
        self._finish_run()


def main() -> None:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
