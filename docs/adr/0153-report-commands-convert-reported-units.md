# ADR-0153: The other report commands convert ReportedUnits too

**Status:** Proposed

**Date:** 2026-12-22

## Context
ADR-0151 made `generate-reg-tables` convert each result to ug/L and read a nested `--screening-levels` file's declared `units`. The other report commands still screened every `ResultValue` as if it were in the level's unit, whatever `ReportedUnits` said, and loaded `--screening-levels` without units (#771). With `Benzene: 5`, 0.006 mg/L (6 ug/L) was not an exceedance in `build-compliance-table`, and the run passed. A max across mixed units picked the wrong row.

## Decision
Owner, 2026-12-22: "Fix all three" (#771, #773, #774). The issue asked each command to pick its reporting unit; these are the picks.

- One shared rule, `row_in_unit` / `rows_in_unit` in `core/envmon/report_input.py`, also used by `generate-reg-tables`. A row is converted from its `ReportedUnits` with the ADR-0022 registry. A row with no number passes whatever its unit. A number that can't be converted (blank, unknown, `ppb`/`ppm`, or another dimension), or a detect's text with digits (`<0.001`) in another unit, is a blocking `result_unconvertible_units` ERROR naming the row, and the row is left out. The output is still written, and the run fails.
- `build-max-result-dataset`, `build-compliance-table`, `build-exceedance-event`, `build-report-appendix` and `generate-site-narrative` report in ug/L (`SCREEN_UNIT`, the same as the regulatory table) and load `--screening-levels` with `unit=SCREEN_UNIT`. All of them describe groundwater results against MCLs.
  - A nondetect's value is not shown or screened in the max-result, exceedance-event, appendix and narrative outputs, so a nondetect whose unit can't be converted passes there (the ADR-0151 rule).
  - `build-compliance-table` puts a nondetect into the trend at half its `ReportingLimit`/`DetectionLimit`, so those limits are converted too, and a nondetect with a limit needs a convertible unit.
  - `build-exceedance-event` with `latest_per_location`, `specific_event_date` or `date_range_latest` checks only the row it picks. If that row is refused, the location and analyte are left out, never replaced by an older row. `max_exceedance_per_location` checks every row before it compares them.
  - `generate-site-narrative` converts the max-results file's `max_result_value` from its `reported_units`, so an older file in mg/L still reads right next to the MCL. A file with no `reported_units` column is read as ug/L, as before. When rows are left out, the section says so instead of "No detections were reported".
- `load_flat_screening_levels(path, unit=...)` skips a matrix whose levels are all in another dimension (a SOIL block in mg/kg when loading in ug/L) instead of raising `ConfigError`. A level with no declared unit counts as `unit`. An unknown unit raises, naming its level, and so does one level in another dimension inside a matrix that otherwise matches (a GW block with one mg/kg level is a typo). If skipping leaves no levels at all (a soil-only file, or a GW block whose only level is mistyped), `NoLevelsInUnit`, a `ConfigError`, is raised, so no levels never reads as no exceedances (#434). `generate-trend-charts` loads the file in both chart units up front: it fails only if neither loads, or if a unit some series uses fails for a reason other than holding no levels. A skipped matrix still has its values checked. When a unit some series uses holds no levels, a `trend_no_levels_in_unit` WARNING says so. A level with a declared soil unit never screens water results (a unitless level counts as the unit being loaded), and filling in a SOIL value in the shipped file no longer aborts the ug/L commands. This replaces ADR-0151's "cross-dimension unit is a `ConfigError`".
- `generate-trend-charts` charts each series in its dimension's unit: water in ug/L, soil in mg/kg (`CHART_UNITS`), because the history CSV also carries soil results. The `ScreeningLevel` column is taken to be in the row's `ReportedUnits` and converted with the value. A `--screening-levels` override is loaded in each series' unit. Water and soil rows for one well and analyte become separate series.

## Consequences
- Outputs change only for inputs with non-ug/L results (non-mg/kg soil results in trend charts). Their values now show in ug/L and can newly exceed.
- A detect with a blank or unknown unit, which used to pass, now fails these runs. Soil (mg/kg) results now fail the five ug/L commands, as they already did the regulatory table.
- A flat `{Analyte: value}` file carries no units and is taken as ug/L (as a series' unit for trend charts), as in ADR-0151.

## Alternatives considered
- Convert the levels to each result's unit: a max or compliance row compares results across rows, so they need one unit first.
- Leave an unconvertible row in, unconverted: it would be screened against a level in another unit, the bug being fixed.
- Refuse the whole output, like the regulatory table: that table refuses for ADR-0149 conflicts too; these commands already report other row-level errors as a failed run with the output written.

## Related decisions
- [ADR-0022: Unit-conversion gate for screening-level evaluation](0022-screening-unit-conversion-invariant.md)
- [ADR-0151: The regulatory table converts ReportedUnits to ug/L](0151-reg-table-converts-reported-units.md)
- Issue #771
