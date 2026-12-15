"""Round-trip tests for the dataclass<->CSV serialization home."""
import dataclasses
from datetime import date
from typing import Optional

import pytest

from autogis.core.common.qa import QACollector
from autogis.core.common.records_csv import read_records_csv, write_records_csv
from autogis.core.common.tabular import InputError
from autogis.core.envmon.gdb_schema import AnalyticalResultRecord


@dataclasses.dataclass
class _Rec:
    name: str
    count: int
    amount: Optional[float]
    when: Optional[date]


def test_round_trip_preserves_values(tmp_path):
    rows = [
        _Rec("a", 3, 5.5, date(2026, 4, 15)),
        _Rec("b", 0, None, None),
    ]
    out = tmp_path / "r.csv"
    write_records_csv(rows, out)
    back = read_records_csv(out, _Rec)
    assert back == rows


def test_optional_date_writes_iso_and_none_blank(tmp_path):
    out = tmp_path / "r.csv"
    write_records_csv([_Rec("a", 1, None, date(2026, 1, 2))], out)
    text = out.read_text(encoding="utf-8")
    assert "2026-01-02" in text          # date -> ISO
    lines = text.splitlines()
    # None amount serializes to an empty field (",,")
    assert lines[1].split(",")[2] == ""   # amount column blank


def test_empty_with_record_class_writes_header_only(tmp_path):
    out = tmp_path / "r.csv"
    write_records_csv([], out, record_class=_Rec)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines == ["name,count,amount,when"]


def test_header_matches_dataclass_field_order(tmp_path):
    out = tmp_path / "r.csv"
    write_records_csv([_Rec("a", 1, 2.0, None)], out)
    header = out.read_text(encoding="utf-8").splitlines()[0]
    assert header == "name,count,amount,when"


@dataclasses.dataclass
class _PEP604Rec:
    name: str
    amount: float | None
    when: date | None


def test_pep604_optional_fields_round_trip(tmp_path):
    """`X | None` field annotations coerce like Optional[X]."""
    rows = [_PEP604Rec("a", 1.5, date(2026, 4, 1)), _PEP604Rec("b", None, None)]
    out = tmp_path / "r.csv"
    write_records_csv(rows, out)
    back = read_records_csv(out, _PEP604Rec)
    assert back == rows


@dataclasses.dataclass
class _StrRec:
    required: str
    optional: Optional[str]


def test_blank_non_optional_str_round_trips_to_empty_string(tmp_path):
    """A legitimately-blank non-Optional str must read back as "", not None."""
    rows = [_StrRec("", "kept"), _StrRec("x", None)]
    out = tmp_path / "s.csv"
    write_records_csv(rows, out)
    back = read_records_csv(out, _StrRec)
    assert back[0].required == ""        # non-Optional blank -> ""
    assert back[0].optional == "kept"
    assert back[1].required == "x"
    assert back[1].optional is None      # Optional blank -> None


def test_literal_none_string_preserved_for_str_field(tmp_path):
    """The literal text "None" is a valid str value, not a null sentinel."""
    out = tmp_path / "s.csv"
    write_records_csv([_StrRec("None", "None")], out)
    back = read_records_csv(out, _StrRec)
    assert back[0].required == "None"
    assert back[0].optional == "None"


def test_record_class_inferred_from_first_record(tmp_path):
    out = tmp_path / "r.csv"
    write_records_csv([_Rec("a", 1, 2.0, date(2026, 1, 1))], out)  # no record_class
    back = read_records_csv(out, _Rec)
    assert back[0].name == "a"


@dataclasses.dataclass
class _BoolRec:
    name: str
    flag: bool
    maybe: Optional[bool]


def test_bool_fields_round_trip(tmp_path):
    """bool must read back as a real bool, not the string "True"/"False" (#73)."""
    rows = [
        _BoolRec("a", True, True),
        _BoolRec("b", False, False),
        _BoolRec("c", True, None),
    ]
    out = tmp_path / "b.csv"
    write_records_csv(rows, out)
    back = read_records_csv(out, _BoolRec)
    assert back == rows
    assert back[1].flag is False  # a written False must read back as bool False


def test_blank_bool_is_none_when_optional_else_false(tmp_path):
    """Blank field -> None for Optional[bool], False for a required bool (#73)."""
    out = tmp_path / "b.csv"
    out.write_text("name,flag,maybe\nx,,\n", encoding="utf-8")
    back = read_records_csv(out, _BoolRec)
    assert back[0].flag is False      # required blank -> False
    assert back[0].maybe is None      # Optional blank -> None


def test_whitespace_only_bool_treated_as_blank(tmp_path):
    """' ' / ' None ' are blanks too — strip before the sentinel check."""
    out = tmp_path / "b.csv"
    out.write_text('name,flag,maybe\nx, , None \n', encoding="utf-8")
    back = read_records_csv(out, _BoolRec)
    assert back[0].flag is False      # required whitespace -> False
    assert back[0].maybe is None      # Optional whitespace/' None ' -> None


