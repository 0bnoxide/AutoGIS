"""core/common/tabular.py: read_rows, parse_finite_float, InputError (slice S2)."""
import pytest

from autogis.core.common.qa import QACollector, SEV_WARNING
from autogis.core.common.tabular import InputError, optional_finite_float, parse_finite_float, read_rows


def _csv(tmp_path, text, name="in.csv", encoding="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(encoding))
    return p


# --- parse_finite_float -------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("1.5", 1.5), (" -2 ", -2.0), ("1e3", 1000.0), (3, 3.0), (0.25, 0.25),
])
def test_parse_finite_float_accepts_numbers(value, expected):
    assert parse_finite_float(value) == expected


@pytest.mark.parametrize("value", [
    "nan", "NaN", "inf", "-Infinity", float("nan"), float("inf"),
    "", "  ", None, "abc", "1,234", "1_000", True, b"1_0",
])
def test_parse_finite_float_rejects(value):
    with pytest.raises(InputError):
        parse_finite_float(value)


def test_parse_finite_float_rejects_numpy_bool_and_overflow():
    np = pytest.importorskip("numpy")
    for value in (np.True_, np.False_, 10**400, bytearray(b"1.5")):
        with pytest.raises(InputError):
            parse_finite_float(value)


def test_parse_finite_float_error_names_file_line_column():
    with pytest.raises(InputError) as ei:
        parse_finite_float("nan", path="wells.csv", row=4, column="x")
    err = ei.value
    assert (err.path, err.row, err.column) == ("wells.csv", 4, "x")
    assert str(err) == "wells.csv, line 4, column 'x': 'nan' is not a finite number"


def test_input_error_is_a_value_error():
    # Existing `except ValueError` handlers in the CLI keep catching it.
    assert issubclass(InputError, ValueError)
    assert str(InputError("plain")) == "plain"


# --- read_rows: header and encoding ------------------------------------------

def test_reads_rows_in_order_with_bom_and_stripped_header(tmp_path):
    p = _csv(tmp_path, "﻿location_id , x,y\nMW-1,1,2\nMW-2,3,4\n")
    assert read_rows(p, required=("location_id", "x", "y")) == [
        {"location_id": "MW-1", "x": "1", "y": "2"},
        {"location_id": "MW-2", "x": "3", "y": "4"},
    ]


def test_cp1252_export_reads_with_warning(tmp_path):
    p = _csv(tmp_path, "analyte,unit\nArsenic,µg/L\n", encoding="cp1252")
    qa = QACollector()
    assert read_rows(p, qa=qa) == [{"analyte": "Arsenic", "unit": "µg/L"}]
    assert [r.category for r in qa.records] == ["input_encoding"]


@pytest.mark.parametrize("note", ["José’s well", "Café–closed", "Résumé…x"])
def test_cp1252_accent_before_smart_punctuation_still_reads(tmp_path, note):
    # é + ’ is a UTF-8 lead/continuation byte pair but not a whole sequence.
    p = _csv(tmp_path, f"id,note\nA,{note}\n", encoding="cp1252")
    assert read_rows(p) == [{"id": "A", "note": note}]


def test_utf16_without_bom_is_an_input_error(tmp_path):
    p = tmp_path / "u16.csv"
    p.write_bytes("a,b\n1,2\n".encode("utf-16-le"))
    with pytest.raises(InputError, match="NUL"):
        read_rows(p)


def test_generator_required_is_checked(tmp_path):
    p = _csv(tmp_path, "a,b\n1,2\n")
    with pytest.raises(InputError, match="zz"):
        read_rows(p, required=(c for c in ["a", "zz"]), key="b")


