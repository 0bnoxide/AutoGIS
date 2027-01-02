"""#244: only a declared, source-stable EQuIS analysis ID may separate QC runs."""
from pathlib import Path

import openpyxl
import pytest
import yaml

import autogis
from autogis.core.common.qa import QACollector
from autogis.core.envmon.batch_workbook_importer import run_batch_import
from autogis.core.envmon.edd_profile import LabEDDProfile, validate_edd_profile
from tests.envmon.test_equis_timestamp_identity import _import, _keys, _workbook, _writer

WMRD = Path(autogis.__file__).parent / "config/lab_profiles/wmrd.yaml"
QC = "Env_QCResults"


@pytest.fixture
def profile(tmp_path):
    # Hypothetical lab extension. No stock WMRD header has this contract.
    data = yaml.safe_load(WMRD.read_text(encoding="utf-8"))
    data["columns"]["qc_run_id"] = "certified_run_id"
    path = tmp_path / "lab.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return LabEDDProfile.load(path)


def _export(tmp_path, *ids, result="97", analytical=False, **changes):
    sample = dict(sys_sample_code="S1", sys_loc_code="MW1",
                  sample_matrix_code="SOLID", sample_date="03/11/2025",
                  sample_source="Field", sample_type_code="N")
    test = dict(sys_sample_code="S1", lab_anl_method_name="8081",
                fraction="Total", column_number="NA", test_type="INITIAL")
    batch = dict(test, test_batch_type="Analysis", test_batch_id="B1")
    row = dict(test, chemical_name="Synthetic", basis="Dry", dilution_factor="1",
               result_value=result, result_unit="%", result_type_code="SUR",
               analysis_date="03/17/2025 09:14", qc_spike_recovery=result)
    row.update(changes)
    rows = [dict(row, certified_run_id=i) for i in ids]
    if analytical:
        rows.append(dict(row, result_type_code="TRG"))
    return _workbook(tmp_path, {"Sample_v1": [sample], "TestResultQC_v1": rows,
                                "Batch_v1": [batch]},
                     headers={"certified_run_id": "#Certified_Run_ID"})


def test_equal_recoveries_reordered_subsets_and_revised_exports(tmp_path, monkeypatch, profile):
    stored, batches = _writer(monkeypatch)
    expected = ("SITE", "SOIL", "B1", "S1", "SURROGATE", "SYNTHETIC", "TOTAL", "8081")
    for ids, result, new in [
        (["A17"], "97", 1), (["A18", "A17"], "97", 1),
        (["A17", "A18"], "97", 0), (["A18"], "96", 0),
    ]:
        path = _export(tmp_path, *ids, result=result)
        keys, qa = _keys(path, profile)
        assert not qa.has_blocking()
        assert keys == [(*expected, f"1|INITIAL|DRY|RUN={i}") for i in ids]
        _import(path, profile, QACollector())
        status, counts = batches[-1]
        assert status == "PASS"
        assert (counts["qc_results"], counts["qc_skipped"]) == (new, len(ids) - new)
    assert len(stored[QC]) == 2


def test_unmapped_wmrd_blocks_even_with_different_ids(tmp_path, monkeypatch):
    stored, batches = _writer(monkeypatch)
    qa = QACollector()
    _import(_export(tmp_path, "A17", "A18"), LabEDDProfile.load(WMRD), qa)
    assert not stored and batches[0][0] == "ERROR"
    assert any(r.category == "edd_key_collision" for r in qa.records)


@pytest.mark.parametrize("bad", [None, "", " NA ", "bad|id", 17, True, "=ROW()"])
def test_unproven_or_mixed_ids_block_every_append(tmp_path, monkeypatch, profile, bad):
    path = _export(tmp_path, "A17", bad, analytical=True)
    stored, batches = _writer(monkeypatch)
    qa = QACollector()
    _import(path, profile, qa)
    assert not stored and batches[0][0] == "ERROR"
    assert not any(batches[0][1].values())
    assert any(r.category == "equis_invalid_qc_run_id" and r.source_row == 3
               for r in qa.records)