def test_header_with_no_known_column_is_rejected(tmp_path):
    """probe-f28e10219c25: a wrong file must not read as blank records."""
    p = tmp_path / "wrong.csv"
    p.write_text("foo,bar\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="none of the _Rec columns"):
        read_records_csv(p, _Rec)


def test_header_with_one_known_column_still_reads(tmp_path):
    p = tmp_path / "partial.csv"
    p.write_text("name,extra\na,x\n", encoding="utf-8")
    assert read_records_csv(p, _Rec) == [_Rec("a", 0, None, None)]


def test_empty_file_is_still_an_empty_list(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_text("", encoding="utf-8")
    assert read_records_csv(p, _Rec) == []


@pytest.mark.parametrize("count, amount, column", [
    ("xyz", "1.5", "count"),
    ("0.9", "1.5", "count"),     # an int field must not truncate 0.9 to 0
    ("3", "abc", "amount"),
    ("3", "nan", "amount"),
    ("3", "inf", "amount"),
])
def test_unparseable_number_is_an_input_error_naming_row_and_column(
        tmp_path, count, amount, column):
    """#694: text, nan or inf in a number field must not read as 0 / missing."""
    p = tmp_path / "bad.csv"
    p.write_text(f"name,count,amount,when\na,1,2.0,\nb,{count},{amount},\n",
                 encoding="utf-8")
    with pytest.raises(InputError) as info:
        read_records_csv(p, _Rec)
    assert info.value.column == column
    assert info.value.row == 3


def test_bad_value_names_the_physical_line(tmp_path):
    """Blank lines and a multi-line quoted cell still give the file line."""
    p = tmp_path / "gaps.csv"
    p.write_text('name,count\n"a\nb",1\n\n\nc,abc\n', encoding="utf-8")
    with pytest.raises(InputError, match=r"line 6, column 'count'"):
        read_records_csv(p, _Rec)


def test_whole_number_written_as_float_reads_as_int(tmp_path):
    p = tmp_path / "f.csv"
    p.write_text("name,count\na,2.0\nb,1e1\n", encoding="utf-8")
    assert [r.count for r in read_records_csv(p, _Rec)] == [2, 10]


def test_record_with_every_field_blank_is_skipped(tmp_path):
    """The one round-trip exception: an all-blank record is a blank line."""
    out = tmp_path / "s.csv"
    write_records_csv([_StrRec("", None), _StrRec("x", "k")], out)
    assert read_records_csv(out, _StrRec) == [_StrRec("x", "k")]


def test_header_only_file_with_wrong_columns_is_rejected(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("foo,bar\n", encoding="utf-8")
    with pytest.raises(InputError, match="none of the _Rec columns"):
        read_records_csv(p, _Rec)


def test_header_only_file_with_known_columns_is_empty(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("name,count\n", encoding="utf-8")
    assert read_records_csv(p, _Rec) == []


def test_padded_date_reads(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text("name,when\na, 2024-01-02 \n", encoding="utf-8")
    assert read_records_csv(p, _Rec)[0].when == date(2024, 1, 2)


def test_whitespace_number_is_blank(tmp_path):
    p = tmp_path / "ws.csv"
    p.write_text("name,count,amount,when\na, , ,\n", encoding="utf-8")
    assert read_records_csv(p, _Rec) == [_Rec("a", 0, None, None)]


def test_unterminated_quote_is_an_input_error(tmp_path):
    """#704: a broken quote must not swallow the rest of the file."""
    p = tmp_path / "q.csv"
    p.write_text('name,count\n"a,1\nb,2\n', encoding="utf-8")
    with pytest.raises(InputError):
        read_records_csv(p, _Rec)


def test_windows_1252_file_reads_with_a_warning(tmp_path):
    p = tmp_path / "w.csv"
    p.write_bytes("name,count\ncaf\u00e9,1\n".encode("cp1252"))
    qa = QACollector()
    assert read_records_csv(p, _Rec, qa=qa) == [_Rec("caf\u00e9", 1, None, None)]
    assert [r.category for r in qa.records] == ["input_encoding"]


def test_real_analytical_results_header_still_loads(tmp_path):
    """Risk named in the plan: real six-column inputs must still load."""
    p = tmp_path / "r.csv"
    p.write_text("SiteID,SampleID,LocationID,AnalyteCanonicalName,ResultNumeric,IsNonDetect\n"
                 "S1,S-1,MW-1,Benzene,5.2,0\nS1,S-2,MW-2,Benzene,,1\n", encoding="utf-8")
    rows = read_records_csv(p, AnalyticalResultRecord)
    assert [(r.LocationID, r.ResultNumeric, r.IsNonDetect) for r in rows] == [
        ("MW-1", 5.2, 0), ("MW-2", None, 1)]
