# ADR-0150: One --report collision check at the CLI seam

**Status:** Proposed

**Date:** 2026-12-19

## Context
94 CLI commands take `--report`, and the report is written last. Only a few checked that the path was not one of the command's own inputs or outputs (#661, #662, #614, #742). On the rest, a `--report` naming an input replaced it with the QA report and the run could still print `PASS` (#747: `export-civil3d --points pts.csv --report pts.csv`). Fixing each command in turn repeats the bug class in every new command. The shared comparison also used `str.casefold()`, which refused a different file (`Straße` vs `Strasse` on NTFS, case variants on POSIX) (#754).

## Decision
`RecordingCommand.invoke` calls `_reject_report_collision(ctx)` before the command body runs; the workflow executor (GUI, `run-recipe`) calls the same `_report_collision(command, values)` before it launches a step, because the child only sees the job-dir `qa.csv` and the user's `--report` is a copy made afterwards. Both refuse a `--report` that is the same file as:

- any other `click.Path` option of the command: `Error: --report must not overwrite an input file: <path>` for an option that must exist (the wording the per-command guards already used), else `Error: --report must not overwrite <option>: <path>` (an `--out` that may not exist yet, an `--out-dir`);
- a text option whose value is an existing file (`--boundary-fc a.shp`, `gen-map-series --sites list.txt`);
- the run-history CSV the run appends to (`AUTOGIS_RUN_HISTORY`, default `./run_history.csv`), unless recording is `off`.

The CLI exits 1 and the executor halts the step; nothing is read or written.

"Same file" is `_same_file(a, b)`. When both paths exist and the volume gives real file IDs (inode not 0), `os.path.samestat` decides: hard links and case-insensitive volumes match, distinct files in a case-sensitive folder don't. Otherwise the names decide: equal `os.path.normcase(os.path.realpath(...))`. `normcase` folds only what Windows folds (#754); some Windows shares report inode 0 for every file, so 0 is not an ID; `realpath` does not raise on a symlink loop before Python 3.13 (#741, #743). A stat error other than "missing" fails closed (`cannot write <report>: <error>`). `_check_report_writable` uses the same helper for its `inputs`.

The existing per-command guards stay: they also check writability, inputs that are not options (AGOL mart files), and files inside an output folder.

## Consequences
- Every current and future command with `--report` and a path option gets the check with no per-command list.
- The expanded-path checks below cover the listed commands. Other commands that write files inside an output folder still need their own artifact guard.
- On a case-insensitive macOS volume, two case variants of a path that exists for neither are not caught (`normcase` leaves case alone on POSIX; file IDs need both files).

## Expanded files and automatic history (#765, #766)

The merge and boring-log commands check the CSVs in their input folders. Batch imports check the resolved workbook and profile paths in both input modes, plus the three files the importer writes or removes. The DEM downloader checks the actual raster path, its temporary download, its provenance sidecar and a shapefile's projection file. The CLI checks the file list before consuming it. The workflow executor checks the requested report before launching the child and checks a previous job report before removing it.

The automatic recorder checks the expanded files before a command can replace or unlink them, and checks again before appending on success or refusal. Civil 3D export includes its point CSV, projection note and optional LandXML in both report and history checks. Intentional `--run-history` reads allow producer records and event-status audits (ADR-0093). A second input or output naming that same ledger still prevents the append.

The CLI and GUI use the same runner to check all steps before the first child launches. The check includes prospective directory matches, the qualification ledger and the paths a previous job report may alias, including dangling links. If a prior step could rewrite a batch manifest, its current rows cannot establish safety. An unsafe or indeterminate workflow (including nested recipes) disables the parent and child appends, including qualification on runtime refusal. The workflow child passes its argument list directly to Click, so Windows cannot expand a batch pattern against a ledger in the launch directory. The history format and locking are unchanged.

## Alternatives considered
- Add `_check_report_writable(report, inputs=[...])` to each of the 81 unguarded commands: 81 hand-kept input lists that drift as options change.
- Keep `casefold()`: refuses valid paths (#754).

## Related decisions
- [ADR-0054: CLI-seam run recording](0054-cli-seam-run-recording-recording-command.md)
- [ADR-0141: One CLI error seam for bad-input errors](0141-cli-input-error-seam.md)
- Issues #747, #754; follow-ups #765, #766
