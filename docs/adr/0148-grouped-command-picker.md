# ADR-0148: The GUI command picker groups commands by domain

**Status:** Accepted

**Date:** 2026-12-16

## Context

The GUI's command picker was one flat, sorted list of about 136 command
labels, with a substring completer for type-to-search. Slice G5 of the
architecture slice plan asked whether to group it. Greg chose decision D6 on
2026-12-16: group by domain and keep type-to-search.

## Decision

- `gui/picker.command_groups()` is toolkit-free. It groups the window's
  command labels by the `domain` column of the tool table
  (`capabilities.TOOL_REGISTRY`, ADR-0069) and orders the groups by the
  work: Intake, QA, Analysis, Cartography, Reporting, Field, ArcGIS Online,
  Admin. Commands with no table row (the root `harvest` and `handoff`) go
  under Other. A nested leaf (`envmon manage-callout-overrides list`) uses
  its parent command's row. Each command's tooltip is the tool's name and
  description.
- The window keeps its editable `QComboBox` and puts a `QStandardItemModel`
  behind it. Each heading row has no item flags, so it can't be picked or
  reached with the arrow keys. A command row's text is still its label, so
  `currentText()`, `setCurrentText(label)` and everything keyed by label are
  unchanged. The window starts on the first command, never a heading.
- Type-to-search is unchanged: the completer still holds only the command
  labels and matches any part of one.

## Consequences

- A new tool shows under its domain with no GUI change. A new domain value
  without a heading fails `test_every_tool_table_domain_has_a_heading`
  instead of silently landing in Other.
- No tree widget or second search box was added (ponytail). If the list
  outgrows a combo box, a tree is the next step.

## Related decisions

- [ADR-0069: one tool table](0069-tool-registry-single-source-consolidation.md)
- [ADR-0147: GUI rules from one source](0147-gui-rules-from-one-source.md)
