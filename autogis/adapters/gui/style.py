"""Shared look of the GUI window (G4b): the stylesheet and layout sizes."""

# Scrolling panes (step list, output) may shrink this far, so the window's
# minimum stays inside a 768p laptop's client area with steps listed (#357).
_SCROLLER_MIN_HEIGHT = 48

# Code-native echo of the README's neon cartography graphics: dark navy
# surfaces, cyan/violet accents, and restrained glow-like borders. Keeping the
# theme in QSS makes it scale with Qt and avoids shipping a second raster copy
# of the 1.8 MB README banner just to decorate a resizable desktop window.
APP_STYLE = """
QMainWindow, QDialog, QWidget#appRoot {
    background-color: #000714;
    color: #f7faff;
}
QWidget {
    color: #f7faff;
    font-family: "Segoe UI";
    font-size: 10pt;
}
QWidget#brandHeader {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #061d38, stop:0.48 #071326, stop:1 #250b3b);
    border: 1px solid #35cfff;
    border-radius: 12px;
}
QLabel#brandTitle {
    color: #ffffff;
    font-size: 28px;
    font-weight: 700;
}
QLabel#brandSubtitle {
    color: #9eeaff;
    font-size: 10px;
    font-weight: 600;
}
QWidget#panel, QScrollArea#formPanel {
    background-color: #061427;
    border: 1px solid #164a6b;
    border-radius: 9px;
}
QScrollArea#formPanel > QWidget > QWidget {
    background-color: #061427;
}
QLabel#sectionTitle {
    color: #35cfff;
    font-size: 10px;
    font-weight: 700;
}
QLabel#statusLabel {
    color: #d9f6ff;
    font-weight: 600;
    padding: 3px 0;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit,
QListWidget, QTextEdit, QTableWidget {
    background-color: #020d1c;
    color: #f7faff;
    border: 1px solid #245575;
    border-radius: 5px;
    padding: 5px;
    selection-background-color: #147da0;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QDateEdit:focus, QListWidget:focus,
QTextEdit:focus, QTableWidget:focus {
    border: 1px solid #35cfff;
}
QComboBox::drop-down {
    border: 0;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #061427;
    color: #f7faff;
    border: 1px solid #35cfff;
    selection-background-color: #15375b;
}
QPushButton {
    background-color: #102740;
    color: #f7faff;
    border: 1px solid #35658b;
    border-radius: 6px;
    padding: 6px 11px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #15375b;
    border-color: #35cfff;
}
QPushButton:pressed {
    background-color: #0a1b30;
}
QPushButton:disabled {
    background-color: #091321;
    color: #60768b;
    border-color: #1b3043;
}
QPushButton#primaryButton {
    background-color: #0b6584;
    border-color: #35cfff;
}
QPushButton#primaryButton:hover {
    background-color: #147fa2;
}
QPushButton[role="quick-action"] {
    background-color: #251440;
    border-color: #a968ff;
}
QPushButton[role="quick-action"]:hover {
    background-color: #38205c;
    border-color: #e957ff;
}
QPushButton#dangerButton {
    background-color: #401827;
    border-color: #b34b69;
}
QCheckBox {
    spacing: 6px;
}
QRadioButton {
    spacing: 6px;
}
/* An app-level stylesheet drops QRadioButton into styled-indicator mode where
   the *checked* dot renders blank against this dark theme (the unchecked ring
   still draws). Draw both states explicitly: a filled cyan disc = selected,
   a hollow dark disc = not. */
QRadioButton::indicator {
    width: 14px;
    height: 14px;
    border-radius: 8px;
    border: 1px solid #4a7ba0;
    background-color: #0b1d33;
}
QRadioButton::indicator:hover {
    border-color: #35cfff;
}
QRadioButton::indicator:checked {
    border-color: #35cfff;
    background-color: #35cfff;
}
QHeaderView::section {
    background-color: #0d2742;
    color: #9eeaff;
    border: 0;
    border-right: 1px solid #245575;
    padding: 5px;
    font-weight: 600;
}
QLabel#runHint {
    color: #ffd27a;
}
QSplitter::handle {
    background-color: #164a6b;
    height: 2px;
}
QToolTip {
    background-color: #061427;
    color: #f7faff;
    border: 1px solid #35cfff;
    padding: 4px;
}
"""
