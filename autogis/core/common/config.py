"""Configuration loading and validation.

All site-, workbook-, analyte- and figure-specific behaviour lives in YAML or
JSON files under config/ (spec: General rules). YAML requires PyYAML, which
ships with the default ArcGIS Pro conda environment; JSON is always supported
as a fallback so the pipeline never hard-depends on PyYAML.

This module is the canonical home of the suite's config dataclasses. It keeps
envmon's TWO config styles (deltas C5): field-typed ``SheetProfile`` /
``ParserProfile`` and dict-backed ``__getattr__`` wrappers ``SiteConfig`` /
``FigureSpec``. ``HarvestConfig`` (the harvester job config) is re-expressed
field-typed here and re-exported from ``core/harvest/models.py`` for
back-compat.

Note: ``load_config`` here is envmon's flat YAML+JSON loader (the former
harness ``config_loader`` was retired; this is the only ``load_config`` now).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from openpyxl.utils import column_index_from_string

from .tabular import InputError, parse_finite_float


class ConfigError(Exception):
    """Blocking configuration problem (missing file/keys, bad column refs)."""


class _DuplicateKey(ValueError):
    pass


def _unique_json_object(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise _DuplicateKey(repr(k))
        out[k] = v
    return out


def _unique_key_loader(yaml):
    """SafeLoader that rejects duplicate mapping keys instead of keeping the last (#609)."""
    class UniqueKeyLoader(yaml.SafeLoader):
        def scan_flow_scalar(self, style):
            try:
                return super().scan_flow_scalar(style)
            except (ValueError, OverflowError) as exc:
                # PyYAML passes numeric Unicode escapes directly to chr().
                raise yaml.scanner.ScannerError(
                    None, None, "invalid Unicode escape", self.get_mark()) from exc

        def construct_object(self, node, deep=False):
            if not isinstance(node, yaml.ScalarNode):
                return super().construct_object(node, deep=deep)
            try:
                return super().construct_object(node, deep=deep)
            except (ValueError, OverflowError, LookupError, AttributeError) as exc:
                # PyYAML's scalar constructors can leak native conversion errors.
                kind = node.tag.rsplit(":", 1)[-1]
                raise yaml.constructor.ConstructorError(
                    None, None, f"invalid {kind} value", node.start_mark) from exc

        # Check in flatten_mapping, before '<<' merges mutate the node: it also
        # visits each merge source, and a node reused via an alias is checked once.
        def flatten_mapping(self, node):
            checked = self.__dict__.setdefault("_checked", set())
            if id(node) not in checked:
                checked.add(id(node))
                seen = set()
                for key_node, _ in node.value:
                    if key_node.tag == "tag:yaml.org,2002:merge":
                        continue  # merged keys may be overridden explicitly
                    if key_node.tag == "tag:yaml.org,2002:value":
                        key_node.tag = "tag:yaml.org,2002:str"  # as SafeLoader does, before building (#668)
                    key = self.construct_object(key_node, deep=True)
                    try:
                        hash(key)
                    except TypeError:
                        continue  # SafeLoader reports unhashable keys itself
                    if key in seen:
                        raise yaml.constructor.ConstructorError(
                            "while constructing a mapping", node.start_mark,
                            f"found duplicate key {key!r}", key_node.start_mark)
                    seen.add(key)
            self._flatten_merges(node)

        # PyYAML 6.0.4 changed '<<' flattening: merged pairs are de-duplicated
        # first-wins, so a merge source that is itself merged lets its inherited
        # value beat its own explicit key (#665). Own the semantics instead, the
        # same on every PyYAML: explicit keys beat merged ones, an earlier merge
        # source beats a later one, and each flattened node keeps one pair per key.
        def _flatten_merges(self, node):
            merge = []
            index = 0
            while index < len(node.value):
                key_node, value_node = node.value[index]
                if key_node.tag != "tag:yaml.org,2002:merge":
                    if key_node.tag == "tag:yaml.org,2002:value":
                        key_node.tag = "tag:yaml.org,2002:str"
                    index += 1
                    continue
                del node.value[index]
                if isinstance(value_node, yaml.MappingNode):
                    sources = [value_node]
                elif isinstance(value_node, yaml.SequenceNode):
                    sources = value_node.value
                else:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping", node.start_mark,
                        "expected a mapping or list of mappings for merging, "
                        f"but found {value_node.id}", value_node.start_mark)
                for subnode in sources:
                    if not isinstance(subnode, yaml.MappingNode):
                        raise yaml.constructor.ConstructorError(
                            "while constructing a mapping", node.start_mark,
                            "expected a mapping for merging, but found "
                            f"{subnode.id}", subnode.start_mark)
                    self.flatten_mapping(subnode)
                merge.extend(pair for subnode in reversed(sources)
                             for pair in subnode.value)
            if not merge:
                return
            # Later pairs win, each key keeping its first position: what
            # construct_mapping did with PyYAML <= 6.0.3's undeduplicated list.
            pairs, slot = [], {}
            for key_node, value_node in merge + node.value:
                key = self.construct_object(key_node, deep=True)
                try:
                    at = slot.get(key)
                except TypeError:  # unhashable: construct_mapping reports it
                    at = None
                if at is None:
                    try:
                        slot[key] = len(pairs)
                    except TypeError:
                        pass
                    pairs.append((key_node, value_node))
                else:
                    pairs[at] = (pairs[at][0], value_node)
            node.value = pairs
    return UniqueKeyLoader


