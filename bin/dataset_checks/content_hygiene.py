"""Deterministic bilingual hygiene and canonical dataset version checks."""
from __future__ import annotations

import re
from typing import Any

CANONICAL_INITIAL_VERSION = "01.01.000"
VERSION_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{3})$")
CJK_IDEOGRAPH_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
CJK_FULLWIDTH_PUNCT_RE = re.compile(
    r"[\u3001-\u3003\u3008-\u3011\u3014-\u3015\uFF01-\uFF0F\uFF1A-\uFF20\uFF3B-\uFF40\uFF5B-\uFF65]"
)
UNTRANSLATED_EN_BOILERPLATE_RE = re.compile(
    r"\b(?:production\s+mix|consumption\s+mix|at\s+(?:the\s+)?plant|at\s+regional\s+storage"
    r"|to\s+consumers?|to\s+waste\s+(?:incineration|treatment|landfill)"
    r"|unit\s+process,\s*single\s+operation|system\s+process|market\s+for"
    r"|treatment\s+of|source-specific\s+production|technology\s+mix)\b",
    re.IGNORECASE,
)

NAME_SEGMENTS_BY_ROOT: dict[str, tuple[str, tuple[str, ...]]] = {
    "processDataSet": (
        "processInformation",
        ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "functionalUnitFlowProperties"),
    ),
    "flowDataSet": (
        "flowInformation",
        ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "flowProperties"),
    ),
    "lifeCycleModelDataSet": (
        "lifeCycleModelInformation",
        ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "functionalUnitFlowProperties"),
    ),
}

ROOT_TO_ADMIN_KEYS: dict[str, str] = {
    "processDataSet": "processDataSet",
    "flowDataSet": "flowDataSet",
    "lifeCycleModelDataSet": "lifeCycleModelDataSet",
    "sourceDataSet": "sourceDataSet",
    "contactDataSet": "contactDataSet",
}

EXCHANGE_COMMENT_MAX_CHARS = 500

KNOWN_ILCD_FLOW_PROPERTIES: dict[str, dict[str, str]] = {
    "93a60a56-a3c8-11da-a746-0800200b9a66": {
        "dimension": "mass",
        "label": "Mass",
        "unit": "kg",
    },
    "93a60a56-a3c8-22da-a746-0800200c9a66": {
        "dimension": "volume",
        "label": "Volume",
        "unit": "m3",
    },
    "93a60a56-a3c8-11da-a746-0800200c9a66": {
        "dimension": "net_calorific_value",
        "label": "Net calorific value",
        "unit": "MJ",
    },
    "93a60a56-a3c8-14da-a746-0800200c9a66": {
        "dimension": "gross_calorific_value",
        "label": "Gross calorific value",
        "unit": "MJ",
    },
    "93a60a56-a3c8-19da-a746-0800200c9a66": {
        "dimension": "area",
        "label": "Area",
        "unit": "m2",
    },
    "93a60a56-a3c8-21da-a746-0800200c9a66": {
        "dimension": "area_time",
        "label": "Area * time",
        "unit": "m2*a",
    },
    "01846770-4cfe-4a25-8ad9-919d8d378345": {
        "dimension": "number_of_items",
        "label": "Number of items",
        "unit": "Item(s)",
    },
    "838aaa20-0117-11db-92e3-0800200c9a66": {
        "dimension": "goods_transport",
        "label": "Goods transport (mass*distance)",
        "unit": "t*km",
    },
    "838aaa23-0117-11db-92e3-0800200c9a66": {
        "dimension": "length",
        "label": "Length",
        "unit": "m",
    },
    "93a60a56-a3c8-17da-a746-0800200c9a66": {
        "dimension": "radioactivity",
        "label": "Radioactivity",
        "unit": "kBq",
    },
}

