"""EQuIS v1 family EDD reader (Step 3 slice 1 of the ingestion program).

Joins the three-sheet EQuIS shape (sample + result/QC + batch) into flat row
dicts with synthesized ``__equis_*`` columns — transform logic here,
column->canonical mapping in the profile YAML (ADR-0080 pattern). Lab-QC rows
(LAB-source samples, surrogate rows) are tagged ``__equis_stream="qc"`` and
forked by run_edd_import into Env_QCResults.

Column constants target the EQuIS v1 dialect family (wmrd/epar4/nysdec) —
verified against the real B25030623 WMRD export 2026-07-10.

Spec: docs/superpowers/specs/2026-07-10-edd-step3-equis-wmrd-design.md.
arcpy-free; xlrd/openpyxl are lazy-imported in the sheet loaders only.
"""
from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Optional

from ..common.qa import QACollector, SEV_ERROR, SEV_WARNING
from ..common.units import UnitError, convert

# EQuIS v1 family column names (TestResultQC_v1 / Sample_v1 / Batch_v1).
_COL_METHOD = "lab_anl_method_name"
_COL_FRACTION = "fraction"
_COL_COLUMN_NUM = "column_number"
_COL_TEST_TYPE = "test_type"
_COL_RESULT = "result_value"
_COL_RESULT_TYPE = "result_type_code"
_COL_DETECT_FLAG = "detect_flag"
_COL_REPORTABLE = "reportable_result"
_COL_DILUTION = "dilution_factor"
_COL_BASIS = "basis"
_COL_RESULT_UNIT = "result_unit"
_COL_LIMIT_UNIT = "detection_limit_unit"
_COL_MDL = "method_detection_limit"
_COL_RL = "reporting_detection_limit"
_COL_QL = "quantitation_limit"
_COL_QUAL_LAB = "lab_qualifiers"
_COL_QUAL_VAL = "validator_qualifiers"
_COL_QUAL_INT = "interpreted_qualifiers"
_COL_SAMPLE_TYPE = "sample_type_code"
_COL_SAMPLE_SOURCE = "sample_source"
_COL_BATCH_TYPE = "test_batch_type"
_COL_BATCH_ID = "test_batch_id"
_COL_ANALYSIS_DATE = "analysis_date"
_COL_ANALYSIS_TIME = "analysis_time"

# These include raw synthesis inputs that aren't named in a profile's columns.
EQUIS_READER_INPUTS = frozenset({
    _COL_METHOD, _COL_FRACTION, _COL_COLUMN_NUM, _COL_TEST_TYPE, _COL_RESULT,
    _COL_RESULT_TYPE, _COL_DETECT_FLAG, _COL_REPORTABLE, _COL_DILUTION,
    _COL_BASIS, _COL_RESULT_UNIT, _COL_LIMIT_UNIT, _COL_MDL, _COL_RL, _COL_QL,
    _COL_QUAL_LAB, _COL_QUAL_VAL, _COL_QUAL_INT, _COL_SAMPLE_TYPE,
    _COL_SAMPLE_SOURCE, _COL_BATCH_TYPE, _COL_BATCH_ID, _COL_ANALYSIS_DATE,
    _COL_ANALYSIS_TIME, "lab_sample_id", "qc_spike_recovery",
})
_INVALID_QC_RUN = "equis_invalid_qc_run_id"


def _get(row: dict, col: str) -> str:
    val = row.get(col)
    return "" if val is None else str(val).strip()


def _na(val: str) -> str:
    """WMRD uses literal 'NA' as its null in run discriminators."""
    return "" if val.upper() == "NA" else val


def _norm_header(text: str) -> str:
    """R2: casefold + strip ONE leading '#' (the template 'not uploaded'
    marker). No-op for the real WMRD export (lowercase, plain headers)."""
    text = text.strip()
    if text.startswith("#"):
        text = text[1:]
    return text.casefold()


def read_equis_xls(path: Path, profile,
                   qa: Optional[QACollector] = None) -> list[dict]:
    """Read an EQuIS EDD (.xls via xlrd, .xlsx via openpyxl — R1) and return
    transformed flat row dicts. The format id stays ``equis_xls``; the
    profile key, not the extension, selects this reader."""
    qa = qa if qa is not None else QACollector()
    path = Path(path)
    loader = (_load_xlsx_sheets if path.suffix.casefold() == ".xlsx"
              else _load_xls_sheets)
    run_column = profile.qc_run_column(qa)
    if run_column is None:
        return []
    timestamp_columns = _timestamp_columns(
        {_COL_ANALYSIS_DATE, _COL_ANALYSIS_TIME}, profile.source_aliases)
    sheets = loader(path, [profile.sample_sheet, profile.result_sheet,
                           profile.batch_sheet, profile.test_sheet],
                    timestamp_columns if profile.test_sheet else (), run_column, qa)
    return transform_equis_sheets(sheets.get(profile.sample_sheet, []),
                                  sheets.get(profile.result_sheet, []),
                                  sheets.get(profile.batch_sheet, []),
                                  profile, qa,
                                  test_rows=sheets.get(profile.test_sheet, []))


