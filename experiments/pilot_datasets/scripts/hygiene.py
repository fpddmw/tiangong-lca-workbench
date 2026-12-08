#!/usr/bin/env python3
"""Shared PII, credential, and platform-field sanitizer for Set-A pilot deliverables."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]

PLATFORM_STRIP_KEYS = frozenset({
    "owner",
    "stateCode",
    "state_code",
    "user_id",
    "userId",
    "created_by",
    "updated_by",
    "email",
    "reviewer_id",
    "submitter",
    "document_user_id",
    "source_url",
})

SENSITIVE_HANDLES = (
    "xhz",
    "ouyangrt",
    "huimin",
)

ACCOUNT_UUIDS = (
    "dbcf5d8a-60bb-4dfc-a2b3-e8b4ab9352c0",
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HOME_PATH_RE = re.compile(r"/(?:Users|home)/[^\s\"'`,;)}\]]+")
SUPABASE_RE = re.compile(r"https?://[^\s\"']*supabase\.co[^\s\"']*|[A-Za-z0-9-]+\.supabase\.co")
FEISHU_URL_RE = re.compile(r"https?://[^\s\"']*feishu\.cn[^\s\"']*")
HANDLE_RE = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(SENSITIVE_HANDLES) + r")(?![A-Za-z0-9_])", re.IGNORECASE)

# Note: keep standard contact/author emails in public PDFs scrubbed cleanly
ALLOWED_PUBLIC_EMAILS = frozenset()

HYGIENE_PATTERNS = {
    "home_path": HOME_PATH_RE,
    "supabase_url": SUPABASE_RE,
    "feishu_url": FEISHU_URL_RE,
    "email": EMAIL_RE,
    "personal_handle": HANDLE_RE,
    "account_uuid": re.compile("|".join(re.escape(u) for u in ACCOUNT_UUIDS)),
    "platform_key_json": re.compile(r'"(?:owner|userId|user_id|stateCode|state_code|created_by|updated_by)"\s*:'),
}


class Sanitizer:
    """Scrubs PII, home paths, emails, account handles/UUIDs, Supabase and Feishu URLs."""

    def scrub_str(self, text: str) -> str:
        if not text:
            return text
        out = HOME_PATH_RE.sub("[REDACTED_PATH]", text)
        out = SUPABASE_RE.sub("[REDACTED_SUPABASE]", out)
        out = FEISHU_URL_RE.sub("[REDACTED_FEISHU_URL]", out)
        out = EMAIL_RE.sub("[REDACTED_EMAIL]", out)
        for uid in ACCOUNT_UUIDS:
            out = out.replace(uid, "[REDACTED_ACCOUNT_ID]")
        out = HANDLE_RE.sub("[REDACTED_HANDLE]", out)
        return out

    def scrub_obj(self, obj: Any, *, strip_platform_keys: bool = True) -> Any:
        if isinstance(obj, str):
            return self.scrub_str(obj)
        if isinstance(obj, list):
            return [self.scrub_obj(x, strip_platform_keys=strip_platform_keys) for x in obj]
        if isinstance(obj, dict):
            cleaned: dict[str, Any] = {}
            for k, v in obj.items():
                if strip_platform_keys and k in PLATFORM_STRIP_KEYS:
                    continue
                cleaned[k] = self.scrub_obj(v, strip_platform_keys=strip_platform_keys)
            return cleaned
        return copy.deepcopy(obj)


def scan_text_hygiene(text: str) -> list[tuple[str, str]]:
    """Return list of (rule_name, match_snippet) for any hygiene violation."""
    hits: list[tuple[str, str]] = []
    for name, pat in HYGIENE_PATTERNS.items():
        for m in pat.finditer(text):
            hits.append((name, m.group(0)[:80]))
            if len(hits) >= 50:
                return hits
    return hits
