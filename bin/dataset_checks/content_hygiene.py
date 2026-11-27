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
    issues.extend(_check_exchange_comments(root_key, body, path))
    return issues