def _ambiguous_headers(headers, sheet, qa) -> bool:
    # Duplicate routing or join columns can hide a QC row before ID validation.
    names = [h for h in headers if h]
    if len(names) == len(set(names)):
        return False
    qa.add(SEV_ERROR, _INVALID_QC_RUN, "Duplicate normalized EQuIS headers.",
           source_sheet=sheet, source_row=1)
    return True


def _load_xls_sheets(path: Path, names: list[str],
                     timestamp_columns=(), run_column="", qa=None) -> dict[str, list[dict]]:
    import xlrd  # required dep, lazy so nothing else pays the import
    wb = xlrd.open_workbook(str(path))
    out: dict[str, list[dict]] = {}
    for name in names:
        if not name:
            continue
        sheet = wb.sheet_by_name(name)
        if sheet.nrows == 0:
            out[name] = []
            continue
        first = sheet.row(0)
        headers = [_norm_header(_cell_text(c, wb.datemode)) for c in first]
        if run_column and _ambiguous_headers(headers, name, qa):
            return {}
        run_index = headers.index(run_column) if run_column and run_column in headers else None
        if run_index is not None and first[run_index].ctype != xlrd.XL_CELL_TEXT:
            qa.add(SEV_ERROR, _INVALID_QC_RUN, "Expected a literal text run ID header.",
                   source_sheet=name, source_row=1)
            return {}
        rows = []
        for r in range(1, sheet.nrows):
            issues = {}
            cells = sheet.row(r)
            for h, c in zip(headers, cells):
                if h in timestamp_columns and c.ctype == xlrd.XL_CELL_DATE:
                    value = xlrd.xldate_as_datetime(c.value, wb.datemode)
                    if c.value < 1:
                        issues[h] = "BIFF timestamp has time-origin or sub-minute precision"
                    else:
                        try:
                            expected = xlrd.xldate.xldate_from_date_tuple(
                                (value.year, value.month, value.day), wb.datemode)
                            expected += (value.hour * 60 + value.minute) / 1440
                            if value.second or value.microsecond or c.value != expected:
                                issues[h] = "BIFF timestamp has sub-minute precision"
                        except xlrd.xldate.XLDateError:
                            issues[h] = "BIFF timestamp origin cannot be verified"
            row = {h: _cell_text(c, wb.datemode)
                   for h, c in zip(headers, cells) if h}
            # Coercion can erase leading zeros or round a numeric lab ID.
            if run_index is not None and cells[run_index].ctype != xlrd.XL_CELL_TEXT:
                row.pop(run_column)
            if timestamp_columns:
                row["__equis_timestamp_issues"] = issues
            row["__sheet_row"] = r + 1   # 1-based, header = row 1
            rows.append(row)
        out[name] = rows
    return out


def _load_xlsx_sheets(path: Path, names: list[str],
                      timestamp_columns=(), run_column="", qa=None) -> dict[str, list[dict]]:
    import openpyxl  # required dep, lazy (R1)
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        out: dict[str, list[dict]] = {}
        for name in names:
            if not name:
                continue
            rows_iter = wb[name].iter_rows(values_only=True)
            first = next(rows_iter, None)
            if first is None:
                out[name] = []
                continue
            headers = [_norm_header(_xlsx_cell_text(v)) for v in first]
            if run_column and _ambiguous_headers(headers, name, qa):
                return {}
            identity_columns = {openpyxl.utils.get_column_letter(col)
                                for col, h in enumerate(headers, start=1)
                                if h in timestamp_columns or (run_column and h == run_column)}
            raw = (_xlsx_timestamp_sources(path, {name: identity_columns},
                                           include_header=bool(run_column))
                   if identity_columns else {})
            proof = raw.get(name) or {}
            shared = _shared_run_ids(path, proof) if run_column else {}
            run_index = headers.index(run_column) if run_column and run_column in headers else None
            if run_index is not None:
                letter = openpyxl.utils.get_column_letter(run_index + 1)
                if not _literal_run_text(first[run_index], proof.get(f"{letter}1"), shared):
                    qa.add(SEV_ERROR, _INVALID_QC_RUN, "Expected a literal text run ID header.",
                           source_sheet=name, source_row=1)
                    return {}
            rows = []
            for r, values in enumerate(rows_iter, start=2):
                issues = ({h: "Timestamp package source proof is unavailable"
                           for h in headers if h in timestamp_columns}
                          if identity_columns and raw.get(name) is None else {})
                for col, (h, v) in enumerate(zip(headers, values), start=1):
                    if h in timestamp_columns:
                        coordinate = f"{openpyxl.utils.get_column_letter(col)}{r}"
                        source = proof.get(coordinate)
                        # data_only maps uncached formulas to None. Their
                        # nonblank source must not become a genuine blank key.
                        issue = ""
                        if source and source[2] and (
                                source[1] is None or not source[1].strip()
                                or v is None or isinstance(v, str) and not v.strip()):
                            issue = "Timestamp formula has no usable cached value"
                        elif isinstance(v, (datetime.date, datetime.time)):
                            issue = _xlsx_timestamp_issue(v, source, wb.epoch)
                        if issue:
                            issues[h] = issue
                row = {h: _xlsx_cell_text(v)
                       for h, v in zip(headers, values) if h}
                if run_index is not None and run_column in row and not _literal_run_text(
                        values[run_index], proof.get(f"{letter}{r}"), shared):
                    row.pop(run_column)
                if timestamp_columns:
                    row["__equis_timestamp_issues"] = issues
                row["__sheet_row"] = r
                rows.append(row)
            out[name] = rows
        return out
    finally:
        wb.close()


