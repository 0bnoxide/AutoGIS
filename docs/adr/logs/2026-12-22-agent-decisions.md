# Agent decisions for 2026-12-22

## Stale --out on a refused regulatory table (#773)

**Decision** Leave the earlier workbook at `--out` in place and add a
blocking ERROR that names it as stale, instead of deleting it.

**Reasoning** Deleting was the first version. A probe with `--out` set to
the `--results` file deleted the input, because `generate-reg-tables` has no
guard against that alias. ADR-0149 had already chosen to leave an existing
output untouched on refusal. The ERROR names the file, so it can't pass for
this input's table unnoticed.

**Revisit if** `generate-reg-tables` gains an `--out`/input alias guard and
the owner wants refused runs to clear `--out`.

## Reporting units for the other report commands (#771)

**Decision** ug/L for max-result, compliance, exceedance-event, appendix and
narrative; each series' dimension unit (ug/L or mg/kg) for trend charts.

**Reasoning** The five commands describe groundwater against MCLs, and ug/L
matches the regulatory table (ADR-0151). A test feeds trend charts soil
history in mg/kg, so forcing ug/L there would have broken soil charts. A
per-dimension unit is order-independent, unlike "the series' first unit".

**Revisit if** Soil results need the max-result or compliance commands; they
would then need a per-dimension unit like trend charts.