FLOW_PROPERTY_EXPECTATIONS: dict[str, tuple[str, str, frozenset[str]]] = {
    "mass": ("Mass", "kg", frozenset({"93a60a56-a3c8-11da-a746-0800200b9a66"})),
    "volume": ("Volume", "m3", frozenset({"93a60a56-a3c8-22da-a746-0800200c9a66"})),
    "net_calorific_value": (
        "Net calorific value",
        "MJ",
        frozenset({"93a60a56-a3c8-11da-a746-0800200c9a66"}),
    ),
    "gross_calorific_value": (
        "Gross calorific value",
        "MJ",
        frozenset({"93a60a56-a3c8-14da-a746-0800200c9a66"}),
    ),
    "energy_mj": (
        "Calorific value",
        "MJ",
        frozenset(
            {
                "93a60a56-a3c8-11da-a746-0800200c9a66",
                "93a60a56-a3c8-14da-a746-0800200c9a66",
            }
        ),
    ),
    "area": ("Area", "m2", frozenset({"93a60a56-a3c8-19da-a746-0800200c9a66"})),
    "area_time": ("Area * time", "m2*a", frozenset({"93a60a56-a3c8-21da-a746-0800200c9a66"})),
    "number_of_items": (
        "Number of items",
        "Item(s)",
        frozenset({"01846770-4cfe-4a25-8ad9-919d8d378345"}),
    ),
    "goods_transport": (
        "Goods transport (mass*distance)",
        "t*km",
        frozenset({"838aaa20-0117-11db-92e3-0800200c9a66"}),
    ),
    "length": ("Length", "m", frozenset({"838aaa23-0117-11db-92e3-0800200c9a66"})),
    "radioactivity": ("Radioactivity", "kBq", frozenset({"93a60a56-a3c8-17da-a746-0800200c9a66"})),
}

PAREN_UNIT_RE = re.compile(
    r"(?:\(|（)((?:[^()（）]|\([^()（）]*\)|（[^()（）]*）)+)(?:\)|）)"
)
NCV_HINT_RE = re.compile(r"\bnet\s+calorific\s+value\b|净热值|低位(?:发)?热值", re.IGNORECASE)
GCV_HINT_RE = re.compile(r"\bgross\s+calorific\s+value\b|总热值|毛热值|高位(?:发)?热值", re.IGNORECASE)
NON_TARGET_COMPOUND_RE = re.compile(
    r"\b(?:normal|standard)\s+volume\b|标准体积|标态体积"
    r"|\bvolume\s*[*×·]\s*(?:time|distance)\b|体积\s*(?:乘以|[*×·])\s*(?:时间|距离)"
    r"|\bmass\s*[*×·]\s*time\b|质量\s*(?:乘以|[*×·])\s*时间"
    r"|\bperson\s+transport\b|客运|人员运输",
    re.IGNORECASE,
)

SHORT_DESC_DIMENSION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "goods_transport",
        re.compile(
            r"\bgoods\s+transport\b(?:\s*\(\s*mass\s*[*×·]\s*distance\s*\))?"
            r"|货物(?:周转量|运输)(?:\s*[（(]\s*质量\s*[*×·]\s*距离\s*[)）])?"
        ),
    ),
    ("area_time", re.compile(r"\barea\s*[*×·-]\s*time\b|面积\s*(?:乘以|[*×·-])?\s*时间")),
    ("net_calorific_value", re.compile(r"\bnet\s+calorific\s+value\b|净热值|低位(?:发)?热值")),
    ("gross_calorific_value", re.compile(r"\bgross\s+calorific\s+value\b|总热值|毛热值|高位(?:发)?热值")),
    ("radioactivity", re.compile(r"\bradioactivity\b|放射性")),
    ("number_of_items", re.compile(r"\bnumber\s+of\s+items?\b|\bitem\s+count\b|物品数量|件数")),
    ("length", re.compile(r"\blength\b|长度")),
    ("volume", re.compile(r"\bvolume\b|体积")),
    ("area", re.compile(r"\barea\b|面积")),
    ("mass", re.compile(r"\bmass\b|质量")),
)