def _literal_run_text(value, source, shared) -> bool:
    if not isinstance(value, str) or not source or source[2]:
        return False
    return source[0] == "inlineStr" or (source[0] == "s" and shared.get(source[1]) == value)


def _shared_run_ids(path: Path, proof: dict) -> dict[str, str]:
    """Compare the original text because openpyxl strips x005F_ from shared strings."""
    import xml.etree.ElementTree as ET
    from zipfile import ZipFile

    from openpyxl.cell.text import Text
    from openpyxl.xml.constants import SHARED_STRINGS, SHEET_MAIN_NS

    needed = {index for kind, index, _ in proof.values() if kind == "s"}
    if not needed:
        return {}
    with ZipFile(path) as archive:
        manifest = ET.fromstring(archive.read("[Content_Types].xml"))
        parts = [p.attrib["PartName"].lstrip("/") for p in manifest
                 if p.get("ContentType") == SHARED_STRINGS and p.get("PartName")]
        if len(parts) != 1 or parts[0] not in archive.namelist():
            return {}
        strings = {}
        with archive.open(parts[0]) as stream:
            entries = (node for _, node in ET.iterparse(stream)
                       if node.tag == f"{{{SHEET_MAIN_NS}}}si")
            for index, node in enumerate(entries):
                if str(index) in needed:
                    strings[str(index)] = Text.from_tree(node).content
                node.clear()
        return strings


def _xlsx_timestamp_sources(path: Path, columns: dict[str, set[str]],
                            *, include_header=False) -> dict:
    """Stream only identity-cell proof from the actual OPC worksheet parts."""
    import posixpath
    import xml.etree.ElementTree as ET
    from zipfile import BadZipFile, ZipFile
    out = dict.fromkeys(columns)
    try:
        with ZipFile(path) as archive:
            ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            relationship = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            book_part = _xlsx_workbook_part(archive)
            directory, filename = posixpath.split(book_part)
            rels_part = posixpath.join(directory, "_rels", filename + ".rels")
            relations = [r for r in ET.fromstring(archive.read(rels_part))
                         if r.attrib.get("TargetMode") != "External"]
            targets = {r.attrib["Id"]: r.attrib["Target"] for r in relations}
            if len(targets) != len(relations):
                return out
            book = ET.fromstring(archive.read(book_part))
            sheets = book.findall("m:sheets/m:sheet", ns)
            names = [s.attrib["name"] for s in sheets]
            if len(names) != len(set(names)):
                return out
            for sheet in sheets:
                name = sheet.attrib["name"]
                if name not in columns:
                    continue
                target = targets.get(sheet.attrib.get(relationship))
                if target is None:
                    continue
                member = (target.lstrip("/") if target.startswith("/") else
                          posixpath.normpath(posixpath.join(directory, target)))
                out[name] = _stream_timestamp_cells(archive, member, columns[name], include_header)
    except (BadZipFile, KeyError, ET.ParseError, OSError, ValueError):
        return dict.fromkeys(columns)
    return out


def _xlsx_workbook_part(archive) -> str:
    import posixpath
    import xml.etree.ElementTree as ET
    root_rels = ET.fromstring(archive.read("_rels/.rels"))
    workbooks = [r.attrib["Target"].lstrip("/") for r in root_rels
                 if r.attrib.get("Type", "").endswith("/officeDocument")
                 and r.attrib.get("TargetMode") != "External"]
    if len(workbooks) != 1:
        raise ValueError("Ambiguous workbook package relationship")
    book_part = posixpath.normpath(workbooks[0])
    workbook_types = {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
        "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
        "application/vnd.ms-excel.template.macroEnabled.main+xml"}
    content_types = ET.fromstring(archive.read("[Content_Types].xml"))
    declared = [p.attrib.get("PartName", "").lstrip("/") for p in content_types
                if p.attrib.get("ContentType") in workbook_types]
    if declared != [book_part]:
        raise ValueError("Workbook relationship disagrees with content types")
    return book_part


