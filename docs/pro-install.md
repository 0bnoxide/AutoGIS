# Installing the AutoGIS toolbox into ArcGIS Pro

The `.pyt` toolbox (`autogis/adapters/toolbox.pyt`) is a thin GUI marshaller
over the installed `autogis` package. It does **not** use a `sys.path` hack to
find the core — instead you install `autogis` into a clone of the ArcGIS Pro
Python environment so `import autogis...` resolves normally.

## 1. Clone the Pro Python environment

ArcGIS Pro ships a managed conda env named `arcgis-pro-py3` (the interpreter
is `arcgispro-py3`). Never install into the default env — clone it first so
Pro's baseline stays intact.

From the **Python Command Prompt** that ships with Pro (or via `conda`):

```bash
conda create --clone arcgispro-py3 --name autogis-py3
proswap autogis-py3          # make the clone the active Pro env
```

(`proswap` is the Pro-bundled helper; alternatively switch the active env via
Pro → Settings → Package Manager → Environments.)

## 2. Install autogis editable into the clone

With the cloned env active, install this repo in editable mode so code edits
are picked up without reinstalling:

```bash
conda activate autogis-py3        # if not already active
cd /path/to/AutoGIS
pip install -e .
```

Verify the core imports with neither `arcgis` nor `arcpy` required:

```bash
python -c "from autogis.adapters import toolbox_core; print('ok')"
```

If you need the cloud (`arcgis`) extra for AGOL harvesting outside Pro:

```bash
pip install -e ".[cloud]"
```

`arcpy` is **not** a pip dependency — it ships with Pro and is detected at
runtime. The LOCAL tools (2–8) only run inside Pro.

## 3. Add the toolbox to a Pro project

In the **Catalog** pane: right-click **Toolboxes → Add Toolbox**, browse to
`autogis/adapters/toolbox.pyt`, and select it. The **AutoGIS Suite** toolbox
(alias `autogis`) appears with its tool(s), e.g. **Harvest Attachments**.

## 4. Toolbox cache / reload gotcha

ArcGIS Pro **caches** loaded Python toolboxes. After editing the `.pyt` or any
imported `autogis` module, the running Pro process will keep executing the
stale, cached code. To reload:

- **Edited the `.pyt` itself** (params, labels, `execute` body): right-click
  the toolbox in Catalog → **Refresh**. Often enough on its own.
- **Edited an imported `autogis` module** (e.g. `toolbox_core.py`,
  anything under `autogis.core`): Pro will not re-import an already-imported
  module. **Restart ArcGIS Pro** to pick up the change. A toolbox Refresh
  alone does *not* re-import already-loaded Python modules.

When in doubt after an import-graph change, restart Pro — it is the only
reliable way to clear cached `autogis.*` modules.

## 5. Assess Surface Accuracy (optional, draft)

Use the **two-wheel** path below in place of step 2 for this tool. Keep an existing
editable setup in its own clone. Never mix a different checkout's toolbox with
installed code. The approved standalone `SurfaceAccuracy.pyt` remains usable
without AutoGIS. The two tools share the standalone engine and its native Assess
controls. **Compare Drone Surfaces** still computes change between surfaces.

### Prepare a private pair

From the reviewed AutoGIS source directory use a development Python with
setuptools, wheel and pip already installed. Set `$source` to the authorized
local standalone Git repository and `$build` to a fresh private build directory
outside that repository. Use PowerShell.

```powershell
python -m tools.build_surface_accuracy $source "$build\engine"
if ($LASTEXITCODE) { throw "Engine build failed" }
python -m pip wheel . --no-index --no-deps --no-build-isolation --no-cache-dir -w "$build\app"
if ($LASTEXITCODE) { throw "AutoGIS build failed" }
$app = (Get-ChildItem "$build\app\autogis-*.whl").FullName
$engine = (Get-ChildItem "$build\engine\autogis_surface_accuracy_engine-0.9.1-*.whl").FullName
$verify = (Resolve-Path tools\verify_surface_install.py).Path
$appHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $app).Hash
$engineHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $engine).Hash
git rev-parse HEAD
$appHash
$engineHash
```

The builder reads immutable Git objects at tag `v0.9.1`, commit
`d36620c5821530938ae565ee767412e5a48e593b`. It verifies the package and native
binding against SHA-256 `42f873329b2f882c8476b56f1aa10e72c99f28572d5f2f813cc949ce4005339c`.
Record the reviewed Git revision, both wheel paths and SHA-256 values from the
trusted build together. Archive timestamps can vary. Keep the pair private.
The standalone repository grants no explicit public redistribution license.
See [ADR-0154](adr/0154-surface-accuracy-engine.md) for the release process.

### Install and check the entry point

Use an authorized, dedicated **clone** with an active Pro license, Python 3.11+
and AutoGIS base dependencies already present. Close Pro. Use the clone's
Python from outside both repositories. Keep the approved absolute paths, digests
and verifier from the reviewed checkout above. Check the interpreter before
installing. These offline commands update only the two selected packages.

The AutoGIS candidate `0.1.1rc2` supersedes `0.1.1rc1` and `0.1.0`. Pip can
retain a different wheel with the same version even when given the correct
file. If either installed version already matches but came from a different
build, start with a clean authorized clone. Give future changed builds distinct
versions. Keep the default Pro environment unchanged.

