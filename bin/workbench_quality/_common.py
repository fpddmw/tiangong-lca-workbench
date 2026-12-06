"""Shared local contracts and public-output sanitization."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from agent_execution._common import SCHEMA_ROOT, inside, read_json, safe_name, validate_schema
from execution_lease import atomic_json
from repository import TOKEN_PATTERNS


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


_SENSITIVE = re.compile(r"secret|token|password|authorization|credential|api[_-]?key|session[_-]?key", re.I)
_ASSIGNMENT = re.compile(
    r"(?i)\b([\w.-]*(?:secret|token|password|authorization|credential|api[_-]?key)[\w.-]*)"
    r"\s*[:=]\s*(?:Bearer\s+)?(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)")
_HOME = re.compile(r"(?:/(?:Users|home)/[^\s\"'<>),;]+|[A-Za-z]:[\\/]Users[\\/][^\s\"'<>),;]+|~/[^\s\"'<>),;]+)", re.I)


def sanitize(value):
    """Sanitize keys AND values before fingerprinting or rendering public drafts."""
    if isinstance(value, dict):
        metrics = {"token_usage", "input_tokens", "output_tokens", "total_tokens", "cached_input_tokens", "reasoning_output_tokens"}
        return {sanitize(str(k)): "[REDACTED]" if str(k) not in metrics and _SENSITIVE.search(str(k)) else sanitize(v)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize(v) for v in value]
    if not isinstance(value, str):
        return value
    text = re.sub(r"-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----.*?(?:-----END \1-----|$)",
                  "[REDACTED]", value, flags=re.S)
    for _, pattern in TOKEN_PATTERNS:
        text = pattern.sub(b"[REDACTED]", text.encode()).decode()
    text = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", text)
    text = _ASSIGNMENT.sub(lambda m: m[1] + "=[REDACTED]", text)
    text = re.sub(r"(https?://)[^/@\s]+:[^/@\s]+@", r"\1[REDACTED]@", text)
    return _HOME.sub("[HOME_PATH]", text)


def validate_summary(summary):
    """Revalidate the entire summary, including the optional advisory extension."""
    validate_schema(summary, read_json(SCHEMA_ROOT / "summary.schema.json"))


__all__ = ["SCHEMA_ROOT", "inside", "read_json", "safe_name", "validate_schema", "atomic_json",
           "utc_now", "fingerprint", "sanitize", "validate_summary"]
