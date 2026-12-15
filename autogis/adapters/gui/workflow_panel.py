"""The WORKFLOW panel of the GUI window (G4b, ADR-0063): the step list, its
edit buttons, and recipe load/save."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..workflow.executor import Decision, Step, build_argv, needs_arcpy_env
from ..workflow.forms import build_step
from ..workflow.runner import Workflow
from .form_panel import _window_forms
from .reachability import UNREACHABLE
from .style import _SCROLLER_MIN_HEIGHT

_STEP_LIST_MAX_HEIGHT = 140   # the workflow list scrolls past ~6 steps

_LOCAL_PYTHON_REQUIRED = (
    "LOCAL (arcpy) tool: set the arcgispro-py3 python.exe above to run it.")


class WorkflowPanel(QWidget):
    """Owns the workflow being built: ``steps`` (edited in place) and
    ``workflow_name``. The window supplies ``is_busy`` (a run is active),
    ``set_status`` (the results status line), ``local_python`` (its current
    value) and ``on_run`` (the Run workflow button)."""

    def __init__(self, *, is_busy, set_status, local_python, on_run,
                 parent=None):
        super().__init__(parent)
        self._is_busy = is_busy
        self._set_status = set_status
        self._local_python = local_python
        self.steps: list[Step] = []
        self.workflow_name = "gui-workflow"
        self.setObjectName("panel")
        # A QWidget subclass paints its stylesheet background and border only
        # with this set; a plain QWidget gets it for free (#728).
        self.setAttribute(Qt.WA_StyledBackground, True)
        steps_layout = QVBoxLayout(self)
        steps_layout.setContentsMargins(5, 4, 5, 5)
        # Title and recipe loading stay visible when the panel is collapsed,
        # so an empty workflow costs one row and a recipe can still be opened.
        header_row = QHBoxLayout()
        steps_title = QLabel("WORKFLOW")
        steps_title.setObjectName("sectionTitle")
        header_row.addWidget(steps_title)
        self.empty_label = QLabel("no steps")
        self.empty_label.setObjectName("statusLabel")
        header_row.addWidget(self.empty_label)
        header_row.addStretch()
        self.load_button = QPushButton("Load recipe…")
        self.load_button.clicked.connect(self.load_recipe)
        self.save_button = QPushButton("Save recipe…")
        self.save_button.clicked.connect(self.save_recipe)
        header_row.addWidget(self.load_button)
        header_row.addWidget(self.save_button)
        steps_layout.addLayout(header_row)

        self.body = QWidget()
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        self.step_list = QListWidget()
        self.step_list.setMaximumHeight(_STEP_LIST_MAX_HEIGHT)
        self.step_list.setMinimumHeight(_SCROLLER_MIN_HEIGHT)
        body_layout.addWidget(self.step_list)
        wf_row = QHBoxLayout()
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self.remove_selected)
        self.up_button = QPushButton("↑")
        self.up_button.clicked.connect(lambda: self.move(-1))
        self.down_button = QPushButton("↓")
        self.down_button.clicked.connect(lambda: self.move(1))
        self.run_button = QPushButton("Run workflow")
        self.run_button.setObjectName("primaryButton")
        self.run_button.clicked.connect(on_run)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self.clear)
        for _b in (self.remove_button, self.up_button, self.down_button,
                   self.run_button, self.clear_button):
            wf_row.addWidget(_b)
        wf_row.addStretch()
        body_layout.addLayout(wf_row)
        steps_layout.addWidget(self.body)

    def refresh(self) -> None:
        """Enable the step-list buttons only when idle and steps exist, and
        collapse the workflow panel to its header row while it has no steps
        (G7) so the form and results get the room."""
        has_steps = bool(self.steps)
        self.body.setVisible(has_steps)
        self.empty_label.setVisible(not has_steps)
        active = has_steps and not self._is_busy()
        wf_reason = self.blocked_reason() if has_steps else None
        self.run_button.setEnabled(active and wf_reason is None)
        # A greyed Run workflow says why on hover, as Run does beside it.
        self.run_button.setToolTip(wf_reason or "")
        self.clear_button.setEnabled(active)
        self.save_button.setEnabled(active)
        self.load_button.setEnabled(not self._is_busy())
        for b in (self.remove_button, self.up_button, self.down_button):
            b.setEnabled(active)

    def blocked_reason(self) -> str | None:
        for step in self.steps:
            if step.command:
                reason = UNREACHABLE.get(" ".join(step.command))
                if reason:
                    return reason
        if not self._local_python() and any(
                step.command and needs_arcpy_env(step.command)
                for step in self.steps):
            return _LOCAL_PYTHON_REQUIRED
        return None

    def add_step(self, step: Step) -> None:
        if not self.steps:
            self.workflow_name = "gui-workflow"
        self.steps.append(step)
        self.step_list.addItem(self.step_row_text(step))
        self.refresh()

    def disable_all(self) -> None:
        """Grey every workflow control for the length of a run."""
        for b in (self.run_button, self.clear_button,
                  self.load_button, self.save_button,
                  self.remove_button, self.up_button,
                  self.down_button):
            b.setEnabled(False)

    def clear_marks(self) -> None:
        for i in range(self.step_list.count()):   # clear any prior-run glyphs
            item = self.step_list.item(i)
            item.setText(item.text().lstrip("✓⏸✗ "))

    def mark(self, index: int, decision: Decision) -> None:
        """Prefix step ``index``'s row with its decision glyph."""
        if index < self.step_list.count():
            glyph = {Decision.CONTINUE: "✓", Decision.HALT: "✗",
                     Decision.PAUSE_FOR_REVIEW: "⏸"}[decision]
            item = self.step_list.item(index)
            item.setText(f"{glyph} {item.text().lstrip('✓⏸✗ ')}")

    def load_recipe(self) -> None:
        """Replace the current step list with a validated workflow recipe."""
        if self._is_busy():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Load workflow recipe", "",
            "Workflow recipe (*.yaml *.yml *.json)")
        if not path:
            return
        from autogis.adapters.recipe_workflow import recipe_to_workflow
        from autogis.core.common.workflow_recipe import load_recipe
        try:
            workflow = recipe_to_workflow(load_recipe(Path(path)))
            forms_by_path = {form.path: form for form in _window_forms()}
            steps: list[Step] = []
            for step in workflow.steps:
                if step.command:
                    build_argv(step.command, step.values,
                               fail_on=step.fail_on)
                    if " ".join(step.command) not in UNREACHABLE:
                        # Keep the normalized values, don't just validate and
                        # drop them (#398): forms._normalize is where an
                        # nargs>1 value written as one YAML string ("W S E N")
                        # is split into its tuple, so discarding the result
                        # left a loaded step diverging from the identical step
                        # built through the GUI form.
                        normalized = build_step(
                            forms_by_path[step.command], step.values,
                            fail_on=step.fail_on,
                            pause_on_warning=step.pause_on_warning)
                        step = replace(step, values=normalized.values)
                steps.append(step)
        except Exception as exc:  # noqa: BLE001 - surface parse/map error in-UI
            self._set_status(f"Load failed: {exc}")
            return
        self.workflow_name = workflow.name
        self.steps[:] = steps
        self.step_list.clear()
        for step in self.steps:
            self.step_list.addItem(self.step_row_text(step))
        self.refresh()
        loaded = f"Loaded recipe: {workflow.name} ({len(workflow.steps)} steps)"
        reason = self.blocked_reason()
        self._set_status(f"{loaded} — {reason}" if reason else loaded)

    def save_recipe(self) -> None:
        """Serialize the built or loaded workflow to a reusable recipe YAML."""
        if self._is_busy() or not self.steps:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save workflow recipe", "", "YAML recipe (*.yaml *.yml)")
        if not path:
            return
        from autogis.adapters.recipe_workflow import workflow_to_recipe
        from autogis.core.common.workflow_recipe import save_recipe
        try:
            recipe = workflow_to_recipe(
                Workflow(self.workflow_name, tuple(self.steps)))
            save_recipe(recipe, Path(path))
        except Exception as exc:  # noqa: BLE001 - surface any save error in-UI
            self._set_status(f"Save failed: {exc}")
            return
        self._set_status(f"Saved recipe: {path}")

    def _step_summary(self, form_label: str, values: dict, pause: bool) -> str:
        """One-line row label: command + first non-empty text arg + pause tag."""
        hint = next((str(v) for v in values.values()
                     if isinstance(v, str) and v.strip()), "")
        hint = f" ({hint})" if hint else ""
        return f"{form_label}{hint}{'  [pause-on-warn]' if pause else ''}"

    def step_row_text(self, step: Step) -> str:
        """Render command and review-checkpoint recipe steps in the list."""
        if step.command is None:
            return (
                f"Review checkpoint ({step.message})"
                if step.message else "Review checkpoint"
            )
        return self._step_summary(
            " ".join(step.command), step.values, step.pause_on_warning)

    def remove_selected(self) -> None:
        i = self.step_list.currentRow()
        if self._is_busy() or i < 0:
            return
        del self.steps[i]
        self.step_list.takeItem(i)
        if not self.steps:
            self.workflow_name = "gui-workflow"
        self.refresh()

    def move(self, delta: int) -> None:
        i = self.step_list.currentRow()
        j = i + delta
        if self._is_busy() or i < 0 or not (0 <= j < len(self.steps)):
            return
        self.steps[i], self.steps[j] = self.steps[j], self.steps[i]
        self.step_list.insertItem(j, self.step_list.takeItem(i))
        self.step_list.setCurrentRow(j)

    def clear(self) -> None:
        if self._is_busy():
            return
        self.steps.clear()
        self.workflow_name = "gui-workflow"
        self.step_list.clear()
        self.refresh()
