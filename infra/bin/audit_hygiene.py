"""Zero-leak hygiene scan, text sanitization, and isolated self_eval writer."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

from audit_core import unique
from lca_checks import require

SKIP_DIRS = {".git", "__pycache__", "node_modules"}
TEXT_SUFFIXES = {
    ".txt",
    ".md",
    ".json",
    ".jsonl",
    ".csv",
    ".tsv",
    ".yaml",
    ".yml",
    ".toml",
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".sh",
    ".html",
    ".xml",
    ".ini",
    ".cfg",
    ".env",
    ".log",
}
LOCAL_PATH_RE = re.compile(
    r"(?:/Users/[A-Za-z0-9_.-]+/|/home/[A-Za-z0-9_.-]+/|[A-Za-z]:(?:\\\\|\\)Users(?:\\\\|\\)[A-Za-z0-9_.-]+(?:\\\\|\\))"
)
SECRET_PATTERNS = (
    ("api_key", re.compile(r"\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b")),
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    ),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "private_key",
        re.compile(r"BEGIN (?:(?:RSA|EC|DSA|OPENSSH|PGP|ENCRYPTED) )?PRIVATE KEY"),
    ),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._~+/=-]{16,})")),
)
CREDENTIAL_ASSIGN_RE = re.compile(
    r"""(?i)(?:^|[\s,{(\["'])([\w-]*(?:password|passwd|secret(?:_?(?:key|token))?|api_?(?:key|token)|access_?token|auth_?token|private_?key))["']?\s*[:=]\s*["']?([^\s,;}"'\]]{8,})"""
)
PLACEHOLDER_RE = re.compile(
    r"(?i)^(?:\[?redacted\]?|<[^>]+>|\*+|x+|your[_-].*|example.*|placeholder.*|changeme.*|dummy.*|sample.*|none|null|true|false|test[_-]?(?:only|placeholder))$"
)
RAW_SESSION_NAME_RE = re.compile(r"(?i)(?:rollout|transcript|session|events)")
RAW_SESSION_CONTENT_RE = re.compile(
    r'(?:"type"\s*:\s*"(?:session_meta|response_item|PLANNER_RESPONSE|USER_INPUT)"|"source"\s*:\s*"SYSTEM_INJECTED"|"thinking"\s*:|<SYSTEM_MESSAGE>|# AGENTS\.md instructions)'
)
OUTSIDE_SESSION_CONTENT_RE = re.compile(
    r'(?:"type"\s*:\s*"(?:session_meta|response_item|PLANNER_RESPONSE|USER_INPUT)"|"conversation_id"\s*:|"thread_id"\s*:|"tool_calls"\s*:|"thinking"\s*:)'
)
SYSTEM_BLOCK_RE = re.compile(
    r"(?:<SYSTEM_MESSAGE>.*?</SYSTEM_MESSAGE>|<environment_context>.*?</environment_context>|<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>)",
    re.DOTALL,
)
BARE_SYSTEM_TAG_RE = re.compile(
    r"</?(?:SYSTEM_MESSAGE|environment_context|ADDITIONAL_METADATA)>"
)
AGENTS_MD_MARKER_RE = re.compile(r"# AGENTS\.md instructions")
MAX_EXTENSIONLESS_TEXT_BYTES = 2 * 1024 * 1024
EXPORT_RESTRICTED_PREFIXES = (
    "evidence/",
    "notes/supplements/",
    "notes/",
    "self_eval/",
)


def _is_placeholder(val):
    return bool(PLACEHOLDER_RE.fullmatch(val.strip()))


def sanitize_text(text, *, max_len=None):
    """Strip system prompt blocks, local user paths, and credential patterns."""
    if not isinstance(text, str):
        return ""
    cleaned = SYSTEM_BLOCK_RE.sub("", text)
    cleaned = BARE_SYSTEM_TAG_RE.sub("[redacted]", cleaned)
    if cleaned.lstrip().startswith("# AGENTS.md instructions"):
        cleaned = "[system-instructions-removed]"
    else:
        cleaned = AGENTS_MD_MARKER_RE.sub("[system-instructions-removed]", cleaned)
    cleaned = LOCAL_PATH_RE.sub("<local-path>/", cleaned)
    for _, pat in SECRET_PATTERNS:
        cleaned = pat.sub("[redacted]", cleaned)

    def _redact_assign(m):
        val = m.group(2)
        if _is_placeholder(val):
            return m.group(0)
        return m.group(0).replace(val, "[redacted]")

    cleaned = CREDENTIAL_ASSIGN_RE.sub(_redact_assign, cleaned)
    if max_len is not None and len(cleaned) > max_len:
        cleaned = cleaned[:max_len] + "... [truncated]"
    return cleaned


def _load_restricted_sources(registry_path):
    restricted_paths = set()
    restricted_shas = set()
    if registry_path is None:
        return restricted_paths, restricted_shas
    reg = Path(registry_path)
    require(not reg.is_symlink(), f"symlink in registry path: {reg}")
    require(reg.is_file(), f"registry not found: {reg}")
    data = json.loads(reg.read_bytes(), object_pairs_hook=unique)
    require(
        isinstance(data, dict) and isinstance(data.get("sources"), list),
        "invalid evidence-registry format",
    )
    for entry in data["sources"]:
        if not isinstance(entry, dict):
            continue
        allowed = entry.get("external_upload_allowed")
        if allowed is None and isinstance(entry.get("rights"), dict):
            allowed = entry["rights"].get("external_upload_allowed")
        if allowed is False:
            raw_path = entry.get("path") or entry.get("relpath") or ""
            if isinstance(raw_path, str) and raw_path.strip():
                norm = Path(raw_path.strip()).as_posix().lstrip("./")
                restricted_paths.add(norm)
            digest_val = entry.get("sha256")
            if isinstance(digest_val, str) and re.fullmatch(
                r"[0-9a-fA-F]{64}", digest_val.strip()
            ):
                restricted_shas.add(digest_val.strip().lower())
    return restricted_paths, restricted_shas


def _restricted_path_candidates(rel):
    norm = Path(rel).as_posix().lstrip("./")
    candidates = {norm}
    for prefix in EXPORT_RESTRICTED_PREFIXES:
        if norm.startswith(prefix):
            stripped = norm.removeprefix(prefix).lstrip("./")
            if stripped:
                candidates.add(stripped)
    return candidates


def hygiene_scan(root_dir, *, registry_path=None):
    """Scan a directory tree for local paths, secrets, symlinks, restricted sources, and raw .jsonl dumps."""
    root = Path(root_dir)
    require(not root.is_symlink(), f"symlink not allowed: {root}")
    require(root.is_dir(), f"not a directory: {root}")
    restricted_paths, restricted_shas = _load_restricted_sources(registry_path)
    violations = []
    checked_files = 0
    stack = [root]
    while stack:
        current = stack.pop()
        entries = sorted(current.iterdir(), key=lambda p: p.name)
        for entry in entries:
            rel = entry.relative_to(root).as_posix()
            if entry.is_symlink():
                violations.append(
                    dict(path=rel, code="symlink", detail="symlink rejected")
                )
                continue
            if entry.is_dir():
                if entry.name in SKIP_DIRS:
                    continue
                stack.append(entry)
                continue
            if not entry.is_file():
                continue
            checked_files += 1
            raw_bytes = entry.read_bytes()
            matched_restricted = (
                bool(_restricted_path_candidates(rel) & restricted_paths)
                or (
                    bool(restricted_shas)
                    and sha256(raw_bytes).hexdigest() in restricted_shas
                )
            )
            if matched_restricted:
                violations.append(
                    dict(
                        path=rel,
                        code="restricted_source",
                        detail="file marked external_upload_allowed=false in evidence-registry",
                    )
                )
            is_jsonl = entry.suffix.lower() == ".jsonl"
            is_extensionless_text = (
                entry.suffix == ""
                and len(raw_bytes) <= MAX_EXTENSIONLESS_TEXT_BYTES
                and b"\x00" not in raw_bytes[:4096]
            )
            is_text = (
                entry.suffix.lower() in TEXT_SUFFIXES
                or entry.name.startswith(".env")
                or is_extensionless_text
            )
            if not (is_text or is_jsonl):
                continue
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                text = raw_bytes.decode("utf-8", errors="replace")
            if LOCAL_PATH_RE.search(text):
                violations.append(
                    dict(
                        path=rel,
                        code="local_path",
                        detail="contains local absolute user path",
                    )
                )
            secret_found = False
            for kind, pat in SECRET_PATTERNS:
                m = pat.search(text)
                if m:
                    if kind == "bearer_token" and _is_placeholder(m.group(1)):
                        continue
                    violations.append(
                        dict(
                            path=rel,
                            code="secret",
                            detail=f"matched credential pattern ({kind})",
                        )
                    )
                    secret_found = True
                    break
            if not secret_found:
                for m in CREDENTIAL_ASSIGN_RE.finditer(text):
                    if not _is_placeholder(m.group(2)):
                        violations.append(
                            dict(
                                path=rel,
                                code="secret",
                                detail=f"matched credential assignment ({m.group(1)})",
                            )
                        )
                        break
            if is_jsonl:
                parts = Path(rel).parts
                in_history = len(parts) >= 2 and parts[0] == "history"
                if not in_history:
                    if RAW_SESSION_NAME_RE.search(
                        entry.name
                    ) or OUTSIDE_SESSION_CONTENT_RE.search(text):
                        violations.append(
                            dict(
                                path=rel,
                                code="unsanitized_jsonl",
                                detail="raw session .jsonl placed outside history/",
                            )
                        )
                elif RAW_SESSION_CONTENT_RE.search(text):
                    violations.append(
                        dict(
                            path=rel,
                            code="unsanitized_jsonl",
                            detail="unsanitized raw session content inside history/",
                        )
                    )
    violations.sort(key=lambda v: (v["path"], v["code"]))
    return dict(
        ok=not violations,
        checked_files=checked_files,
        violations=violations,
    )


def write_self_eval(target, payload):
    """Atomically write self-check payload strictly inside a self_eval/ directory (mode 0700)."""
    path = Path(target)
    require(not path.is_symlink(), f"symlink not allowed: {path}")
    if "self_eval" in path.parts:
        idx = path.parts.index("self_eval")
        se_dir = Path(*path.parts[: idx + 1])
        dest = path / "self_check.json" if path == se_dir else path
    else:
        if path.suffix:
            se_dir = path.parent / "self_eval"
            dest = se_dir / path.name
        else:
            se_dir = path / "self_eval"
            dest = se_dir / "self_check.json"
    require(not se_dir.is_symlink(), f"symlink self_eval dir: {se_dir}")
    se_dir.parent.mkdir(parents=True, exist_ok=True)
    se_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(se_dir, 0o700)
    cur = se_dir
    for part in dest.relative_to(se_dir).parts[:-1]:
        cur = cur / part
        require(not cur.is_symlink(), f"symlink in self_eval path: {cur}")
        cur.mkdir(mode=0o700, exist_ok=True)
    require(not dest.is_symlink(), f"symlink self_eval output: {dest}")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=dest.parent, delete=False
        ) as f:
            tmp_path = Path(f.name)
            json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return dest
