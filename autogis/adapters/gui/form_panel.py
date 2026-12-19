"""The command form of the GUI window (G4b): one widget per CLI option,
built from ``introspect_cli()``, and the values read back for ``build_step``."""
from __future__ import annotations

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..workflow.introspect import CommandForm, FormField, introspect_cli
from .reachability import UNREACHABLE

# The form's scroll area keeps at least this much height in the splitter, so
# dragging results up never hides the form entirely (G7).
_FORM_MIN_HEIGHT = 80


def _window_forms() -> list[CommandForm]:
    """Every leaf command the window offers. Class-1 redirect-only LOCAL tools
    are stamped ``unreachable_reason`` (``reachability.UNREACHABLE``) so they
    render greyed; headless and class-2 (arcpy-executable) LOCAL tools carry no
    reason -- the latter become runnable once a ``local_python`` is set."""
    return introspect_cli(unreachable=UNREACHABLE)


def _dialog_kind(field: FormField) -> str:
    """Which QFileDialog a path field's Browse button opens: a folder-only
    param always wants a directory picker; a bare-output path a save picker;
    anything else (an existing input) an open picker. ``is_dir`` wins over
    ``is_path_output`` because a directory is picked the same way whether it
    is read or written."""
    if field.is_dir:
        return "dir"
    return "save" if field.is_path_output else "open"


def _pick_path(kind: str, parent, title: str, start: str) -> str:
    """Open the native folder/save/open dialog for ``kind`` and return the
    chosen path, or "" if cancelled. Thin QFileDialog glue -- the one piece
    here a headless test can't drive (a modal native dialog); the ``kind``
    decision it acts on is :func:`_dialog_kind`, which is unit-tested, and
    the wiring around it (:meth:`FormPanel.browse`) is tested by stubbing
    this function out."""
    if kind == "dir":
        return QFileDialog.getExistingDirectory(parent, title, start)
    if kind == "save":
        return QFileDialog.getSaveFileName(parent, title, start)[0]
    return QFileDialog.getOpenFileName(parent, title, start)[0]


_USE_CONFIG_LABEL = "Use my config file's setting (default)"
# Per-field wording for the on/off states of a nullable Click flag
# (``--x/--no-x`` with default=None). harvest ``--incremental`` is the only
# such flag in the tree today; an unlisted nullable flag falls back to generic
# wording keyed off its own label so the radio group still reads sensibly.
_NULLABLE_FLAG_LABELS = {
    "incremental": (
        "Incremental — only harvest new or changed attachments",
        "Full re-harvest — process every attachment",
    ),
}


class _NullableFlagRadios(QWidget):
    """Three mutually-exclusive radios for a nullable Click flag (``--x/--no-x``
    with default=None), whose three states are "use the config file" (None),
    on (True) and off (False). Replaces the old tri-state checkbox whose dash
    state was undiscoverable and whose blank box silently forced ``--no-<flag>``
    over the config file (#352). The "use config" option is pre-checked, so an
    untouched form still overrides nothing; ``raw_values`` reads
    :meth:`value` -> None/True/False, exactly the flag contract ``build_argv``
    expects."""

    def __init__(self, options: list[tuple[str, object]]) -> None:
        # ``options`` are (label, value) pairs, default first (pre-checked).
        super().__init__()
        self._values = [value for _label, value in options]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._group = QButtonGroup(self)  # exclusive by default
        for index, (label, _value) in enumerate(options):
            button = QRadioButton(label)
            self._group.addButton(button, index)
            if index == 0:
                button.setChecked(True)
            layout.addWidget(button)

    def value(self) -> object:
        index = self._group.checkedId()
        return self._values[index] if index >= 0 else self._values[0]