def _stream_timestamp_cells(archive, member: str, columns: set[str], include_header=False) -> dict | None:
    import xml.etree.ElementTree as ET
    from openpyxl.utils.cell import column_index_from_string, get_column_letter
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    proof = {}
    with archive.open(member) as stream:
        container = None
        row_index = column_index = 0
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start" and element.tag == f"{{{ns['m']}}}sheetData":
                container = element
            elif event == "start" and element.tag == f"{{{ns['m']}}}row":
                declared_row = element.attrib.get("r")
                if declared_row is not None and not re.fullmatch(r"[1-9][0-9]*", declared_row):
                    return None
                row_index = int(declared_row) if declared_row is not None else row_index + 1
                column_index = 0
            elif event == "end" and element.tag == f"{{{ns['m']}}}c":
                coordinate = element.attrib.get("r")
                if coordinate is None:
                    # Public XLSX decoding infers omitted coordinates from
                    # the preceding cell column and the current row position.
                    column_index += 1
                else:
                    match = re.fullmatch(r"([A-Z]+)([1-9][0-9]*)", coordinate)
                    if match is None or int(match[2]) != row_index:
                        return None
                    column_index = column_index_from_string(match[1])
                column = get_column_letter(column_index)
                coordinate = f"{column}{row_index}"
                if column in columns and (include_header or row_index > 1):
                    if include_header and coordinate in proof:
                        return None
                    proof[coordinate] = (element.attrib.get("t", "n"),
                                         element.findtext("m:v", None, ns),
                                         element.find("m:f", ns) is not None)
                element.clear()
            elif event == "end" and element.tag == f"{{{ns['m']}}}row":
                element.clear()
                if container is not None:
                    container.remove(element)
    return proof


def _xlsx_timestamp_issue(value, source, epoch) -> str:
    from decimal import Decimal, InvalidOperation
    from openpyxl.utils.datetime import to_excel
    if isinstance(value, (datetime.datetime, datetime.time)) and (
            value.second or value.microsecond or value.tzinfo is not None):
        return "Timestamp has seconds, fractions or a timezone"
    if source is None or source[1] is None:
        return "Timestamp source precision cannot be verified"
    kind, raw = source[:2]
    if kind == "n":
        # Accept only the exact minute serialization, never a tolerance that
        # could hide source fractions rounded away by the spreadsheet decoder.
        expected = Decimal(format(to_excel(value, epoch), ".16g"))
        try:
            if Decimal(raw) == expected:
                return ""
        except InvalidOperation:
            pass
    elif kind == "d" and re.fullmatch(re.escape(value.isoformat()) + r"(?:\.0+)?", raw):
        return ""
    return "Timestamp source has unsupported or unverifiable precision"


def _xlsx_cell_text(value) -> str:
    """Normalize one openpyxl cell value to the same text contract as
    _cell_text: dates -> %m/%d/%Y [%H:%M], times -> %H:%M, int-valued floats
    without the .0 artifact, everything else stripped str."""
    import datetime
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        return (value.strftime("%m/%d/%Y %H:%M")
                if (value.hour or value.minute)
                else value.strftime("%m/%d/%Y"))
    if isinstance(value, datetime.date):
        return value.strftime("%m/%d/%Y")
    if isinstance(value, datetime.time):
        return value.strftime("%H:%M")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _cell_text(cell, datemode: int) -> str:
    """Normalize one xlrd cell to text: BIFF dates -> ISO, int-valued floats
    without the .0 artifact, everything else stripped str."""
    import xlrd
    if cell.ctype == xlrd.XL_CELL_DATE:
        dt = xlrd.xldate_as_datetime(cell.value, datemode)
        return dt.strftime("%m/%d/%Y %H:%M") if (dt.hour or dt.minute) \
            else dt.strftime("%m/%d/%Y")
    if cell.ctype == xlrd.XL_CELL_NUMBER and float(cell.value).is_integer():
        return str(int(cell.value))
    if cell.ctype == xlrd.XL_CELL_EMPTY:
        return ""
    return str(cell.value).strip()


def _apply_source_aliases(rows: list[dict], aliases: dict[str, str]) -> None:
    """R3: bridge a dialect's renamed source columns onto the EQuIS names the
    ``_COL_*`` synthesis rules read. The source key is kept — profile
    ``columns:`` maps may still reference it. Applied after R2 (keys are
    already casefolded), before any synthesis."""
    for row in rows:
        for src, dst in aliases.items():
            if src in row and dst not in row:
                row[dst] = row[src]