@pytest.mark.parametrize("ids,category", [
    (["A17", "A17"], "edd_key_collision"),
    (["A17", "a17"], "edd_key_collision"),
    (["X" * 47], "edd_key_too_long"),
])
def test_collision_and_length_guards_still_abort(tmp_path, monkeypatch, profile, ids, category):
    stored, batches = _writer(monkeypatch)
    qa = QACollector()
    _import(_export(tmp_path, *ids, analytical=True), profile, qa)
    assert not stored and batches[0][0] == "ERROR"
    assert any(r.category == category for r in qa.records)


def test_analytical_key_unchanged_and_exact_width_qc_allowed(tmp_path, monkeypatch, profile):
    stored, batches = _writer(monkeypatch)
    _import(_export(tmp_path, "X" * 46, analytical=True), profile, QACollector())
    assert batches[0][0] == "PASS"
    assert len(next(iter(stored[QC]))[-1]) == 64
    assert next(iter(stored["Env_AnalyticalResults"]))[-1] == "1|INITIAL|DRY|8081"


@pytest.mark.parametrize("column", [None, True, ["certified_run_id"], "__sheet_row",
                                    "analysis_date", "result_value", "lab_sample_id",
                                    "qc_dup_spike_recovery", "test_batch_id"])
def test_profile_rejects_unsafe_mapping_at_validation_and_import(
        tmp_path, monkeypatch, profile, column):
    profile.columns["qc_run_id"] = column
    qa = QACollector()
    validate_edd_profile(profile, qa)
    assert qa.has_blocking()
    stored, batches = _writer(monkeypatch)
    _import(_export(tmp_path, "A17"), profile, QACollector())
    assert not stored and batches[0][0] == "ERROR"


@pytest.mark.parametrize("run_id", [None, "A17"])
def test_batch_csv_cannot_project_opted_in_qc_as_analytical(tmp_path, profile, run_id):
    path = _export(tmp_path, run_id, analytical=True)
    result = run_batch_import([dict(workbook_path=str(path), profile_path=str(profile.path),
                                    site_id="SITE")])
    assert result.manifest[0].Status == "ERROR"
    assert not result.all_results and not result.all_samples
    if run_id:
        assert "import-edd" in result.manifest[0].ErrorSummary
    else:
        assert any(r.category == "equis_invalid_qc_run_id" for r in result.qa.records)


@pytest.mark.parametrize("duplicate", [True, False])
def test_run_id_must_be_one_direct_result_header(tmp_path, monkeypatch, profile, duplicate):
    path = _export(tmp_path, "A17")
    wb = openpyxl.load_workbook(path)
    ws = wb[profile.result_sheet]
    if duplicate:
        ws.cell(1, ws.max_column + 1, "certified_run_id")
        ws.cell(2, ws.max_column, "A18")
    else:
        ws.delete_cols(ws.max_column)
        sample = wb[profile.sample_sheet]
        sample.cell(1, sample.max_column + 1, "certified_run_id")
        sample.cell(2, sample.max_column, "A17")
    wb.save(path)
    wb.close()
    stored, batches = _writer(monkeypatch)
    _import(path, profile, QACollector())
    assert not stored and batches[0][0] == "ERROR"


def test_stock_xls_lacks_certified_field(monkeypatch, profile):
    path = Path(__file__).parents[1] / "fixtures/wmrd_equis_fixture.xls"
    stored, batches = _writer(monkeypatch)
    qa = QACollector()
    _import(path, profile, qa)
    assert not stored and batches[0][0] == "ERROR"
    assert any(r.category == "equis_invalid_qc_run_id" for r in qa.records)


@pytest.mark.parametrize("conflict", ["aliases", "recipe", "format", "test_sheet"])
def test_bad_profile_cannot_bypass_fold(tmp_path, monkeypatch, profile, conflict):
    if conflict == "aliases":
        profile.source_aliases["result_value"] = "certified_run_id"
    elif conflict == "recipe":
        profile.columns["dilution_factor"] = "dilution_factor"
    elif conflict == "format":
        profile.format = "flat_csv"
    else:
        profile.test_sheet = "Test"
    stored, batches = _writer(monkeypatch)
    qa = QACollector()
    _import(_export(tmp_path, "A17"), profile, qa)
    assert not stored and batches[0][0] == "ERROR"
    assert any(r.category == "equis_invalid_qc_run_id" for r in qa.records)