BASIS_DIMENSION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("goods_transport", re.compile(r"\bgoods\s+transport\s+basis\b|货物(?:周转量|运输)计量")),
    ("area_time", re.compile(r"\barea[- *×·]+time\s+basis\b|面积(?:乘以|[*×·])?时间计量")),
    ("net_calorific_value", re.compile(r"\bnet\s+calorific\s+value\s+basis\b|(?:净热值|低位(?:发)?热值)计量")),
    ("gross_calorific_value", re.compile(r"\bgross\s+calorific\s+value\s+basis\b|(?:总热值|毛热值|高位(?:发)?热值)计量")),
    ("radioactivity", re.compile(r"\bradioactivity\s+basis\b|放射性计量")),
    ("number_of_items", re.compile(r"\b(?:number\s+of\s+items?|item\s+count)\s+basis\b|(?:物品数量|件数|数量)计量")),
    ("length", re.compile(r"\blength\s+basis\b|长度计量")),
    ("volume", re.compile(r"\bvolume\s+basis\b|体积计量")),
    ("area", re.compile(r"\barea\s+basis\b|面积计量")),
    ("mass", re.compile(r"\bmass\s+basis\b|质量计量")),
    ("energy_mj", re.compile(r"\b(?:calorific\s+value|energy)\s+basis\b|(?:热值|能量)计量")),
)

UNIT_TOKEN_TO_DIMENSION: dict[str, str] = {
    "t*km": "goods_transport",
    "t·km": "goods_transport",
    "t×km": "goods_transport",
    "m2*a": "area_time",
    "m²*a": "area_time",
    "m2·a": "area_time",
    "m²·a": "area_time",
    "m2×a": "area_time",
    "m²×a": "area_time",
    "m3": "volume",
    "m³": "volume",
    "m2": "area",
    "m²": "area",
    "m": "length",
    "kg": "mass",
    "mj": "energy_mj",
    "item(s)": "number_of_items",
    "items": "number_of_items",
    "item": "number_of_items",
    "pcs": "number_of_items",
    "kbq": "radioactivity",
    "bq": "radioactivity",
}

STANDALONE_SEGMENT_TO_DIMENSION: dict[str, str] = {
    "length": "length",
    "长度": "length",
    "mass": "mass",
    "质量": "mass",
    "volume": "volume",
    "体积": "volume",
    "area": "area",
    "面积": "area",
    "area * time": "area_time",
    "area*time": "area_time",
    "area-time": "area_time",
    "面积乘以时间": "area_time",
    "面积时间": "area_time",
    "net calorific value": "net_calorific_value",
    "净热值": "net_calorific_value",
    "低位热值": "net_calorific_value",
    "低位发热量": "net_calorific_value",
    "gross calorific value": "gross_calorific_value",
    "总热值": "gross_calorific_value",
    "毛热值": "gross_calorific_value",
    "高位热值": "gross_calorific_value",
    "高位发热量": "gross_calorific_value",
    "number of items": "number_of_items",
    "物品数量": "number_of_items",
    "件数": "number_of_items",
    "goods transport": "goods_transport",
    "goods transport (mass*distance)": "goods_transport",
    "货物运输": "goods_transport",
    "货物运输（质量×距离）": "goods_transport",
    "货物运输(质量×距离)": "goods_transport",
    "货物周转量": "goods_transport",
    "radioactivity": "radioactivity",
    "放射性": "radioactivity",
}