def _test_key(row: dict, sample_id: str) -> tuple:
    """R4: 7-column composite key for test-sheet join: sample, method, date,
    time, fraction, column, test_type (casefolded)."""
    return (sample_id, _get(row, _COL_METHOD),
            _get(row, _COL_ANALYSIS_DATE), _get(row, _COL_ANALYSIS_TIME),
            _get(row, _COL_FRACTION), _get(row, _COL_COLUMN_NUM),
            _get(row, _COL_TEST_TYPE).casefold())


# Columns already pinned by _test_key — excluded from the payload compare so a
# benign test_type case variant ('initial' vs 'INITIAL', which _test_key
# casefolds together) is not misread as a conflicting duplicate (PR #253).
_TEST_KEY_COLS = frozenset({_COL_METHOD, _COL_ANALYSIS_DATE, _COL_ANALYSIS_TIME,
                            _COL_FRACTION, _COL_COLUMN_NUM, _COL_TEST_TYPE})


def _test_payload(row: dict) -> dict:
    """Fields of a test-sheet row NOT already fixed by ``_test_key`` — the
    content merged under each result row. Compared to tell a benign exact
    duplicate from a real conflict when two rows share the same key; key
    columns are excluded so their case/format has no vote (PR #253)."""
    return {k: v for k, v in row.items()
            if not k.startswith("__") and k not in _TEST_KEY_COLS}