def test_undecodable_bytes_are_an_input_error(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_bytes(b"a,b\n\x81\x8d,1\n")   # invalid in UTF-8 and cp1252
    with pytest.raises(InputError, match="CSV UTF-8"):
        read_rows(p)


@pytest.mark.parametrize("data", [
    b"\xef\xbb\xbfid,unit\nA,\xb5g/L\n",              # UTF-8 BOM, then a cp1252 byte
    "id,unit\nA,µg/L\n".encode("utf-16"),               # Excel "Unicode Text"
    "id,unit\nA,µg/L\n".encode("utf-8") + b"B,\xb5g/L\n",  # mixed encodings
])
def test_declared_or_mixed_utf_is_not_read_as_cp1252(tmp_path, data):
    p = tmp_path / "enc.csv"
    p.write_bytes(data)
    with pytest.raises(InputError, match="CSV UTF-8"):
        read_rows(p)


@pytest.mark.parametrize("data, line", [
    (b"\xef\xbb\xbfid,unit\nA,\xb5g/L\n", 2),      # BOM shifts the decoder's offset
    (b"id,unit\rA,1\rB,\x81\x8d\r", 3),             # CR-only line endings
    (b"a,b\r\n1,2\r\n3,\x00\r\n", 3),              # NUL, CRLF
])
def test_encoding_errors_name_the_line(tmp_path, data, line):
    p = tmp_path / "enc.csv"
    p.write_bytes(data)
    with pytest.raises(InputError) as ei:
        read_rows(p)
    assert ei.value.row == line


def test_string_required_is_a_type_error(tmp_path):
    p = _csv(tmp_path, "location_id\nMW-1\n")
    with pytest.raises(TypeError):
        read_rows(p, required="location_id")


def test_missing_required_column(tmp_path):
    p = _csv(tmp_path, "location_id,x\nMW-1,1\n")
    with pytest.raises(InputError) as ei:
        read_rows(p, required=("location_id", "x", "y"))
    assert ei.value.row == 1 and "y" in ei.value.reason


def test_key_counts_as_required(tmp_path):
    p = _csv(tmp_path, "x,y\n1,2\n")
    with pytest.raises(InputError, match="location_id"):
        read_rows(p, key="location_id")


def test_header_with_none_of_the_columns_is_rejected(tmp_path):
    # ADR-0139: a wrong file is an error, not blank rows.
    p = _csv(tmp_path, "foo,bar\n1,2\n")
    with pytest.raises(InputError, match="missing required"):
        read_rows(p, required=("location_id",))


@pytest.mark.parametrize("header", ["a,a,b", "a,,b", "\n"])
def test_bad_header_is_rejected(tmp_path, header):
    p = _csv(tmp_path, header + "\n1,2,3\n")
    with pytest.raises(InputError) as ei:
        read_rows(p)
    assert ei.value.row == 1


def test_trailing_blank_header_cells_are_dropped(tmp_path):
    p = _csv(tmp_path, "a,b,,\n1,2,,\n")
    assert read_rows(p) == [{"a": "1", "b": "2"}]


def test_empty_file(tmp_path):
    p = _csv(tmp_path, "")
    assert read_rows(p) == []
    with pytest.raises(InputError, match="empty file"):
        read_rows(p, required=("a",))


# --- read_rows: ragged rows ---------------------------------------------------

def test_short_row_is_padded_and_blank_lines_skipped(tmp_path):
    p = _csv(tmp_path, "a,b,c\n1,2\n\n,,\n4,5,6\n")
    assert read_rows(p) == [{"a": "1", "b": "2", "c": ""},
                            {"a": "4", "b": "5", "c": "6"}]


def test_long_row_is_an_error_naming_the_line(tmp_path):
    p = _csv(tmp_path, "a,b\n1,2\n3,4,5\n")
    with pytest.raises(InputError) as ei:
        read_rows(p)
    assert ei.value.row == 3 and str(ei.value).startswith(str(p))


def test_long_row_of_blank_cells_is_fine(tmp_path):
    p = _csv(tmp_path, "a,b\n1,2,, \n")
    assert read_rows(p) == [{"a": "1", "b": "2"}]


@pytest.mark.parametrize("text, line", [
    ('a,b\n1,"2\n3,4\n', 2),            # unterminated quote at EOF
    ('a,b\n1,"2\n3,4\n5,6\n', 2),
    ('a,b\n1,2\n3,"x"y\n', 3),          # text after a closing quote
])
def test_malformed_quoting_is_an_error_not_lost_rows(tmp_path, text, line):
    p = _csv(tmp_path, text)
    with pytest.raises(InputError, match="unreadable CSV") as ei:
        read_rows(p)
    assert ei.value.row == line


def test_inch_marks_and_doubled_quotes_still_read(tmp_path):
    p = _csv(tmp_path, 'id,size\nA,2" PVC\nB,"2"" PVC"\n')
    assert read_rows(p) == [{"id": "A", "size": '2" PVC'}, {"id": "B", "size": '2" PVC'}]


def test_multiline_record_reports_its_first_line(tmp_path):
    p = _csv(tmp_path, 'id,note\nA,"one\ntwo"\nA,"three\nfour"\n')
    with pytest.raises(InputError) as ei:
        read_rows(p, key="id")
    assert ei.value.row == 4 and "repeats line 2" in ei.value.reason


def test_key_is_returned_stripped(tmp_path):
    p = _csv(tmp_path, "location_id,x\n MW-1 ,1\n")
    assert read_rows(p, key="location_id") == [{"location_id": "MW-1", "x": "1"}]


def test_quoted_newline_reports_physical_line(tmp_path):
    p = _csv(tmp_path, 'id,note\nA,"two\nlines"\nB,x,y\n')
    with pytest.raises(InputError) as ei:
        read_rows(p)
    assert ei.value.row == 4


def test_csv_error_is_an_input_error(tmp_path):
    # A field over csv.field_size_limit() (131,072 chars) raises csv.Error.
    p = _csv(tmp_path, "a,b\n1,2\n3," + "x" * 200_000 + "\n")
    with pytest.raises(InputError, match="unreadable CSV") as ei:
        read_rows(p)
    assert ei.value.row == 3


# --- read_rows: duplicate keys (ADR-0139 / ADR-0084) ---------------------------

def test_identical_duplicate_kept_once_with_warning(tmp_path):
    p = _csv(tmp_path, "location_id,x,y\nMW-1,1,2\nMW-2,3,4\nMW-1, 1 ,2\n")
    qa = QACollector()
    rows = read_rows(p, key="location_id", qa=qa)
    assert [r["location_id"] for r in rows] == ["MW-1", "MW-2"]
    assert [(r.severity, r.category) for r in qa.records] == [
        (SEV_WARNING, "duplicate_key")]
    assert "line 4" in qa.records[0].message


def test_identical_duplicate_without_qa_is_still_kept_once(tmp_path):
    p = _csv(tmp_path, "location_id,x\nMW-1,1\nMW-1,1\n")
    assert read_rows(p, key="location_id") == [{"location_id": "MW-1", "x": "1"}]


def test_differing_duplicate_is_an_error(tmp_path):
    p = _csv(tmp_path, "location_id,x,y\nMW-1,1,2\nMW-1,9,2\n")
    with pytest.raises(InputError) as ei:
        read_rows(p, key="location_id")
    err = ei.value
    assert (err.row, err.column) == (3, "location_id")
    assert "repeats line 2 with different values" in err.reason


def test_dup_policy_error_rejects_any_repeat(tmp_path):
    p = _csv(tmp_path, "location_id,x\nMW-1,1\nMW-1,1\n")
    with pytest.raises(InputError, match="repeats line 2"):
        read_rows(p, key="location_id", dup_policy="error")


def test_blank_key_is_an_error(tmp_path):
    p = _csv(tmp_path, "location_id,x\n ,1\n")
    with pytest.raises(InputError) as ei:
        read_rows(p, key="location_id")
    assert (ei.value.row, ei.value.column) == (2, "location_id")


def test_unknown_dup_policy_is_a_programming_error(tmp_path):
    p = _csv(tmp_path, "a\n1\n")
    with pytest.raises(ValueError) as ei:
        read_rows(p, key="a", dup_policy="last")
    assert not isinstance(ei.value, InputError)


def test_missing_file_is_os_error_not_input_error(tmp_path):
    # The CLI seam (ADR-0141) maps OSError separately; read_rows does not swallow it.
    with pytest.raises(FileNotFoundError):
        read_rows(tmp_path / "nope.csv")


@pytest.mark.parametrize("value, expected", [
    ("1.5", 1.5), (" -2 ", -2.0), ("0", 0.0), (3, 3.0),
    ("", None), (None, None), ("ND", None), ("<0.5", None),
    ("nan", None), ("inf", None), ("-Infinity", None), (True, None),
])
def test_optional_finite_float(value, expected):
    assert optional_finite_float(value) == expected


def test_read_rows_reports_first_physical_line_of_each_row(tmp_path):
    p = tmp_path / "l.csv"
    p.write_bytes(b'a,b\n1,2\n\n"x\ny",3\n4,5\n')   # bytes: no \r\n on Windows
    lines = []
    rows = read_rows(p, lines=lines)
    assert [r["a"] for r in rows] == ["1", "x\ny", "4"]
    assert lines == [2, 4, 6]
