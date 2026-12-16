"""The RESULTS & QA panel of the GUI window (G4a): status line, sorted QA
table and colored output pane."""
from __future__ import annotations

import html
import sys

from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..workflow.executor import _SEV_ORDER, Decision, StepResult, _stderr_tail
from .style import _SCROLLER_MIN_HEIGHT

_DECISION_LABEL = {
    Decision.CONTINUE: "CONTINUE",
    Decision.HALT: "HALT",
    Decision.PAUSE_FOR_REVIEW: "PAUSE FOR REVIEW",
}

# QA severity -> cell-text color. These stay above WCAG AA's 4.5:1 normal-text
# contrast floor on the themed output surface (#020d1c).
_SEV_COLOR = {"CRITICAL": "#ff6b6b", "ERROR": "#ff6b6b",
              "WARNING": "#ffb74d", "INFO": "#b0bec5"}

# Line-level coloring for the raw output/decision pane (#205 comment).
# Distinct from _SEV_COLOR (the QA *table*, INFO=gray): here INFO is blue and
# CONTINUE/PASS green, per the issue. First matching group wins; the order is
# the precedence -- a red signal beats a warning, and INFO stays blue even on
# an "...QA pass." line where "pass" would otherwise read as green.
_LINE_COLORS = (
    ("#ff6b6b", ("CRITICAL", "ERROR", "FAIL", "HALT")),   # red
    ("#ffb74d", ("WARNING", "PAUSE")),                      # orange
    ("#7db8ff", ("INFO",)),                                 # blue
    ("#73d17c", ("CONTINUE", "PASS")),                      # green
)


def _colorize_output(text: str) -> str:
    """Render raw output/decision text as HTML, coloring each line by the first
    severity/decision keyword it contains (#205). Every line is escaped so
    arbitrary child-process stdout can't inject markup; the whole is wrapped in
    ``<pre>`` to keep console monospacing and the ``[SEVERITY] category``
    alignment."""
    lines = []
    for line in text.split("\n"):
        upper = line.upper()
        color = next((c for c, words in _LINE_COLORS
                      if any(w in upper for w in words)), None)
        esc = html.escape(line)
        lines.append(f'<span style="color:{color}">{esc}</span>' if color else esc)
    # pre-wrap: keep console spacing but wrap long lines instead of scrolling.
    return ('<pre style="white-space: pre-wrap">' + "\n".join(lines)
            + "</pre>")


class ResultsPanel(QWidget):
    """Shows one step's outcome. ``status``, ``qa_table`` and ``output`` are
    public so the window can write the status line for non-result events."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 4, 5, 5)

        title = QLabel("RESULTS & QA")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        self.status = QLabel("")
        self.status.setObjectName("statusLabel")
        layout.addWidget(self.status)

        # Structured QA view: the executor already parses the injected
        # qa.csv into StepResult.qa_rows -- render it here as a sorted
        # (worst-severity-first), per-column, color-coded table (stdout only
        # shows it as flat text). Hidden until a run produces QA rows.
        self.qa_table = QTableWidget()
        self.qa_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.qa_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.qa_table.setVisible(False)
        layout.addWidget(self.qa_table)

        # QTextEdit (not QPlainTextEdit) so decision/QA lines can be colored via
        # setHtml/_colorize_output (#205 comment); read-only, still monospaced
        # by the <pre> wrapper the colorizer emits.
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setMinimumHeight(_SCROLLER_MIN_HEIGHT)
        layout.addWidget(self.output)

    def start_run(self) -> None:
        self.status.setText("Running...")
        self.output.clear()
        self.qa_table.setVisible(False)

    def show_qa(self, rows: tuple[dict, ...]) -> None:
        """Render StepResult.qa_rows (parsed qa.csv) as a table -- worst
        severity first, with columns that are empty across every row dropped
        so the 15-field QARecord schema stays readable in a narrow window.
        Hidden when a run produced no QA rows (a command with no --report
        option, or a crash before any check ran)."""
        tbl = self.qa_table
        tbl.setRowCount(0)      # deletes every item + header (setColumnCount too)
        tbl.setColumnCount(0)
        if not rows:
            tbl.setVisible(False)
            return
        # csv.DictReader gives every row the same keys in qa.csv header order
        # (severity, category, message, ... from QARecord's field order).
        cols = [c for c in rows[0]
                if any((r.get(c) or "").strip() for r in rows)]
        ordered = sorted(
            rows, key=lambda r: _SEV_ORDER.get(r.get("severity", ""), 9))
        tbl.setColumnCount(len(cols))
        tbl.setHorizontalHeaderLabels(cols)
        tbl.setRowCount(len(ordered))
        sev_col = cols.index("severity") if "severity" in cols else -1
        for i, row in enumerate(ordered):
            for j, col in enumerate(cols):
                # `or ""` (not a .get default): csv.DictReader fills a short
                # row's missing trailing fields with None, which str() would
                # otherwise render as the literal "None".
                item = QTableWidgetItem(str(row.get(col) or ""))
                if j == sev_col:
                    color = _SEV_COLOR.get(row.get("severity", ""))
                    if color is not None:
                        item.setForeground(QColor(color))
                tbl.setItem(i, j, item)
        # ponytail: full-scan resize on the UI thread; add a row cap if a tool
        # ever emits thousands of QA records (walking-skeleton scope: fine).
        tbl.resizeColumnsToContents()
        tbl.setVisible(True)

    def show_result(self, result: StepResult, *,
                    cancelled: bool = False) -> None:
        """Show one step's result. ``cancelled``: the run was cancelled while
        this step ran, so the step's own decision (often CONTINUE) must not
        read as the run's outcome."""
        if cancelled:
            self.status.setText("Cancelled")
            text = [("Cancelled. The running step was stopped, so its output "
                     "may be partial, and no later step ran. If it was an "
                     "ArcGIS step, check its geodatabase for a leftover lock "
                     "before you use it again.")]
        else:
            self.status.setText(_DECISION_LABEL[result.decision])
            text = [f"Decision: {_DECISION_LABEL[result.decision]}"]
        text.append(f"Reason: {result.reason}")
        if result.report_out:      # #205: the qa.csv was copied to the user's path
            text.append(f"Report saved to: {result.report_out}")
        if result.report_error:    # copy-out failed; decision unaffected, just shown
            text.append(f"Report NOT saved: {result.report_error}")
        if result.stdout:
            text += ["", "-- stdout --", result.stdout]
        # A HALT reason already quotes short stderr (<= 3 lines); repeating
        # it made one bad-input error print twice.
        if (result.stderr.strip()
                and (result.decision is not Decision.HALT
                     or _stderr_tail(result.stderr, sys.maxsize) not in result.reason)):
            text += ["", "-- stderr --", result.stderr]
        self.output.setHtml(_colorize_output("\n".join(text)))
        self.show_qa(result.qa_rows)

    def append_line(self, line: str) -> None:
        """Add one live output line while a step runs (G3). show_result
        replaces this raw text with the formatted result when the step
        ends."""
        self.output.moveCursor(QTextCursor.MoveOperation.End)
        self.output.insertPlainText(line + "\n")
        self.output.ensureCursorVisible()

    def show_failure(self, message: str) -> None:
        self.output.setHtml(_colorize_output(message))
        self.show_qa(())
        self.status.setText("Failed to run")