class _RepeatableRows(QWidget):
    """One :class:`QFormLayout` row for a ``multiple=True`` field (#350): a
    value row plus a ``+`` button; every row after the first gets its own
    ``−`` to remove itself. ``values()``/``set_values()`` are the container's
    list round-trip -- ``forms._normalize``/``executor.build_argv`` already
    handle a list correctly, so this is the only piece #350 needed.

    Rows use editable combos when Click provides suggestions and plain
    ``QLineEdit`` otherwise. ``on_browse``, when given, adds a Browse… button
    to every line-edit row (objectName
    ``repeatable-browse``, distinct from the single-field ``field-browse`` the
    browse-count tests target) -- used for the 5 repeatable path fields.
    """

    def __init__(self, on_browse=None, choices=(), *, editable=True, parent=None):
        super().__init__(parent)
        self._on_browse = on_browse  # Callable[[QLineEdit], None] | None
        self._choices = tuple(choices)
        self._editable = editable
        self._rows: list[tuple[QWidget, QWidget]] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        add_btn = QPushButton("+")
        add_btn.setObjectName("repeatable-add")
        add_btn.clicked.connect(lambda: self._add_row())
        self._layout.addWidget(add_btn)
        self._add_row()  # baseline: one row, no remove button yet

    def _add_row(self, text: str = "") -> None:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        if self._choices:
            value: QWidget = QComboBox()
            value.addItem("")
            value.addItems(self._choices)
            value.setEditable(self._editable)
            if self._editable:
                value.setInsertPolicy(QComboBox.NoInsert)
            value.setCurrentText(text)
        else:
            value = QLineEdit(text)
        row_layout.addWidget(value)
        if self._on_browse is not None:
            browse = QPushButton("Browse…")
            browse.setObjectName("repeatable-browse")
            browse.clicked.connect(lambda _=False, le=value: self._on_browse(le))
            row_layout.addWidget(browse)
        if self._rows:  # every row after the first can remove itself
            minus = QPushButton("−")
            minus.setObjectName("repeatable-remove")
            minus.clicked.connect(lambda _=False, r=row: self._remove_row(r))
            row_layout.addWidget(minus)
        self._layout.insertWidget(self._layout.count() - 1, row)  # before "+"
        self._rows.append((row, value))

    def _remove_row(self, row: QWidget) -> None:
        self._rows = [(r, le) for r, le in self._rows if r is not row]
        self._layout.removeWidget(row)
        # removeWidget only unmanages it from the layout -- it stays a child
        # of this container (and findable via findChildren) until reparented.
        row.setParent(None)
        row.deleteLater()

    def values(self) -> list[str]:
        """Non-empty row values, in row order -- a blank middle row is
        skipped entirely, never emitted as an empty-string argument."""
        def text(widget):
            return (widget.currentText() if isinstance(widget, QComboBox)
                    else widget.text()).strip()

        return [text(widget) for _, widget in self._rows if text(widget)]

    def set_values(self, values: list[str]) -> None:
        """Replace every row with one per item in ``values`` (at least one
        blank row if ``values`` is empty), matching the container's own
        just-built layout."""
        for row, _ in list(self._rows):
            self._remove_row(row)
        for v in (values or [""]):
            self._add_row(v)