def transform_equis_sheets(sample_rows: list[dict], result_rows: list[dict],
                           batch_rows: list[dict], profile,
                           qa: QACollector,
                           test_rows: Optional[list[dict]] = None) -> list[dict]:
    """Join + synthesize; returns flat rows, QC rows tagged __equis_stream."""
    test_rows = test_rows or []
    run_column = profile.qc_run_column(qa)
    if run_column is None:
        return []
    if profile.source_aliases:
        for rows in (sample_rows, result_rows, batch_rows, test_rows):
            _apply_source_aliases(rows, profile.source_aliases)
    if profile.test_sheet:
        for sheet, rows in ((profile.sample_sheet, sample_rows),
                            (profile.test_sheet, test_rows),
                            (profile.result_sheet, result_rows)):
            for row in rows:
                _validate_run_timestamp(row, sheet, profile, qa)
    sample_index = {}
    for s in sample_rows:
        key = profile.resolve_column(s, "sample_id")
        if key:
            prior = sample_index.get(key)
            if run_column and prior is not None and any(
                    prior.get(k) != s.get(k) for k in prior.keys() | s.keys()
                    if k != "__sheet_row"):
                qa.add(SEV_ERROR, _INVALID_QC_RUN,
                       "Conflicting sample rows make QC run identity ambiguous.",
                       source_sheet=profile.sample_sheet, source_row=s.get("__sheet_row"))
            sample_index[key] = s

    # (sample, method, fraction, column, test_type) -> {"prep": id, ...}
    # test_type is casefolded: the real WMRD export carries "initial" on
    # Batch_v1 vs "INITIAL" on TestResultQC_v1 (verified against the real
    # B25030623 export 2026-07-10) — case carries no meaning here, and a
    # case-sensitive join flooded every row with equis_missing_batch.
    # Batch type keys are also casefolded to handle NYSDEC's uppercase PREP/ANALYSIS
    # and Mining's enum records.
    # R6: NYSDEC's Batch_v5 adds analysis_date to the 5-column composite;
    # WMRD's 5-column join is byte-identical when the column is absent.
    join_date = bool(batch_rows and _COL_ANALYSIS_DATE in batch_rows[0]
                     and result_rows and _COL_ANALYSIS_DATE in result_rows[0])
    batch_index: dict[tuple, dict] = {}
    for b in batch_rows:
        key = (_get_sample_id(b, profile), _get(b, _COL_METHOD),
               _get(b, _COL_FRACTION), _get(b, _COL_COLUMN_NUM),
               _get(b, _COL_TEST_TYPE).casefold()) \
            + ((_get(b, _COL_ANALYSIS_DATE),) if join_date else ())
        batches = batch_index.setdefault(key, {})
        kind = _get(b, _COL_BATCH_TYPE).casefold()
        batch_id = _get(b, _COL_BATCH_ID)
        if run_column and kind == "analysis" and batches.get(kind, batch_id) != batch_id:
            qa.add(SEV_ERROR, _INVALID_QC_RUN,
                   "Conflicting analysis batches would change the QC key with row order.",
                   source_sheet=profile.batch_sheet, source_row=b.get("__sheet_row"))
        batches[kind] = batch_id

    # R4 (ADR-0090): epar4 splits Test and Result into two sheets sharing a
    # 7-column composite; index the test sheet and merge under each result
    # row. fraction is the post-alias name (total_or_dissolved bridged by R3).
    # Two test rows sharing the composite but carrying conflicting content
    # (e.g. dilution 1 vs 5) would let file order pick which dilution/prep
    # metadata rides a frozen key — a blocking, batch-gated collision, not a
    # silent last-write-wins (PR #253; precedent ADR-0084 key-collision guard).
    test_index: dict[tuple, dict] = {}
    for t in test_rows:
        key = _test_key(t, _get_sample_id(t, profile))
        prior = test_index.get(key)
        if prior is None:
            test_index[key] = t
        elif _test_payload(prior) != _test_payload(t):
            qa.add(SEV_ERROR, "equis_test_key_collision",
                   f"Test sheet '{profile.test_sheet}' rows "
                   f"{prior.get('__sheet_row')} and {t.get('__sheet_row')} "
                   f"share test key {key} with conflicting content — import "
                   f"blocked (would attach order-dependent dilution/prep "
                   f"metadata to a frozen key)",
                   source_row=t.get("__sheet_row"))

    out = []
    for row_num, src in enumerate(result_rows, start=2):
        row_num = int(src.get("__sheet_row") or row_num)
        sample_id = _get_sample_id(src, profile)
        sample = sample_index.get(sample_id)
        if sample is None:
            qa.add(SEV_ERROR if run_column else SEV_WARNING,
                   _INVALID_QC_RUN if run_column else "equis_missing_sample",
                   f"Row {row_num}: result sample '{sample_id}' not found in "
                   f"sheet '{profile.sample_sheet}' — row skipped",
                   source_row=row_num)
            continue

        row = dict(sample)
        if test_rows or profile.test_sheet:
            test = test_index.get(_test_key(src, sample_id))
            if test is None:
                qa.add(SEV_WARNING, "equis_missing_test",
                       f"Row {row_num}: no test-sheet entry for sample "
                       f"'{sample_id}' — test-side fields empty",
                       source_row=row_num)
            else:
                row.update(test)
        row.update(src)             # result columns win on collision
        row["__source_row"] = row_num
        _tag_stream(row, profile, qa, row_num)
        _synthesize_result(row, qa, row_num)
        _synthesize_qualifier(row)
        run_token = ""
        if profile.test_sheet:
            # Injective run identity: join date & time with '@' — absent from
            # normalized m/d/Y dates and H:M times, so distinct (date, time)
            # pairs never collide. Stripping the separators did: '1/23/2025'
            # + '4:56' and '12/3/2025' + '4:56' both became '1232025456' and
            # collapsed the frozen key (PR #253).
            date = _get(row, _COL_ANALYSIS_DATE)
            time = _get(row, _COL_ANALYSIS_TIME)
            run_token = f"{date}@{time}" if (date or time) else ""
        elif run_column and row.get("__equis_stream") == "qc":
            # Only the direct result cell can identify a run, never sample metadata.
            value = src.get(run_column)
            if (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value)
                    and value.upper() not in {"NA", "NULL", "NONE"}):
                run_token = f"RUN={value.upper()}"
            else:
                qa.add(SEV_ERROR, _INVALID_QC_RUN,
                       "Missing or invalid lab analysis ID on a QC result. "
                       "Export one stable text ID per run, including singleton rows.",
                       source_sheet=profile.result_sheet, source_row=row_num,
                       source_column=run_column)
        _compose_dilution_key(row, run_token)
        _route_limits(row, qa, row_num)
        _synthesize_reportable(row)
        _attach_batches(row, batch_index, batch_rows, sample_id,
                        qa, row_num, join_date)
        if (run_column and row.get("__equis_stream") == "qc"
                and ((profile.batch_sheet and not batch_rows)
                     or ("analysis_batch_id" in profile.columns
                         and not profile.resolve_column(row, "analysis_batch_id")))):
            qa.add(SEV_ERROR, _INVALID_QC_RUN,
                   "Missing declared analysis batch for the QC key.",
                   source_sheet=profile.result_sheet, source_row=row_num)
        out.append(row)
    return out


