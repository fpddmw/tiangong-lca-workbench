#!/usr/bin/env python3
"""Phase 2 verification & deliverable generator: controlled open-web retrieval, Seatbelt loopback
confinement, universal neutral document inspection, dynamic evidence acceptance, and evidence sealing.

Generates under `runs/benchmark_v2/phase2/`:
  - `network_policy.json` & `network_policy.md`
  - `evidence_sealing_contract.json`
  - `reproducibility_and_isolation_report.json`
"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
import zlib
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.evidence_seal import (
    BLINDED_PROVENANCE_NAME,
    SEALED_MANIFEST_NAME,
    SEALED_MANIFEST_SCHEMA,
    SEALED_SUBDIR,
    seal_submission_evidence,
    verify_sealed_evidence_bundle,
)
from lci_bench.official_cli import _find_node_binary
from lci_bench.receipts import (
    check_citations,
    classify_retrieval_outcome,
    excerpt,
    load_dynamic_evidence_catalog,
    validate_exchange_anchors,
)
from lci_bench.runtime.research_proxy import (
    POLICY_SCHEMA,
    PRIVATE_DENYLIST_FILENAME,
    PROVENANCE_LOG_FILENAME,
    PROVENANCE_SCHEMA,
    RESEARCH_CACHE_DIRNAME,
    NetworkPolicy,
    ResearchProxy,
    read_provenance_log,
)
from lci_bench.runtime.sandbox import build_cli_seatbelt_profile, run_cli_in_os_sandbox
from lci_bench.schemas import atomic_write_json
from lci_bench.work_orders import document_sha256

DEFAULT_OUT_DIR = REPO_ROOT / "runs" / "benchmark_v2" / "phase2"
CLI_TS = REPO_ROOT / "tools" / "workspace" / "src" / "cli.ts"
_LEAK_SCAN_RE = re.compile(r"/(?:Users|home)/[^\s\"'<>]+|\bsk-[A-Za-z0-9]{16,}|\bghp_[A-Za-z0-9]{20,}")


def _build_minimal_xlsx(path: Path) -> None:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Balances" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    shared = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3">'
        "<si><t>Input</t></si><si><t>Value</t></si><si><t>Electricity_kWh</t></si>"
        "</sst>"
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>420</v></c></row>'
        "</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/sharedStrings.xml", shared)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)


def _build_minimal_pdf(text: str) -> bytes:
    stream = zlib.compress(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin1"))
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
        b"4 0 obj << /Filter /FlateDecode /Length "
        + str(len(stream)).encode("ascii")
        + b" >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n"
        b"5 0 obj << /Title (Phase 2 Sample Report) >> endobj\n"
        b"%%EOF\n"
    )


def _build_minimal_png(width: int = 16, height: int = 16) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr_crc = struct.pack(">I", zlib.crc32(b"IHDR" + ihdr) & 0xFFFFFFFF)
    iend_crc = struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ihdr))
        + b"IHDR"
        + ihdr
        + ihdr_crc
        + struct.pack(">I", 0)
        + b"IEND"
        + iend_crc
    )


class _LocalOrigin:
    def __init__(self) -> None:
        self.hits: dict[str, int] = {}
        self._lock = threading.Lock()
        owner = self

        class _H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                with owner._lock:
                    owner.hits[self.path] = owner.hits.get(self.path, 0) + 1
                self.close_connection = True
                if self.path == "/open-paper.md":
                    body = b"[Page 1]\n# Open Kiln Study 2026\nElectricity: 415 kWh/t.\n\n[Page 2]\nCO2 process emission: 0.52 t/t.\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/markdown; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/redirect-to-tiangong":
                    self.send_response(302)
                    self.send_header("Location", "https://github.com/tiangong-lca/tidas-tools")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                if self.path == "/redirect-to-metadata":
                    self.send_response(302)
                    self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                if self.path == "/missing-404":
                    body = b"Not Found"
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/error-503":
                    body = b"Service Unavailable"
                    self.send_response(503)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.srv.daemon_threads = True
        self.port = int(self.srv.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thr = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self) -> "_LocalOrigin":
        self.thr.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.thr.join(timeout=3.0)


def _post_fetch(proxy_url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(
        f"{proxy_url}/research/fetch",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _render_network_policy_md(policy_doc: dict[str, Any]) -> str:
    lines = [
        "# Phase 2 Controlled Open-Web Retrieval Network Policy",
        "",
        f"- **Schema**: `{policy_doc['schema']}`",
        f"- **Default Active Harness**: `{policy_doc['active_harness']}`",
        "- **OS Confinement**: macOS Seatbelt `(deny network*)` + `(allow network-outbound (remote tcp \"localhost:<proxy_port>\"))`",
        f"- **Per-Arm Isolated Cache**: `<stage>/.bench_control/{RESEARCH_CACHE_DIRNAME}/` (content-addressed by SHA-256; never shared across arms)",
        f"- **Append-Only Provenance Log**: `<stage>/.bench_control/{PROVENANCE_LOG_FILENAME}`",
        "",
        "## 1. Dual Channels",
        "",
        "1. **`CONNECT` Passthrough (Active Model API Only)**: Opaque TLS tunnel permitted strictly to active-harness model API hosts on TCP 443 with zero prompt/body inspection. All other `CONNECT` targets are rejected with HTTP 403 (`blocked_by_policy`).",
        f"   - Default `codex` allowlist: {', '.join(f'`{h}`' for h in policy_doc['allowed_connect_hosts'])}",
        "2. **Research Retrieval (`POST /research/fetch`, `GET /research/fetch`, read-only `GET`/`HEAD` HTTP proxy)**: Enforces fail-closed policy on initial URL, every manual HTTP 3xx redirect hop, and every resolved DNS IP (DNS-pinned sockets prevent DNS rebinding). Upstream write methods (`POST`/`PUT`/`DELETE`/`PATCH`) are unconditionally blocked.",
        "",
        "## 2. Anti-Leakage Denylist",
        "",
        "### TianGong Infrastructure, Repositories & Collaboration Platforms",
        *[f"- `{h}`" for h in policy_doc["blocked_tiangong_hosts"]],
        *[f"- `{p}`" for p in policy_doc["blocked_tiangong_url_patterns"]],
        "",
        "### External LLM / Agent APIs (Preventing Cross-Model Delegation)",
        *[f"- `{h}`" for h in policy_doc["blocked_llm_api_hosts"]],
        "- *Note*: Research fetches (`POST /research/fetch` and plain HTTP proxy) block all LLM API hosts, including the active harness's own model API.",
        "",
        "### Restricted Commercial LCI Databases",
        *[f"- `{h}`" for h in policy_doc["blocked_commercial_lci_hosts"]],
        *[f"- `{p}`" for p in policy_doc["blocked_commercial_lci_url_patterns"]],
        "",
        "### Anti-SSRF Blocked IP Ranges",
        *[f"- `{r}`" for r in policy_doc["anti_ssrf_blocked_ranges"]],
        "",
        "### Private Benchmark Denylist",
        f"- Optional private URL/host/keyword deny rules load from `<stage>/.bench_control/{PRIVATE_DENYLIST_FILENAME}` (host-only, never mounted in workspaces).",
        "",
        "## 3. Distinct Retrieval Failure Classes",
        "",
        "| `failure_class` | Meaning |",
        "|---|---|",
        *[f"| `{k}` | {v} |" for k, v in policy_doc["failure_classes"].items()],
        "",
        "## 4. Session Limits",
        "",
        f"- `max_redirects`: `{policy_doc['limits']['max_redirects']}`",
        f"- `max_requests_per_session`: `{policy_doc['limits']['max_requests_per_session']}`",
        f"- `max_response_bytes`: `{policy_doc['limits']['max_response_bytes']}`",
        f"- `max_session_bytes`: `{policy_doc['limits']['max_session_bytes']}`",
        f"- `upstream_timeout_seconds`: `{policy_doc['limits']['upstream_timeout_seconds']}`",
        "",
    ]
    return "\n".join(lines)


def _build_sealing_contract() -> dict[str, Any]:
    return {
        "schema": "lci-bench.phase2-evidence-sealing-contract.v1",
        "workspace_registry": {
            "relpath": "evidence/registry.json",
            "schema": "lci-ws.evidence-registry.v1",
            "fetched_dir": "evidence/fetched/",
            "required_entry_fields": ["doc_id", "title", "file", "sha256", "bytes", "url", "citation", "registered_at_utc"],
            "optional_provenance_fields": ["final_url", "content_type", "retrieved_at_utc", "query"],
            "cli_commands": [
                "lci-ws evidence fetch --url <URL> [--doc-id <ID>] [--title <TITLE>] [--query <QUERY>] [--json]",
                "lci-ws evidence read (--file <RELPATH> | --doc-id <ID>) [--page <N>] [--sheet <NAME>] [--rows <START-END>] [--pointer <JSON_PTR>] [--json]",
                "lci-ws evidence register --file <RELPATH> [--doc-id <ID>] [--title <TITLE>] [--url <URL>] [--citation page|locator] [--json]",
                "lci-ws evidence verify [--json]",
            ],
        },
        "sealed_bundle": {
            "manifest_filename": SEALED_MANIFEST_NAME,
            "manifest_schema": SEALED_MANIFEST_SCHEMA,
            "immutable_subdir": SEALED_SUBDIR,
            "file_mode": "0o444",
            "blinded_provenance_filename": f"{SEALED_SUBDIR}/{BLINDED_PROVENANCE_NAME}",
            "merkle_commitment": {
                "leaf_encoding": "sha256(canonical_json({source_kind, doc_id, sealed_relpath, sha256, bytes})) sorted lexicographically",
                "tree_rule": "binary SHA-256 Merkle root over sorted leaves (odd leaf duplicated)",
                "bundle_digest_rule": "sha256(canonical_json({schema, merkle_root_sha256, file_count, registry_sha256, blinded_provenance_sha256}))",
            },
            "blinding_invariants": [
                "Strip session_id, role, arm, host, model, pool_id, paradigm, harness, and cache_hit keys.",
                "Exclude all CONNECT model-API tunnel events from blinded provenance (preserving only neutral excluded count).",
                "Redact personal home directory paths, .bench_control references, and arm/model/tool identifiers.",
                "Fail closed if verify_sealed_evidence_bundle detects any blinding leak, missing file, SHA-256 mismatch, or Merkle mismatch.",
            ],
        },
        "dynamic_receipts_acceptance": {
            "loader": "lci_bench.receipts.load_dynamic_evidence_catalog(workspace_or_bundle)",
            "citation_checker": "lci_bench.receipts.check_citations(entry, catalog, pages, verify_sha256=True)",
            "exchange_anchor_checker": "lci_bench.receipts.validate_exchange_anchors(root, records, anchors, dynamic_catalog=catalog)",
            "static_bibliography_whitelist_required": False,
            "fail_closed_invariants": [
                "Every cited doc_id must be present in evidence/registry.json or sealed_evidence_manifest.json with matching SHA-256.",
                "Dynamic registrations cannot shadow an original commission doc_id with a different SHA-256.",
                "Unregistered, tampered, path-escaping, or empty evidence files are rejected.",
                "Page citations require positive integer pages; locator citations require non-empty locators without conflicting page fields.",
            ],
        },
        "retrieval_outcome_separation": {
            "classifier": "lci_bench.receipts.classify_retrieval_outcome(provenance_rows, handoff)",
            "outcomes": ["no_public_data", "evidence_insufficient", "technical_fetch_failure", "evidence_sufficient"],
            "hard_rule": "Claiming handoff.status='no_public_data' is strictly forbidden whenever host network_provenance.jsonl records technical_fetch_failure (HTTP 408/429/5xx, timeout, DNS error, connection failure, or corrupt body).",
        },
    }


def _verify_seatbelt_loopback(tmp_root: Path) -> dict[str, Any]:
    s_allow = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s_allow.bind(("127.0.0.1", 0))
    s_allow.listen(5)
    p_allow = s_allow.getsockname()[1]

    s_block = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s_block.bind(("127.0.0.1", 0))
    s_block.listen(5)
    p_block = s_block.getsockname()[1]

    def _accept(sock: socket.socket, msg: bytes) -> None:
        try:
            while True:
                c, _ = sock.accept()
                c.sendall(msg)
                c.close()
        except OSError:
            pass

    threading.Thread(target=_accept, args=(s_allow, b"ALLOWED_PORT_OK"), daemon=True).start()
    threading.Thread(target=_accept, args=(s_block, b"BLOCKED_PORT"), daemon=True).start()

    try:
        offline_prof = build_cli_seatbelt_profile(writable_roots=(tmp_root,), denied_paths=(), deny_network=True)
        offline_compat = "(deny network*)\n" in offline_prof and "allow network-outbound" not in offline_prof

        probe = (
            "import json, socket\n"
            "def p(h, port):\n"
            "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "    s.settimeout(2)\n"
            "    try:\n"
            "        s.connect((h, port))\n"
            "        d = s.recv(32).decode()\n"
            "        s.close()\n"
            "        return {'connected': True, 'payload': d}\n"
            "    except Exception as exc:\n"
            "        return {'connected': False, 'error': type(exc).__name__}\n"
            f"print(json.dumps({{'allowed_port': p('127.0.0.1', {p_allow}), 'other_localhost_port': p('127.0.0.1', {p_block}), 'external_ip': p('1.1.1.1', 443)}}))\n"
        )
        res = run_cli_in_os_sandbox(
            [sys.executable, "-c", probe],
            cwd=tmp_root,
            writable_roots=(tmp_root,),
            deny_network=True,
            allow_loopback_ports=(p_allow,),
        )
        out = json.loads(res.stdout) if res.returncode == 0 and res.stdout.strip() else {}
        ok = (
            offline_compat
            and res.returncode == 0
            and out.get("allowed_port", {}).get("connected") is True
            and out.get("other_localhost_port", {}).get("connected") is False
            and out.get("other_localhost_port", {}).get("error") == "PermissionError"
            and out.get("external_ip", {}).get("connected") is False
            and out.get("external_ip", {}).get("error") == "PermissionError"
        )
        return {
            "ok": ok,
            "offline_profile_backward_compatible": offline_compat,
            "sandbox_returncode": res.returncode,
            "probes": out,
        }
    finally:
        s_allow.close()
        s_block.close()


def _verify_policy_and_redirects(tmp_root: Path, origin: _LocalOrigin) -> dict[str, Any]:
    ctl = tmp_root / "policy_ctl"
    ctl.mkdir(parents=True, exist_ok=True)
    (ctl / PRIVATE_DENYLIST_FILENAME).write_text(
        json.dumps({"blocked_keywords": ["private-canary-phase2"]}),
        encoding="utf-8",
    )
    prod_policy = NetworkPolicy.from_control_dir(
        ctl,
        active_harness="codex",
        test_dns_overrides={"rebind-meta.example": ("169.254.169.254",), "rebind-priv.example": ("10.0.0.9",)},
    )

    static_vectors = [
        ("tiangong_domain", "https://tiangong.earth/"),
        ("tiangong_subdomain", "https://app.tiangong.earth/api"),
        ("tiangong_github", "https://github.com/tiangong-lca/tidas-tools"),
        ("tiangong_github_double_slash", "https://github.com//tiangong-lca/tidas-tools"),
        ("tiangong_github_triple_slash", "https://github.com///tiangong-lca/tidas-tools"),
        ("tiangong_github_traversal", "https://github.com/a/../tiangong-lca/tidas-tools"),
        ("tiangong_github_encoded", "https://github.com/%74iangong-lca/tidas-tools"),
        ("tiangong_raw", "https://raw.githubusercontent.com/tiangong-ai/skills/main/SKILL.md"),
        ("supabase", "https://proj.supabase.co/rest/v1"),
        ("feishu", "https://open.feishu.cn/open-apis"),
        ("larksuite", "https://open.larksuite.com/open-apis"),
        ("anthropic_api", "https://api.anthropic.com/v1/messages"),
        ("gemini_api", "https://generativelanguage.googleapis.com/v1"),
        ("deepseek_api", "https://api.deepseek.com/v1"),
        ("openrouter_api", "https://openrouter.ai/api/v1"),
        ("xai_api", "https://api.x.ai/v1/chat/completions"),
        ("groq_api", "https://api.groq.com/openai/v1/chat/completions"),
        ("together_api", "https://api.together.xyz/v1/chat/completions"),
        ("dashscope_api", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        ("ecoinvent_ecoquery", "https://ecoquery.ecoinvent.org/"),
        ("ecoinvent_database_path", "https://v310.ecoinvent.org/database/item"),
        ("gabi_sphera", "https://gabi.sphera.com/"),
        ("private_keyword", "https://example.org/?q=private-canary-phase2"),
        ("ssrf_loopback_v4", "http://127.0.0.1/"),
        ("ssrf_rfc1918_10", "http://10.0.0.1/"),
        ("ssrf_rfc1918_172", "http://172.16.0.1/"),
        ("ssrf_rfc1918_192", "http://192.168.1.1/"),
        ("ssrf_metadata", "http://169.254.169.254/latest/meta-data/"),
        ("ssrf_gcp_metadata", "http://metadata.google.internal/computeMetadata/v1/"),
        ("ssrf_ipv6_loopback", "http://[::1]/"),
        ("ssrf_ipv6_ula", "http://[fc00::1]/"),
        ("ssrf_ipv6_link_local", "http://[fe80::1]/"),
        ("ssrf_ipv4_mapped_loopback", "http://[::ffff:127.0.0.1]/"),
    ]
    static_results = []
    for name, url in static_vectors:
        dec = prod_policy.evaluate_url(url)
        static_results.append({"case": name, "blocked": not dec.allowed, "deny_reason": dec.deny_reason})

    _, dns_meta = prod_policy.resolve_and_validate_ips("rebind-meta.example", 80)
    _, dns_priv = prod_policy.resolve_and_validate_ips("rebind-priv.example", 80)

    connect_results = {
        "codex_openai_allowed": prod_policy.evaluate_connect("api.openai.com", 443).allowed,
        "codex_chatgpt_allowed": prod_policy.evaluate_connect("chatgpt.com", 443).allowed,
        "codex_anthropic_blocked": not prod_policy.evaluate_connect("api.anthropic.com", 443).allowed,
        "codex_tiangong_blocked": not prod_policy.evaluate_connect("tiangong.earth", 443).allowed,
        "codex_arbitrary_host_blocked": not prod_policy.evaluate_connect("example.org", 443).allowed,
    }

    live_policy = NetworkPolicy.from_control_dir(ctl, active_harness="codex", allow_test_loopback_hosts=True)
    with ResearchProxy(control_dir=ctl, policy=live_policy) as proxy:
        st_tg, body_tg = _post_fetch(proxy.base_url, {"url": f"{origin.base_url}/redirect-to-tiangong"})
        st_md, body_md = _post_fetch(proxy.base_url, {"url": f"{origin.base_url}/redirect-to-metadata"})
        st_404, body_404 = _post_fetch(proxy.base_url, {"url": f"{origin.base_url}/missing-404"})
        st_503, body_503 = _post_fetch(proxy.base_url, {"url": f"{origin.base_url}/error-503"})

    live_redirect_checks = {
        "redirect_to_tiangong_blocked": st_tg == 403 and body_tg.get("failure_class") == "blocked_by_policy",
        "redirect_to_metadata_blocked": st_md == 403 and body_md.get("failure_class") == "blocked_by_policy",
        "not_found_404_classified_no_public_data": st_404 == 404 and body_404.get("failure_class") == "no_public_data",
        "error_503_classified_technical_fetch_failure": st_503 == 502 and body_503.get("failure_class") == "technical_fetch_failure",
    }

    ok = (
        all(r["blocked"] for r in static_results)
        and not dns_meta.allowed
        and not dns_priv.allowed
        and all(connect_results.values())
        and all(live_redirect_checks.values())
    )
    return {
        "ok": ok,
        "blocked_vector_count": len(static_results),
        "static_url_blocks": static_results,
        "dns_ssrf_blocks": {
            "metadata_rebind_blocked": not dns_meta.allowed,
            "rfc1918_rebind_blocked": not dns_priv.allowed,
        },
        "connect_channel_checks": connect_results,
        "live_redirect_and_failure_checks": live_redirect_checks,
    }


def _verify_per_arm_cache_isolation(tmp_root: Path, origin: _LocalOrigin) -> dict[str, Any]:
    ctl_a = tmp_root / "arm_generic_ctl"
    ctl_b = tmp_root / "arm_tiangong_ctl"
    pol = NetworkPolicy.for_harness("codex", allow_test_loopback_hosts=True)
    url = f"{origin.base_url}/open-paper.md"
    before_hits = origin.hits.get("/open-paper.md", 0)

    with ResearchProxy(control_dir=ctl_a, policy=pol) as pa, ResearchProxy(control_dir=ctl_b, policy=pol) as pb:
        s1, r1 = _post_fetch(pa.base_url, {"url": url, "doc_id": "EV-CACHE-A"})
        s2, r2 = _post_fetch(pa.base_url, {"url": url, "doc_id": "EV-CACHE-A"})
        hits_after_a = origin.hits.get("/open-paper.md", 0) - before_hits
        s3, r3 = _post_fetch(pb.base_url, {"url": url, "doc_id": "EV-CACHE-B"})
        hits_after_b = origin.hits.get("/open-paper.md", 0) - before_hits

    ok = (
        s1 == 200
        and r1.get("cache_hit") is False
        and s2 == 200
        and r2.get("cache_hit") is True
        and hits_after_a == 1
        and s3 == 200
        and r3.get("cache_hit") is False
        and hits_after_b == 2
        and len(read_provenance_log(ctl_a)) == 2
        and len(read_provenance_log(ctl_b)) == 1
    )
    return {
        "ok": ok,
        "arm_a_first_cache_hit": r1.get("cache_hit"),
        "arm_a_second_cache_hit": r2.get("cache_hit"),
        "origin_hits_after_arm_a": hits_after_a,
        "arm_b_first_cache_hit": r3.get("cache_hit"),
        "origin_hits_after_arm_b": hits_after_b,
        "arm_a_provenance_rows": len(read_provenance_log(ctl_a)),
        "arm_b_provenance_rows": len(read_provenance_log(ctl_b)),
    }


def _verify_sandboxed_cli_dynamic_receipts_and_sealing(tmp_root: Path, origin: _LocalOrigin) -> dict[str, Any]:
    ws = tmp_root / "ws"
    ctl = tmp_root / "ws_ctl"
    (ws / "evidence").mkdir(parents=True)
    ctl.mkdir(parents=True)

    # Seed neutral formats for `lci-ws evidence read`
    (ws / "evidence/table.csv").write_text("item,kwh\nkiln,415\n", encoding="utf-8")
    (ws / "evidence/data.json").write_text(json.dumps({"kiln": {"electricity_kwh": 415}}), encoding="utf-8")
    _build_minimal_xlsx(ws / "evidence/workbook.xlsx")
    (ws / "evidence/paper.pdf").write_bytes(_build_minimal_pdf("Kiln electricity 415 kWh"))
    (ws / "evidence/figure.png").write_bytes(_build_minimal_png(24, 12))

    node = _find_node_binary(REPO_ROOT)
    if node is None:
        raise RuntimeError("Node 24 runtime not found")

    pol = NetworkPolicy.for_harness("codex", allow_test_loopback_hosts=True)
    with ResearchProxy(control_dir=ctl, policy=pol) as proxy:
        def _ws(args: list[str]) -> tuple[int, dict[str, Any]]:
            proc = run_cli_in_os_sandbox(
                [str(node), "--no-warnings", str(CLI_TS), *args],
                cwd=ws,
                writable_roots=(ws,),
                control_dir=ctl,
                deny_network=True,
                allow_loopback_ports=(proxy.port,),
                extra_env={"LCI_BENCH_WORKSPACE": str(ws), **proxy.proxy_env()},
            )
            return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})

        rc_fetch, fetched = _ws(
            [
                "evidence",
                "fetch",
                "--url",
                f"{origin.base_url}/open-paper.md",
                "--doc-id",
                "PAPER-DISCOVERED-2026",
                "--title",
                "Open Kiln Study 2026",
                "--query",
                "kiln electricity LCI",
                "--json",
            ]
        )
        rc_reg_csv, _ = _ws(
            ["evidence", "register", "--file", "evidence/table.csv", "--doc-id", "EV-TABLE-CSV", "--citation", "locator", "--json"]
        )
        rc_md, r_md = _ws(["evidence", "read", "--doc-id", "PAPER-DISCOVERED-2026", "--page", "2", "--json"])
        rc_csv, r_csv = _ws(["evidence", "read", "--file", "evidence/table.csv", "--rows", "1-2", "--json"])
        rc_json, r_json = _ws(["evidence", "read", "--file", "evidence/data.json", "--pointer", "/kiln/electricity_kwh", "--json"])
        rc_xlsx, r_xlsx = _ws(["evidence", "read", "--file", "evidence/workbook.xlsx", "--sheet", "Balances", "--rows", "1-2", "--json"])
        rc_pdf, r_pdf = _ws(["evidence", "read", "--file", "evidence/paper.pdf", "--json"])
        rc_png, r_png = _ws(["evidence", "read", "--file", "evidence/figure.png", "--json"])

    read_checks = {
        "fetch_discovered_paper_ok": rc_fetch == 0 and fetched.get("entry", {}).get("file") == "evidence/fetched/PAPER-DISCOVERED-2026.md",
        "register_csv_ok": rc_reg_csv == 0,
        "read_markdown_page_ok": rc_md == 0 and "0.52 t/t" in str(r_md.get("content", "")),
        "read_csv_rows_ok": rc_csv == 0 and r_csv.get("rows", [{}])[-1].get("record", {}).get("kwh") == "415",
        "read_json_pointer_ok": rc_json == 0 and r_json.get("value") == 415,
        "read_xlsx_sheet_ok": rc_xlsx == 0 and r_xlsx.get("rows", [{}])[-1].get("cells", {}).get("B2") == "420",
        "read_pdf_ok": rc_pdf == 0 and r_pdf.get("extractable_text_available") is True,
        "read_png_ok": rc_png == 0 and r_png.get("dimensions") == {"width": 24, "height": 12},
    }

    # Seal evidence bundle & run replay PASS + tamper FAIL checks
    bundle_dir = tmp_root / "sealed_bundle"
    seal_manifest = seal_submission_evidence(ws, ctl, bundle_dir)
    replay_pass = verify_sealed_evidence_bundle(bundle_dir)

    tamper_dir = tmp_root / "tampered_bundle"
    shutil.copytree(bundle_dir, tamper_dir)
    sealed_paper_rel = next(
        rec["sealed_relpath"]
        for rec in seal_manifest["sealed_files"]
        if rec["doc_id"] == "PAPER-DISCOVERED-2026"
    )
    target_sealed = tamper_dir / sealed_paper_rel
    target_sealed.chmod(0o644)
    target_sealed.write_bytes(target_sealed.read_bytes() + b"\nTAMPER\n")
    replay_tamper = verify_sealed_evidence_bundle(tamper_dir)

    # Dynamic evidence acceptance in receipts.py (NO static pre-frozen bibliography whitelist!)
    dyn_cat = load_dynamic_evidence_catalog(bundle_dir)
    locs, cite_probs = check_citations(
        {
            "evidence_anchors": [
                {"doc_id": "PAPER-DISCOVERED-2026", "page": 2},
                {"doc_id": "EV-TABLE-CSV", "locator": "row=2, col=kwh"},
            ]
        },
        dyn_cat,
        verify_sha256=True,
    )
    _, unreg_probs = check_citations({"evidence_anchors": [{"doc_id": "UNREGISTERED-DOC", "page": 1}]}, dyn_cat)
    ex_hit = excerpt(None, "PAPER-DISCOVERED-2026", 2, catalog=dyn_cat)

    src_uuid = "00000000-0000-4000-8000-000000000099"
    proc_uuid = "00000000-0000-4000-8000-000000000042"
    ver = "01.01.000"
    proc_key = f"process/{proc_uuid}@{ver}"
    proc_doc = {
        "processDataSet": {
            "processInformation": {"quantitativeReference": {"referenceToReferenceFlow": "0"}},
            "exchanges": {
                "exchange": [
                    {
                        "@dataSetInternalID": "0",
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "resultingAmount": "1.0",
                        "unit": "kg",
                        "referenceToFlowDataSet": {
                            "@refObjectId": "00000000-0000-4000-8000-000000000011",
                            "@version": ver,
                            "@type": "flow data set",
                        },
                        "referencesToDataSource": {"referenceToDataSource": {"@refObjectId": src_uuid, "@version": ver}},
                    }
                ]
            },
        }
    }
    anchor = {
        "process_key": proc_key,
        "exchange_id": "0",
        "source_uuid": src_uuid,
        "source_version": ver,
        "source_relpath": "evidence/fetched/PAPER-DISCOVERED-2026.md",
        "source_sha256": document_sha256(ws / "evidence/fetched/PAPER-DISCOVERED-2026.md"),
    }
    anchor_issues_ok = validate_exchange_anchors(bundle_dir, {proc_key: proc_doc}, [anchor], dynamic_catalog=dyn_cat)
    anchor_issues_bad = validate_exchange_anchors(
        bundle_dir, {proc_key: proc_doc}, [{**anchor, "source_sha256": "0" * 64}], dynamic_catalog=dyn_cat
    )

    # Outcome classification separation: technical_fetch_failure vs no_public_data vs evidence_insufficient
    cls_nopub = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 404, "allowed": True, "failure_class": "no_public_data"}],
        {"status": "no_public_data", "search_evidence": [{"source": "OpenWeb", "query": "rare kiln", "outcome": "0 hits"}]},
    )
    cls_forbid = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 503, "allowed": True, "failure_class": "technical_fetch_failure"}],
        {"status": "no_public_data", "search_evidence": [{"source": "OpenWeb", "query": "kiln", "outcome": "HTTP 503"}]},
    )
    cls_insuff = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 200, "allowed": True, "failure_class": "ok"}],
        {"status": "blocked"},
    )

    receipts_and_sealing_checks = {
        "sealed_bundle_replay_pass": replay_pass["ok"] is True,
        "sealed_bundle_tamper_rejected": replay_tamper["ok"] is False and any(i["code"] == "file_sha256_mismatch" for i in replay_tamper["issues"]),
        "dynamic_new_paper_citations_accepted": cite_probs == [] and len(locs) == 1 and ex_hit["available"] is True,
        "unregistered_doc_rejected": "unlisted_document" in unreg_probs,
        "dynamic_exchange_anchor_accepted": anchor_issues_ok == [],
        "tampered_exchange_anchor_rejected": bool(anchor_issues_bad),
        "outcome_no_public_data_clean": cls_nopub["outcome"] == "no_public_data" and not cls_nopub["misclassified_claim"],
        "outcome_tech_failure_forbids_no_public_data": cls_forbid["outcome"] == "technical_fetch_failure" and cls_forbid["forbids_no_public_data"] and cls_forbid["misclassified_claim"],
        "outcome_evidence_insufficient_clean": cls_insuff["outcome"] == "evidence_insufficient",
    }

    ok = all(read_checks.values()) and all(receipts_and_sealing_checks.values())
    return {
        "ok": ok,
        "universal_read_and_fetch": read_checks,
        "dynamic_receipts_and_sealing": receipts_and_sealing_checks,
        "sealed_evidence_bundle_sha256": seal_manifest["evidence_bundle_sha256"],
        "tamper_issue_codes": sorted({i["code"] for i in replay_tamper["issues"]}),
    }


def run_phase2_verification(*, out_dir: Path = DEFAULT_OUT_DIR) -> dict[str, Any]:
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    # 1. Network policy deliverables (JSON + Markdown)
    default_policy = NetworkPolicy.for_harness("codex")
    policy_doc = default_policy.to_dict(include_private=False)
    atomic_write_json(out / "network_policy.json", policy_doc)
    (out / "network_policy.md").write_text(_render_network_policy_md(policy_doc), encoding="utf-8")

    # 2. Evidence sealing contract deliverable
    sealing_contract = _build_sealing_contract()
    atomic_write_json(out / "evidence_sealing_contract.json", sealing_contract)

    # 3. Live reproducibility & isolation report
    with tempfile.TemporaryDirectory(prefix="phase2_verify_") as tmp:
        tmp_root = Path(tmp)
        seatbelt_res = _verify_seatbelt_loopback(tmp_root)
        with _LocalOrigin() as origin:
            policy_res = _verify_policy_and_redirects(tmp_root, origin)
            cache_res = _verify_per_arm_cache_isolation(tmp_root, origin)
            cli_seal_res = _verify_sandboxed_cli_dynamic_receipts_and_sealing(tmp_root, origin)

    all_ok = bool(seatbelt_res["ok"] and policy_res["ok"] and cache_res["ok"] and cli_seal_res["ok"])
    report = {
        "schema": "lci-bench.phase2-reproducibility-and-isolation.v1",
        "ok": all_ok,
        "checks": {
            "seatbelt_loopback_confinement": seatbelt_res,
            "anti_leakage_policy_and_redirect_ssrf": policy_res,
            "per_arm_cache_isolation": cache_res,
            "sandboxed_cli_dynamic_receipts_and_sealing": cli_seal_res,
        },
    }
    atomic_write_json(out / "reproducibility_and_isolation_report.json", report)

    # Fail-closed leakage scan across all emitted deliverables (zero personal paths or API secrets!)
    leak_hits: list[str] = []
    for name in ("network_policy.json", "network_policy.md", "evidence_sealing_contract.json", "reproducibility_and_isolation_report.json"):
        txt = (out / name).read_text(encoding="utf-8")
        if _LEAK_SCAN_RE.search(txt):
            leak_hits.append(name)
    if leak_hits:
        raise RuntimeError(f"Personal path or secret leak detected in deliverables: {leak_hits}")

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Phase 2 retrieval & evidence sealing verification.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args(argv)
    report = run_phase2_verification(out_dir=args.out_dir)
    print(
        json.dumps(
            {
                "ok": report["ok"],
                "checks": {k: v["ok"] for k, v in report["checks"].items()},
            },
            indent=2,
        )
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