def yaml_load(stream):
    """``yaml.safe_load`` that raises on duplicate mapping keys (#609, #627)."""
    import yaml
    return yaml.load(stream, Loader=_unique_key_loader(yaml))  # noqa: S506 - SafeLoader subclass


def load_config(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError(
            f"{path} could not be parsed: invalid UTF-8 ({exc})") from None
    except OSError as exc:  # a directory, or permission denied
        raise ConfigError(f"{path} could not be read: {exc}") from None
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover
            raise ConfigError(
                f"PyYAML is required to read {path.name}. Either run "
                f"'conda install pyyaml' in the ArcGIS Pro environment or "
                f"provide the same configuration as .json.") from exc
        try:
            data = yaml.load(text, Loader=_unique_key_loader(yaml))  # noqa: S506 - SafeLoader subclass
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path} could not be parsed: {exc}") from None
    else:
        try:
            data = json.loads(text, object_pairs_hook=_unique_json_object)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{path} could not be parsed: {exc}") from None
        except _DuplicateKey as exc:
            raise ConfigError(f"{path} could not be parsed: duplicate key {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    return data


def _require(data: dict, keys: List[str], context: str) -> None:
    missing = [k for k in keys if k not in data or data[k] is None]
    if missing:
        raise ConfigError(f"{context}: missing required keys: {', '.join(missing)}")


def col_index(ref) -> Optional[int]:
    """Accept 'A', 'AB' or 1-based ints; return 1-based column index."""
    if ref is None:
        return None
    if isinstance(ref, int):
        return ref
    return column_index_from_string(str(ref).strip().upper())


# ---------------------------------------------------------------------------
# Site configuration
# ---------------------------------------------------------------------------
# Load-blocking keys: the site's identity, plus the wells feature class --
# kept required because a wrong feature-class name fails loudly at the first
# arcpy cursor, unlike a defaulted-away CRS, which fails silently.
# The other keys init-site scaffolds
# (project_number, address, coordinate_system, default_gdb, ...) are
# informational -- absent, they change no tool's behaviour beyond a documented
# fallback, so they are validated but not required (ADR-0135).
# `config_validation.SITE_RECOMMENDED` still reports them, at WARNING.
SITE_REQUIRED = ["site_id", "site_name", "monitoring_wells_fc"]


@dataclass
class SiteConfig:
    data: dict
    path: Optional[Path] = None

    @classmethod
    def load(cls, path: Path) -> "SiteConfig":
        data = load_config(path)
        _require(data, SITE_REQUIRED, f"site config {path}")
        return cls(data=data, path=Path(path))

    # Typed accessors for SITE_REQUIRED fields — IDE-navigable, load-time validated.
    @property
    def site_id(self) -> str: return self.data["site_id"]
    @property
    def site_name(self) -> str: return self.data["site_name"]
    @property
    def monitoring_wells_fc(self) -> str: return self.data["monitoring_wells_fc"]

    def __getattr__(self, item):
        try:
            return self.data[item]
        except KeyError as exc:
            raise AttributeError(item) from exc

    def get(self, key, default=None):
        return self.data.get(key, default)


# ---------------------------------------------------------------------------
# Parser profile
# ---------------------------------------------------------------------------
@dataclass
class SheetProfile:
    sheet_name: str
    data_type: str
    raw: dict

    # Row anchors (1-based, may be None where not applicable)
    title_rows: List[int] = field(default_factory=list)
    group_header_row: Optional[int] = None
    analyte_header_row: Optional[int] = None
    units_row: Optional[int] = None
    screening_level_row: Optional[int] = None
    data_start_row: int = 2
    data_end_detection_strategy: str = "consecutive_blank_ids:3"

    # Column anchors (1-based after resolution)
    id_column: Optional[int] = None
    sample_id_column: Optional[int] = None
    depth_column: Optional[int] = None
    screen_interval_column: Optional[int] = None
    date_column: Optional[int] = None
    mpe_column: Optional[int] = None
    dtw_column: Optional[int] = None
    gwe_column: Optional[int] = None
    analyte_columns: List[int] = field(default_factory=list)
    ignored_columns: List[int] = field(default_factory=list)
    rpd_layout: dict = field(default_factory=dict)
    source_cell_tracking_enabled: bool = True

    @classmethod
    def from_dict(cls, d: dict) -> "SheetProfile":
        _require(d, ["sheet_name", "data_type", "data_start_row"],
                 f"sheet profile {d.get('sheet_name', '?')}")
        cols = d.get("analyte_columns")
        analyte_cols: List[int] = []
        if isinstance(cols, dict) and "from" in cols and "to" in cols:
            analyte_cols = list(range(col_index(cols["from"]), col_index(cols["to"]) + 1))
        elif isinstance(cols, list):
            analyte_cols = [col_index(c) for c in cols]
        sp = cls(
            sheet_name=d["sheet_name"], data_type=d["data_type"], raw=d,
            title_rows=d.get("title_rows", []) or [],
            group_header_row=d.get("group_header_row"),
            analyte_header_row=d.get("analyte_header_row"),
            units_row=d.get("units_row"),
            screening_level_row=d.get("screening_level_row"),
            data_start_row=int(d["data_start_row"]),
            data_end_detection_strategy=d.get("data_end_detection_strategy",
                                              "consecutive_blank_ids:3"),
            id_column=col_index(d.get("id_column") or d.get("location_column")),
            sample_id_column=col_index(d.get("sample_id_column")),
            depth_column=col_index(d.get("depth_column")),
            screen_interval_column=col_index(d.get("screen_interval_column")),
            date_column=col_index(d.get("date_column")),
            mpe_column=col_index(d.get("mpe_column")),
            dtw_column=col_index(d.get("dtw_column")),
            gwe_column=col_index(d.get("gwe_column")),
            analyte_columns=analyte_cols,
            ignored_columns=[col_index(c) for c in d.get("ignored_columns", [])],
            rpd_layout=d.get("rpd_layout", {}),
            source_cell_tracking_enabled=d.get("source_cell_tracking_enabled", True),
        )
        return sp


@dataclass
class ParserProfile:
    profile_id: str
    data: dict
    sheets: Dict[str, SheetProfile]
    date_system: str = "1900"
    formula_handling: str = "use_cached_then_qa"
    path: Optional[Path] = None

    @classmethod
    def load(cls, path: Path) -> "ParserProfile":
        data = load_config(path)
        _require(data, ["profile_id", "sheets"], f"parser profile {path}")
        if not (isinstance(data["sheets"], list)
                and all(isinstance(sd, dict) for sd in data["sheets"])):
            raise ConfigError(
                f"parser profile {path}: 'sheets' must be a list of mappings")
        sheets = {}
        for sd in data["sheets"]:
            sp = SheetProfile.from_dict(sd)
            sheets[sp.sheet_name] = sp
        return cls(profile_id=data["profile_id"], data=data, sheets=sheets,
                   date_system=str(data.get("date_system", "1900")),
                   formula_handling=data.get("formula_handling",
                                             "use_cached_then_qa"),
                   path=Path(path))

    def sheets_of_type(self, data_type: str) -> List[SheetProfile]:
        return [s for s in self.sheets.values() if s.data_type == data_type]


# ---------------------------------------------------------------------------
# Analyte dictionary / screening levels
# ---------------------------------------------------------------------------

# Canonical nondetect-qualifier vocabulary, shared by every report-family
# module so a result that imports as nondetect (result_parser.py's
# QUALIFIER_FLAGS: "U"/"UJ") also reports as nondetect. "BDL" is kept for
# back-compat with lab data using that alias, even though result_parser.py
# doesn't parse it. See issue #340 -- this used to be copy-pasted into seven
# modules, none of which included "UJ".
ND_QUALIFIERS = frozenset({"ND", "U", "UJ", "BDL"})


def load_analyte_dictionary(path: Path) -> dict:
    data = load_config(path)
    analytes = data.get("analytes", data)
    if not isinstance(analytes, dict):
        raise ConfigError(f"{path}: 'analytes' must be a mapping")
    for name, entry in analytes.items():
        if not isinstance(name, str):
            raise ConfigError(f"{path}: analyte name {name!r} must be a string")
        if name.startswith("_"):
            continue
        if not isinstance(entry, dict):
            raise ConfigError(f"analyte dictionary entry '{name}' must be a mapping")
        entry.setdefault("canonical_name", name)
        entry.setdefault("aliases", [])
        entry.setdefault("abbreviation", name)
        entry.setdefault("display_order", 9999)
        # #606: a bare string alias means one alias; any other wrong shape is rejected.
        if isinstance(entry["aliases"], str):
            entry["aliases"] = [entry["aliases"]]
        elif entry["aliases"] is None:
            entry["aliases"] = []
        elif not isinstance(entry["aliases"], list) or \
                not all(isinstance(a, str) for a in entry["aliases"]):
            raise ConfigError(f"{path}: '{name}' aliases must be a list of strings, "
                              f"got {entry['aliases']!r}")
        order = entry["display_order"]
        if isinstance(order, bool) or not isinstance(order, (int, float)):
            raise ConfigError(f"{path}: '{name}' display_order must be a number, "
                              f"got {order!r}")
    return analytes


def load_raw_screening_levels(path: Path) -> dict:
    """Unwrap levels for callers with their own validation and diagnostics."""
    data = load_config(path)
    levels = data.get("screening_levels", data)
    if levels is None:  # a blank `screening_levels:` means no levels
        return {}
    if not isinstance(levels, dict):
        raise ConfigError(f"{path}: 'screening_levels' must be a mapping")
    return levels


def _screening_entry(entry, matrix, analyte, path=None):
    if entry is None:
        return None
    prefix = f"{path}: " if path is not None else ""
    if not isinstance(entry, dict):
        raise ConfigError(f"{prefix}screening_levels.{matrix}.{analyte} must be a mapping")
    value = entry.get("value")
    if value is None:
        return entry  # no established threshold
    try:
        number = parse_finite_float(value)
    except InputError as exc:
        raise ConfigError(
            f"{prefix}screening level for {matrix!r}/{analyte!r}: {exc}") from exc
    return {**entry, "value": number} if isinstance(value, str) else entry


def checked_screening_levels(levels: dict, *, path=None) -> dict:
    """Check all canonical thresholds before opening a batch, without mutating input."""
    if not isinstance(levels, dict):
        raise ConfigError("'screening_levels' must be a mapping")
    checked = levels.copy()
    for matrix, entries in levels.items():
        if entries is None or str(matrix).startswith("_"):
            continue
        if not isinstance(entries, dict):
            prefix = f"{path}: " if path is not None else ""
            raise ConfigError(f"{prefix}screening_levels.{matrix} must be a mapping")
        checked[matrix] = entries.copy()
        for analyte, entry in entries.items():
            if not str(analyte).startswith("_"):
                checked[matrix][analyte] = _screening_entry(entry, matrix, analyte, path)
    return checked


def load_screening_levels(path: Path) -> dict:
    """Return canonical {matrix: {analyte: {value, units, source}}} thresholds."""
    return checked_screening_levels(load_raw_screening_levels(path), path=path)


def screening_for(screening_levels: dict, matrix: str,
                  canonical: str) -> Optional[dict]:
    # Normalizers can also receive a dictionary directly, without a file load.
    if str(matrix).startswith("_") or str(canonical).startswith("_"):
        return None  # metadata skipped by the preflight
    entries = screening_levels.get(matrix)
    if entries is None:
        return None
    if not isinstance(entries, dict):
        raise ConfigError(f"screening_levels.{matrix} must be a mapping")
    return _screening_entry(entries.get(canonical), matrix, canonical)


def validate_screening_numbers(levels: dict, *, path=None) -> None:
    """Check raw thresholds before either YAML layout is flattened or transposed."""
    def check(key, value):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return  # Existing shape checks handle non-numbers (#650).
        except OverflowError:
            number = math.inf
        if not math.isfinite(number):
            prefix = f"{path}: " if path is not None else ""
            raise ConfigError(
                f"{prefix}screening level for {key} is not a finite number ({value!r}).")

    for outer, entries in levels.items():
        if not isinstance(entries, dict):
            check(repr(outer), entries)
            continue
        for inner, entry in entries.items():
            key = f"{outer!r}/{inner!r}"
            if isinstance(entry, dict):
                for field in ("value", "level"):
                    if field in entry:
                        check(key, entry[field])
            else:
                check(key, entry)


class NoLevelsInUnit(ConfigError):
    """Every level in the file is in another dimension than the one asked for."""


def _other_dimension_matrix(analytes: dict, unit: str, path, matrix) -> bool:
    """True when every valued level of a matrix is in another dimension than
    *unit* (a level with no declared unit counts as *unit*). A matrix that
    mixes dimensions is not skipped, so a mistyped unit (``mg/kg`` in GW)
    still raises; an unknown unit raises here, naming its level (#779 review)."""
    from .units import dimension_of
    target, dims = dimension_of(unit), set()
    for analyte, e in analytes.items():
        value = e.get("value") if isinstance(e, dict) else e
        if value is None:
            continue
        try:
            if isinstance(value, bool):  # float(True) == 1.0 (#781)
                raise ValueError
            float(value)  # a skipped matrix still gets its typos reported
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                f"{path}: screening level for {analyte!r} in matrix "
                f"{matrix!r} is not a number ({value!r}).") from exc
        declared = e.get("units") if isinstance(e, dict) else None
        if declared and dimension_of(declared) is None:
            raise ConfigError(
                f"{path}: screening level for {analyte!r} in matrix {matrix!r}: "
                f"unknown unit {declared!r}; this command screens in {unit}.")
        dims.add(dimension_of(declared) if declared else target)
    return bool(dims) and target is not None and target not in dims


