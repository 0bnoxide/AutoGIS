# Civil 3D handoff: evidence map and native checklist (#542 / #238)

Prepared 2026-12-18 against `main` at `ed0523f`. No native Civil 3D, AutoCAD
or ArcGIS Pro work was done to write this page. **Every native gate below is
OPEN** until an operator records real evidence and an independent reviewer
accepts it. This page does not close #542 or #238.

Expected values come from the synthetic fixture in
[`tests/fixtures/civil3d_handoff/`](../../tests/fixtures/civil3d_handoff/)
(`expected.json`). The fixture uses invented EPSG:2256 coordinates. It is
regenerated through the real arcpy-free code paths and checked by
`tests/test_civil3d_handoff_fixture.py`, so it cannot drift silently.

## 1. Evidence map

Status key: **verified** means accepted evidence exists. **partially** means
some evidence exists but the criterion is not fully met. **open** means
there is no qualifying evidence.

| # | Check | Existing evidence | Status |
|---|---|---|---|
| 542-1 | EPSG:2256 in Civil 3D CgPoints import/drawing settings | LandXML carries `epsgCode="2256"`, `linearUnit="foot"` ([PR #541](https://github.com/0bnoxide/AutoGIS/pull/541), [`issue-238-headless-qa.md`](issue-238-headless-qa.md)). Civil 3D imported 9 COGO points and showed foot units, but the zone was not read ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5844478879)). | open |
| 542-2 | DWG: geometry, 9 points / 5 lines, mapped layers, color indexes, Continuous linetype (after owner confirms the Foreign DWG warning) | ArcPy readback of DWG_R2018 found 9/9 points, 5/5 lines and the mapped layer names ([2026-07-18](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5010902769), [2026-09-26](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5844244069)). The native open was cancelled at the Foreign DWG warning ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5844478879)). No native viewer evidence. | open |
| 542-3 | DXF in the native viewer: 9/5 split, exact layer/color/linetype, hash recheck after the file handle is released | Civil 3D opened the DXF with visible geometry and SELECT ALL = 14 entities. The split and color indexes were not captured well enough to sign off, and no hash recheck was done ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5844478879)). ArcPy readback: 9 + 5 ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5844244069)). | partially |
| 542-4 | LandXML TIN Full Import into a disposable blank drawing; surface and counts | Two private TIN files exist. (a) 2026-07-18: `tin_surface_zconv.xml`, surface `AutoGIS_QA_Surface_ftconv`, 262,302 points, about 524,372 triangles expected, z 3248.03-3458.01 ft ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5010950469)). (b) 2026-09-26 fresh export: 262,302 points and 524,372 faces, structure checked; no public file or surface name ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5844244069)). Never imported; the 2026-09-20 attempt was blocked by an expired trial ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5746268836)). | open |
| 542-5 | Freeze evidence, then independent criterion-by-criterion review | Only the bounded 9-point import and DXF visual check were independently reviewed ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5844478879)). | open |
| 238-a | 8.9 writes a DWG/DXF that opens and contains the geometry | File writing and readback are verified (see 542-2/3). The DXF opened natively. The DWG has not been opened natively. | partially |
| 238-b | `projection_note.txt` and `mapping_report.csv` land beside the CAD file | Live QA confirmed both sidecars are correct ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5010902769)). Arcpy-free reference copies are in the fixture. | verified |
| 238-c | CAD layer-name behavior | **The premise changed.** The checkbox expected source feature-class names. [ADR-0089](../adr/0089-cad-layer-properties-and-civil3d-tin-landxml.md) now applies the mapped `cad_layer` names through `LyrName`. Live readback showed `V-NODE-TEST` / `V-LINE-TEST` ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5010902769)). Native viewer confirmation belongs to 542-2/3. | verified (changed premise) |
| 238-d | Unmapped layer or blank CRS: blocking QA ERROR, no partial CAD file | Live QA: an unmapped layer, a non-EPSG CRS and a mismatched CRS each left 0 CAD files and 0 sidecars ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5010902769)). A blank CRS was not run live. It raises `missing_crs` in `resolve_cad_plan` (`tests/envmon/test_cad_layer_map.py::test_missing_crs_is_qa_error`, plus the fixture test), and `run_build_cad_package` returns on that before writing anything. A blank CRS also fails `parse_epsg`, the same return that `tests/test_toolbox_core_bodies.py::test_cad_package_refuses_a_crs_that_is_not_an_epsg_code` pins with `ExportCAD.assert_not_called()`. | verified |
| 238-e | One `DWG_*` and one `DXF_*` family both produce valid files | DWG_R2018 and DXF_R2018 were written and read back ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5010902769)). Native validity of the DWG is still pending (542-2). | partially |
| 238-f | Run history records the `build-cad-package` run | `@toolbox_core.record_pyt_run("build-cad-package")` is wired at `autogis/adapters/toolbox.pyt:1068`. No public evidence shows a recorded row from a native run. | open |
| 238-g | `export-civil3d --landxml` imports into Civil 3D as CgPoints | 9 COGO points were imported ([comment](https://github.com/0bnoxide/AutoGIS/issues/238#issuecomment-5844478879)). The EPSG leg is 542-1. | verified (except 542-1) |
| 238-h | `export-civil3d --landxml` needs no ArcGIS Pro | Verified by a replay with arcpy unavailable ([PR #541](https://github.com/0bnoxide/AutoGIS/pull/541)). | verified |

**Needs an owner decision:** can a run of this checklist on the *synthetic*
fixture satisfy a gate (for example 542-1, which depends only on the CRS
setting), or must each gate be re-run on the private artifacts (the 2026-09-26 CAD exports and one of the
private TIN files in 542-4)?
Until the owner decides, a synthetic pass counts as rehearsal evidence only.

## 2. Fixture

| File | Produced by | Expected (from `expected.json`) |
|---|---|---|
| `points.csv` | generator (input to `export-civil3d`) | 9 points, EPSG:2256 ft |
| `points.json` | generator (CAD input, Esri JSON FeatureSet) | 9 points, `esriGeometryPoint`, `wkid` 2256 |
| `lines.json` | generator (CAD input, Esri JSON FeatureSet) | 5 polylines, `esriGeometryPolyline`, `wkid` 2256 |
| `cad_mapping.yaml` | generator (input) | `fixture_points` -> `AUTOGIS-FIX-PT`, color 1, Continuous; `fixture_lines` -> `AUTOGIS-FIX-LN`, color 3, Continuous |
| `points_pnezd.xml`, `projection_note.txt` | real `autogis envmon export-civil3d --landxml --units foot` | 9 CgPoints, `epsgCode` 2256, `linearUnit` foot, `elevationUnit` feet |
| `tin_surface.xml` | `toolbox_core.surface_from_triangle_json` -> `landxml.write_landxml_surface`, the arcpy-free tail of the `.pyt` TIN export | surface `AutoGIS_Fixture_TIN`, 9 points, 8 faces, z 3200-3210 ft |
| `mapping_report.csv` | `resolve_cad_plan` -> `write_mapping_report` | 2 rows, as in the mapping |

Regenerate the fixture with `python tests/fixtures/make_civil3d_handoff_fixture.py`.
The writers stamp the time, so the generator freezes the clock at
`2026-01-01T00:00:00`. Hashes in `expected.json` are SHA-256 over
LF-normalized bytes. To check a copy on Windows, run:

```powershell
python -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read().replace(b'\r\n',b'\n')).hexdigest())" <file>
```

**Not in the fixture: DWG and DXF.** They need ArcPy `ExportCAD`, so only
the single native QA worker produces them, in step N2. The opt-in harness
`docs/qa/cad_export_smoke.py` ([PR #746](https://github.com/0bnoxide/AutoGIS/pull/746),
on `main` after `ed0523f`) exports points only, to DXF, on layer
`AUTOGIS-SMOKE-PT`. It produces no lines and no DWG. A synthetic 9/5 DWG/DXF
needs either a manual `.pyt` run (N2) or a Track C extension of that harness.

## 3. Native checklist

Ground rules apply to every step:

- Open only a **disposable blank drawing** or a disposable copy of a fixture
  file. Never open a production or client drawing.
- An agent must not dismiss, accept or cancel any Autodesk or Esri dialog.
  The **owner** answers every prompt.
- For the synthetic fixture, screenshots are acceptable evidence. For the
  private artifacts, capture text values only (settings, counts,
  layer table, hashes). Capture no geometry screenshots.
- Record each result in `$Evidence\checklist-results.md` as
  `step | observed value | PASS/FAIL`. `$Evidence` is a new, empty folder
  outside the repository.

### N0. Preconditions

1. Confirm Civil 3D starts with a usable license. Record the product name and
   version from Help > About. If the license is expired (as on 2026-09-20),
   stop: the result is **BLOCKED**, not FAIL.
2. Copy the fixture directory into `$Evidence\fixture\`. For each file listed
   in `expected.json` -> `sha256_lf_normalized` (every file except
   `expected.json` itself), check that its LF-normalized hash matches.
   Pass only if all listed files match.

### N1. CgPoints import and EPSG:2256 (gate 542-1)

1. Start a new drawing from a blank template, for example `_AutoCAD Civil 3D
   (Imperial) NCS.dwt`. Save it as `$Evidence\cg-blank.dwg`.
2. Open Toolspace > Settings, right-click the drawing name, choose Edit
   Drawing Settings, and open the **Units and Zone** tab. Set the zone to the
   NAD83 Montana State Plane coordinate system in **International Feet**
   (EPSG:2256). Record the displayed *code*, *description*, *drawing units*
   and *scale objects inserted from other drawings* verbatim.
3. Insert > LandXML, then choose `points_pnezd.xml`. In the Import LandXML
   dialog, record verbatim the coordinate system and units it reports **for
   the file**, which come from the file's `epsgCode` and `<Units>`, not from
   the drawing. Use Edit LandXML Settings > Import tab if they are not on the
   main dialog.
4. Import. In Prospector > Points, record the point count and the N/E/Z of
   points 1 and 9.
5. **PASS** only if all of the following hold:
   - The file coordinate system from step 3 identifies EPSG:2256 (NAD83 /
     Montana State Plane, International Feet). This is the gate criterion.
     The drawing zone set in step 2 only shows what the operator typed.
   - The step-2 zone readback is the same coordinate system, and the drawing
     units are feet.
   - There are exactly 9 points.
   - Point 1 = N 500000.0, E 1968500.0, Z 3200.0.
   - Point 9 = N 500200.0, E 1968700.0, Z 3210.0, with no shift or scaling.

   The Autodesk menu paths and field names on this page are written from
   recall, not checked against current Autodesk documentation. If a dialog or
   field differs, record what is actually shown and do not improvise a
   substitute criterion. If the file's coordinate system is not shown
   anywhere, the result is **BLOCKED** (no safe inspection path), not PASS.
6. For the private artifact, repeat steps 2-5 with its 9 points and compare
   against its private PNEZD CSV. Whether this repeat is required is the open
   owner decision above.

### N2. Produce the DWG and DXF (single native QA worker only)

1. In the `arcgispro-py3-autogis` environment, create a disposable file GDB
   and load the two Esri JSON FeatureSets with the **JSON To Features** tool:

   ```python
   arcpy.conversion.JSONToFeatures(r"<fixture>\points.json", r"<gdb>\fixture_points")
   arcpy.conversion.JSONToFeatures(r"<fixture>\lines.json", r"<gdb>\fixture_lines")
   ```

   The signature is `JSONToFeatures(in_json_file, out_features, {geometry_type})`.
   `geometry_type` applies only to `.geojson`, so omit it; the `.json`
   extension selects Esri JSON. The tool is available at Basic and has no
   deprecation notice. Checked against
   [Pro 3.6](https://pro.arcgis.com/en/pro-app/3.6/tool-reference/conversion/json-to-features.htm)
   and the
   [Pro 3.5 floor](https://pro.arcgis.com/en/pro-app/3.5/tool-reference/conversion/json-to-features.htm)
   (ADR-0077, 2026-12-18). Neither page documents how the output spatial
   reference is chosen. Before continuing, confirm that each output feature
   class reports EPSG 2256 (`arcpy.Describe(fc).spatialReference.factoryCode`)
   and holds 9 points and 5 polylines respectively. If not, stop and record
   **BLOCKED (harness)**: that is a loading failure, not a product failure.
2. Run **BuildCADExportPackage** with both layers, `cad_mapping.yaml`, CRS
   `EPSG:2256`, once as `DWG_R2018` and once as `DXF_R2018`, each into its own
   empty folder. Select `fixture_points` first, then `fixture_lines`.
   `mapping_report.csv` rows follow the selection order, so this order
   reproduces the fixture copy's hash exactly. Another order is still valid
   (see step 4).
3. Before any viewer opens them, run `Get-FileHash -Algorithm SHA256` on both
   files. Save the output to `$Evidence\cad-hashes-before.txt`.
4. **PASS** only if each folder has exactly one CAD file plus
   `projection_note.txt` and `mapping_report.csv`, and:
   - `mapping_report.csv`, after LF normalization, has a header line exactly
     equal to the fixture copy's (`gis_layer,cad_layer,color,linetype`), and
     its data rows equal the fixture copy's data rows **as a set**. Row order
     follows layer selection order and is not a criterion. With the step-2
     order, the LF-normalized hash also matches `expected.json`;
   - `projection_note.txt` matches the fixture copy on every line **except
     `Generated:`**. That line holds the export time (`datetime.now()` in
     `write_projection_note`), while the fixture is frozen at
     `2026-01-01T00:00:00`, so ignore it. The `Coordinate system: EPSG:2256`
     line must match.

### N3. DWG in the native viewer (gate 542-2)

1. Open the DWG with **File > Open > Open Read-Only**.
2. If Autodesk shows the **Foreign DWG File** warning: **the owner confirms
   explicitly whether to continue. The agent must not dismiss it.** Record the
   owner's decision. If the owner declines, the result is BLOCKED.
3. Run `LAYER` and record each row's Name, Color and Linetype.
4. Run `QSELECT` (Object type = Point, Layer = `AUTOGIS-FIX-PT`) and record
   the count. Repeat with Object type = Polyline (or LWPOLYLINE),
   Layer = `AUTOGIS-FIX-LN`.
5. Run `LIST` on one point and record its X/Y.
6. **PASS** only if all of the following hold:
   - The layers `AUTOGIS-FIX-PT` and `AUTOGIS-FIX-LN` exist with colors 1 and
     3 respectively and linetype `Continuous`.
   - There are exactly 9 points and 5 polylines (14 objects in total).
   - The listed X/Y equals a `points.json` x/y.
7. Close the drawing without saving. The owner answers the save prompt.

### N4. DXF in the native viewer and hash recheck (gate 542-3)

1. Repeat N3 steps 1 and 3-6 on the DXF. A Foreign DWG prompt is not
   expected; if any prompt appears, the owner handles it.
2. Close the drawing without saving, then exit Civil 3D so the exclusive file
   handle is released.
3. Rerun `Get-FileHash` on the DXF and DWG and save the output to
   `$Evidence\cad-hashes-after.txt`.
4. **PASS** only if the N3-equivalent checks pass and the before and after
   hashes are identical.
5. For the private 2026-09-26 artifacts, the expected layer names, color
   indexes and linetype come from that run's private `mapping_report.csv`.
   They are not in any public record and must be supplied by the owner. The
   expected hash is the one recorded at export time.

### N5. LandXML TIN Full Import (gate 542-4)

1. Start a new drawing from the blank template. Set the zone exactly as in
   N1.2 and save it as `$Evidence\tin-blank.dwg`.
2. Go to Insert > LandXML and select `tin_surface.xml`. Under Edit LandXML
   Settings > Import tab, record the surface import mode. It must be **Full
   Import**. Record the units shown.
3. Import. In Prospector > Surfaces, record the surface name. Under Surface
   Properties > Statistics, record General (minimum and maximum elevation)
   and TIN (number of points and number of triangles).
4. **PASS** only if all of the following hold:
   - The surface is named `AutoGIS_Fixture_TIN`.
   - It has 9 points and 8 triangles.
   - Elevations run from 3200.0 to 3210.0 ft.
   - The extents are E 1968500-1968700 and N 500000-500200.
5. For the private TIN files (see 542-4), record text only, and say which
   file was imported:
   - **2026-07-18 `tin_surface_zconv.xml`:** surface
     `AutoGIS_QA_Surface_ftconv`, 262,302 points, about 524,372 triangles,
     elevations about 3248.03-3458.01 ft.
   - **2026-09-26 fresh export:** 262,302 points and 524,372 triangles. The
     file name, surface name and elevation range are not in any public record
     and must be supplied by the owner.
6. Close without saving. The owner answers the prompt.

### N6. Freeze and independent review (gate 542-5)

1. Write `Get-FileHash` output for every file in `$Evidence` to
   `$Evidence\FROZEN-SHA256.txt`. After that, nothing in the folder changes.
2. A reviewer who did not operate N1-N5 checks each step's PASS criterion
   against the frozen evidence and records `step | verdict | reason`.
3. Post only sanitized text values (counts, settings, layer table, hashes) to
   #542 and #238. Close #238 only if the owner accepts every gate. If a
   defect is demonstrated, fix it through a reviewed PR first.
