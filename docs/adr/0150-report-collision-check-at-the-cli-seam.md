# ADR-0150: One --report collision check at the CLI seam

**Status:** Proposed

**Date:** 2026-12-19

## Context
94 CLI commands take `--report`, and the report is written last. Only a few checked that the path was not one of the command's own inputs or outputs (#661, #662, #614, #742). On the rest, a `--report` naming an input replaced it with the QA report and the run could still print `PASS` (#747: `export-civil3d --points pts.csv --report pts.csv`). Fixing each command in turn repeats the bug class in every new command. The shared comparison also used `str.casefold()`, which refused a different file (`Straße` vs `Strasse` on NTFS, case variants on POSIX) (#754).

## Decision
`RecordingCommand.invoke` calls `_reject_report_collision(ctx)` before the command body runs. If `--report` is the same file as the value of any other `click.Path` option of that command, the command fails with exit 1 and nothing is read or written:

- an option that must exist (`click.Path(exists=True)`): `Error: --report must not overwrite an input file: <path>` (the wording the per-command guards already used);
- any other path option (an `--out` that may not exist yet, an `--out-dir`): `Error: --report must not overwrite <option>: <path>`.

"Same file" is `_same_file(a, b)`: equal `os.path.normcase(os.path.realpath(...))`, or `os.path.samefile` when both exist (hard links, case-insensitive POSIX volumes). `normcase` folds only what Windows folds; `realpath` does not raise on a symlink loop before Python 3.13 (#741, #743). `_check_report_writable` uses the same helper for its `inputs`.

The existing per-command guards stay: they also check writability, inputs that are not options (AGOL mart files), and files inside an output folder.

## Consequences
- Every current and future command with `--report` and a path option gets the check with no per-command list.
- A report written *inside* an `--out-dir` is not compared with the files the command will create there; only commands with their own artifact guard (`export-wqx`, report packages) catch that.
- On a case-insensitive macOS volume, two case variants of a path that exists for neither are not caught (`normcase` leaves case alone on POSIX; `samefile` needs both files).

## Alternatives considered
- Add `_check_report_writable(report, inputs=[...])` to each of the 81 unguarded commands: 81 hand-kept input lists that drift as options change.
- Keep `casefold()`: refuses valid paths (#754).

## Related decisions
- [ADR-0054: CLI-seam run recording](0054-cli-seam-run-recording-recording-command.md)
- [ADR-0141: One CLI error seam for bad-input errors](0141-cli-input-error-seam.md)
- Issues #747, #754
