"""Headless workflow engine shared by the GUI and ``run-recipe`` (slice G2).

CLI introspection (ADR-0052), the per-step executor (ADR-0053), the workflow
runner (ADR-0055) and the form-values -> Step adapter (ADR-0056). No Qt here:
``autogis.adapters.cli`` and ``recipe_workflow`` import this package, never
``autogis.adapters.gui``. The old ``autogis.adapters.gui.<module>`` paths are
aliases of these modules."""
