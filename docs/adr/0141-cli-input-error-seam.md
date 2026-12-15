# ADR-0141: One CLI error seam for bad-input errors

**Status:** Accepted

**Date:** 2026-12-15

## Context
An unreadable or malformed input file (missing or locked file, bad encoding, broken CSV, YAML or JSON, bad site config) crashed many of the 147 CLI commands with a Python traceback. Each fix so far added a per-command `try/except` that re-raises a `click.ClickException` (#573, #672, #678, #683), and the GUI shows only the last three stderr lines of a failed step, often a traceback tail. The architecture slice plan (slice S1, decision D1) proposed one seam instead; the owner approved it on 2026-12-15.

## Decision
`RecordingCommand.invoke` in `autogis/adapters/cli.py` maps an unhandled input error to a one-line `ClickException` (`Error: <message> (set AUTOGIS_DEBUG=1 for the traceback)`, exit 1) for every leaf command.

An `OSError` with a filename reads `Error: <path>: <reason>` (`<path> -> <path2>` for a rename), with the path as given: `str(OSError)` repr-quotes it, which doubles every backslash in a Windows path (S3, PR 708).

- Mapped: `OSError`, `UnicodeDecodeError`, `csv.Error`, `yaml.YAMLError`, `json.JSONDecodeError`, `ConfigError`, `InputError` (ADR-0140), `zipfile.BadZipFile` and openpyxl's `InvalidFileException` (a workbook that is not an .xlsx), and any other exception raised `from` one of these (for example `RunHistoryError` and `CustodyError` "Cannot read ... at <path>").
- Not mapped: programming errors (`TypeError`, `KeyError`, `AttributeError`, bare `ValueError`, ...) keep their traceback so defects stay visible; click's own exits keep their exit codes; `EPIPE` stays with click's quiet broken-pipe exit.
- `AUTOGIS_DEBUG=1` (exactly `1`; PowerShell: `$env:AUTOGIS_DEBUG=1`) re-raises the original exception.
- XML parse errors (`ET.ParseError`, lxml) are not mapped yet (#705).
- Run history (ADR-0054) records the original exception before the mapping, so `status` and `message` are unchanged.

Existing per-command wrappers stay; they are deleted as commands are touched.

## Consequences
- A new command no longer needs its own wrapper to fail cleanly on bad input.
- Messages from the seam have no file context beyond what the exception carries (`OSError` names its path; `csv.Error` and a bare `UnicodeDecodeError` do not). Per-command wrappers stay where the file name matters.
- A real defect that surfaces as an `OSError` would read as an input error; `AUTOGIS_DEBUG=1` shows it.

## Alternatives considered
- Keep adding per-command wrappers: every new command repeats the bug class.
- Map every `Exception`: hides real defects, rejected in the slice plan.

## Related decisions
- [ADR-0054: CLI-seam run recording](0054-cli-seam-run-recording-recording-command.md)
