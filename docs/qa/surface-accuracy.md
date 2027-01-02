# Assess Surface Accuracy verification plan

The approved standalone project is authoritative. Test synthetic observations at the native entry point and compare every full-precision row before considering the integration ready.

1. Before implementing, demonstrate missing registration, discovery, identity checks and wheel payload with failing focused tests. Check base-only imports and an actionable missing-engine error.
2. Add the local companion builder, version and origin checks, rerun the tests and install clean wheel builds in an isolated target. Test stale and conflicting imports explicitly.
3. Verify the installed AutoGIS toolbox and the original toolbox in separate Pro processes. Exercise explicit PNEZD and PENZD with unequal digit counts, CSV mapping and missing reference rejection. Include the upstream regression suite, both own and common populations, masks, boundary precision, unit conflicts, numerical ties and TIN voids.
4. Compare returned manifests and independently read the reports. Check source hashes and schemas, closed failure paths, ASPRS limitations and recorded engine paths. Preserve local evidence under the task worktree.
5. Run focused, full and installed-wheel tests. Document the five probes and hand the exact committed revision to a separate reviewer. Interactive Catalog and active-map behavior require an available coordinated desktop.

## Release pair and scope

AutoGIS `0.1.1rc2` application change `625664b53e5814fce924ec18cee6acf2f3eccf4c`
builds on `7bb6dda30d740a2652b02cdb7b3f484289b796a2`. The reviewed independent
application revision `091040fa130387498d78d319f6e380999c2e49f8` and upstream
`v0.9.1` (`d36620c5821530938ae565ee767412e5a48e593b`) differ only in documentation.
The builder reads the tag's Git objects, preserving the standalone checkout.
Every `accuracy/*.py` is packaged byte-for-byte under `autogis_surface_accuracy_091`.
The generated binding imports ArcPy, preserves the upstream Assess class and
makes its pipeline import relative. The hash input is each sorted Python
filename in UTF-8, NUL, raw bytes and NUL. Compare the digest and wheel hashes
as described in [Pro installation](../pro-install.md#5-assess-surface-accuracy-optional-draft).
PDF, workbook, GIS and symbol generation are self-contained Python modules
in this release. No external image or template tree is required.

## Reproduce from wheels

Use synthetic data only, an existing licensed Pro clone, the private pair built
above and pypdf for QA. Do not use Python optimization, which disables assertions.
From the AutoGIS worktree run the following PowerShell with `$source`, `$app` and
`$engine` set as above. Set `$propy` to the installed Pro `propy.bat` and
`$clean` to a fresh absolute directory on a local drive outside both repositories.
Keep the clean installation targets separate from the empty working directory.
Use a new evidence directory per rerun.

```powershell
python -B -m pytest -q tests/test_surface_accuracy.py tests/test_toolbox_import.py tests/test_toolbox_run_recording.py tests/test_gui_reachability.py tests/envmon/test_cli_compare_drone_surfaces.py tests/test_cli_package.py tests/test_qualification.py tests/coordination/test_hook_check.py tests/core/common/test_run_history.py tests/core/common/test_run_history_concurrency.py
python -B -m pytest -q -rs
python -I tests/smoke_wheel_install.py
$qa = Join-Path (Get-Location) "build\surface-replay"
$test = (Resolve-Path tests\smoke_surface_accuracy_pro.py).Path
New-Item -ItemType Directory -Path $qa,"$clean\empty" -ErrorAction Stop
python -B -m pip install --no-index --no-deps --no-compile --target "$clean\base" $app
if ($LASTEXITCODE) { throw "Base installation failed" }
python -B -m pip install --no-index --no-deps --no-compile --target "$clean\pair" $app $engine
if ($LASTEXITCODE) { throw "Paired installation failed" }
$env:AUTOGIS_RUN_HISTORY = "$qa\history.csv"
$launch = "import runpy,site,sys; site.addsitedir(sys.argv[3]); runpy.run_path(sys.argv.pop(1),run_name='__main__')"
Set-Location "$clean\empty"
& $propy -B -u -I -X utf8 -c $launch $test base "$clean\base" --source $source
if ($LASTEXITCODE) { throw "Base-only check failed" }
& $propy -B -u -I -X utf8 -c $launch $test reference "$clean\base" --source $source --reference "$qa\ref"
if ($LASTEXITCODE) { throw "Reference check failed" }
& $propy -B -u -I -X utf8 -c $launch $test compare "$clean\pair" --source $source --reference "$qa\ref" --out "$qa\app"
if ($LASTEXITCODE) { throw "Parity check failed" }
```

The isolated targets above are synthetic test installations. Before using
a persistent clone follow the paired upgrade and fresh-process verifier in
[Pro installation](../pro-install.md#install-and-check-the-entry-point).
Check archive hashes against trusted build records. To test replacement in a
disposable environment, install the prior AutoGIS 0.1.1rc1 and the same companion.
The current verifier must reject it. Upgrade with the exact reviewed pair and
repeat verification in a fresh process before running the fixture comparison.

The first Pro process checks the diagnostic parameter and unrelated tool
availability. The second generates fixtures in a minimal snapshot of pinned
Git blobs, runs the original numerical tests in an ArcPy-free child process
and executes the original native tool. The third opens the installed AutoGIS
toolbox and calls `AssessSurfaceAccuracy` with the same paths. The harness
removes editable fallback finders for the process, checks the history CSV in the new comparison output folder, verifies origins,
version and digest, and compares package bytes. It imports standalone report
test helpers only after all AutoGIS executions. Keep pytest's ordinary temporary
directory outside any checkout because the coordination tests simulate a
non-repository working directory.

## Author preflight

On Pro 3.6.1, Python 3.13.7, Basic (ArcView) and 3D Analyst available, the
native comparison covered 16 assessments, 101 GIS assessment rows and four
rejections. The full JSON models matched after omitting the run timestamp,
output folder and generated paths. Read-back checks covered file geodatabase
rows, PDF appendix, workbook detail and unique-value renderer definitions.
The blank ID is an invalid row in both engines. Excel reopens its empty cell
as None, so the Named case verifies the six original positions and invalid
count explicitly. These are synthetic headless results.

| Probe | Result | Adversarial evidence |
| --- | --- | --- |
| BOUNDARY_SHAPE | PASS | `explicit_layouts` exercises both unequal-digit orders, exact .25 and .2500001 ft, and six named rows including a blank ID, both duplicate occurrences and NaN. Pinned `Review.test_precision` and `test_mask` verify near-limit display and conflicting validity signals. |
| CONTRACT_REACHABILITY | PASS | `test_registry_and_redirect`, `test_toolbox_probes_all_registered_tools` and Pro `base` / `compare` exercise CLI discovery, coexistence with CompareDroneSurfaces, 31 native parameters with the engine, and actual execution returning a manifest. `test_assessment_history` checks GP counts through exceptions and partial results. Headerless rows treated as Header fail. |
| IDENTITY_PROVENANCE | PASS | `test_builder_rejects_moved_tag_before_writing`, `test_identity_fails_closed`, `test_shadowed_package_is_rejected_before_import` and `test_first_engine_resolution` check moved tag, version, digest, cold sibling package shadowing, cached child specs and namespace paths. `test_installer_rejects_previous_app` checks stale bytes and wrong wheel hash. `Review.test_unit` rejects an explicit metre band presented as feet. |
| SIDE_EFFECT_SAFETY | PASS | `test_history_cannot_overwrite_a_survey_on_failure`, `test_history_protects_components_before_execute` and `test_non_history_is_never_appended` cover direct paths, aliases, DBF, TFW, new companions, TIN and geodatabase paths, and the locked writer. `test_extended_path_cannot_bypass_input_boundary` covers both directions of Windows extended paths. `test_history_cannot_occupy_a_referenced_index` and `test_output_container_checked_without_history` cover absent and empty LASX and work or report folders at or inside source containers. `integration.safeguards` and `advanced` verify input hashes and schemas, disjoint coverage, exclusions and no ranking after partial failure. Rejected runs produce no assessment products. |
| ENVIRONMENT_SEAM | PASS | `smoke_wheel_install.py` runs outside the source in a clean ArcPy-free virtual environment. `smoke_surface_accuracy_pro.py` runs fresh Pro processes against isolated targets, checks package contents and exercises raster, linear TIN including hard erase, LAS, LAZ, LASD and report generation. The fresh verifier rejected the old application and checked both upgraded wheel payloads and receipts. |

The acceptance fixture has A RMSE .25 ft on 2/2 passing and B RMSE
.30618621784789724 ft on 2/3 passing. P3 is NoData on A. Both pass at P1/P2.
Common RMSE favors B at .125 ft versus .25 ft. The five-surface sloped
plane gives tied ranks. Only common length rankings use max(1e-10 m,
1e-12 relative) against the best score. Tolerance decisions are exact.
Partial and disjoint cases have no leaders. The per-point limit does not set
an overall project criterion.

## Follow-up to independent review

The initial review found three failures on `edfc0b8`. Synthetic repetitions on
that revision reproduced both sidecar appends, the first-use shadow import
and a partial assessment with zero history warnings. The replacement code
checks every engine module's fresh resolution and cached identity before
loading the binding. It leaves existing modules in place. A stale package
requires an installation repair and fresh process.

The assessment wrapper checks the history path before entering the recorder.
The shared CSV writer rechecks the header under the existing lock before
appending to any nonempty file. If the header is wrong, it logs the failure
without changing the file. The wrapper also blocks empty or future source
companions. A native repeat left the synthetic DBF and world file at 410 and
34 bytes, respectively, with unchanged content. A cold byte-identical
`core/__init__.py` shadow resulted in no binding, core import or assessment.

For v0.9.1 each failed surface emits a warning in addition to the manifest
warning list. Count those GP events once. Keep the process outcome separate
from the completeness field per [ADR-0068](../adr/0068-pyt-run-history-recording.md).
`test_assessment_history` and the Pro comparator check both. The three-surface
Conflict case has two failures and three further warnings. The recorded call
is `success` with five warnings, zero GP errors, a `PARTIAL` message and both
failure reasons. The mask-conflict case has two warnings. An all-failed
single-surface call has one warning and one error. An invalid Z declaration
has one error. Native XY validation can reject before execution. The repeat
of the review fixtures compared 13 assessments and five rejections, including
90 assessment rows, 211 PDF pages and 221 workbook sheets per entry point.

## Second independent review

On `bf5aff0570907ce957abb2d5e00836b511663a13` the native replay reproduced
four issues. History could occupy an absent LAS index through an indirect
LAS dataset reference. A work or report folder could be an input TIN.
Pip retained a prior same-version application while the engine probe passed.
Common terrain failure lost warning counts. The new tests failed first.

* Validate every destination before the recorder or engine can write.
  Restrict history to an ordinary CSV in an existing directory, including
  after path resolution. This reserves non-CSV index and component names
  without opening LASD members for discovery. Direct and indirect LAS tests
  preserved empty and absent indexes. Reject work, report and history paths
  in resolved input containers or file geodatabases. Native probes covered
  separate output, nested paths, normalized aliases, rejected Z declarations
  and history off. Both TIN input trees stayed unchanged. This preflight is
  specific to AutoGIS. Use separate scratch directories with standalone 0.9.1.
* In an isolated upgrade, the previous 0.1.0 failed verification. Pip replaced
  it with 0.1.1rc1. A fresh Pro process compared both receipts and all 239
  application and 11 companion package files to the selected local wheels,
  resolved both entry points and registered the installed toolbox. The same
  checks passed for the fresh target. The ArcPy-free wheel smoke used only
  the application and its normal dependencies.
* The running GP tool could see an empty warning buffer even when its caller
  later received warnings. The adapter observes the pinned pipeline's local
  ArcPy reference under a lock during execution, forwards each message once
  and restores the reference on exit. It leaves ArcPy itself unchanged.
  History now includes emitted warning text on pipeline failure. Native
  common-reference failures with one and two preceding warnings recorded
  those exact counts and one error each. The all-failed, partial and clean
  controls recorded two, five and zero warnings respectively. These counts
  cover explicit pipeline messages. They exclude diagnostics emitted
  internally by nested ArcGIS operations.

## Windows path aliases

After the main branch update, independent review reproduced an additional
source-directory collision on Windows. An extended-length path can designate
the same TIN as a normal path even though the resolved strings differ. On
the previous build, an engine failure created a history CSV inside that TIN
under either spelling. The current preflight also compares physical file
identities of existing inputs against the destination and its ancestors,
including the container of a virtual file geodatabase path. Missing history
files still require a safe parent. A volume reporting an unusable file ID
stops the assessment before writes. The Windows regression runs through the
toolbox with the prefix on each side for work, report and history paths.

## Distribution boundary

The private companion contains upstream Python sources and a derived binding.
Keep both local. The AutoGIS changes contain adapter code, tests, build logic
and documentation. The builder contains source markers for the class and
pipeline import, and requires the authorized Git objects to create the wheel.
The QA harness reads upstream tests only during an authorized local replay.
An adapter-only release would still require a separately authorized companion.
Do not attach generated wheels, snapshots, reports or local evidence to a
public change. Obtain explicit rights before distributing private material.

## Limitations and further review

* The current ASPRS Edition 2 Version 2 (2024) numerical screen follows the
  upstream `docs/STANDARDS.md` sections 7.4, 7.12–7.16 and Appendix C.
  Read its recorded gaps. Formal compliance stays **NOT EVALUABLE** even with
  a class, area, land cover, enough points and survey RMSE. Independence,
  distribution, land cover, survey quality and internal precision require
  separate evidence. Reduced counts are descriptive.
* A missing vertical chain was rejected. Successful grid-based height
  transformation needs independent controls and the appropriate installed
  grids. Field scale, production performance and complex breaklines remain
  unverified. The hard-erase test checks one synthetic TIN.
* The Pro environment is an existing clone. Isolated installation targets
  avoid changing it. No interactive Catalog or active-map execution is
  claimed. In a coordinated fresh desktop session select the authorized
  clone, add the printed installed toolbox, check dynamic field controls,
  run the acceptance fixture with map layers enabled, inspect symbol classes,
  save and reopen the scratch project, then compare the manifest to the
  results above. An independent reviewer must inspect the exact final diff
  before publication.

## Esri API checks

The Pro 3.6 documentation checked for the wrapper and native tests includes
[Parameter](https://pro.arcgis.com/en/pro-app/3.6/arcpy/classes/parameter.htm),
[Define parameters](https://pro.arcgis.com/en/pro-app/3.6/arcpy/geoprocessing_and_python/defining-parameters-in-a-python-toolbox.htm),
[Customize tool behavior](https://pro.arcgis.com/en/pro-app/3.6/arcpy/geoprocessing_and_python/customizing-tool-behavior-in-a-python-toolbox.htm),
[ImportToolbox](https://pro.arcgis.com/en/pro-app/3.6/arcpy/functions/importtoolbox.htm),
[Messages](https://pro.arcgis.com/en/pro-app/3.6/arcpy/geoprocessing_and_python/writing-messages-in-a-python-toolbox.htm),
[AddMessage](https://pro.arcgis.com/en/pro-app/3.6/arcpy/functions/addmessage.htm),
[AddWarning](https://pro.arcgis.com/en/pro-app/3.6/arcpy/functions/addwarning.htm),
[AddError](https://pro.arcgis.com/en/pro-app/3.6/arcpy/functions/adderror.htm),
[GetMessages](https://pro.arcgis.com/en/pro-app/3.6/arcpy/functions/getmessages.htm),
[Create LAS Dataset](https://pro.arcgis.com/en/pro-app/3.6/tool-reference/data-management/create-las-dataset.htm),
[EnvManager](https://pro.arcgis.com/en/pro-app/3.6/arcpy/classes/envmanager.htm),
[SearchCursor](https://pro.arcgis.com/en/pro-app/3.6/arcpy/data-access/searchcursor-class.htm),
[CheckExtension](https://pro.arcgis.com/en/pro-app/3.6/arcpy/functions/checkextension.htm).