def load_flat_screening_levels(path: Path, unit: Optional[str] = None, *,
                               preserve_precision: bool = False) -> Dict[str, float]:
    """Load a ``--screening-levels``/``--sl-path`` YAML for the matrix-agnostic
    report commands, which expect a flat ``{AnalyteName: value}`` mapping.

    Set preserve_precision when the report also uses that conversion
    for its results, so equal readings and levels compare equally (#755).

    Accepts two shapes:

    - Already flat: ``{AnalyteName: value}`` (legacy per-report files).
    - Matrix-nested (the shipped ``screening_levels.yaml`` shape,
      ``{matrix: {AnalyteName: {value, units, source}}}``): flattened across
      matrices, since these commands have no per-row Matrix to disambiguate.
      Raises ``ConfigError`` if the same analyte carries two different
      non-null values in different matrices -- there is no safe way to pick
      one, so this fails loudly instead of silently choosing the wrong one
      (issue #341).

    A file that *mixes* the two shapes is rejected with ``ConfigError``: the
    old "any value is a dict" test sent such a file down the nested branch,
    where every flat key was skipped and the result was silently ``{}`` --
    a screening surface with no levels reports no exceedances (issue #434).
    ``None`` values are ignored when classifying, so a blank level
    (``Benzene:``) and an empty matrix (``SO:``) stay legal in either shape.

    With ``unit``, a nested entry's declared ``units`` are converted to
    ``unit`` (ADR-0022 registry). A matrix whose declared units are all in
    another dimension (a SOIL mg/kg block when ``unit`` is ug/L) is skipped;
    an unknown unit, or one entry in another dimension inside a matrix that
    otherwise matches, raises ``ConfigError`` (ADR-0153). Flat values carry no units and are taken as ``unit``
    (#757).
    """
    raw = load_raw_screening_levels(path)
    validate_screening_numbers(raw, path=path)
    if not raw:
        return {}

    present = {k: v for k, v in raw.items() if v is not None}
    nested_keys = [k for k, v in present.items() if isinstance(v, dict)]
    if nested_keys and len(nested_keys) != len(present):
        flat_keys = [k for k in present if not isinstance(present[k], dict)]
        raise ConfigError(
            f"{path}: screening-levels file mixes matrix-nested entries "
            f"({', '.join(sorted(str(k) for k in nested_keys))}) with flat "
            f"entries ({', '.join(sorted(str(k) for k in flat_keys))}). "
            f"Use either {{matrix: {{AnalyteName: value}}}} or a flat "
            f"{{AnalyteName: value}} mapping, not both.")

    if not nested_keys:
        out = {}
        for k, v in raw.items():
            if v is None:
                continue
            try:
                if isinstance(v, bool):  # float(True) == 1.0 (#781)
                    raise ValueError
                out[str(k)] = float(v)
            except (TypeError, ValueError) as exc:
                raise ConfigError(
                    f"{path}: screening level for {k!r} is not a number "
                    f"({v!r}).") from exc
        return out

    flat: Dict[str, float] = {}
    sources: Dict[str, str] = {}
    skipped: list = []
    for matrix, analytes in raw.items():
        if not isinstance(analytes, dict):
            continue
        if unit and _other_dimension_matrix(analytes, unit, path, matrix):
            skipped.append(str(matrix))
            continue  # a SOIL mg/kg block never screens water results (ADR-0153)
        for analyte, entry in analytes.items():
            value = entry.get("value") if isinstance(entry, dict) else entry
            if value is None:
                continue
            try:
                if isinstance(value, bool):  # float(True) == 1.0 (#781)
                    raise ValueError
                value = float(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(
                    f"{path}: screening level for {analyte!r} in matrix "
                    f"{matrix!r} is not a number ({value!r}).") from exc
            if unit and isinstance(entry, dict) and entry.get("units"):
                from .units import UnitError, convert
                try:
                    value = convert(value, entry["units"], unit,
                                    preserve_precision=preserve_precision)
                except UnitError as exc:
                    raise ConfigError(
                        f"{path}: screening level for {analyte!r} in matrix "
                        f"{matrix!r}: {exc}; this command screens in {unit}."
                    ) from exc
            if analyte in flat and flat[analyte] != value:
                raise ConfigError(
                    f"{path}: analyte {analyte!r} has conflicting screening "
                    f"levels across matrices ({sources[analyte]}={flat[analyte]!r} "
                    f"vs {matrix}={value!r}); this command has no per-row "
                    f"Matrix to disambiguate -- provide a flat, single-matrix "
                    f"{{AnalyteName: value}} screening-levels file instead.")
            flat[analyte] = value
            sources[analyte] = matrix
    if skipped and not flat:  # #434: no levels must not read as no exceedances
        raise NoLevelsInUnit(
            f"{path}: every screening level is in matrix "
            f"{', '.join(sorted(skipped))}, in another dimension than {unit}; "
            f"this command screens in {unit}, so none applies.")
    return flat


# ---------------------------------------------------------------------------
# Figure spec
# ---------------------------------------------------------------------------
FIGURE_REQUIRED = ["figure_spec_id", "map_type", "matrix", "layout_name",
                   "figure_title", "output_filename_pattern", "callout_template"]


@dataclass
class FigureSpec:
    data: dict
    path: Optional[Path] = None

    @classmethod
    def load(cls, path: Path) -> "FigureSpec":
        data = load_config(path)
        _require(data, FIGURE_REQUIRED, f"figure spec {path}")
        return cls(data=data, path=Path(path))

    def __getattr__(self, item):
        try:
            return self.data[item]
        except KeyError as exc:
            raise AttributeError(item) from exc

    def get(self, key, default=None):
        return self.data.get(key, default)

    def analyte_list(self, analyte_dictionary: dict,
                     analyte_set_name: Optional[str] = None,
                     custom_list: Optional[List[str]] = None) -> List[str]:
        """Resolve the ordered canonical analyte list for this figure."""
        if custom_list:
            names = custom_list
        else:
            sets = self.data.get("analyte_sets", {})
            set_name = analyte_set_name or self.data.get("default_analyte_set")
            if set_name and set_name in sets:
                names = sets[set_name]
            else:
                names = self.data.get("analytes", [])
        if not names:
            raise ConfigError(f"figure spec {self.data.get('figure_spec_id')}: "
                              f"no analyte set resolved")
        ordered = sorted(
            names,
            key=lambda n: analyte_dictionary.get(n, {}).get("display_order", 9999))
        return ordered


# ---------------------------------------------------------------------------
# Harvest configuration (field-typed; canonical home — deltas H1/C5)
# ---------------------------------------------------------------------------
VALID_STATUSES = ("downloaded", "skipped", "failed")


@dataclass
class HarvestConfig:
    """Attachment-harvest job config.

    The ``url``-XOR-``item_id`` invariant is validated at construction in
    ``.load`` (the single validation source per MERGE_PLAN §2). Direct
    construction stays permissive so ``layer_ref()`` can raise lazily — this
    preserves the harness's existing semantics/tests.
    """
    directory: str
    group_template: str
    filename_template: str
    item_id: str | None = None
    url: str | None = None
    # Index into the item's COMBINED layers+tables list (layers first, then
    # tables) — the same continuous numbering AGOL uses for the portal
    # ``?sublayer=N`` URL parameter and REST service sublayer ids. It is NOT
    # an index into the arcgis Python API's separate ``.layers[]`` /
    # ``.tables[]`` arrays. Only used with ``item_id``; ignored for ``url``.
    layer_index: int = 0
    # Harvest every attachment-bearing layer AND table of the item in one
    # run (each under its own sanitized-name subfolder). Requires ``item_id``;
    # mutually exclusive with ``layer_index`` and ``incremental`` — see
    # ``.load``.
    all_sublayers: bool = False
    where: str = "1=1"
    incremental: bool = False
    skip_existing: bool = True
    retries: int = 3
    backoff_seconds: float = 2

    def layer_ref(self) -> str:
        if self.url:
            return self.url
        if self.item_id:
            return self.item_id
        raise ValueError("HarvestConfig requires either url or item_id")

    @classmethod
    def load(cls, path: Path) -> "HarvestConfig":
        """Load a harvest job config from nested YAML/JSON.

        Flattens the ``connection``/``layer``/``output``/``options`` sections
        into the field-typed dataclass and validates the url-XOR-item_id
        invariant on the dataclass. Returns ONLY the config — ``connection.
        profile`` is a session concern owned by ``runtime/sessions.py`` and the
        CLI override whitelist is an adapter concern (deltas H1).
        """
        data = load_config(path)
        layer = data.get("layer") or {}
        output = data.get("output") or {}
        options = data.get("options") or {}

        _require(output, ["directory", "group_template", "filename_template"],
                 f"harvest config {path} output")

        item_id = layer.get("item_id")
        url = layer.get("url")
        if bool(item_id) == bool(url):
            raise ConfigError(
                f"harvest config {path}: layer must set exactly one of "
                f"'url' or 'item_id'")

        all_sublayers = bool(layer.get("all_sublayers", False))
        if all_sublayers:
            if url:
                raise ConfigError(
                    f"harvest config {path}: all_sublayers requires item_id, "
                    f"not url (a url targets exactly one layer/table)")
            # layer_index defaults to 0 even when absent, so check the RAW
            # YAML dict for an explicit key — the two selections are
            # mutually exclusive.
            if "layer_index" in layer:
                raise ConfigError(
                    f"harvest config {path}: all_sublayers and layer_index "
                    f"are mutually exclusive — pick one")
            if options.get("incremental", False):
                raise ConfigError(
                    f"harvest config {path}: all_sublayers cannot be "
                    f"combined with incremental — last-run state is kept "
                    f"per output directory, so one shared directory would "
                    f"conflate 'last run' across unrelated sublayers")

        where = layer.get("where")
        return cls(
            directory=output["directory"],
            group_template=output["group_template"],
            filename_template=output["filename_template"],
            item_id=item_id,
            url=url,
            # layer_index counts across layers-then-tables combined (AGOL
            # ?sublayer=N numbering), not the API's separate arrays — see the
            # field comment on the dataclass.
            layer_index=layer.get("layer_index", 0),
            all_sublayers=all_sublayers,
            where=where if where is not None else "1=1",
            incremental=options.get("incremental", False),
            skip_existing=options.get("skip_existing", True),
            retries=options.get("retries", 3),
            backoff_seconds=options.get("backoff_seconds", 2),
        )