def _validate_run_timestamp(row: dict, sheet: str, profile,
                             qa: QACollector) -> None:
    issues = row.get("__equis_timestamp_issues", {})
    for col, pattern, fmt in ((_COL_ANALYSIS_DATE, r"[0-9]{2}/[0-9]{2}/[0-9]{4}", "%m/%d/%Y"),
                              (_COL_ANALYSIS_TIME, r"[0-9]{2}:[0-9]{2}", "%H:%M")):
        contributors = _timestamp_columns({col}, profile.source_aliases)
        issue = next((reason for src, reason in issues.items()
                      if src in contributors), "")
        if not issue:
            bad_source = next((src for src in sorted(contributors)
                               if not _timestamp_text_valid(_get(row, src), pattern, fmt)), None)
            if bad_source is not None:
                issue = f"{bad_source}: expected separate {fmt} with no seconds or timezone"
        if issue:
            qa.add(SEV_ERROR, "equis_invalid_run_timestamp",
                   f"{sheet} row {row.get('__sheet_row')}: {col}: {issue} — "
                   "whole import blocked to preserve frozen run identity",
                   source_sheet=sheet, source_row=row.get("__sheet_row"),
                   recommended_action="Export separate zero-padded MM/DD/YYYY and HH:MM "
                                      "fields; review source precision without rounding runs.")


def _timestamp_columns(columns: set[str], aliases: dict[str, str]) -> set[str]:
    """All source columns declared to reach these identity roles, including cycles."""
    while True:
        expanded = columns | {src for src, dst in aliases.items() if dst in columns}
        if expanded == columns:
            return columns
        columns = expanded


def _timestamp_text_valid(value: str, pattern: str, fmt: str) -> bool:
    if not value:
        return True
    if not re.fullmatch(pattern, value):
        return False
    try:
        datetime.datetime.strptime(value, fmt)
    except ValueError:
        return False
    return True


def _get_sample_id(row: dict, profile) -> str:
    return (profile.resolve_column(row, "sample_id") or "").strip()


def _tag_stream(row: dict, profile, qa: QACollector, row_num: int) -> None:
    is_lab = _get(row, _COL_SAMPLE_SOURCE).casefold() == "lab"
    is_sur = _get(row, _COL_RESULT_TYPE).upper() == "SUR"
    raw = _get(row, _COL_SAMPLE_TYPE)
    mapped = profile.value_maps.get("qc_sample_type", {}).get(raw)
    if is_sur:
        row["__equis_stream"] = "qc"
        row["__equis_qc_type"] = "SURROGATE"
        return
    if is_lab:
        row["__equis_stream"] = "qc"
        if mapped is None:
            qa.add(SEV_WARNING, "equis_unmapped_qc_type",
                   f"Row {row_num}: lab-QC sample type '{raw}' not in the "
                   f"profile qc_sample_type map — imported with the raw "
                   f"code; verify and extend the map",
                   source_row=row_num)
            mapped = raw
        row["__equis_qc_type"] = mapped
        return
    # Field stream: field-QC types (FIELD_DUP etc.) ride the analytical
    # table's QCType column via the same map; unmapped non-N types keep the
    # raw code truthy (fail-safe: canonical read hides them) + WARN.
    if raw and raw != "N" and mapped is None:
        qa.add(SEV_WARNING, "equis_unmapped_qc_type",
               f"Row {row_num}: field sample type '{raw}' not in the "
               f"profile qc_sample_type map — row imports QC-flagged "
               f"(hidden from canonical reads); verify the map",
               source_row=row_num)
        mapped = raw
    row["__equis_qc_type"] = mapped if mapped is not None else ""


def _synthesize_result(row: dict, qa: QACollector, row_num: int) -> None:
    value = _get(row, _COL_RESULT)
    if _get(row, _COL_DETECT_FLAG).casefold() == "n":
        if value:
            qa.add(SEV_WARNING, "equis_detect_flag_conflict",
                   f"Row {row_num}: detect_flag='N' with result value "
                   f"'{value}' — flag wins, row treated as non-detect",
                   source_row=row_num)
        row["__equis_result"] = "ND"
        return
    row["__equis_result"] = value


def _synthesize_qualifier(row: dict) -> None:
    # Q4 convention (paper mapping): final/interpreted qualifier wins.
    row["__equis_qualifier"] = (_get(row, _COL_QUAL_INT)
                                or _get(row, _COL_QUAL_VAL)
                                or _get(row, _COL_QUAL_LAB))


def _compose_dilution_key(row: dict, run_token: str = "") -> None:
    # Per-row fold (ADR-0080 determinism argument); WMRD's literal 'NA' nulls
    # normalized out so an undiluted INITIAL run keys compatibly with formats
    # that leave the columns blank.
    parts = [_na(_get(row, _COL_DILUTION)), _na(_get(row, _COL_TEST_TYPE)),
             _na(_get(row, _COL_COLUMN_NUM)), _na(_get(row, _COL_BASIS))]
    # ADR-0084 §1: EQuIS reports the same analyte under two methods on one
    # sample/date/fraction, and MethodID is not an Env_AnalyticalResults key
    # part — without the method run-token in the key the second method's row
    # silently loses to idempotent dedup. QC rows already carry MethodID as a
    # frozen Env_QCResults key part, so folding it there would only churn keys
    # on reimport; the method discriminator is analytical-only. Still per-row
    # deterministic — a given physical row always keys the same.
    if row.get("__equis_stream") != "qc":
        parts.append(_na(_get(row, _COL_METHOD)))
    # R9 (ADR-0090): epar4's TST composite treats analysis date/time as the
    # run identity, but neither survives into the frozen keys — the '@'-joined
    # date/time token makes reanalyses key distinctly on both tables. Bounded
    # (one date + one time, ~20 chars); the TEXT(64) overlength guard backs it.
    if run_token:
        parts.append(run_token)
    row["__equis_method_dilution_key"] = "|".join(p for p in parts if p)