def parse_version_tuple(version: str) -> tuple[int, int, int] | None:
    """Parse an NN.NN.NNN dataset version into an integer 3-tuple."""
    match = VERSION_RE.fullmatch((version or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _find_dataset_root(raw: dict[str, Any]) -> tuple[str, dict[str, Any]] | tuple[None, None]:
    if not isinstance(raw, dict):
        return None, None
    for root_key in ROOT_TO_ADMIN_KEYS:
        body = raw.get(root_key)
        if isinstance(body, dict):
            return root_key, body
    return None, None


def extract_predecessor_versions(raw: dict[str, Any]) -> list[str]:
    """Extract declared @version values from common:referenceToPrecedingDataSetVersion."""
    _, body = _find_dataset_root(raw)
    if not body:
        return []
    admin = body.get("administrativeInformation")
    if not isinstance(admin, dict):
        return []
    pub = admin.get("publicationAndOwnership")
    if not isinstance(pub, dict):
        return []
    preds = _as_list(pub.get("common:referenceToPrecedingDataSetVersion"))
    versions: list[str] = []
    for entry in preds:
        if isinstance(entry, dict):
            ver = entry.get("@version")
            if isinstance(ver, str) and ver.strip():
                versions.append(ver.strip())
    return versions


def check_candidate_version(
    version: str,
    path: str,
    *,
    predecessor_versions: list[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Enforce canonical initial version (01.01.000) and predecessor increment rules."""
    ver = (version or "").strip()
    ver_tuple = parse_version_tuple(ver)
    if ver_tuple is None:
        return []

    if ver.startswith("00."):
        return [
            {
                "code": "forbidden-dataset-version",
                "path": path,
                "version": ver,
                "detail": (
                    f"Dataset version '{ver}' is forbidden; use canonical initial version "
                    f"'{CANONICAL_INITIAL_VERSION}' for new datasets or increment an existing 01.xx.xxx predecessor."
                ),
            }
        ]

    parsed_preds: list[tuple[tuple[int, int, int], str]] = []
    for pver in predecessor_versions:
        pt = parse_version_tuple(pver)
        if pt is not None:
            parsed_preds.append((pt, pver.strip()))

    if not parsed_preds:
        if ver != CANONICAL_INITIAL_VERSION:
            return [
                {
                    "code": "non-canonical-initial-version",
                    "path": path,
                    "version": ver,
                    "expected": CANONICAL_INITIAL_VERSION,
                    "detail": (
                        f"Net-new candidate dataset must use canonical initial version "
                        f"'{CANONICAL_INITIAL_VERSION}' (got '{ver}'); if revising an existing version, "
                        "declare common:referenceToPrecedingDataSetVersion."
                    ),
                }
            ]
        return []

    max_pred_tuple, max_pred_str = max(parsed_preds, key=lambda item: item[0])
    if ver_tuple <= max_pred_tuple:
        return [
            {
                "code": "version-not-greater-than-predecessor",
                "path": path,
                "version": ver,
                "predecessor_version": max_pred_str,
                "detail": (
                    f"Revision version '{ver}' must be strictly greater than "
                    f"declared predecessor '{max_pred_str}'."
                ),
            }
        ]
    return []


def _check_name_segments(root_key: str, body: dict[str, Any], path: str) -> list[dict[str, Any]]:
    spec = NAME_SEGMENTS_BY_ROOT.get(root_key)
    if not spec:
        return []
    info_key, seg_fields = spec
    info = body.get(info_key)
    if not isinstance(info, dict):
        return []
    dsi = info.get("dataSetInformation")
    if not isinstance(dsi, dict):
        return []
    name_obj = dsi.get("name")
    if not isinstance(name_obj, dict):
        return []

    seg_map: dict[str, dict[str, str]] = {}
    union_langs: set[str] = set()
    for seg_field in seg_fields:
        lang_texts: dict[str, str] = {}
        for item in _as_list(name_obj.get(seg_field)):
            if not isinstance(item, dict):
                continue
            lang = item.get("@xml:lang")
            text = item.get("#text")
            if not isinstance(lang, str) or not isinstance(text, str):
                continue
            lang_norm = lang.strip().lower()
            text_clean = text.strip()
            if not lang_norm or text_clean in ("", "-"):
                continue
            if lang_norm not in lang_texts:
                lang_texts[lang_norm] = text_clean
            union_langs.add(lang_norm)
        seg_map[seg_field] = lang_texts

    issues: list[dict[str, Any]] = []
    if union_langs:
        for seg_field in seg_fields:
            lang_texts = seg_map[seg_field]
            if not lang_texts and seg_field != "baseName":
                continue
            for lang in sorted(union_langs):
                if lang not in lang_texts:
                    issues.append(
                        {
                            "code": "name-segment-language-mismatch",
                            "path": path,
                            "field": seg_field,
                            "missing_language": lang,
                            "detail": (
                                f"Name segment '{seg_field}' is missing '@xml:lang=\"{lang}\"' "
                                f"while sibling name segments provide '{lang}'."
                            ),
                        }
                    )

    tsr = seg_map.get("treatmentStandardsRoutes", {})
    mlt = seg_map.get("mixAndLocationTypes", {})
    for lang in sorted(set(tsr) & set(mlt)):
        tsr_norm = " ".join(tsr[lang].split()).casefold()
        mlt_norm = " ".join(mlt[lang].split()).casefold()
        if tsr_norm and tsr_norm == mlt_norm:
            issues.append(
                {
                    "code": "duplicate-name-segment",
                    "path": path,
                    "language": lang,
                    "detail": (
                        "Name segments 'treatmentStandardsRoutes' and 'mixAndLocationTypes' "
                        f"have identical '{lang}' text ({tsr[lang]!r})."
                    ),
                }
            )
    return issues


def _check_exchange_comments(root_key: str, body: dict[str, Any], path: str) -> list[dict[str, Any]]:
    if root_key != "processDataSet":
        return []
    exchanges_obj = body.get("exchanges")
    if not isinstance(exchanges_obj, dict):
        return []
    issues: list[dict[str, Any]] = []
    for idx, exchange in enumerate(_as_list(exchanges_obj.get("exchange"))):
        if not isinstance(exchange, dict):
            continue
        gc = exchange.get("generalComment")
        for gc_idx, item in enumerate(_as_list(gc)):
            if not isinstance(item, dict):
                continue
            text = item.get("#text")
            if isinstance(text, str) and len(text) > EXCHANGE_COMMENT_MAX_CHARS:
                lang = str(item.get("@xml:lang") or "").strip()
                json_path = f"/processDataSet/exchanges/exchange/{idx}/generalComment"
                if isinstance(gc, list):
                    json_path += f"/{gc_idx}"
                issues.append(
                    {
                        "code": "exchange-general-comment-too-long",
                        "path": path,
                        "json_path": json_path,
                        "language": lang,
                        "length": len(text),
                        "maximum": EXCHANGE_COMMENT_MAX_CHARS,
                        "detail": (
                            f"Exchange generalComment for '{lang or 'unknown'}' has length "
                            f"{len(text)} > {EXCHANGE_COMMENT_MAX_CHARS} chars."
                        ),
                    }
                )
    return issues


def _dedupe_dimensions(dims: list[str]) -> list[str]:
    ordered: list[str] = []
    for dim in dims:
        if dim and dim not in ordered:
            ordered.append(dim)
    if "energy_mj" in ordered and ("net_calorific_value" in ordered or "gross_calorific_value" in ordered):
        ordered = [dim for dim in ordered if dim != "energy_mj"]
    return ordered


def _extract_parenthesized_unit_dimensions(text: str) -> list[str]:
    dims: list[str] = []
    has_ncv = bool(NCV_HINT_RE.search(text))
    has_gcv = bool(GCV_HINT_RE.search(text))
    for match in PAREN_UNIT_RE.finditer(text):
        token = re.sub(r"\s+", "", match.group(1)).casefold()
        dim = UNIT_TOKEN_TO_DIMENSION.get(token)
        if dim == "energy_mj":
            if has_ncv and not has_gcv:
                dim = "net_calorific_value"
            elif has_gcv and not has_ncv:
                dim = "gross_calorific_value"
        if dim:
            dims.append(dim)
    return _dedupe_dimensions(dims)


def _infer_short_description_dimensions(text: str) -> list[str]:
    text_clean = text.strip()
    if not text_clean or text_clean == "-":
        return []
    dims = _extract_parenthesized_unit_dimensions(text_clean)
    working = NON_TARGET_COMPOUND_RE.sub(" ", text_clean).casefold()
    for dim, pattern in SHORT_DESC_DIMENSION_PATTERNS:
        if pattern.search(working):
            dims.append(dim)
            working = pattern.sub(" ", working)
    compact = re.sub(r"\s+", "", working)
    if compact in UNIT_TOKEN_TO_DIMENSION:
        dims.append(UNIT_TOKEN_TO_DIMENSION[compact])
    return _dedupe_dimensions(dims)


def _infer_name_flow_properties_dimensions(text: str) -> list[str]:
    text_clean = text.strip()
    if not text_clean or text_clean == "-":
        return []
    dims = _extract_parenthesized_unit_dimensions(text_clean)
    working = re.sub(r"\s+", " ", NON_TARGET_COMPOUND_RE.sub(" ", text_clean)).casefold()
    for dim, pattern in BASIS_DIMENSION_PATTERNS:
        if pattern.search(working):
            dims.append(dim)
            working = pattern.sub(" ", working)
    if not dims:
        for segment in re.split(r"[,;，；]", working):
            seg_norm = re.sub(r"\s+", " ", segment.strip())
            if not seg_norm:
                continue
            if seg_norm in STANDALONE_SEGMENT_TO_DIMENSION:
                dims.append(STANDALONE_SEGMENT_TO_DIMENSION[seg_norm])
                continue
            seg_compact = seg_norm.replace(" ", "")
            if seg_compact in UNIT_TOKEN_TO_DIMENSION:
                dims.append(UNIT_TOKEN_TO_DIMENSION[seg_compact])
    return _dedupe_dimensions(dims)


def _iter_lang_entries(val: Any, base_pointer: str) -> list[tuple[str, str, str]]:
    if isinstance(val, str):
        text = val.strip()
        return [(base_pointer, "", text)] if text and text != "-" else []
    if isinstance(val, dict):
        text = val.get("#text")
        if isinstance(text, str) and text.strip() and text.strip() != "-":
            lang = str(val.get("@xml:lang") or "").strip()
            return [(base_pointer, lang, text.strip())]
        return []
    if isinstance(val, list):
        entries: list[tuple[str, str, str]] = []
        for idx, item in enumerate(val):
            if isinstance(item, str):
                text = item.strip()
                if text and text != "-":
                    entries.append((f"{base_pointer}/{idx}", "", text))
            elif isinstance(item, dict):
                text = item.get("#text")
                if isinstance(text, str) and text.strip() and text.strip() != "-":
                    lang = str(item.get("@xml:lang") or "").strip()
                    entries.append((f"{base_pointer}/{idx}", lang, text.strip()))
        return entries
    return []


def _build_flow_property_mismatch_issue(
    *,
    path: str,
    json_path: str,
    source_field: str,
    language: str,
    declared_text: str,
    declared_dimension: str,
    fp_uuid: str,
    actual: dict[str, str],
) -> dict[str, Any]:
    exp_label, exp_unit, allowed_uuids = FLOW_PROPERTY_EXPECTATIONS[declared_dimension]
    expected_uuids = sorted(allowed_uuids)
    return {
        "code": "flow-property-semantic-mismatch",
        "path": path,
        "json_path": json_path,
        "source_field": source_field,
        "language": language,
        "declared_text": declared_text,
        "declared_dimension": declared_dimension,
        "declared_unit": exp_unit,
        "expected_uuids": expected_uuids,
        "actual_uuid": fp_uuid,
        "actual_property": actual["label"],
        "actual_unit": actual["unit"],
        "detail": (
            f"Flow property semantic mismatch at {source_field}: declared {declared_text!r} "
            f"({exp_label}, unit {exp_unit!r}, expected ILCD UUID {', '.join(expected_uuids)}), "
            f"but @refObjectId={fp_uuid} is ILCD {actual['label']!r} (unit {actual['unit']!r})."
        ),
    }


def _check_flow_property_semantics(root_key: str, body: dict[str, Any], path: str) -> list[dict[str, Any]]:
    if root_key != "flowDataSet":
        return []
    fp_container = body.get("flowProperties")
    if not isinstance(fp_container, dict):
        return []
    fps_raw = fp_container.get("flowProperty")
    is_list = isinstance(fps_raw, list)
    fps = [fp for fp in _as_list(fps_raw) if isinstance(fp, dict)]
    if not fps:
        return []

    info = body.get("flowInformation")
    info = info if isinstance(info, dict) else {}
    qref = info.get("quantitativeReference")
    qref = qref if isinstance(qref, dict) else {}
    raw_ref_id = qref.get("referenceToReferenceFlowProperty")
    ref_fp_id = "" if raw_ref_id is None else str(raw_ref_id).strip()

    chosen_fp: dict[str, Any] | None = None
    if ref_fp_id:
        for fp in fps:
            raw_id = fp.get("@dataSetInternalID")
            if raw_id is not None and str(raw_id).strip() == ref_fp_id:
                chosen_fp = fp
                break
    if chosen_fp is None:
        chosen_fp = fps[0]

    issues: list[dict[str, Any]] = []
    for idx, fp in enumerate(fps):
        ref = fp.get("referenceToFlowPropertyDataSet")
        if not isinstance(ref, dict):
            continue
        fp_uuid = str(ref.get("@refObjectId") or "").strip().lower()
        actual = KNOWN_ILCD_FLOW_PROPERTIES.get(fp_uuid)
        if actual is None:
            continue
        base_ptr = (
            f"/flowDataSet/flowProperties/flowProperty/{idx}/referenceToFlowPropertyDataSet/common:shortDescription"
            if is_list
            else "/flowDataSet/flowProperties/flowProperty/referenceToFlowPropertyDataSet/common:shortDescription"
        )
        for json_path, language, text in _iter_lang_entries(ref.get("common:shortDescription"), base_ptr):
            for dim in _infer_short_description_dimensions(text):
                _, _, allowed_uuids = FLOW_PROPERTY_EXPECTATIONS[dim]
                if fp_uuid not in allowed_uuids:
                    issues.append(
                        _build_flow_property_mismatch_issue(
                            path=path,
                            json_path=json_path,
                            source_field="referenceToFlowPropertyDataSet.common:shortDescription",
                            language=language,
                            declared_text=text,
                            declared_dimension=dim,
                            fp_uuid=fp_uuid,
                            actual=actual,
                        )
                    )

    chosen_ref = chosen_fp.get("referenceToFlowPropertyDataSet")
    if isinstance(chosen_ref, dict):
        ref_uuid = str(chosen_ref.get("@refObjectId") or "").strip().lower()
        ref_actual = KNOWN_ILCD_FLOW_PROPERTIES.get(ref_uuid)
        if ref_actual is not None:
            dsi = info.get("dataSetInformation")
            name_obj = dsi.get("name") if isinstance(dsi, dict) else None
            if isinstance(name_obj, dict) and "flowProperties" in name_obj:
                base_ptr = "/flowDataSet/flowInformation/dataSetInformation/name/flowProperties"
                for json_path, language, text in _iter_lang_entries(name_obj.get("flowProperties"), base_ptr):
                    for dim in _infer_name_flow_properties_dimensions(text):
                        _, _, allowed_uuids = FLOW_PROPERTY_EXPECTATIONS[dim]
                        if ref_uuid not in allowed_uuids:
                            issues.append(
                                _build_flow_property_mismatch_issue(
                                    path=path,
                                    json_path=json_path,
                                    source_field="name.flowProperties",
                                    language=language,
                                    declared_text=text,
                                    declared_dimension=dim,
                                    fp_uuid=ref_uuid,
                                    actual=ref_actual,
                                )
                            )
    return issues


def _walk_localized_hygiene(
    node: Any,
    pointer: str,
    path: str,
    *,
    local_flow_keys: set[str] | frozenset[str],
    issues: list[dict[str, Any]],
    in_external_flow_ref_short_desc: bool = False,
) -> None:
    if isinstance(node, list):
        seen_langs: set[str] = set()
        reported_dup_langs: set[str] = set()
        for item in node:
            if isinstance(item, dict) and isinstance(item.get("@xml:lang"), str):
                lang_raw = item["@xml:lang"].strip()
                lang_norm = lang_raw.casefold()
                if lang_norm in seen_langs and lang_norm not in reported_dup_langs:
                    reported_dup_langs.add(lang_norm)
                    issues.append(
                        {
                            "code": "duplicate-language-entry",
                            "path": path,
                            "json_path": pointer,
                            "language": lang_raw,
                            "detail": f"Duplicate @xml:lang={lang_raw!r} entry at {pointer}.",
                        }
                    )
                seen_langs.add(lang_norm)
        for idx, item in enumerate(node):
            _walk_localized_hygiene(
                item,
                f"{pointer}/{idx}",
                path,
                local_flow_keys=local_flow_keys,
                issues=issues,
                in_external_flow_ref_short_desc=in_external_flow_ref_short_desc,
            )
        return

    if not isinstance(node, dict):
        return

    if "@xml:lang" in node and "#text" in node:
        lang = node.get("@xml:lang")
        text = node.get("#text")
        if isinstance(lang, str) and isinstance(text, str):
            lang_norm = lang.strip().lower()
            text_clean = text.strip()
            if text_clean and text_clean != "-":
                if lang_norm == "en":
                    if CJK_IDEOGRAPH_RE.search(text):
                        issues.append(
                            {
                                "code": "en-contains-chinese",
                                "path": path,
                                "json_path": pointer,
                                "detail": f"English text contains Chinese characters: {text[:120]!r}",
                            }
                        )
                    elif not in_external_flow_ref_short_desc and CJK_FULLWIDTH_PUNCT_RE.search(text):
                        issues.append(
                            {
                                "code": "en-contains-fullwidth-punctuation",
                                "path": path,
                                "json_path": pointer,
                                "detail": f"English text contains fullwidth CJK punctuation: {text[:120]!r}",
                            }
                        )
                elif lang_norm == "zh":
                    if not CJK_IDEOGRAPH_RE.search(text):
                        issues.append(
                            {
                                "code": "zh-missing-chinese",
                                "path": path,
                                "json_path": pointer,
                                "detail": f"Chinese ('zh') text contains no Chinese characters: {text[:120]!r}",
                            }
                        )
                    elif UNTRANSLATED_EN_BOILERPLATE_RE.search(text):
                        issues.append(
                            {
                                "code": "zh-contains-untranslated-english",
                                "path": path,
                                "json_path": pointer,
                                "detail": (
                                    "Chinese ('zh') text mixes untranslated English LCA boilerplate: "
                                    f"{text[:120]!r}"
                                ),
                            }
                        )

    parts = pointer.split("/")
    is_exchange_flow_ref = pointer.startswith("/processDataSet/exchanges/exchange") and (
        parts[-1] == "referenceToFlowDataSet"
        or (len(parts) >= 2 and parts[-2] == "referenceToFlowDataSet" and parts[-1].isdigit())
    )
    external_short_desc = False
    if is_exchange_flow_ref:
        ref_id = str(node.get("@refObjectId") or "").strip().lower()
        ref_ver = str(node.get("@version") or "").strip()
        if ref_id and ref_ver:
            external_short_desc = f"{ref_id}@{ref_ver}" not in local_flow_keys

    for key, child in node.items():
        escaped = str(key).replace("~", "~0").replace("/", "~1")
        child_exempt = external_short_desc and key == "common:shortDescription"
        _walk_localized_hygiene(
            child,
            f"{pointer}/{escaped}",
            path,
            local_flow_keys=local_flow_keys,
            issues=issues,
            in_external_flow_ref_short_desc=child_exempt,
        )


def check_native_dataset_hygiene(
    raw: dict[str, Any],
    path: str,
    *,
    local_flow_keys: set[str] | frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Run deterministic version and bilingual hygiene checks on one native candidate dataset."""
    root_key, body = _find_dataset_root(raw)
    if not root_key or body is None:
        return []

    issues: list[dict[str, Any]] = []
    admin = body.get("administrativeInformation")
    pub = admin.get("publicationAndOwnership") if isinstance(admin, dict) else None
    version = str(pub.get("common:dataSetVersion") or "") if isinstance(pub, dict) else ""
    issues.extend(
        check_candidate_version(
            version,
            path,
            predecessor_versions=extract_predecessor_versions(raw),
        )
    )
    issues.extend(_check_name_segments(root_key, body, path))
    _walk_localized_hygiene(
        body,
        f"/{root_key}",
        path,
        local_flow_keys=local_flow_keys,
        issues=issues,
    )
    issues.extend(_check_flow_property_semantics(root_key, body, path))
    issues.extend(_check_exchange_comments(root_key, body, path))
    return issues