class FormPanel(QWidget):
    """The selected command's help text and its fields, in a scroll area.
    ``field_widgets`` and ``field_browse_buttons`` are refilled in place by
    :meth:`rebuild`, so callers may keep a reference to them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.field_widgets: dict[str, QWidget] = {}
        self.field_browse_buttons: dict[str, QPushButton] = {}

        self.help_label = QLabel()
        self.help_label.setTextFormat(Qt.PlainText)
        self.help_label.setWordWrap(True)
        layout.addWidget(self.help_label)

        self.form_layout = QFormLayout()
        self.form_layout.setSpacing(3)
        form_container = QWidget()
        form_container.setLayout(self.form_layout)
        # Without a scroll area the layout minimum pins the window at ~874x871
        # for a 15-field command, pushing Run and the output pane off a 768p
        # screen with no way to shrink (#357).
        self.form_scroll = QScrollArea()
        self.form_scroll.setObjectName("formPanel")
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setWidget(form_container)
        self.form_scroll.setMinimumHeight(_FORM_MIN_HEIGHT)
        layout.addWidget(self.form_scroll, 1)

    def rebuild(self, form: CommandForm | None) -> None:
        """Replace the fields with ``form``'s (none for ``None``)."""
        while self.form_layout.rowCount():
            self.form_layout.removeRow(0)
        self.field_widgets.clear()
        self.field_browse_buttons.clear()
        # Reflow CLI paragraphs to the window width. Keep the original help
        # available even when a narrow splitter clips a long description.
        help_text = (form.help_text or "") if form else ""
        self.help_label.setToolTip(help_text)
        paragraphs = help_text.strip().split("\n\n")
        self.help_label.setText("\n".join(" ".join(p.splitlines()) for p in paragraphs))
        if form is None:
            return
        for field in form.fields:
            # Must precede every kind-specific branch below (#350): a
            # repeatable path/choice field would otherwise be captured by
            # the path/choice branch and rendered as a single-value widget.
            if field.repeatable:
                on_browse = ((lambda le, f=field: self.browse(f, le))
                            if field.kind == "path" else None)
                choices = field.choices if field.kind == "choice" else ()
                widget = _RepeatableRows(
                    on_browse=on_browse,
                    choices=choices,
                    editable=not field.strict,
                )
                if field.help_text:
                    widget.setToolTip(field.help_text)
                label_text = field.label + (
                    " *" if (field.required or field.xor_group) else "")
                self.form_layout.addRow(label_text, widget)
                self.field_widgets[field.name] = widget
                continue
            if field.nargs > 1:
                # Must precede the int/float branch (#351): --bbox etc. are
                # kind=="float" but a QDoubleSpinBox can only hold ONE
                # number, so an nargs>1 field stays a plain QLineEdit --
                # the user types the N values space-separated (forms.py
                # splits and count-checks them).
                widget: QWidget = QLineEdit()
                widget.setPlaceholderText(
                    f"{field.nargs} space-separated values")
            elif field.kind == "flag" and field.default is None:
                # A nullable flag (Click `--x/--no-x` with default=None) carries
                # three meanings, not two: on, off, and "leave whatever the
                # config file says alone". A tri-state checkbox cycled through
                # these with no words -- the "leave config alone" dash was
                # undiscoverable, and a blank box looked like "off" while
                # silently forcing --no-<flag> over the config file (#352). A
                # radio group names all three and shows the default; "use
                # config" (None) is pre-checked so an untouched form overrides
                # nothing. raw_values reads the selected value back.
                on_label, off_label = _NULLABLE_FLAG_LABELS.get(
                    field.name,
                    (f"Yes — enable {field.label}",
                     f"No — disable {field.label}"))
                widget = _NullableFlagRadios([
                    (_USE_CONFIG_LABEL, None),
                    (on_label, True),
                    (off_label, False),
                ])
            elif field.kind == "flag":
                widget = QCheckBox()
                widget.setChecked(bool(field.default))
            elif field.kind == "choice":
                widget = QComboBox()
                # A leading blank item: an untouched combo box otherwise
                # always sits on item 0, silently running the command with
                # a value that can differ from Click's own default (or, for
                # an optional field with no default, forcing a choice the
                # command would otherwise treat as unset) -- blank maps to
                # omitted via forms.py's own empty-string handling.
                widget.addItem("")
                widget.addItems(field.choices or ())
                if field.default is not None:
                    widget.setCurrentText(str(field.default))
                if not field.strict:
                    # SuggestedChoice: pick from the list or type a value the
                    # CLI hasn't seen yet -- NoInsert keeps typed text from
                    # permanently growing the dropdown's own item list.
                    widget.setEditable(True)
                    widget.setInsertPolicy(QComboBox.NoInsert)
            elif field.kind == "multichoice":
                # CommaList: a checkable list, one widget in one form row.
                # Height is fixed (not scaled to item count) so the 11-item
                # MESSINESS vocabulary can't dominate the form -- shorter
                # lists (e.g. 4-tier) just leave blank space below their
                # items; QListWidget scrolls internally past the cap.
                widget = QListWidget()
                widget.setMaximumHeight(120)
                for choice in field.choices or ():
                    item = QListWidgetItem(choice)
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Unchecked)
                    widget.addItem(item)
            elif (field.kind in ("int", "float")
                  and (field.minimum is None or field.maximum is None)):
                # A Qt spin box requires a finite range. Inventing one (the
                # original implementation used +/-1,000,000) silently clamps
                # valid open-ended values such as state-plane coordinates.
                # Keep these fields textual; Click remains the validator.
                widget = QLineEdit()
                if field.default is not None:
                    widget.setText(str(field.default))
                if field.help_text:
                    widget.setPlaceholderText(field.help_text)
            elif field.kind in ("int", "float"):
                widget = QSpinBox() if field.kind == "int" else QDoubleSpinBox()
                # A comma-decimal locale renders e.g. "0,800", which Click's
                # FLOAT parser in the child process rejects with a usage
                # error the user has no way to connect back to this field.
                widget.setLocale(QLocale.c())
                if isinstance(widget, QDoubleSpinBox):
                    # Qt's default (2) truncates a real tolerance like 0.001;
                    # 6 covers that and finer geospatial/ratio values without
                    # per-field tuning.
                    widget.setDecimals(6)
                low, high = field.minimum, field.maximum
                if field.default is None:
                    # A spin box always holds a number, but blank->omitted is
                    # the contract (forms._normalize). Qt's own answer: put a
                    # sentinel one step below the floor and label it -- this
                    # applies even to a required field with no default (e.g.
                    # a coordinate argument): the sentinel round-trips to ""
                    # -> None, and build_step's own required check catches it
                    # with a clear "is required" message before any process
                    # launches, so the softer label costs nothing real.
                    widget.setRange(low - 1, high)
                    widget.setSpecialValueText("(use default)")
                    widget.setValue(low - 1)
                else:
                    widget.setRange(low, high)
                    widget.setValue(field.default)
            elif field.kind == "date" and field.allow_time:
                # datetime.fromisoformat accepts more than a date-only picker
                # can represent (time, seconds, offsets). Keep that full CLI
                # contract reachable rather than silently truncating to a day.
                widget = QLineEdit()
                if field.help_text:
                    widget.setPlaceholderText(field.help_text)
            elif field.kind == "date":
                widget = QDateEdit()
                widget.setCalendarPopup(True)
                widget.setDisplayFormat("yyyy-MM-dd")
                widget.setLocale(QLocale.c())
                # All current IsoDate options (verified via introspect_cli())
                # have default=None -- unlike int/float, there's no "has a
                # real default" case to branch on, so building one here would
                # be untestable dead code. Park the value at minimumDate() and
                # label it: round-trips to "" -> omitted by forms._normalize.
                widget.setSpecialValueText("(none)")
                widget.setDate(widget.minimumDate())
            else:
                widget = QLineEdit()
                if field.default is not None:
                    widget.setText(str(field.default))
                if field.help_text:
                    widget.setPlaceholderText(field.help_text)
            # Help reaches the screen for EVERY kind, not just line edits: the
            # flag/choice branches never set it, and setPlaceholderText above is
            # a no-op whenever a default was already written into the field (#356).
            if field.help_text:
                widget.setToolTip(field.help_text)
            # xor_group fields aren't individually `required` (Click sees them
            # as optional; the CLI body enforces "choose exactly one"), but
            # from the user's perspective they're just as required -- reuse
            # the same marker rather than leaving them looking optional.
            label_text = field.label + (
                " *" if (field.required or field.xor_group) else "")
            if field.kind == "path":
                # line edit stays the value widget (raw_values reads it) and
                # stays editable -- Browse is a convenience over typing, which
                # is the only option for the many click.Path() params that are
                # file-or-dir ambiguous (see introspect.py).
                browse = QPushButton("Browse…")
                browse.setObjectName("field-browse")  # distinct from the
                # single local_python Browse button in the settings row
                browse.clicked.connect(
                    lambda _=False, f=field, le=widget: self.browse(f, le))
                row = QHBoxLayout()
                row.addWidget(widget)
                row.addWidget(browse)
                self.form_layout.addRow(label_text, row)
                self.field_browse_buttons[field.name] = browse
            else:
                self.form_layout.addRow(label_text, widget)
            self.field_widgets[field.name] = widget
        self._wire_xor_groups(form)

    def _wire_xor_groups(self, form: CommandForm) -> None:
        """Grey out an xor sibling once its pair is filled (reuses the shape
        of ``config_builder_dialog._sync_xor``): fill one side and the other
        control disables but keeps its typed text; clear it and both re-enable
        (owner decision, spec Sec 4.1a). Driven off each widget's own
        ``textChanged`` -- never ``labelForField()``, which returns None for
        a path row (wrapped in its own Browse-button ``QHBoxLayout``, not
        added to the form layout directly)."""
        # ponytail: envmon reconcile-locations' --gdb unconditionally HALTs
        # ("use the .pyt toolbox" -- cli/qa.py's reconcile_locations_cmd), so
        # greying its --wells-csv sibling would steer the user into that
        # dead end. Leave this one pair as it is today.
        if form.label == "envmon reconcile-locations":
            return
        groups: dict[str, list[FormField]] = {}
        for field in form.fields:
            if field.xor_group:
                groups.setdefault(field.xor_group, []).append(field)
        for members in groups.values():
            widgets = [self.field_widgets[f.name] for f in members]
            browse_buttons = [
                self.field_browse_buttons.get(f.name) for f in members
            ]
            # Every live xor pair today (besides the reconcile-locations
            # exception above) is two plain path QLineEdits -- verified via
            # introspect_cli() before writing this. A repeatable/choice/flag
            # xor member would need its own signal wired here; skip rather
            # than guess at one with no real case to test against yet.
            if not all(isinstance(w, QLineEdit) for w in widgets):
                continue

            def _sync(_text: str = "", widgets=widgets,
                      browse_buttons=browse_buttons) -> None:
                filled = [bool(w.text().strip()) for w in widgets]
                for i, (w, browse) in enumerate(zip(widgets, browse_buttons)):
                    other_filled = any(f for j, f in enumerate(filled) if j != i)
                    enabled = not other_filled
                    w.setEnabled(enabled)
                    if browse is not None:
                        browse.setEnabled(enabled)

            for w in widgets:
                w.textChanged.connect(_sync)

    def browse(self, field: FormField, line: QLineEdit) -> None:
        """Open the right file/folder dialog for ``field`` and, if the user
        picks something, drop it into ``line``. The field stays editable, so
        a cancelled dialog (empty return) leaves whatever was typed."""
        path = _pick_path(_dialog_kind(field), self,
                          f"Select {field.label}", line.text())
        if path:
            line.setText(path)

    def raw_values(self) -> dict[str, object]:
        values: dict[str, object] = {}
        for name, widget in self.field_widgets.items():
            if isinstance(widget, _NullableFlagRadios):
                values[name] = widget.value()  # None / True / False
            elif isinstance(widget, QCheckBox):
                # Every form-field flag is now two-state -- the sole nullable
                # flag renders as _NullableFlagRadios above -- so a checkbox is
                # always a plain bool.
                values[name] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                values[name] = widget.currentText()
            elif isinstance(widget, QListWidget):
                # CommaList round-trip: checked items, list order, joined --
                # matches exactly what the CLI's CommaList type parses back.
                checked = [widget.item(i).text() for i in range(widget.count())
                          if widget.item(i).checkState() == Qt.Checked]
                values[name] = ",".join(checked)
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                # The sentinel means "unset" -> "" -> omitted by _normalize.
                values[name] = ("" if widget.text() == widget.specialValueText()
                                else widget.value())
            elif isinstance(widget, QDateEdit):
                values[name] = ("" if widget.text() == widget.specialValueText()
                                else widget.date().toString("yyyy-MM-dd"))
            elif isinstance(widget, QLineEdit):
                values[name] = widget.text()
            elif isinstance(widget, _RepeatableRows):
                values[name] = widget.values()
            else:
                # QSpinBox/QDoubleSpinBox/QDateEdit all inherit .text(), so an
                # unhandled widget class falling through here would silently
                # ship a sentinel label or a comma-decimal render to the child
                # process. Fail loudly instead.
                raise TypeError(
                    f"raw_values has no rule for {type(widget).__name__} "
                    f"(field {name!r})")
        return values