```powershell
python -I -c "import sys,arcpy; print(sys.executable, arcpy.GetInstallInfo()['Version'])"
if ($LASTEXITCODE) { throw "Check the Pro interpreter" }
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $app).Hash -ne $appHash -or
    (Get-FileHash -Algorithm SHA256 -LiteralPath $engine).Hash -ne $engineHash) {
    throw "The wheel pair differs from the approved build"
}
python -I -m pip install --upgrade --no-index --no-deps $app $engine
if ($LASTEXITCODE) { throw "Wheel installation failed" }
python -I -B $verify $app $appHash $engine $engineHash
if ($LASTEXITCODE) { throw "Wheel verification failed. Stop and check the clone and build receipts." }
```

The fresh process checks both versions, hashes, pip local archive receipts,
installed package files, import origins, the pinned engine digest, 31 parameters
and native registration of both tools. Missing receipts, extra Python modules
and mismatched files block verification. Check the printed paths against the
selected clone. Restart Pro with
the clone selected and add the **printed toolbox.pyt** in Catalog. Open **AutoGIS
Suite → Assess Surface Accuracy**. The CLI command `autogis envmon assess-surface-accuracy`
points to the Pro tool. An absent, shadowed or mismatched companion blocks this
tool. Check the wheel pair, restart Pro and reopen the dialog. A successful
toolbox import or parameter probe alone does not verify an assessment.

NumPy, SciPy, Matplotlib and openpyxl are required. File rasters use GDAL with
`ExceptionMgr`. Direct LAS/LAZ and LAS datasets need PDAL and pyproj.
TIN and LAS dataset extraction require an available 3D Analyst license.
Raster and direct LAS/LAZ sampling use no Spatial Analyst checkout.

### Supply observations and interpret results

* Use original, unrounded observations. Choose **PNEZD** for
  `P1,1200,400000,100,CHK` and **PENZD** for `P1,400000,1200,100,CHK`.
  Both mean easting 400000 and northing 1200. No digit or RTK heuristic applies.
  For named CSV select **Header** and enter the actual names in
  `ID,X,Y,Z,description,cover` order, for example `Point,E,N,Elevation_ft`.
  For **Features** use `SurveyID,,,Elev` or choose geometry Z on a Z-enabled
  point class. Keep leading zeroes. Review every invalid row and reason.
* Supply the text XY WKID and confirm each height WKID and unit separately.
  A column name does not establish a datum. The synthetic example uses 26915
  for XY and 8228 with international ft for both heights. Use `usft` only
  for US survey feet. Missing or mismatched vertical references require
  correction or a supported, explicitly configured transformation. The engine
  rejects ambiguous or conflicting band units and honors both masks and NoData.
* Select nearest or bilinear raster sampling. TIN uses linear facets. Projected
  clouds default to class 2 and linear Delaunay interpolation with a 5 m maximum
  triangle edge. Tile larger inputs with overlap before the 1,000,000-return
  cap. LAS datasets with constraints are unsupported. Terrain samples use
  a configurable projected spacing and support a common reference surface.
* Choose existing scratch work and report folders outside all input datasets,
  including directory rasters and TINs. Avoid geodatabases and aliases into
  those folders. The adapter checks filesystem IDs for existing paths and
  their ancestors to catch alternate Windows names. If the volume supplies
  no usable file IDs, choose storage with verifiable identities.
  Set `AUTOGIS_RUN_HISTORY` to a separate ordinary `.csv` file
  in an existing folder or to `off`. The default is `run_history.csv` in the
  working directory. Both the supplied and resolved file must be CSV. This
  keeps reserved sidecars such as a referenced LAS file's future `.lasx` free
  even when the LAS dataset and its members have different names. Multiply
  linked files and nonempty files without the AutoGIS history header are
  refused. All destinations are checked before processing or history writes,
  including work and report folders when history is off.
  Open the returned manifest, log, geodatabase,
  layer files, PDF and workbook in the new run folder. A **PARTIAL** assessment
  needs review of every failed surface. The history status records the Pro
  call outcome. A call that produces results with warnings retains `success`
  under ADR-0068. Check `outputs.assessment_status` for completeness and
  `outputs.failed_surfaces` for the affected inputs and reasons. The history
  message also identifies partial results. An exception during execution
  records `error`. The adapter counts native pipeline warning events and
  retains their text in `outputs.warnings` when the pipeline fails. Validation
  can stop before the recorder starts, leaving no history row.
  Keep report files private because they include
  dataset paths and observations.
* Signed residual is surface Z minus surveyed Z. Absolute residual ≤0.25
  international ft passes the default point test. Overall acceptance needs
  separately declared criteria. Flagged rows remain included unless an exclusion
  has an ID and reason. Compare rankings only on common included IDs. With no
  common IDs there is no paired ranking. Formal ASPRS compliance is always
  **NOT EVALUABLE** in this release.

See [verification and limitations](qa/surface-accuracy.md) and the pinned
standalone README, `examples/acceptance.json`, `docs/METHODS.md` and
`docs/STANDARDS.md` for the complete JSON settings, thresholds and evidence.
