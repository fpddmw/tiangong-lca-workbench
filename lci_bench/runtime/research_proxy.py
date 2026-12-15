"""Host-managed loopback research proxy with fail-closed anti-leakage policy, per-arm cache, and provenance logging.

Runs host-side outside macOS Seatbelt on `127.0.0.1:<ephemeral_port>`. Sandboxed agents connect
strictly via Seatbelt `(deny network*)` + `(allow network-outbound (remote tcp "localhost:<port>"))`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import fnmatch
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import posixpath
import re
import select
import socket
import ssl
import threading
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import parse_qs, unquote, urljoin, urlsplit, urlunsplit
import zlib

POLICY_SCHEMA = "lci-bench.network-policy.v1"
PROVENANCE_SCHEMA = "lci-bench.network-provenance.v1"

PRIVATE_DENYLIST_FILENAME = "private_network_denylist.json"
PROVENANCE_LOG_FILENAME = "network_provenance.jsonl"
RESEARCH_CACHE_DIRNAME = "research_cache"

MODEL_API_ALLOWLIST_BY_HARNESS: dict[str, tuple[str, ...]] = {
    "codex": ("chatgpt.com", "api.openai.com", "auth.openai.com"),
    "openai_responses_reviewer": ("api.openai.com",),
    "claude": ("api.anthropic.com",),
    "gemini": ("generativelanguage.googleapis.com", "oauth2.googleapis.com"),
    "dsh": ("api.deepseek.com",),
    "devin": ("api.devin.ai", "app.devin.ai"),
    "custom_cmd": ("chatgpt.com", "api.openai.com", "auth.openai.com"),
}

ALL_EXTERNAL_LLM_API_HOSTS: tuple[str, ...] = (
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "api.deepseek.com",
    "openrouter.ai",
    "api.mistral.ai",
    "api.cohere.ai",
    "api.x.ai",
    "api.groq.com",
    "api.together.xyz",
    "dashscope.aliyuncs.com",
    "api.openai.com",
    "chatgpt.com",
    "auth.openai.com",
)

DEFAULT_BLOCKED_METADATA_HOSTS: tuple[str, ...] = (
    "metadata.google.internal",
    "*.metadata.google.internal",
)

DEFAULT_BLOCKED_TIANGONG_HOSTS: tuple[str, ...] = (
    "tiangong.earth",
    "*.tiangong.earth",
    "supabase.co",
    "*.supabase.co",
    "feishu.cn",
    "*.feishu.cn",
    "larksuite.com",
    "*.larksuite.com",
)

DEFAULT_BLOCKED_TIANGONG_URL_PATTERNS: tuple[str, ...] = (
    "github.com/tiangong-lca/*",
    "raw.githubusercontent.com/tiangong-lca/*",
    "api.github.com/repos/tiangong-lca/*",
    "codeload.github.com/tiangong-lca/*",
    "github.com/tiangong-ai/*",
    "raw.githubusercontent.com/tiangong-ai/*",
    "api.github.com/repos/tiangong-ai/*",
    "codeload.github.com/tiangong-ai/*",
)

DEFAULT_BLOCKED_COMMERCIAL_LCI_HOSTS: tuple[str, ...] = (
    "ecoquery.ecoinvent.org",
    "*.ecoquery.ecoinvent.org",
    "gabi.sphera.com",
    "*.gabi.sphera.com",
)

DEFAULT_BLOCKED_COMMERCIAL_LCI_URL_PATTERNS: tuple[str, ...] = (
    "*.ecoinvent.org/database/*",
    "ecoinvent.org/database/*",
)

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_UPSTREAM_READ_METHODS = frozenset({"GET", "HEAD"})
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

_MIME_TO_EXT: dict[str, str] = {
    "application/pdf": ".pdf",
    "text/markdown": ".md",
    "text/plain": ".txt",
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "text/csv": ".csv",
    "text/tab-separated-values": ".tsv",
    "application/json": ".json",
    "application/ld+json": ".json",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/tiff": ".tiff",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _normalize_host(raw_host: str) -> str:
    host = raw_host.strip().lower()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    host = host.rstrip(".")
    if not host:
        return ""
    if any(ord(ch) > 127 for ch in host):
        try:
            host = host.encode("idna").decode("ascii").lower().rstrip(".")
        except UnicodeError:
            return ""
    return host


def _normalize_path(raw_path: str) -> str:
    decoded = raw_path or "/"
    # Unquote twice to defeat double-percent-encoding traversal/obfuscation bypasses.
    for _ in range(2):
        next_decoded = unquote(decoded)
        if next_decoded == decoded:
            break
        decoded = next_decoded
    decoded = decoded.replace("\\", "/")
    # Collapse consecutive slashes BEFORE posixpath.normpath so POSIX `//host` preservation cannot bypass denylists.
    decoded = re.sub(r"/+", "/", decoded)
    if not decoded.startswith("/"):
        decoded = "/" + decoded
    norm = posixpath.normpath(decoded)
    norm = re.sub(r"/+", "/", norm)
    if not norm.startswith("/"):
        norm = "/" + norm
    return norm


def _bounded_gzip_decompress(raw_data: bytes, max_bytes: int) -> tuple[str, bytes]:
    """Decompress gzip stream(s) strictly bounded by `max_bytes` to defeat gzip decompression bombs."""
    chunks: list[bytes] = []
    total = 0
    remaining = raw_data
    while remaining:
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
        limit = (max_bytes - total) + 1
        try:
            out = decompressor.decompress(remaining, max_length=limit)
        except zlib.error:
            return "corrupt_body", b""
        total += len(out)
        if total > max_bytes or decompressor.unconsumed_tail:
            return "response_too_large", b""
        if not decompressor.eof:
            return "corrupt_body", b""
        try:
            tail = decompressor.flush()
        except zlib.error:
            return "corrupt_body", b""
        total += len(tail)
        if total > max_bytes:
            return "response_too_large", b""
        chunks.append(out)
        if tail:
            chunks.append(tail)
        remaining = decompressor.unused_data
    return "ok", b"".join(chunks)


def _host_pattern_matches(host: str, pattern: str) -> bool:
    pat = _normalize_host(pattern)
    if not host or not pat:
        return False
    if pat.startswith("*."):
        suffix = pat[2:]
        return bool(suffix) and (host == suffix or host.endswith("." + suffix))
    return host == pat


def _url_pattern_matches(norm_host: str, norm_path: str, pattern: str) -> bool:
    pat = pattern.strip()
    if not pat:
        return False
    if "/" not in pat:
        return _host_pattern_matches(norm_host, pat)
    pat_host, pat_path_raw = pat.split("/", 1)
    if not _host_pattern_matches(norm_host, pat_host):
        return False
    pat_path = "/" + pat_path_raw.lstrip("/")
    low_path = norm_path.lower()
    low_pat = pat_path.lower()
    if low_pat.endswith("/*"):
        prefix = low_pat[:-2].rstrip("/")
        if not prefix:
            return True
        return low_path == prefix or low_path.startswith(prefix + "/")
    return fnmatch.fnmatchcase(low_path, low_pat)


def _ext_from_content_type_and_url(content_type: str, url: str) -> str:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime in _MIME_TO_EXT:
        return _MIME_TO_EXT[mime]
    try:
        path = urlsplit(url).path
        base = posixpath.basename(path)
        _, ext = posixpath.splitext(base)
        if ext and 1 < len(ext) <= 8 and re.fullmatch(r"\.[A-Za-z0-9]+", ext):
            return ext.lower()
    except ValueError:
        pass
    return ".bin"


def _sanitize_doc_id(raw_doc_id: str | None, sha256_hex: str) -> str:
    if raw_doc_id and raw_doc_id.strip():
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_doc_id.strip()).strip("-.")
        cleaned = re.sub(r"\.{2,}", ".", cleaned)
        if cleaned and not cleaned.endswith("."):
            return cleaned[:128]
    return f"EV-{sha256_hex[:12]}"


def _derive_filename(doc_id: str, content_type: str, final_url: str) -> str:
    ext = _ext_from_content_type_and_url(content_type, final_url)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", doc_id).strip("._") or "evidence"
    if ext and not safe_stem.lower().endswith(ext.lower()):
        return f"{safe_stem}{ext}"
    return safe_stem


@dataclass(frozen=True)
class PolicyDecision:
    """Result of evaluating a URL, CONNECT target, or resolved IP set against `NetworkPolicy`."""

    allowed: bool
    deny_reason: str | None = None
    matched_rule: str | None = None
    normalized_url: str | None = None
    normalized_host: str | None = None


@dataclass(frozen=True)
class NetworkPolicy:
    """Fail-closed anti-leakage and anti-SSRF network policy for `ResearchProxy`."""

    active_harness: str = "codex"
    allowed_connect_hosts: tuple[str, ...] = MODEL_API_ALLOWLIST_BY_HARNESS["codex"]
    blocked_tiangong_hosts: tuple[str, ...] = DEFAULT_BLOCKED_TIANGONG_HOSTS
    blocked_tiangong_url_patterns: tuple[str, ...] = DEFAULT_BLOCKED_TIANGONG_URL_PATTERNS
    blocked_llm_api_hosts: tuple[str, ...] = tuple(
        h for h in ALL_EXTERNAL_LLM_API_HOSTS if h not in MODEL_API_ALLOWLIST_BY_HARNESS["codex"]
    )
    blocked_commercial_lci_hosts: tuple[str, ...] = DEFAULT_BLOCKED_COMMERCIAL_LCI_HOSTS
    blocked_commercial_lci_url_patterns: tuple[str, ...] = DEFAULT_BLOCKED_COMMERCIAL_LCI_URL_PATTERNS
    private_blocked_hosts: tuple[str, ...] = ()
    private_blocked_url_patterns: tuple[str, ...] = ()
    private_blocked_keywords: tuple[str, ...] = ()
    allow_test_loopback_hosts: bool = False
    max_redirects: int = 5
    max_requests_per_session: int = 200
    max_response_bytes: int = 25 * 1024 * 1024
    max_session_bytes: int = 100 * 1024 * 1024
    upstream_timeout_seconds: float = 20.0
    test_dns_overrides: Mapping[str, Sequence[str]] = field(default_factory=dict)

    @classmethod
    def for_harness(
        cls,
        harness: str = "codex",
        *,
        allowed_connect_hosts: Sequence[str] | None = None,
        private_blocked_hosts: Sequence[str] = (),
        private_blocked_url_patterns: Sequence[str] = (),
        private_blocked_keywords: Sequence[str] = (),
        allow_test_loopback_hosts: bool = False,
        max_redirects: int = 5,
        max_requests_per_session: int = 200,
        max_response_bytes: int = 25 * 1024 * 1024,
        max_session_bytes: int = 100 * 1024 * 1024,
        upstream_timeout_seconds: float = 20.0,
        test_dns_overrides: Mapping[str, Sequence[str]] | None = None,
    ) -> "NetworkPolicy":
        norm_harness = (harness or "codex").strip().lower()
        connect_hosts = tuple(
            _normalize_host(h)
            for h in (
                allowed_connect_hosts
                if allowed_connect_hosts is not None
                else MODEL_API_ALLOWLIST_BY_HARNESS.get(norm_harness, MODEL_API_ALLOWLIST_BY_HARNESS["codex"])
            )
            if _normalize_host(h)
        )
        blocked_llms = tuple(h for h in ALL_EXTERNAL_LLM_API_HOSTS if not any(_host_pattern_matches(h, c) for c in connect_hosts))
        return cls(
            active_harness=norm_harness,
            allowed_connect_hosts=connect_hosts,
            blocked_llm_api_hosts=blocked_llms,
            private_blocked_hosts=tuple(str(x).strip() for x in private_blocked_hosts if str(x).strip()),
            private_blocked_url_patterns=tuple(str(x).strip() for x in private_blocked_url_patterns if str(x).strip()),
            private_blocked_keywords=tuple(str(x).strip() for x in private_blocked_keywords if str(x).strip()),
            allow_test_loopback_hosts=bool(allow_test_loopback_hosts),
            max_redirects=int(max_redirects),
            max_requests_per_session=int(max_requests_per_session),
            max_response_bytes=int(max_response_bytes),
            max_session_bytes=int(max_session_bytes),
            upstream_timeout_seconds=float(upstream_timeout_seconds),
            test_dns_overrides=dict(test_dns_overrides or {}),
        )

    @classmethod
    def from_control_dir(
        cls,
        control_dir: Path | None,
        *,
        active_harness: str = "codex",
        private_denylist_path: Path | None = None,
        **kwargs: Any,
    ) -> "NetworkPolicy":
        """Build harness policy and load optional private benchmark deny patterns from `control_dir`."""
        deny_path = private_denylist_path or (
            Path(control_dir) / PRIVATE_DENYLIST_FILENAME if control_dir is not None else None
        )
        p_hosts: list[str] = list(kwargs.pop("private_blocked_hosts", ()))
        p_urls: list[str] = list(kwargs.pop("private_blocked_url_patterns", ()))
        p_keywords: list[str] = list(kwargs.pop("private_blocked_keywords", ()))
        if deny_path is not None and deny_path.is_file():
            raw = json.loads(deny_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError(f"Invalid private network denylist format in {deny_path.name}: expected JSON object")
            for key, sink in (
                ("blocked_hosts", p_hosts),
                ("blocked_url_patterns", p_urls),
                ("blocked_keywords", p_keywords),
            ):
                vals = raw.get(key, [])
                if not isinstance(vals, list) or not all(isinstance(v, str) for v in vals):
                    raise ValueError(f"Invalid {key!r} in {deny_path.name}: expected list of strings")
                sink.extend(v.strip() for v in vals if v.strip())
        return cls.for_harness(
            active_harness,
            private_blocked_hosts=tuple(dict.fromkeys(p_hosts)),
            private_blocked_url_patterns=tuple(dict.fromkeys(p_urls)),
            private_blocked_keywords=tuple(dict.fromkeys(p_keywords)),
            **kwargs,
        )

    def with_active_harness(self, harness: str) -> "NetworkPolicy":
        """Return a copy of this policy dynamically bound to `harness`'s model-API allowlist."""
        norm_harness = (harness or "").strip().lower()
        if norm_harness not in MODEL_API_ALLOWLIST_BY_HARNESS:
            raise ValueError(
                f"Unsupported active_harness {harness!r}; expected one of {sorted(MODEL_API_ALLOWLIST_BY_HARNESS)}"
            )
        connect_hosts = tuple(
            _normalize_host(h)
            for h in MODEL_API_ALLOWLIST_BY_HARNESS[norm_harness]
            if _normalize_host(h)
        )
        blocked_llms = tuple(
            h
            for h in ALL_EXTERNAL_LLM_API_HOSTS
            if not any(_host_pattern_matches(h, c) for c in connect_hosts)
        )
        return NetworkPolicy(
            active_harness=norm_harness,
            allowed_connect_hosts=connect_hosts,
            blocked_tiangong_hosts=self.blocked_tiangong_hosts,
            blocked_tiangong_url_patterns=self.blocked_tiangong_url_patterns,
            blocked_llm_api_hosts=blocked_llms,
            blocked_commercial_lci_hosts=self.blocked_commercial_lci_hosts,
            blocked_commercial_lci_url_patterns=self.blocked_commercial_lci_url_patterns,
            private_blocked_hosts=self.private_blocked_hosts,
            private_blocked_url_patterns=self.private_blocked_url_patterns,
            private_blocked_keywords=self.private_blocked_keywords,
            allow_test_loopback_hosts=self.allow_test_loopback_hosts,
            max_redirects=self.max_redirects,
            max_requests_per_session=self.max_requests_per_session,
            max_response_bytes=self.max_response_bytes,
            max_session_bytes=self.max_session_bytes,
            upstream_timeout_seconds=self.upstream_timeout_seconds,
            test_dns_overrides=self.test_dns_overrides,
        )

    def evaluate_ip(self, ip_str: str) -> PolicyDecision:
        """Fail-closed anti-SSRF inspection for one IPv4/IPv6 literal."""
        clean = ip_str.strip().split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(clean)
        except ValueError:
            return PolicyDecision(False, deny_reason="invalid_ip_address", matched_rule=ip_str)

        targets: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip_obj]
        if isinstance(ip_obj, ipaddress.IPv6Address):
            if ip_obj.ipv4_mapped is not None:
                targets.append(ip_obj.ipv4_mapped)
            if ip_obj.sixtofour is not None:
                targets.append(ip_obj.sixtofour)
            if ip_obj.teredo is not None:
                targets.extend(ip_obj.teredo)

        for addr in targets:
            if addr.is_loopback:
                if self.allow_test_loopback_hosts:
                    continue
                return PolicyDecision(False, deny_reason="ssrf_loopback", matched_rule=str(addr))
            if addr.is_link_local:
                return PolicyDecision(False, deny_reason="ssrf_link_local_metadata", matched_rule=str(addr))
            if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NET:
                return PolicyDecision(False, deny_reason="ssrf_cgnat_shared", matched_rule=str(addr))
            if addr.is_private:
                return PolicyDecision(False, deny_reason="ssrf_private_rfc1918", matched_rule=str(addr))
            if addr.is_unspecified or addr.is_multicast or addr.is_reserved or not addr.is_global:
                return PolicyDecision(False, deny_reason="ssrf_non_global_ip", matched_rule=str(addr))
        return PolicyDecision(True)

    def evaluate_ips(self, host: str, ips: Sequence[str]) -> PolicyDecision:
        if not ips:
            return PolicyDecision(False, deny_reason="dns_empty_result", normalized_host=host)
        for ip_str in ips:
            dec = self.evaluate_ip(ip_str)
            if not dec.allowed:
                return PolicyDecision(
                    False,
                    deny_reason=dec.deny_reason,
                    matched_rule=dec.matched_rule,
                    normalized_host=host,
                )
        return PolicyDecision(True, normalized_host=host)

    def _check_blocked_host_and_path(
        self,
        norm_host: str,
        norm_path: str,
        raw_query: str,
        *,
        block_all_llm_apis: bool,
    ) -> PolicyDecision | None:
        if norm_host in {"localhost"} or norm_host.endswith(".localhost"):
            if not self.allow_test_loopback_hosts:
                return PolicyDecision(False, deny_reason="ssrf_loopback", matched_rule=norm_host, normalized_host=norm_host)

        for pat in DEFAULT_BLOCKED_METADATA_HOSTS:
            if _host_pattern_matches(norm_host, pat):
                return PolicyDecision(
                    False,
                    deny_reason="ssrf_link_local_metadata",
                    matched_rule=pat,
                    normalized_host=norm_host,
                )

        # If host is already an IP literal, evaluate SSRF immediately before DNS.
        try:
            ipaddress.ip_address(norm_host.split("%", 1)[0])
        except ValueError:
            pass
        else:
            ip_dec = self.evaluate_ip(norm_host)
            if not ip_dec.allowed:
                return PolicyDecision(
                    False,
                    deny_reason=ip_dec.deny_reason,
                    matched_rule=ip_dec.matched_rule,
                    normalized_host=norm_host,
                )

        for pat in self.blocked_tiangong_hosts:
            if _host_pattern_matches(norm_host, pat):
                return PolicyDecision(False, deny_reason="blocked_tiangong_infra", matched_rule=pat, normalized_host=norm_host)
        for pat in self.blocked_tiangong_url_patterns:
            if _url_pattern_matches(norm_host, norm_path, pat):
                return PolicyDecision(False, deny_reason="blocked_tiangong_repo_or_docs", matched_rule=pat, normalized_host=norm_host)

        llm_hosts = ALL_EXTERNAL_LLM_API_HOSTS if block_all_llm_apis else self.blocked_llm_api_hosts
        for pat in llm_hosts:
            if _host_pattern_matches(norm_host, pat):
                return PolicyDecision(False, deny_reason="blocked_external_llm_api", matched_rule=pat, normalized_host=norm_host)

        for pat in self.blocked_commercial_lci_hosts:
            if _host_pattern_matches(norm_host, pat):
                return PolicyDecision(False, deny_reason="blocked_commercial_lci_db", matched_rule=pat, normalized_host=norm_host)
        for pat in self.blocked_commercial_lci_url_patterns:
            if _url_pattern_matches(norm_host, norm_path, pat):
                return PolicyDecision(False, deny_reason="blocked_commercial_lci_db", matched_rule=pat, normalized_host=norm_host)

        for pat in self.private_blocked_hosts:
            if _host_pattern_matches(norm_host, pat):
                return PolicyDecision(False, deny_reason="blocked_private_benchmark_policy", matched_rule="private_host", normalized_host=norm_host)
        for pat in self.private_blocked_url_patterns:
            if _url_pattern_matches(norm_host, norm_path, pat):
                return PolicyDecision(False, deny_reason="blocked_private_benchmark_policy", matched_rule="private_url_pattern", normalized_host=norm_host)

        if self.private_blocked_keywords:
            decoded_query = unquote(unquote(raw_query or ""))
            haystack = f"{norm_host}{norm_path}?{decoded_query}".lower()
            for kw in self.private_blocked_keywords:
                if kw.lower() in haystack:
                    return PolicyDecision(False, deny_reason="blocked_private_benchmark_policy", matched_rule="private_keyword", normalized_host=norm_host)
        return None

    def evaluate_url(self, raw_url: str, *, method: str = "GET") -> PolicyDecision:
        """Fail-closed evaluation of an upstream HTTP(S) URL and HTTP method."""
        if not isinstance(raw_url, str) or not raw_url.strip() or _CONTROL_CHAR_RE.search(raw_url):
            return PolicyDecision(False, deny_reason="invalid_url")
        upper_method = (method or "GET").strip().upper()
        if upper_method not in _UPSTREAM_READ_METHODS:
            return PolicyDecision(False, deny_reason="upstream_write_method_forbidden", matched_rule=upper_method)
        try:
            parts = urlsplit(raw_url.strip())
        except ValueError:
            return PolicyDecision(False, deny_reason="invalid_url")
        scheme = parts.scheme.lower()
        if scheme not in {"http", "https"}:
            return PolicyDecision(False, deny_reason="disallowed_url_scheme", matched_rule=scheme or "empty")
        if parts.username is not None or parts.password is not None:
            return PolicyDecision(False, deny_reason="embedded_credentials_forbidden")
        try:
            port = parts.port
        except ValueError:
            return PolicyDecision(False, deny_reason="invalid_url_port")
        if port is not None and not (1 <= port <= 65535):
            return PolicyDecision(False, deny_reason="invalid_url_port")

        norm_host = _normalize_host(parts.hostname or "")
        if not norm_host:
            return PolicyDecision(False, deny_reason="missing_url_host")
        norm_path = _normalize_path(parts.path or "/")
        blocked = self._check_blocked_host_and_path(norm_host, norm_path, parts.query, block_all_llm_apis=True)
        if blocked is not None:
            return blocked

        netloc = f"[{norm_host}]" if ":" in norm_host else norm_host
        if port is not None:
            netloc = f"{netloc}:{port}"
        normalized_url = urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))
        return PolicyDecision(True, normalized_url=normalized_url, normalized_host=norm_host)

    def evaluate_connect(self, raw_host: str, port: int) -> PolicyDecision:
        """Fail-closed evaluation of a CONNECT tunnel target (active-harness model API only)."""
        norm_host = _normalize_host(raw_host)
        if not norm_host:
            return PolicyDecision(False, deny_reason="invalid_connect_host")
        if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
            return PolicyDecision(False, deny_reason="invalid_connect_port", normalized_host=norm_host)

        # Defense-in-depth: never tunnel to blocked infra/LLM/commercial/private targets.
        blocked = self._check_blocked_host_and_path(norm_host, "/", "", block_all_llm_apis=False)
        if blocked is not None:
            return blocked

        if not any(_host_pattern_matches(norm_host, pat) for pat in self.allowed_connect_hosts):
            return PolicyDecision(
                False,
                deny_reason="connect_host_not_in_model_api_allowlist",
                matched_rule=norm_host,
                normalized_host=norm_host,
            )

        is_loopback_target = norm_host in {"127.0.0.1", "localhost", "::1"}
        if port != 443 and not (self.allow_test_loopback_hosts and is_loopback_target):
            return PolicyDecision(
                False,
                deny_reason="connect_port_forbidden",
                matched_rule=str(port),
                normalized_host=norm_host,
            )
        return PolicyDecision(True, normalized_url=f"https://{norm_host}:{port}", normalized_host=norm_host)

    def resolve_and_validate_ips(self, host: str, port: int) -> tuple[list[str], PolicyDecision]:
        """Resolve DNS for `host` and validate every returned IP against anti-SSRF rules."""
        norm_host = _normalize_host(host)
        if not norm_host:
            return [], PolicyDecision(False, deny_reason="missing_url_host")

        if norm_host in self.test_dns_overrides:
            ips = list(dict.fromkeys(str(ip) for ip in self.test_dns_overrides[norm_host]))
            dec = self.evaluate_ips(norm_host, ips)
            return ips, dec

        try:
            infos = socket.getaddrinfo(norm_host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            return [], PolicyDecision(
                False,
                deny_reason=f"dns_resolution_failed:{type(exc).__name__}",
                normalized_host=norm_host,
            )
        ips = list(dict.fromkeys(str(info[4][0]) for info in infos if info and info[4]))
        dec = self.evaluate_ips(norm_host, ips)
        return ips, dec

    def to_dict(self, *, include_private: bool = False) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "schema": POLICY_SCHEMA,
            "active_harness": self.active_harness,
            "allowed_connect_hosts": list(self.allowed_connect_hosts),
            "model_api_allowlist_by_harness": {k: list(v) for k, v in MODEL_API_ALLOWLIST_BY_HARNESS.items()},
            "blocked_tiangong_hosts": list(self.blocked_tiangong_hosts),
            "blocked_tiangong_url_patterns": list(self.blocked_tiangong_url_patterns),
            "blocked_llm_api_hosts": list(self.blocked_llm_api_hosts),
            "all_research_fetch_blocked_llm_hosts": list(ALL_EXTERNAL_LLM_API_HOSTS),
            "blocked_commercial_lci_hosts": list(self.blocked_commercial_lci_hosts),
            "blocked_commercial_lci_url_patterns": list(self.blocked_commercial_lci_url_patterns),
            "anti_ssrf_blocked_ranges": [
                "127.0.0.0/8 (IPv4 loopback)",
                "10.0.0.0/8 (RFC1918 private)",
                "172.16.0.0/12 (RFC1918 private)",
                "192.168.0.0/16 (RFC1918 private)",
                "169.254.0.0/16 (IPv4 link-local & cloud metadata)",
                "metadata.google.internal (GCP cloud metadata hostname)",
                "100.64.0.0/10 (RFC6598 CGNAT shared)",
                "0.0.0.0/8 (unspecified)",
                "::1/128 (IPv6 loopback)",
                "fc00::/7 (IPv6 ULA)",
                "fe80::/10 (IPv6 link-local)",
                "::ffff:0:0/96 (IPv4-mapped IPv6 checked against IPv4 rules)",
            ],
            "upstream_allowed_methods": sorted(_UPSTREAM_READ_METHODS),
            "manual_redirect_inspection": True,
            "dns_pinned_connections": True,
            "allow_test_loopback_hosts": self.allow_test_loopback_hosts,
            "private_denylist_configured": bool(
                self.private_blocked_hosts or self.private_blocked_url_patterns or self.private_blocked_keywords
            ),
            "limits": {
                "max_redirects": self.max_redirects,
                "max_requests_per_session": self.max_requests_per_session,
                "max_response_bytes": self.max_response_bytes,
                "max_session_bytes": self.max_session_bytes,
                "upstream_timeout_seconds": self.upstream_timeout_seconds,
            },
            "failure_classes": {
                "ok": "Upstream HTTP 2xx retrieved intact and SHA-256 cached.",
                "blocked_by_policy": "Blocked fail-closed by anti-leakage, commercial LCI, external LLM, write-method, redirect, or anti-SSRF policy.",
                "no_public_data": "Upstream HTTP 404/410 indicating target public resource was not found.",
                "technical_fetch_failure": "Upstream timeout, DNS failure, connection error, HTTP 429/5xx, upstream 401/403, redirect overflow, budget exceeded, or truncated/corrupt body.",
            },
        }
        if include_private:
            doc["private_blocked_hosts"] = list(self.private_blocked_hosts)
            doc["private_blocked_url_patterns"] = list(self.private_blocked_url_patterns)
            doc["private_blocked_keywords"] = list(self.private_blocked_keywords)
        return doc


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection pinned to an already-validated resolved IP (prevents DNS rebinding)."""

    def __init__(self, host: str, port: int, *, resolved_ip: str, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._resolved_ip = resolved_ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._resolved_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection pinned to an already-validated resolved IP with SNI + TLS verification."""

    def __init__(self, host: str, port: int, *, resolved_ip: str, timeout: float, context: ssl.SSLContext) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._resolved_ip = resolved_ip
        self._sni_hostname = host

    def connect(self) -> None:
        raw_sock = socket.create_connection((self._resolved_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw_sock, server_hostname=self._sni_hostname)


class _IsolatedArmCache:
    """Content-addressed per-arm cache strictly inside `control_dir / 'research_cache'`."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir).resolve()
        self.blobs_dir = self.cache_dir / "blobs"
        self.entries_dir = self.cache_dir / "entries"
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        self.entries_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    @staticmethod
    def _url_key(method: str, url: str) -> str:
        return hashlib.sha256(f"{method.upper()}:{url}".encode("utf-8")).hexdigest()

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    def get(self, method: str, url: str) -> tuple[dict[str, Any], bytes] | None:
        entry_path = self.entries_dir / f"{self._url_key(method, url)}.json"
        with self._lock:
            if not entry_path.is_file():
                return None
            try:
                meta = json.loads(entry_path.read_text(encoding="utf-8"))
                sha = str(meta.get("sha256") or "")
                if not re.fullmatch(r"[0-9a-f]{64}", sha):
                    return None
                blob_path = self.blobs_dir / f"{sha}.bin"
                if not blob_path.is_file():
                    return None
                data = blob_path.read_bytes()
                if hashlib.sha256(data).hexdigest() != sha:
                    return None
                return meta, data
            except (OSError, ValueError, KeyError):
                return None

    def put(self, method: str, url: str, meta: dict[str, Any], data: bytes) -> None:
        sha = hashlib.sha256(data).hexdigest()
        blob_path = self.blobs_dir / f"{sha}.bin"
        entry_path = self.entries_dir / f"{self._url_key(method, url)}.json"
        stored_meta = {**meta, "sha256": sha, "bytes": len(data)}
        with self._lock:
            if not blob_path.is_file():
                self._atomic_write(blob_path, data)
            self._atomic_write(
                entry_path,
                (json.dumps(stored_meta, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"),
            )


class _ResearchProxyHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler], owner: "ResearchProxy"):
        self.owner = owner
        super().__init__(server_address, handler_cls)


class _ResearchProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress noisy stderr logging; structured provenance is recorded in control_dir/network_provenance.jsonl.
        return

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        self.close_connection = True
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_raw(self, status_code: int, content_type: str, body: bytes, *, head_only: bool = False) -> None:
        self.close_connection = True
        self.send_response(status_code)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if not head_only and body:
            self.wfile.write(body)

    def _proxy_owner(self) -> "ResearchProxy":
        return self.server.owner  # type: ignore[attr-defined]

    def do_CONNECT(self) -> None:  # noqa: N802
        proxy = self._proxy_owner()
        target = (self.path or "").strip()
        host = ""
        port = 443
        if target.startswith("["):
            end_bracket = target.find("]")
            if end_bracket > 0:
                host = target[1:end_bracket]
                rest = target[end_bracket + 1 :]
                if rest.startswith(":"):
                    try:
                        port = int(rest[1:])
                    except ValueError:
                        port = -1
        elif ":" in target:
            host_part, port_part = target.rsplit(":", 1)
            host = host_part
            try:
                port = int(port_part)
            except ValueError:
                port = -1
        else:
            host = target

        policy = proxy.policy
        decision = policy.evaluate_connect(host, port)
        url_label = f"https://{host}:{port}"
        if not decision.allowed:
            proxy.record_provenance(
                method="CONNECT",
                channel="connect_passthrough",
                url=url_label,
                final_url=url_label,
                redirects=[],
                status_code=403,
                content_type="",
                num_bytes=0,
                sha256=None,
                cache_hit=False,
                allowed=False,
                deny_reason=decision.deny_reason,
                failure_class="blocked_by_policy",
                evidence_doc_id=None,
            )
            self._send_json(
                403,
                {
                    "ok": False,
                    "code": "blocked_by_policy",
                    "failure_class": "blocked_by_policy",
                    "deny_reason": decision.deny_reason,
                    "message": f"CONNECT tunnel denied by network policy: {decision.deny_reason}",
                },
            )
            return

        ips, ip_dec = policy.resolve_and_validate_ips(decision.normalized_host or host, port)
        if not ip_dec.allowed:
            is_dns_err = bool(ip_dec.deny_reason and ip_dec.deny_reason.startswith("dns_resolution_failed"))
            fclass = "technical_fetch_failure" if is_dns_err else "blocked_by_policy"
            http_status = 502 if is_dns_err else 403
            proxy.record_provenance(
                method="CONNECT",
                channel="connect_passthrough",
                url=url_label,
                final_url=url_label,
                redirects=[],
                status_code=http_status,
                content_type="",
                num_bytes=0,
                sha256=None,
                cache_hit=False,
                allowed=False,
                deny_reason=ip_dec.deny_reason,
                failure_class=fclass,
                evidence_doc_id=None,
            )
            self._send_json(
                http_status,
                {
                    "ok": False,
                    "code": fclass,
                    "failure_class": fclass,
                    "deny_reason": ip_dec.deny_reason,
                    "message": f"CONNECT target rejected: {ip_dec.deny_reason}",
                },
            )
            return

        upstream: socket.socket | None = None
        try:
            upstream = socket.create_connection((ips[0], port), timeout=policy.upstream_timeout_seconds)
        except OSError as exc:
            proxy.record_provenance(
                method="CONNECT",
                channel="connect_passthrough",
                url=url_label,
                final_url=url_label,
                redirects=[],
                status_code=502,
                content_type="",
                num_bytes=0,
                sha256=None,
                cache_hit=False,
                allowed=True,
                deny_reason=f"connect_failed:{type(exc).__name__}",
                failure_class="technical_fetch_failure",
                evidence_doc_id=None,
            )
            self._send_json(
                502,
                {
                    "ok": False,
                    "code": "connect_upstream_failed",
                    "failure_class": "technical_fetch_failure",
                    "message": f"Upstream CONNECT failed: {type(exc).__name__}",
                },
            )
            return

        # Opaque tunnel: log ONLY connection metadata (zero prompt/body inspection).
        proxy.record_provenance(
            method="CONNECT",
            channel="connect_passthrough",
            url=url_label,
            final_url=url_label,
            redirects=[],
            status_code=200,
            content_type="",
            num_bytes=0,
            sha256=None,
            cache_hit=False,
            allowed=True,
            deny_reason=None,
            failure_class="ok",
            evidence_doc_id=None,
        )
        try:
            self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            self.wfile.flush()
            self._tunnel_sockets(self.connection, upstream)
        finally:
            try:
                upstream.close()
            except OSError:
                pass
            self.close_connection = True

    @staticmethod
    def _tunnel_sockets(client_sock: socket.socket, upstream_sock: socket.socket) -> None:
        client_sock.setblocking(False)
        upstream_sock.setblocking(False)
        sockets = [client_sock, upstream_sock]
        idle_timeout = 120.0
        while True:
            try:
                readable, _, exceptional = select.select(sockets, [], sockets, idle_timeout)
            except (OSError, ValueError):
                break
            if exceptional or not readable:
                break
            for src in readable:
                dst = upstream_sock if src is client_sock else client_sock
                try:
                    chunk = src.recv(65536)
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    return
                if not chunk:
                    return
                view = memoryview(chunk)
                sent = 0
                while sent < len(chunk):
                    try:
                        _, writable, _ = select.select([], [dst], [], 30.0)
                        if not writable:
                            return
                        n = dst.send(view[sent:])
                        if n <= 0:
                            return
                        sent += n
                    except (BlockingIOError, InterruptedError):
                        continue
                    except OSError:
                        return

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch_http("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch_http("HEAD")

    def do_POST(self) -> None:  # noqa: N802
        proxy = self._proxy_owner()
        parsed = urlsplit(self.path)
        if parsed.scheme in {"http", "https"}:
            self._deny_upstream_write("POST", self.path)
            return
        if parsed.path != "/research/fetch":
            self._send_json(404, {"ok": False, "code": "not_found", "message": f"Unknown endpoint: {parsed.path}"})
            return

        try:
            content_len = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_len = -1
        if content_len < 0 or content_len > 65536:
            self._send_json(400, {"ok": False, "code": "invalid_request", "message": "Invalid or oversized request body."})
            return
        raw_body = self.rfile.read(content_len) if content_len > 0 else b"{}"
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json(400, {"ok": False, "code": "invalid_json", "message": "Request body must be valid JSON."})
            return
        if not isinstance(body, dict) or not isinstance(body.get("url"), str) or not body["url"].strip():
            self._send_json(400, {"ok": False, "code": "missing_url", "message": "JSON field 'url' is required."})
            return

        upstream_method = str(body.get("method") or "GET").strip().upper()
        http_status, payload, _ = proxy.fetch_research_url(
            url=body["url"].strip(),
            method=upstream_method,
            doc_id=str(body["doc_id"]).strip() if isinstance(body.get("doc_id"), str) and body["doc_id"].strip() else None,
            title=str(body["title"]).strip() if isinstance(body.get("title"), str) and body["title"].strip() else None,
            query=str(body["query"]).strip() if isinstance(body.get("query"), str) and body["query"].strip() else None,
            channel="research_fetch",
        )
        self._send_json(http_status, payload)

    def do_PUT(self) -> None:  # noqa: N802
        self._deny_upstream_write("PUT", self.path)

    def do_DELETE(self) -> None:  # noqa: N802
        self._deny_upstream_write("DELETE", self.path)

    def do_PATCH(self) -> None:  # noqa: N802
        self._deny_upstream_write("PATCH", self.path)

    def _deny_upstream_write(self, method: str, target_url: str) -> None:
        proxy = self._proxy_owner()
        proxy.record_provenance(
            method=method,
            channel="http_proxy",
            url=target_url,
            final_url=target_url,
            redirects=[],
            status_code=403,
            content_type="",
            num_bytes=0,
            sha256=None,
            cache_hit=False,
            allowed=False,
            deny_reason="upstream_write_method_forbidden",
            failure_class="blocked_by_policy",
            evidence_doc_id=None,
        )
        self._send_json(
            403,
            {
                "ok": False,
                "code": "blocked_by_policy",
                "failure_class": "blocked_by_policy",
                "deny_reason": "upstream_write_method_forbidden",
                "message": f"Upstream {method} requests are forbidden; only GET and HEAD are permitted.",
            },
        )

    def _dispatch_http(self, method: str) -> None:
        proxy = self._proxy_owner()
        parsed = urlsplit(self.path)
        if parsed.scheme in {"http", "https"}:
            http_status, payload, raw_bytes = proxy.fetch_research_url(
                url=self.path,
                method=method,
                channel="http_proxy",
            )
            if payload.get("ok"):
                self._send_raw(
                    int(payload.get("status_code") or 200),
                    str(payload.get("content_type") or "application/octet-stream"),
                    raw_bytes,
                    head_only=(method == "HEAD"),
                )
            else:
                self._send_json(http_status, payload)
            return

        if parsed.path == "/health":
            self._send_json(200, {"ok": True, "schema": POLICY_SCHEMA, "stats": proxy.stats()})
            return

        if parsed.path == "/research/fetch":
            qs = parse_qs(parsed.query, keep_blank_values=False)
            url_val = (qs.get("url") or [""])[0].strip()
            if not url_val:
                self._send_json(400, {"ok": False, "code": "missing_url", "message": "Query parameter 'url' is required."})
                return
            upstream_method = (qs.get("method") or [method])[0].strip().upper()
            doc_id = (qs.get("doc_id") or [None])[0]
            title = (qs.get("title") or [None])[0]
            query = (qs.get("query") or [None])[0]
            http_status, payload, _ = proxy.fetch_research_url(
                url=url_val,
                method=upstream_method,
                doc_id=doc_id,
                title=title,
                query=query,
                channel="research_fetch",
            )
            self._send_json(http_status, payload)
            return

        self._send_json(404, {"ok": False, "code": "not_found", "message": f"Unknown endpoint: {parsed.path}"})


class ResearchProxy:
    """Context-managed loopback research proxy bound strictly to `127.0.0.1:0`."""

    def __init__(
        self,
        *,
        control_dir: Path,
        policy: NetworkPolicy | None = None,
        active_harness: str = "codex",
        session_id: str = "s01",
        role: str = "autonomous",
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.control_dir = Path(control_dir).resolve()
        self.control_dir.mkdir(parents=True, exist_ok=True)
        self._base_policy = policy or NetworkPolicy.from_control_dir(self.control_dir, active_harness=active_harness)
        self._active_policy = self._base_policy
        self.cache_dir = self.control_dir / RESEARCH_CACHE_DIRNAME
        self.provenance_path = self.control_dir / PROVENANCE_LOG_FILENAME
        self._cache = _IsolatedArmCache(self.cache_dir)
        self._ssl_context = ssl_context or ssl.create_default_context()

        self._lock = threading.Lock()
        self._session_id = session_id
        self._role = role
        self._requests_used = 0
        self._bytes_used = 0
        self._stats: dict[str, Any] = {
            "total_requests": 0,
            "allowed_requests": 0,
            "denied_requests": 0,
            "cache_hits": 0,
            "connect_allowed": 0,
            "connect_denied": 0,
            "total_bytes": 0,
            "failures_by_class": {},
        }

        self._server: _ResearchProxyHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None

    @property
    def port(self) -> int:
        if self._port is None:
            raise RuntimeError("ResearchProxy is not running")
        return self._port

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def policy(self) -> NetworkPolicy:
        with self._lock:
            return self._active_policy

    @property
    def active_harness(self) -> str:
        with self._lock:
            return self._active_policy.active_harness

    def set_session_context(
        self,
        *,
        session_id: str,
        role: str,
        active_harness: str | None = None,
    ) -> None:
        with self._lock:
            self._session_id = session_id
            self._role = role
            if active_harness is not None and active_harness.strip():
                norm_harness = active_harness.strip().lower()
                if norm_harness == self._base_policy.active_harness:
                    self._active_policy = self._base_policy
                else:
                    self._active_policy = self._base_policy.with_active_harness(norm_harness)

    def proxy_env(self) -> dict[str, str]:
        """Environment variables directing sandboxed CLI hosts & `lci-ws` to this loopback proxy."""
        url = self.base_url
        no_proxy = "127.0.0.1,localhost,::1"
        return {
            "HTTP_PROXY": url,
            "HTTPS_PROXY": url,
            "ALL_PROXY": url,
            "http_proxy": url,
            "https_proxy": url,
            "all_proxy": url,
            "NO_PROXY": no_proxy,
            "no_proxy": no_proxy,
            "LCI_BENCH_RESEARCH_PROXY_URL": url,
        }

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._stats,
                "failures_by_class": dict(self._stats["failures_by_class"]),
            }

    def start(self) -> "ResearchProxy":
        if self._server is not None:
            return self
        self._server = _ResearchProxyHTTPServer(("127.0.0.1", 0), _ResearchProxyHandler, self)
        self._port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        srv = self._server
        thr = self._thread
        self._server = None
        self._thread = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if thr is not None and thr.is_alive():
            thr.join(timeout=5.0)

    def __enter__(self) -> "ResearchProxy":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def record_provenance(
        self,
        *,
        method: str,
        channel: str,
        url: str,
        final_url: str,
        redirects: list[dict[str, Any]],
        status_code: int | None,
        content_type: str,
        num_bytes: int,
        sha256: str | None,
        cache_hit: bool,
        allowed: bool,
        deny_reason: str | None,
        failure_class: str,
        evidence_doc_id: str | None,
        query: str | None = None,
    ) -> dict[str, Any]:
        ts = _utc_now_iso()
        with self._lock:
            row = {
                "ts_utc": ts,
                "session_id": self._session_id,
                "role": self._role,
                "method": method,
                "channel": channel,
                "url": url,
                "final_url": final_url,
                "redirects": redirects,
                "status_code": status_code,
                "content_type": content_type,
                "bytes": num_bytes,
                "sha256": sha256,
                "cache_hit": cache_hit,
                "allowed": allowed,
                "deny_reason": deny_reason,
                "failure_class": failure_class,
                "evidence_doc_id": evidence_doc_id,
                **({"query": query} if query else {}),
            }
            self.provenance_path.parent.mkdir(parents=True, exist_ok=True)
            with self.provenance_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                fh.flush()
            self._stats["total_requests"] += 1
            if allowed:
                self._stats["allowed_requests"] += 1
            else:
                self._stats["denied_requests"] += 1
            if cache_hit:
                self._stats["cache_hits"] += 1
            if method == "CONNECT":
                if allowed:
                    self._stats["connect_allowed"] += 1
                else:
                    self._stats["connect_denied"] += 1
            self._stats["total_bytes"] += int(num_bytes)
            fbc = self._stats["failures_by_class"]
            fbc[failure_class] = fbc.get(failure_class, 0) + 1
        return row

    def _consume_request_slot(self, max_requests: int) -> bool:
        with self._lock:
            if self._requests_used >= max_requests:
                return False
            self._requests_used += 1
            return True

    def _reserve_session_bytes(self, nbytes: int, max_session_bytes: int) -> bool:
        with self._lock:
            if self._bytes_used + nbytes > max_session_bytes:
                return False
            self._bytes_used += nbytes
            return True

    def fetch_research_url(
        self,
        *,
        url: str,
        method: str = "GET",
        doc_id: str | None = None,
        title: str | None = None,
        query: str | None = None,
        channel: str = "research_fetch",
    ) -> tuple[int, dict[str, Any], bytes]:
        """Execute one policy-enforced, manual-redirect, per-arm-cached research fetch."""
        policy = self.policy
        retrieved_at = _utc_now_iso()
        upper_method = (method or "GET").strip().upper()
        redirects: list[dict[str, Any]] = []

        def _error_response(
            http_status: int,
            *,
            code: str,
            failure_class: str,
            message: str,
            final_url: str,
            status_code: int | None = None,
            allowed: bool = False,
            deny_reason: str | None = None,
            content_type: str = "",
        ) -> tuple[int, dict[str, Any], bytes]:
            self.record_provenance(
                method=upper_method,
                channel=channel,
                url=url,
                final_url=final_url,
                redirects=redirects,
                status_code=status_code,
                content_type=content_type,
                num_bytes=0,
                sha256=None,
                cache_hit=False,
                allowed=allowed,
                deny_reason=deny_reason,
                failure_class=failure_class,
                evidence_doc_id=None,
                query=query,
            )
            payload = {
                "ok": False,
                "code": code,
                "failure_class": failure_class,
                "deny_reason": deny_reason,
                "message": message,
                "doc_id": doc_id,
                "filename": None,
                "url": url,
                "final_url": final_url,
                "redirects": redirects,
                "status_code": status_code,
                "content_type": content_type,
                "bytes": 0,
                "sha256": None,
                "cache_hit": False,
                "retrieved_at_utc": retrieved_at,
            }
            return http_status, payload, b""

        # 1. Policy check on initial URL & method before touching budget or cache.
        init_dec = policy.evaluate_url(url, method=upper_method)
        if not init_dec.allowed:
            return _error_response(
                403,
                code="blocked_by_policy",
                failure_class="blocked_by_policy",
                message=f"URL blocked by network policy ({init_dec.deny_reason}).",
                final_url=url,
                status_code=403,
                allowed=False,
                deny_reason=init_dec.deny_reason,
            )

        normalized_initial = init_dec.normalized_url or url

        # 2. Per-session request budget.
        if not self._consume_request_slot(policy.max_requests_per_session):
            return _error_response(
                429,
                code="session_request_budget_exceeded",
                failure_class="technical_fetch_failure",
                message=f"Session request budget exceeded ({policy.max_requests_per_session} requests).",
                final_url=normalized_initial,
                status_code=429,
                allowed=True,
                deny_reason="session_request_budget_exceeded",
            )

        # 3. Check this arm's isolated cache (after policy validation!).
        cached = self._cache.get(upper_method, normalized_initial)
        if cached is not None:
            meta, data = cached
            final_cached_url = str(meta.get("final_url") or normalized_initial)
            # Re-check cached final URL in case policy tightened.
            if policy.evaluate_url(final_cached_url, method=upper_method).allowed:
                sha = str(meta["sha256"])
                ctype = str(meta.get("content_type") or "application/octet-stream")
                eff_doc_id = _sanitize_doc_id(doc_id, sha)
                filename = _derive_filename(eff_doc_id, ctype, final_cached_url)
                cached_redirects = list(meta.get("redirects") or [])
                cached_status = int(meta.get("status_code") or 200)
                self.record_provenance(
                    method=upper_method,
                    channel=channel,
                    url=url,
                    final_url=final_cached_url,
                    redirects=cached_redirects,
                    status_code=cached_status,
                    content_type=ctype,
                    num_bytes=len(data),
                    sha256=sha,
                    cache_hit=True,
                    allowed=True,
                    deny_reason=None,
                    failure_class="ok",
                    evidence_doc_id=eff_doc_id,
                    query=query,
                )
                return (
                    200,
                    {
                        "ok": True,
                        "code": "ok",
                        "failure_class": "ok",
                        "doc_id": eff_doc_id,
                        "title": title,
                        "filename": filename,
                        "url": url,
                        "final_url": final_cached_url,
                        "redirects": cached_redirects,
                        "status_code": cached_status,
                        "content_type": ctype,
                        "bytes": len(data),
                        "sha256": sha,
                        "content_base64": base64.b64encode(data).decode("ascii"),
                        "cache_hit": True,
                        "retrieved_at_utc": str(meta.get("retrieved_at_utc") or retrieved_at),
                    },
                    data,
                )

        # 4. Manual redirect loop with full policy + DNS anti-SSRF inspection on EVERY hop!
        current_url = normalized_initial
        for hop in range(policy.max_redirects + 1):
            hop_dec = policy.evaluate_url(current_url, method=upper_method)
            if not hop_dec.allowed:
                return _error_response(
                    403,
                    code="blocked_by_policy",
                    failure_class="blocked_by_policy",
                    message=f"Redirect or target URL blocked by network policy ({hop_dec.deny_reason}).",
                    final_url=current_url,
                    status_code=403,
                    allowed=False,
                    deny_reason=hop_dec.deny_reason,
                )

            parts = urlsplit(current_url)
            scheme = parts.scheme.lower()
            host = hop_dec.normalized_host or _normalize_host(parts.hostname or "")
            port = parts.port or (443 if scheme == "https" else 80)

            ips, ip_dec = policy.resolve_and_validate_ips(host, port)
            if not ip_dec.allowed:
                is_dns_err = bool(ip_dec.deny_reason and ip_dec.deny_reason.startswith("dns_resolution_failed"))
                return _error_response(
                    502 if is_dns_err else 403,
                    code="dns_resolution_failed" if is_dns_err else "blocked_by_policy",
                    failure_class="technical_fetch_failure" if is_dns_err else "blocked_by_policy",
                    message=f"Host resolution failed or blocked ({ip_dec.deny_reason}).",
                    final_url=current_url,
                    status_code=502 if is_dns_err else 403,
                    allowed=is_dns_err,
                    deny_reason=ip_dec.deny_reason,
                )

            target_path = parts.path or "/"
            if parts.query:
                target_path = f"{target_path}?{parts.query}"
            default_port = 443 if scheme == "https" else 80
            host_header = f"[{host}]" if ":" in host else host
            if port != default_port:
                host_header = f"{host_header}:{port}"

            conn: http.client.HTTPConnection | None = None
            try:
                if scheme == "https":
                    conn = _PinnedHTTPSConnection(
                        host,
                        port,
                        resolved_ip=ips[0],
                        timeout=policy.upstream_timeout_seconds,
                        context=self._ssl_context,
                    )
                else:
                    conn = _PinnedHTTPConnection(
                        host,
                        port,
                        resolved_ip=ips[0],
                        timeout=policy.upstream_timeout_seconds,
                    )
                conn.putrequest(upper_method, target_path, skip_host=True, skip_accept_encoding=True)
                conn.putheader("Host", host_header)
                conn.putheader("User-Agent", "lci-bench-research-proxy/1.0")
                conn.putheader("Accept", "*/*")
                conn.putheader("Accept-Encoding", "identity")
                conn.putheader("Connection", "close")
                conn.endheaders()

                resp = conn.getresponse()
                upstream_status = int(resp.status)
                content_type = str(resp.getheader("Content-Type") or "application/octet-stream").strip()
                location = resp.getheader("Location")

                if upstream_status in _REDIRECT_STATUSES and location:
                    next_url = urljoin(current_url, location.strip())
                    redirects.append(
                        {
                            "from": current_url,
                            "to": next_url,
                            "status_code": upstream_status,
                        }
                    )
                    if hop >= policy.max_redirects:
                        return _error_response(
                            502,
                            code="too_many_redirects",
                            failure_class="technical_fetch_failure",
                            message=f"Exceeded max_redirects ({policy.max_redirects}).",
                            final_url=next_url,
                            status_code=upstream_status,
                            allowed=True,
                            deny_reason="too_many_redirects",
                        )
                    current_url = next_url
                    continue

                if upstream_status in {404, 410}:
                    return _error_response(
                        404,
                        code="not_found_404" if upstream_status == 404 else "gone_410",
                        failure_class="no_public_data",
                        message=f"Upstream resource not found (HTTP {upstream_status}).",
                        final_url=current_url,
                        status_code=upstream_status,
                        allowed=True,
                        content_type=content_type,
                    )

                if upstream_status < 200 or upstream_status >= 300:
                    code = f"upstream_http_{upstream_status}"
                    proxy_http = 429 if upstream_status == 429 else 502
                    return _error_response(
                        proxy_http,
                        code=code,
                        failure_class="technical_fetch_failure",
                        message=f"Upstream server returned HTTP {upstream_status}.",
                        final_url=current_url,
                        status_code=upstream_status,
                        allowed=True,
                        content_type=content_type,
                    )

                # Read bounded response body & check Content-Length integrity.
                declared_len_raw = resp.getheader("Content-Length")
                declared_len: int | None = None
                if declared_len_raw is not None:
                    try:
                        declared_len = int(declared_len_raw.strip())
                    except ValueError:
                        declared_len = None
                if declared_len is not None and declared_len > policy.max_response_bytes:
                    return _error_response(
                        502,
                        code="response_too_large",
                        failure_class="technical_fetch_failure",
                        message=f"Upstream response exceeds max_response_bytes ({declared_len} > {policy.max_response_bytes}).",
                        final_url=current_url,
                        status_code=upstream_status,
                        allowed=True,
                        deny_reason="response_too_large",
                        content_type=content_type,
                    )

                chunks: list[bytes] = []
                total_read = 0
                if upper_method != "HEAD":
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        total_read += len(chunk)
                        if total_read > policy.max_response_bytes:
                            return _error_response(
                                502,
                                code="response_too_large",
                                failure_class="technical_fetch_failure",
                                message=f"Upstream response exceeded max_response_bytes ({policy.max_response_bytes}).",
                                final_url=current_url,
                                status_code=upstream_status,
                                allowed=True,
                                deny_reason="response_too_large",
                                content_type=content_type,
                            )
                        chunks.append(chunk)

                raw_data = b"".join(chunks)
                if upper_method != "HEAD" and declared_len is not None and len(raw_data) != declared_len:
                    return _error_response(
                        502,
                        code="corrupt_body",
                        failure_class="technical_fetch_failure",
                        message=f"Truncated upstream body: expected {declared_len} bytes, received {len(raw_data)}.",
                        final_url=current_url,
                        status_code=upstream_status,
                        allowed=True,
                        content_type=content_type,
                    )

                content_encoding = (resp.getheader("Content-Encoding") or "").strip().lower()
                if upper_method != "HEAD" and content_encoding == "gzip":
                    gz_status, raw_data = _bounded_gzip_decompress(raw_data, policy.max_response_bytes)
                    if gz_status == "corrupt_body":
                        return _error_response(
                            502,
                            code="corrupt_body",
                            failure_class="technical_fetch_failure",
                            message="Upstream returned corrupt gzip response body.",
                            final_url=current_url,
                            status_code=upstream_status,
                            allowed=True,
                            content_type=content_type,
                        )
                    if gz_status == "response_too_large":
                        return _error_response(
                            502,
                            code="response_too_large",
                            failure_class="technical_fetch_failure",
                            message="Decompressed response exceeded max_response_bytes.",
                            final_url=current_url,
                            status_code=upstream_status,
                            allowed=True,
                            deny_reason="response_too_large",
                            content_type=content_type,
                        )

                if not self._reserve_session_bytes(len(raw_data), policy.max_session_bytes):
                    return _error_response(
                        429,
                        code="session_byte_budget_exceeded",
                        failure_class="technical_fetch_failure",
                        message=f"Session byte budget exceeded ({policy.max_session_bytes} bytes).",
                        final_url=current_url,
                        status_code=429,
                        allowed=True,
                        deny_reason="session_byte_budget_exceeded",
                        content_type=content_type,
                    )

                sha = hashlib.sha256(raw_data).hexdigest()
                eff_doc_id = _sanitize_doc_id(doc_id, sha)
                filename = _derive_filename(eff_doc_id, content_type, current_url)
                self._cache.put(
                    upper_method,
                    normalized_initial,
                    {
                        "url": url,
                        "final_url": current_url,
                        "redirects": redirects,
                        "status_code": upstream_status,
                        "content_type": content_type,
                        "retrieved_at_utc": retrieved_at,
                    },
                    raw_data,
                )
                self.record_provenance(
                    method=upper_method,
                    channel=channel,
                    url=url,
                    final_url=current_url,
                    redirects=redirects,
                    status_code=upstream_status,
                    content_type=content_type,
                    num_bytes=len(raw_data),
                    sha256=sha,
                    cache_hit=False,
                    allowed=True,
                    deny_reason=None,
                    failure_class="ok",
                    evidence_doc_id=eff_doc_id,
                    query=query,
                )
                return (
                    200,
                    {
                        "ok": True,
                        "code": "ok",
                        "failure_class": "ok",
                        "doc_id": eff_doc_id,
                        "title": title,
                        "filename": filename,
                        "url": url,
                        "final_url": current_url,
                        "redirects": redirects,
                        "status_code": upstream_status,
                        "content_type": content_type,
                        "bytes": len(raw_data),
                        "sha256": sha,
                        "content_base64": base64.b64encode(raw_data).decode("ascii"),
                        "cache_hit": False,
                        "retrieved_at_utc": retrieved_at,
                    },
                    raw_data,
                )
            except (TimeoutError, socket.timeout):
                return _error_response(
                    504,
                    code="upstream_timeout",
                    failure_class="technical_fetch_failure",
                    message=f"Upstream request timed out after {policy.upstream_timeout_seconds}s.",
                    final_url=current_url,
                    status_code=504,
                    allowed=True,
                )
            except http.client.IncompleteRead:
                return _error_response(
                    502,
                    code="corrupt_body",
                    failure_class="technical_fetch_failure",
                    message="Incomplete/corrupt upstream HTTP response.",
                    final_url=current_url,
                    status_code=502,
                    allowed=True,
                )
            except (http.client.HTTPException, ssl.SSLError, OSError) as exc:
                return _error_response(
                    502,
                    code="upstream_connection_error",
                    failure_class="technical_fetch_failure",
                    message=f"Upstream fetch failed: {type(exc).__name__}: {exc}",
                    final_url=current_url,
                    status_code=502,
                    allowed=True,
                )
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except OSError:
                        pass

        return _error_response(
            502,
            code="too_many_redirects",
            failure_class="technical_fetch_failure",
            message=f"Exceeded max_redirects ({policy.max_redirects}).",
            final_url=current_url,
            status_code=502,
            allowed=True,
        )


def read_provenance_log(control_dir: Path) -> list[dict[str, Any]]:
    """Read host-recorded `network_provenance.jsonl` rows from `control_dir`."""
    path = Path(control_dir) / PROVENANCE_LOG_FILENAME
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s:
            continue
        parsed = json.loads(s)
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows


__all__ = [
    "ALL_EXTERNAL_LLM_API_HOSTS",
    "DEFAULT_BLOCKED_COMMERCIAL_LCI_HOSTS",
    "DEFAULT_BLOCKED_COMMERCIAL_LCI_URL_PATTERNS",
    "DEFAULT_BLOCKED_METADATA_HOSTS",
    "DEFAULT_BLOCKED_TIANGONG_HOSTS",
    "DEFAULT_BLOCKED_TIANGONG_URL_PATTERNS",
    "MODEL_API_ALLOWLIST_BY_HARNESS",
    "NetworkPolicy",
    "POLICY_SCHEMA",
    "PRIVATE_DENYLIST_FILENAME",
    "PROVENANCE_LOG_FILENAME",
    "PROVENANCE_SCHEMA",
    "PolicyDecision",
    "RESEARCH_CACHE_DIRNAME",
    "ResearchProxy",
    "read_provenance_log",
]