def _route_limits(row: dict, qa: QACollector, row_num: int) -> None:
    result_unit = _get(row, _COL_RESULT_UNIT)
    limit_unit = _get(row, _COL_LIMIT_UNIT)
    row["__equis_units"] = result_unit or limit_unit
    for src_col, dest in ((_COL_RL, "__equis_reporting_limit"),
                          (_COL_MDL, "__equis_detection_limit"),
                          (_COL_QL, "__equis_quantitation_limit")):
        row[dest] = _convert_limit(_get(row, src_col), limit_unit,
                                   result_unit, qa, row_num)


def _convert_limit(raw: str, limit_unit: str, result_unit: str,
                   qa: QACollector, row_num: int) -> str:
    if not raw:
        return ""
    try:
        value = float(raw.replace(",", ""))
    except ValueError:
        qa.add(SEV_WARNING, "equis_bad_limit_value",
               f"Row {row_num}: cannot parse limit value '{raw}'; "
               f"limit dropped", source_row=row_num)
        return ""
    # Convert-at-load (ADR-0075 decision 5) with same-unit short-circuit;
    # empty limit unit = result units.
    converted = False
    if limit_unit and result_unit \
            and limit_unit.casefold() != result_unit.casefold():
        try:
            value = convert(value, limit_unit, result_unit)
            converted = True
        except UnitError as exc:
            qa.add(SEV_WARNING, "equis_limit_unit_mismatch",
                   f"Row {row_num}: {exc}; raw limit value kept",
                   source_row=row_num)
    return f"{value:g}" if converted else raw


def _synthesize_reportable(row: dict) -> None:
    raw = _get(row, _COL_REPORTABLE).casefold()
    row["__equis_is_reportable"] = ("1" if raw in ("yes", "y")
                                    else "0" if raw in ("no", "n") else "")


def _attach_batches(row: dict, batch_index: dict, batch_rows: list[dict],
                    sample_id: str, qa: QACollector,
                    row_num: int, join_date: bool = False) -> None:
    if not batch_rows:
        _attach_inline_batch(row, qa, row_num)
        return
    key = (sample_id, _get(row, _COL_METHOD), _get(row, _COL_FRACTION),
           _get(row, _COL_COLUMN_NUM), _get(row, _COL_TEST_TYPE).casefold()) \
        + ((_get(row, _COL_ANALYSIS_DATE),) if join_date else ())
    hit = batch_index.get(key, {})
    row["__equis_prep_batch"] = hit.get("prep", "")
    row["__equis_analysis_batch"] = hit.get("analysis", "")
    if not hit:
        date_part = f", {key[5]}" if join_date else ""
        qa.add(SEV_WARNING, "equis_missing_batch",
               f"Row {row_num}: no batch-sheet entry for "
               f"({sample_id}, {key[1]}, {key[2]}, {key[3]}, {key[4]}"
               f"{date_part}) — batch ids empty", source_row=row_num)


def _attach_inline_batch(row: dict, qa: QACollector, row_num: int) -> None:
    """R5: no batch sheet — route the row's single inline
    test_batch_type/test_batch_id pair by type, case-insensitively (Mining's
    enum records uppercase PREP/ANALYSIS)."""
    row["__equis_prep_batch"] = ""
    row["__equis_analysis_batch"] = ""
    batch_id = _get(row, _COL_BATCH_ID)
    if not batch_id:
        return
    batch_type = _get(row, _COL_BATCH_TYPE).casefold()
    if batch_type == "prep":
        row["__equis_prep_batch"] = batch_id
        # The frozen Env_QCResults key carries AnalysisBatchID, not
        # PrepBatchID — without this fill, otherwise-identical QC rows from
        # two prep batches key identically and one silently loses to dedup.
        row["__equis_analysis_batch"] = batch_id
    elif batch_type == "analysis":
        row["__equis_analysis_batch"] = batch_id
    else:
        qa.add(SEV_WARNING, "equis_unknown_batch_type",
               f"Row {row_num}: inline batch type "
               f"'{_get(row, _COL_BATCH_TYPE)}' is not Prep/Analysis — "
               f"batch ids left empty", source_row=row_num)
