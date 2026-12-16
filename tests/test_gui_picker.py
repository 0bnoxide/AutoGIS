"""Command picker grouping (G5, ADR-0148), toolkit-free."""
from autogis.adapters.gui.picker import DOMAIN_TITLES, command_groups
from autogis.adapters.workflow.introspect import introspect_cli
from autogis.runtime.capabilities import TOOL_REGISTRY


def _flat(groups):
    return {label: (title, tip) for title, items in groups for label, tip in items}


def test_every_tool_table_domain_has_a_heading():
    # a new domain would otherwise fall silently into "Other"
    assert {t.domain for t in TOOL_REGISTRY} <= set(DOMAIN_TITLES)


def test_every_command_is_listed_once_in_picker_order():
    labels = [f.label for f in introspect_cli()]
    groups = command_groups(labels)
    listed = [label for _t, items in groups for label, _tip in items]
    assert sorted(listed) == sorted(labels)
    titles = [t for t, _ in groups]
    order = [*DOMAIN_TITLES.values(), "Other"]
    assert titles == [t for t in order if t in titles]


def test_labels_map_to_their_tool_table_row():
    flat = _flat(command_groups([
        "envmon validate-db", "agol sync-to-gdb",
        "envmon manage-callout-overrides list", "harvest"]))
    assert flat["envmon validate-db"] == (
        "QA", "ValidateDatabase: " + next(
            t.description for t in TOOL_REGISTRY if t.command == "validate-db"))
    assert flat["agol sync-to-gdb"][0] == "ArcGIS Online"
    # a nested leaf groups under its parent command's row
    parent = next(t for t in TOOL_REGISTRY
                  if t.command == "manage-callout-overrides")
    assert flat["envmon manage-callout-overrides list"][0] == \
        DOMAIN_TITLES[parent.domain]
    assert flat["harvest"] == ("Other", "")
