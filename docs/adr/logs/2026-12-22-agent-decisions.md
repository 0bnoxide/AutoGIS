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
