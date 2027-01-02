# autogis/core/envmon/edd_profile.py
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from autogis.core.common.config import load_config
from autogis.core.common.qa import QACollector, SEV_ERROR

_REQUIRED_COLUMNS = {
    "sample_id", "location_id", "event_date", "matrix",
    "analyte", "result", "units", "qualifier", "reporting_limit",
}
_VALID_FORMATS = {"flat_csv", "two_tab_xlsx", "wqx_csv", "equis_xls"}


@dataclass
class LabEDDProfile:
    profile_id: str
    lab_name: str
    format: str                              # "flat_csv" | "two_tab_xlsx" | "wqx_csv" | "equis_xls"
    date_format: str
    encoding: str
    columns: dict[str, str | list[str]]     # field_name -> col_name(s)
    matrix_map: dict[str, str]
    nondetect_qualifiers: list[str]
    sample_sheet: str = "Samples"            # two_tab_xlsx only
    result_sheet: str = "Results"            # two_tab_xlsx only
    batch_sheet: str = ""                    # equis_xls only; "" = no batch sheet
    test_sheet: str = ""                     # equis_xls only (R4, ADR-0090)
    source_aliases: dict[str, str] = field(default_factory=dict)  # equis_xls only (R3)
    value_maps: dict[str, dict[str, str]] = field(default_factory=dict)
    path: Optional[Path] = field(default=None, compare=False)

    def __post_init__(self) -> None:
        # matrix_map is the legacy spelling of value_maps["matrix"]; merge it
        # so all value lookups go through one place. matrix_map itself is
        # kept untouched for backward compatibility.
        if self.matrix_map and "matrix" not in self.value_maps:
            self.value_maps["matrix"] = self.matrix_map

    def map_value(self, field: str, raw: str) -> str:
        """Canonicalize a raw code via value_maps; pass through if unmapped."""
        return self.value_maps.get(field, {}).get(raw, raw)

    @classmethod
    def load(cls, path: Path) -> "LabEDDProfile":
        path = Path(path)
        data = load_config(path)
        return cls(
            profile_id=data["profile_id"],
            lab_name=data.get("lab_name", data["profile_id"]),
            format=data.get("format", "flat_csv"),
            date_format=data.get("date_format", "%m/%d/%Y"),
            encoding=data.get("encoding", "utf-8"),
            columns=data.get("columns", {}),
            matrix_map=data.get("matrix_map", {}),
            nondetect_qualifiers=data.get("nondetect_qualifiers", ["U", "UJ"]),
            sample_sheet=data.get("sample_sheet", "Samples"),
            result_sheet=data.get("result_sheet", "Results"),
            batch_sheet=data.get("batch_sheet", ""),
            test_sheet=data.get("test_sheet", ""),
            source_aliases=data.get("source_aliases", {}),
            value_maps=data.get("value_maps", {}),
            path=path,
        )

    def qc_run_column(self, qa: QACollector) -> str | None:
        """Return a certified result header, "" for opt-out or None on invalid input."""
        if not isinstance(self.columns, dict):
            qa.add(SEV_ERROR, "edd_profile_bad_columns", "Profile columns must be a mapping.")
            return None
        if "qc_run_id" not in self.columns:
            return ""
        from .equis_reader import EQUIS_READER_INPUTS

        name = self.columns["qc_run_id"]
        # No alternate headers, synthesized metadata, or repurposed data fields.
        mapped = {source for role, spec in self.columns.items() if role != "qc_run_id"
                  for source in (spec if isinstance(spec, list) else [spec])
                  if isinstance(source, str)}
        if (self.format == "equis_xls" and not self.test_sheet
                and self.columns.get("dilution_factor") == "__equis_method_dilution_key"
                and isinstance(name, str) and name and name == name.strip().casefold()
                and not name.startswith(("__", "#"))
                and name not in mapped and name not in EQUIS_READER_INPUTS
                and isinstance(self.source_aliases, dict)
                and all(isinstance(k, str) and isinstance(v, str)
                        for k, v in self.source_aliases.items())
                and name not in self.source_aliases
                and name not in self.source_aliases.values()):
            return name
        qa.add(SEV_ERROR, "equis_invalid_qc_run_id",
               "qc_run_id requires one dedicated, normalized EQuIS result column "
               "and the standard dilution key, without a test sheet.")
        return None

    def resolve_column(self, row: dict, field: str) -> str | None:
        """Return the row value for a canonical field, or None if not found.

        Tries each alternate column name in order. Caller emits QA on None."""
        spec = self.columns.get(field)
        if spec is None:
            return None
        names = [spec] if isinstance(spec, str) else spec
        for name in names:
            val = row.get(name)
            if val is not None:
                return str(val) if val != "" else None
        return None


def validate_edd_profile(profile: LabEDDProfile, qa: QACollector) -> None:
    if profile.qc_run_column(qa) is None:
        return
    if profile.format not in _VALID_FORMATS:
        qa.add(SEV_ERROR, "edd_profile_bad_format",
               f"Unknown format '{profile.format}'; expected one of "
               f"{sorted(_VALID_FORMATS)}")
    for req in sorted(_REQUIRED_COLUMNS):
        if req not in profile.columns:
            qa.add(SEV_ERROR, "edd_profile_missing_column",
                   f"Required column mapping '{req}' not defined in profile "
                   f"'{profile.profile_id}'")
