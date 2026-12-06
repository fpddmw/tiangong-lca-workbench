"""Loader and schema integrity validator for the canonical bilingual LCA glossary."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

try:
    from dataset_checks.content_hygiene import (
        CJK_IDEOGRAPH_RE,
        UNTRANSLATED_EN_BOILERPLATE_RE,
    )
except ImportError:
    try:
        from .content_hygiene import (
            CJK_IDEOGRAPH_RE,
            UNTRANSLATED_EN_BOILERPLATE_RE,
        )
    except ImportError:
        from content_hygiene import (  # type: ignore[import-not-found]
            CJK_IDEOGRAPH_RE,
            UNTRANSLATED_EN_BOILERPLATE_RE,
        )

SCHEMA = "tiangong-lca-workbench.bilingual-glossary.v1"
DEFAULT_GLOSSARY_PATH = Path(__file__).resolve().parent / "bilingual_glossary.json"

GEOGRAPHY_GROUPS: tuple[str, ...] = ("iso_3166", "lca_regions", "power_grids")
TERM_SECTIONS: tuple[str, ...] = (
    "administrative_short_descriptions",
    "flow_properties",
    "unit_groups",
    "treatment_standards_routes",
    "mix_and_location_types",
    "functional_unit_flow_properties",
    "intended_applications",
)


def _validate_string_map(section_name: str, mapping: Any, errors: list[str]) -> None:
    if not isinstance(mapping, dict) or not mapping:
        errors.append(f"Section {section_name!r} must be a non-empty JSON object.")
        return
    for key, val in mapping.items():
        if not isinstance(key, str) or not key.strip():
            errors.append(f"Section {section_name!r} contains an empty or non-string key: {key!r}.")
            continue
        if not isinstance(val, str) or not val.strip():
            errors.append(f"Section {section_name!r}[{key!r}] must be a non-empty string.")
            continue
        if not CJK_IDEOGRAPH_RE.search(val):
            errors.append(
                f"Section {section_name!r}[{key!r}] Chinese translation {val!r} contains no CJK characters."
            )
        if UNTRANSLATED_EN_BOILERPLATE_RE.search(val):
            errors.append(
                f"Section {section_name!r}[{key!r}] Chinese translation {val!r} retains untranslated English boilerplate."
            )


def validate_bilingual_glossary(data: Any) -> list[str]:
    """Validate structure, uniqueness, and Chinese hygiene of a bilingual glossary dict."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["Glossary root must be a JSON object."]

    if data.get("schema") != SCHEMA:
        errors.append(f"Unexpected glossary schema: {data.get('schema')!r} (expected {SCHEMA!r}).")
    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        errors.append("Glossary 'version' must be a non-empty string.")

    geographies = data.get("geographies")
    if not isinstance(geographies, dict):
        errors.append("Glossary 'geographies' must be a JSON object.")
    else:
        seen_geo: dict[str, str] = {}
        for group in GEOGRAPHY_GROUPS:
            group_map = geographies.get(group)
            _validate_string_map(f"geographies.{group}", group_map, errors)
            if isinstance(group_map, dict):
                for code in group_map:
                    if code in seen_geo:
                        errors.append(
                            f"Duplicate geography code {code!r} across 'geographies.{seen_geo[code]}' and 'geographies.{group}'."
                        )
                    else:
                        seen_geo[code] = group

    for section in TERM_SECTIONS:
        _validate_string_map(section, data.get(section), errors)

    return errors


def load_bilingual_glossary(
    path: Path | str | None = None,
    *,
    validate: bool = True,
) -> dict[str, Any]:
    """Load and optionally validate ``bilingual_glossary.json``."""
    target = Path(path) if path is not None else DEFAULT_GLOSSARY_PATH
    data = json.loads(target.read_text(encoding="utf-8"))
    if validate:
        errors = validate_bilingual_glossary(data)
        if errors:
            raise ValueError(f"Invalid bilingual glossary at {target}: " + "; ".join(errors[:5]))
    return copy.deepcopy(data)


def get_geography_map(glossary: dict[str, Any] | None = None) -> dict[str, str]:
    """Return a flat ``geography_code -> zh`` map combining ISO-3166, LCA regions, and power grids."""
    data = glossary if glossary is not None else load_bilingual_glossary()
    geographies = data.get("geographies") if isinstance(data, dict) else {}
    merged: dict[str, str] = {}
    if isinstance(geographies, dict):
        for group in GEOGRAPHY_GROUPS:
            group_map = geographies.get(group)
            if isinstance(group_map, dict):
                merged.update(group_map)
    return merged


def lookup_geography_zh(
    code: str,
    glossary: dict[str, Any] | None = None,
) -> str | None:
    """Look up the canonical Simplified Chinese label for a geography or grid code."""
    key = (code or "").strip()
    if not key:
        return None
    return get_geography_map(glossary).get(key)


def lookup_term_zh(
    section: str,
    en_text: str,
    glossary: dict[str, Any] | None = None,
    *,
    case_insensitive: bool = True,
) -> str | None:
    """Look up the canonical Simplified Chinese translation for an English term in a glossary section."""
    if section not in TERM_SECTIONS:
        raise ValueError(f"Unknown glossary section: {section!r} (expected one of {', '.join(TERM_SECTIONS)})")
    key = (en_text or "").strip()
    if not key:
        return None
    data = glossary if glossary is not None else load_bilingual_glossary()
    section_map = data.get(section)
    if not isinstance(section_map, dict):
        return None
    if key in section_map:
        return section_map[key]
    if case_insensitive:
        folded = key.casefold()
        for candidate, zh_val in section_map.items():
            if candidate.casefold() == folded:
                return zh_val
    return None
