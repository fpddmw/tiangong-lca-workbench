"""Phase 2 tests: Seatbelt loopback confinement, ResearchProxy anti-leakage/SSRF/cache/provenance,
pure-TS `lci-ws evidence fetch`/`read`, dynamic evidence acceptance in `receipts.py`, and evidence sealing."""

from __future__ import annotations

import base64
import gzip
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
import zlib

import pytest

from lci_bench import REPO_ROOT
from lci_bench.evidence_seal import (
    SEALED_MANIFEST_NAME,
    blind_provenance_rows,
    seal_submission_evidence,
    verify_sealed_evidence_bundle,
)
from lci_bench.method_drivers import _is_decline_only_manifest, dispatch_agent_paradigm
from lci_bench.official_cli import _find_node_binary
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.programmatic_checks import build_programmatic_verification_pack
from lci_bench.receipts import (
    check_citations,
    classify_retrieval_outcome,
    excerpt,
    load_dynamic_evidence_catalog,
    validate_exchange_anchors,
)
from lci_bench.runtime.research_proxy import (
    PRIVATE_DENYLIST_FILENAME,
    NetworkPolicy,
    ResearchProxy,
    read_provenance_log,
)
from lci_bench.runtime.sandbox import build_cli_seatbelt_profile, run_cli_in_os_sandbox
from lci_bench.state_gate import check_state_closure
from lci_bench.work_orders import document_sha256
from tests.lci_bench.fixtures import (
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_process,
    seed_base_db_and_corpus,
)

CLI_TS = REPO_ROOT / "tools" / "workspace" / "src" / "cli.ts"


def _node_bin() -> Path:
    node = _find_node_binary(REPO_ROOT)
    assert node is not None and node.is_file(), "Node 24 binary not found in toolchain"
    return node


def _build_minimal_xlsx(path: Path) -> None:
    """Create a valid minimal OOXML .xlsx workbook using Python stdlib zipfile."""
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
        '<sheets><sheet name="Inventory" sheetId="1" r:id="rId1"/></sheets>'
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
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="4" uniqueCount="4">'
        "<si><t>Material</t></si>"
        "<si><t>Amount_kg</t></si>"
        "<si><t>Quartz sand</t></si>"
        "<si><t>Soda ash</t></si>"
        "</sst>"
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>1.25</v></c></row>'
        '<row r="3"><c r="A3" t="s"><v>3</v></c><c r="B3"><v>0.42</v></c></row>'
        "</sheetData>"
        "</worksheet>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/sharedStrings.xml", shared)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)


def _build_minimal_pdf_with_text(text: str) -> bytes:
    """Create a valid minimal single-page PDF with FlateDecode text stream."""
    stream_body = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin1")
    compressed = zlib.compress(stream_body)
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
        b"4 0 obj << /Filter /FlateDecode /Length "
        + str(len(compressed)).encode("ascii")
        + b" >>\nstream\n"
        + compressed
        + b"\nendstream\nendobj\n"
        b"5 0 obj << /Title (Kiln LCI Report 2026) /Author (Test Lab) >> endobj\n"
        b"%%EOF\n"
    )


def _build_minimal_png(width: int = 32, height: int = 16) -> bytes:
    """Create a valid minimal PNG header+IHDR+IEND for format/dimension inspection."""
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr_crc = struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF)
    iend_crc = struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ihdr_data))
        + b"IHDR"
        + ihdr_data
        + ihdr_crc
        + struct.pack(">I", 0)
        + b"IEND"
        + iend_crc
    )


class _MockOriginServer:
    """Local mock origin HTTP server on 127.0.0.1:0 for deterministic proxy tests."""

    def __init__(self) -> None:
        self.hit_counts: dict[str, int] = {}
        self._lock = threading.Lock()
        owner = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_HEAD(self) -> None:  # noqa: N802
                self._serve(head_only=True)

            def do_GET(self) -> None:  # noqa: N802
                self._serve(head_only=False)

            def _serve(self, *, head_only: bool) -> None:
                with owner._lock:
                    owner.hit_counts[self.path] = owner.hit_counts.get(self.path, 0) + 1
                self.close_connection = True

                if self.path == "/paper.md":
                    body = b"[Page 1]\n# Electric Arc Furnace Study\nElectricity: 420 kWh/t.\n\n[Page 2]\nNatural gas: 18 Nm3/t.\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/markdown; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/good-redirect":
                    self.send_response(302)
                    self.send_header("Location", "/paper.md")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                if self.path == "/evil-redirect-tiangong":
                    self.send_response(302)
                    self.send_header("Location", "https://github.com/tiangong-lca/tidas-tools")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                if self.path == "/evil-redirect-metadata":
                    self.send_response(302)
                    self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                if self.path == "/missing":
                    body = b"Not Found"
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/rate-limit":
                    body = b"Too Many Requests"
                    self.send_response(429)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/server-error":
                    body = b"Service Unavailable"
                    self.send_response(503)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/corrupt-body":
                    # Declare 500 bytes, send only 10 bytes and close socket -> corrupt/truncated body.
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", "500")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(b"0123456789")
                    return

                if self.path == "/large":
                    body = b"A" * 4096
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/slow":
                    time.sleep(1.5)
                    body = b"late"
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/gzip-ok":
                    body = gzip.compress(b"Clean compressed scientific data 420 kWh/t")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/gzip-bomb":
                    # Small compressed payload (~1.1 KB) that expands to 1 MB (> max_response_bytes in test).
                    body = gzip.compress(b"\x00" * (1024 * 1024))
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/gzip-corrupt":
                    body = b"\x1f\x8b\x08\x00not-valid-gzip-stream"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if self.path == "/evil-redirect-double-slash":
                    self.send_response(302)
                    self.send_header("Location", "https://github.com//tiangong-lca/tidas-tools")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.port = int(self.server.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self) -> "_MockOriginServer":
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3.0)


def _proxy_post_json(proxy_base: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{proxy_base}/research/fetch",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# 1. macOS Seatbelt Backward Compatibility & Loopback-Only Confinement
# ---------------------------------------------------------------------------


def test_seatbelt_profile_backward_compatible_and_validates_ports(tmp_path: Path):
    base = build_cli_seatbelt_profile(
        writable_roots=(tmp_path,),
        denied_paths=(),
        deny_network=True,
    )
    explicit_empty = build_cli_seatbelt_profile(
        writable_roots=(tmp_path,),
        denied_paths=(),
        deny_network=True,
        allow_loopback_ports=(),
    )
    assert base == explicit_empty
    assert "(deny network*)\n" in base
    assert "allow network-outbound" not in base

    with_port = build_cli_seatbelt_profile(
        writable_roots=(tmp_path,),
        denied_paths=(),
        deny_network=True,
        allow_loopback_ports=(18443, 18443),
    )
    assert '(deny network*)\n(allow network-outbound (remote tcp "localhost:18443"))\n' in with_port

    for bad_port in (0, -1, 65536, True, "8080"):
        with pytest.raises(ValueError, match="Invalid loopback port"):
            build_cli_seatbelt_profile(
                writable_roots=(tmp_path,),
                denied_paths=(),
                deny_network=True,
                allow_loopback_ports=(bad_port,),  # type: ignore[arg-type]
            )


def test_live_seatbelt_allows_only_configured_loopback_port(tmp_path: Path):
    srv_allowed = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_allowed.bind(("127.0.0.1", 0))
    srv_allowed.listen(5)
    p_allowed = srv_allowed.getsockname()[1]

    srv_blocked = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_blocked.bind(("127.0.0.1", 0))
    srv_blocked.listen(5)
    p_blocked = srv_blocked.getsockname()[1]

    def _serve(sock: socket.socket, msg: bytes) -> None:
        try:
            while True:
                conn, _ = sock.accept()
                conn.sendall(msg)
                conn.close()
        except OSError:
            pass

    threading.Thread(target=_serve, args=(srv_allowed, b"LOOPBACK_OK"), daemon=True).start()
    threading.Thread(target=_serve, args=(srv_blocked, b"MUST_NOT_REACH"), daemon=True).start()

    try:
        probe = (
            "import json, socket\n"
            "def check(host, port):\n"
            "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "    s.settimeout(2)\n"
            "    try:\n"
            "        s.connect((host, port))\n"
            "        data = s.recv(32).decode()\n"
            "        s.close()\n"
            "        return {'ok': True, 'data': data}\n"
            "    except Exception as exc:\n"
            "        return {'ok': False, 'error': type(exc).__name__, 'msg': str(exc)}\n"
            f"print(json.dumps({{'allowed': check('127.0.0.1', {p_allowed}), 'other_local': check('127.0.0.1', {p_blocked}), 'external': check('1.1.1.1', 443)}}))\n"
        )
        res = run_cli_in_os_sandbox(
            [sys.executable, "-c", probe],
            cwd=tmp_path,
            writable_roots=(tmp_path,),
            deny_network=True,
            allow_loopback_ports=(p_allowed,),
        )
        assert res.returncode == 0, (res.stdout, res.stderr)
        out = json.loads(res.stdout)
        assert out["allowed"] == {"ok": True, "data": "LOOPBACK_OK"}
        assert out["other_local"]["ok"] is False
        assert out["other_local"]["error"] == "PermissionError"
        assert out["external"]["ok"] is False
        assert out["external"]["error"] == "PermissionError"
    finally:
        srv_allowed.close()
        srv_blocked.close()


# ---------------------------------------------------------------------------
# 2. NetworkPolicy Anti-Leakage, External LLM, Commercial LCI, Private & SSRF
# ---------------------------------------------------------------------------


def test_network_policy_blocks_all_forbidden_domains_patterns_and_bypasses(tmp_path: Path):
    deny_file = tmp_path / PRIVATE_DENYLIST_FILENAME
    deny_file.write_text(
        json.dumps(
            {
                "blocked_hosts": ["secret-benchmark.example"],
                "blocked_url_patterns": ["docs.example.org/private-rubrics/*"],
                "blocked_keywords": ["canary-token-9942"],
            }
        ),
        encoding="utf-8",
    )
    policy = NetworkPolicy.from_control_dir(tmp_path, active_harness="codex")

    blocked_urls = [
        # TianGong infrastructure/repos/docs (including trailing dot, traversal, and URL encoding bypasses)
        ("https://tiangong.earth/", "blocked_tiangong_infra"),
        ("https://app.tiangong.earth/datasets/123", "blocked_tiangong_infra"),
        ("https://tiangong.earth./docs", "blocked_tiangong_infra"),
        ("https://github.com/tiangong-lca/tidas-tools", "blocked_tiangong_repo_or_docs"),
        ("https://github.com/tiangong-lca", "blocked_tiangong_repo_or_docs"),
        ("https://github.com/foo/../tiangong-lca/tidas-tools", "blocked_tiangong_repo_or_docs"),
        ("https://github.com/%74iangong-lca/tidas-tools", "blocked_tiangong_repo_or_docs"),
        ("https://github.com/%2574iangong-lca/tidas-tools", "blocked_tiangong_repo_or_docs"),
        ("https://raw.githubusercontent.com/tiangong-lca/repo/main/a.json", "blocked_tiangong_repo_or_docs"),
        ("https://api.github.com/repos/tiangong-lca/tidas-tools/contents", "blocked_tiangong_repo_or_docs"),
        ("https://github.com/tiangong-ai/skills", "blocked_tiangong_repo_or_docs"),
        ("https://raw.githubusercontent.com/tiangong-ai/skills/main/SKILL.md", "blocked_tiangong_repo_or_docs"),
        ("https://xyz.supabase.co/rest/v1/processes", "blocked_tiangong_infra"),
        ("https://open.feishu.cn/open-apis/drive/v1", "blocked_tiangong_infra"),
        ("https://open.larksuite.com/open-apis/doc", "blocked_tiangong_infra"),
        # Other LLM APIs (and active LLM API blocked on /research/fetch!)
        ("https://api.anthropic.com/v1/messages", "blocked_external_llm_api"),
        ("https://generativelanguage.googleapis.com/v1beta/models", "blocked_external_llm_api"),
        ("https://api.deepseek.com/v1/chat/completions", "blocked_external_llm_api"),
        ("https://openrouter.ai/api/v1/chat/completions", "blocked_external_llm_api"),
        ("https://api.mistral.ai/v1/chat/completions", "blocked_external_llm_api"),
        ("https://api.cohere.ai/v1/generate", "blocked_external_llm_api"),
        ("https://api.openai.com/v1/responses", "blocked_external_llm_api"),
        # Restricted commercial LCI databases
        ("https://ecoquery.ecoinvent.org/Details/UPR/123", "blocked_commercial_lci_db"),
        ("https://v310.ecoinvent.org/database/process/123", "blocked_commercial_lci_db"),
        ("https://gabi.sphera.com/databases", "blocked_commercial_lci_db"),
        # Private benchmark denylist loaded from control_dir
        ("https://secret-benchmark.example/page", "blocked_private_benchmark_policy"),
        ("https://docs.example.org/private-rubrics/q1", "blocked_private_benchmark_policy"),
        ("https://example.org/search?q=canary-token-9942", "blocked_private_benchmark_policy"),
        # Schemes & credentials
        ("file:///etc/passwd", "disallowed_url_scheme"),
        ("ftp://example.org/data.csv", "disallowed_url_scheme"),
        ("https://user:pass@example.org/data.csv", "embedded_credentials_forbidden"),
    ]
    for url, expected_reason in blocked_urls:
        dec = policy.evaluate_url(url)
        assert dec.allowed is False, f"URL must be blocked: {url}"
        assert dec.deny_reason == expected_reason, (url, dec)

    # Public scientific URLs & non-database pages are allowed.
    for ok_url in (
        "https://doi.org/10.1007/s11367-024-00001-x",
        "https://www.epa.gov/air-emissions-factors-and-quantification",
        "https://github.com/public-lca-lab/open-cement-study",
        "https://ecoinvent.org/about/",
    ):
        assert policy.evaluate_url(ok_url).allowed is True, ok_url

    # Upstream write methods blocked.
    for write_method in ("POST", "PUT", "DELETE", "PATCH"):
        dec = policy.evaluate_url("https://example.org/paper.pdf", method=write_method)
        assert dec.allowed is False
        assert dec.deny_reason == "upstream_write_method_forbidden"

    # CONNECT allowlist is configurable per active harness.
    assert policy.evaluate_connect("api.openai.com", 443).allowed is True
    assert policy.evaluate_connect("chatgpt.com", 443).allowed is True
    assert policy.evaluate_connect("auth.openai.com", 443).allowed is True
    assert policy.evaluate_connect("api.openai.com", 80).allowed is False
    assert policy.evaluate_connect("api.anthropic.com", 443).allowed is False
    assert policy.evaluate_connect("tiangong.earth", 443).allowed is False
    assert policy.evaluate_connect("example.org", 443).allowed is False

    claude_policy = NetworkPolicy.for_harness("claude")
    assert claude_policy.evaluate_connect("api.anthropic.com", 443).allowed is True
    assert claude_policy.evaluate_connect("api.openai.com", 443).allowed is False

    # Public policy serialization excludes private keywords by default.
    public_dict = policy.to_dict()
    assert "canary-token-9942" not in json.dumps(public_dict)
    assert public_dict["private_denylist_configured"] is True


def test_network_policy_anti_ssrf_default_and_dns_resolution():
    prod = NetworkPolicy.for_harness(
        "codex",
        test_dns_overrides={
            "rebind-metadata.example": ("169.254.169.254",),
            "rebind-rfc1918.example": ("10.20.30.40",),
            "rebind-loopback.example": ("127.0.0.1",),
            "clean-public.example": ("93.184.216.34",),
        },
    )
    assert prod.allow_test_loopback_hosts is False

    for ssrf_url in (
        "http://127.0.0.1:8080/secret",
        "http://127.1.2.3/secret",
        "http://localhost/secret",
        "http://sub.localhost/secret",
        "http://10.0.0.1/internal",
        "http://172.16.5.4/internal",
        "http://192.168.1.1/router",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/cgnat",
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://[fc00::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:169.254.169.254]/",
    ):
        assert prod.evaluate_url(ssrf_url).allowed is False, ssrf_url

    _, dec_meta = prod.resolve_and_validate_ips("rebind-metadata.example", 80)
    assert dec_meta.allowed is False and dec_meta.deny_reason == "ssrf_link_local_metadata"
    _, dec_priv = prod.resolve_and_validate_ips("rebind-rfc1918.example", 80)
    assert dec_priv.allowed is False and dec_priv.deny_reason == "ssrf_private_rfc1918"
    _, dec_loop = prod.resolve_and_validate_ips("rebind-loopback.example", 80)
    assert dec_loop.allowed is False and dec_loop.deny_reason == "ssrf_loopback"
    ips_ok, dec_ok = prod.resolve_and_validate_ips("clean-public.example", 443)
    assert dec_ok.allowed is True and ips_ok == ["93.184.216.34"]

    # Opt-in allow_test_loopback_hosts allows 127.0.0.1 ONLY while keeping RFC1918/metadata blocked!
    test_pol = NetworkPolicy.for_harness("codex", allow_test_loopback_hosts=True)
    assert test_pol.evaluate_url("http://127.0.0.1:9999/paper.md").allowed is True
    assert test_pol.evaluate_url("http://169.254.169.254/latest/meta-data/").allowed is False
    assert test_pol.evaluate_url("http://10.0.0.1/internal").allowed is False
    assert test_pol.evaluate_url("http://[fc00::1]/").allowed is False


# ---------------------------------------------------------------------------
# 3. Live ResearchProxy: Dual Channels, Manual 3xx Redirects, Cache Isolation
# ---------------------------------------------------------------------------


def test_research_proxy_dual_channels_redirects_failures_and_provenance(tmp_path: Path):
    ctl = tmp_path / "control"
    # Echo server simulating an active-harness model API endpoint for CONNECT passthrough test.
    echo_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    echo_srv.bind(("127.0.0.1", 0))
    echo_srv.listen(5)
    echo_port = echo_srv.getsockname()[1]

    def _echo_loop() -> None:
        try:
            while True:
                c, _ = echo_srv.accept()
                data = c.recv(1024)
                c.sendall(b"ECHO:" + data)
                c.close()
        except OSError:
            pass

    threading.Thread(target=_echo_loop, daemon=True).start()

    policy = NetworkPolicy.for_harness(
        "codex",
        allowed_connect_hosts=("chatgpt.com", "api.openai.com", "auth.openai.com", "127.0.0.1"),
        allow_test_loopback_hosts=True,
        upstream_timeout_seconds=0.5,
    )

    try:
        with _MockOriginServer() as origin, ResearchProxy(
            control_dir=ctl,
            policy=policy,
            session_id="s_test",
            role="autonomous",
        ) as proxy:
            # 1. Valid fetch via POST /research/fetch
            st, body = _proxy_post_json(
                proxy.base_url,
                {
                    "url": f"{origin.base_url}/paper.md",
                    "doc_id": "EV-EAF-2026",
                    "title": "Electric Arc Furnace Study",
                    "query": "electric arc furnace kWh",
                },
            )
            assert st == 200 and body["ok"] is True
            assert body["failure_class"] == "ok"
            assert body["doc_id"] == "EV-EAF-2026"
            assert body["filename"] == "EV-EAF-2026.md"
            assert body["cache_hit"] is False
            decoded = base64.b64decode(body["content_base64"]).decode("utf-8")
            assert "420 kWh/t" in decoded

            # 2. Valid redirect chain tracked & inspected
            st, redir_ok = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/good-redirect"})
            assert st == 200 and redir_ok["ok"] is True
            assert redir_ok["final_url"] == f"{origin.base_url}/paper.md"
            assert len(redir_ok["redirects"]) == 1 and redir_ok["redirects"][0]["status_code"] == 302

            # 3. 3xx redirect bypass to TianGong repo -> BLOCKED fail-closed!
            st, evil_tg = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/evil-redirect-tiangong"})
            assert st == 403 and evil_tg["ok"] is False
            assert evil_tg["failure_class"] == "blocked_by_policy"
            assert evil_tg["deny_reason"] == "blocked_tiangong_repo_or_docs"
            assert len(evil_tg["redirects"]) == 1

            # 4. 3xx redirect bypass to cloud metadata SSRF -> BLOCKED fail-closed!
            st, evil_meta = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/evil-redirect-metadata"})
            assert st == 403 and evil_meta["ok"] is False
            assert evil_meta["failure_class"] == "blocked_by_policy"
            assert evil_meta["deny_reason"] == "ssrf_link_local_metadata"

            # 5. Distinct failure classification: 404 -> no_public_data; 429/503/corrupt/timeout -> technical_fetch_failure
            st, r404 = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/missing"})
            assert st == 404 and r404["failure_class"] == "no_public_data" and r404["code"] == "not_found_404"

            st, r429 = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/rate-limit"})
            assert st == 429 and r429["failure_class"] == "technical_fetch_failure"

            st, r503 = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/server-error"})
            assert st == 502 and r503["failure_class"] == "technical_fetch_failure" and r503["status_code"] == 503

            st, rcorrupt = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/corrupt-body"})
            assert st == 502 and rcorrupt["failure_class"] == "technical_fetch_failure" and rcorrupt["code"] == "corrupt_body"

            st, rslow = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/slow"})
            assert st == 504 and rslow["failure_class"] == "technical_fetch_failure" and rslow["code"] == "upstream_timeout"

            # 6. GET /research/fetch?url=... and plain HTTP proxy GET/HEAD work; POST upstream rejected!
            conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            conn.request("GET", f"/research/fetch?url={origin.base_url}/paper.md")
            resp_get = conn.getresponse()
            body_get = json.loads(resp_get.read().decode("utf-8"))
            conn.close()
            assert resp_get.status == 200 and body_get["cache_hit"] is True

            conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            conn.request("GET", f"{origin.base_url}/paper.md")
            resp_proxy = conn.getresponse()
            raw_proxy = resp_proxy.read()
            conn.close()
            assert resp_proxy.status == 200 and b"420 kWh/t" in raw_proxy

            conn = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=5)
            conn.request("POST", f"{origin.base_url}/paper.md", body=b"write attempt")
            resp_post = conn.getresponse()
            body_post = json.loads(resp_post.read().decode("utf-8"))
            conn.close()
            assert resp_post.status == 403 and body_post["failure_class"] == "blocked_by_policy"

            # 7. CONNECT passthrough: opaque tunnel allowed ONLY for allowed model API host; zero prompt logging!
            sock = socket.create_connection(("127.0.0.1", proxy.port), timeout=5)
            sock.sendall(f"CONNECT 127.0.0.1:{echo_port} HTTP/1.1\r\nHost: 127.0.0.1:{echo_port}\r\n\r\n".encode("ascii"))
            hdr = sock.recv(1024)
            assert b"200 Connection Established" in hdr
            sock.sendall(b"OPAQUE-SECRET-PROMPT-SENTINEL")
            echoed = sock.recv(1024)
            sock.close()
            assert echoed == b"ECHO:OPAQUE-SECRET-PROMPT-SENTINEL"

            # Denied CONNECT to other LLM API / TianGong / arbitrary research host
            for denied_target in ("api.anthropic.com:443", "tiangong.earth:443", "example.org:443"):
                dsock = socket.create_connection(("127.0.0.1", proxy.port), timeout=5)
                dsock.sendall(f"CONNECT {denied_target} HTTP/1.1\r\nHost: {denied_target}\r\n\r\n".encode("ascii"))
                dhdr = dsock.recv(2048)
                dsock.close()
                assert b"403 Forbidden" in dhdr, denied_target

        # 8. Provenance log completeness & zero prompt logging
        rows = read_provenance_log(ctl)
        assert len(rows) >= 14
        raw_log_text = (ctl / "network_provenance.jsonl").read_text(encoding="utf-8")
        assert "OPAQUE-SECRET-PROMPT-SENTINEL" not in raw_log_text
        required_fields = {
            "ts_utc",
            "session_id",
            "role",
            "method",
            "url",
            "final_url",
            "redirects",
            "status_code",
            "content_type",
            "bytes",
            "sha256",
            "cache_hit",
            "allowed",
            "deny_reason",
            "failure_class",
            "evidence_doc_id",
        }
        for row in rows:
            assert required_fields.issubset(row.keys())
    finally:
        echo_srv.close()


def test_per_arm_cache_isolation_and_session_budgets(tmp_path: Path):
    ctl_a = tmp_path / "arm_a" / ".bench_control"
    ctl_b = tmp_path / "arm_b" / ".bench_control"
    pol_a = NetworkPolicy.for_harness("codex", allow_test_loopback_hosts=True)
    pol_b = NetworkPolicy.for_harness("codex", allow_test_loopback_hosts=True, max_requests_per_session=2, max_response_bytes=512)

    with _MockOriginServer() as origin, ResearchProxy(control_dir=ctl_a, policy=pol_a) as proxy_a, ResearchProxy(
        control_dir=ctl_b, policy=pol_b
    ) as proxy_b:
        url = f"{origin.base_url}/paper.md"
        st1, r1 = _proxy_post_json(proxy_a.base_url, {"url": url})
        st2, r2 = _proxy_post_json(proxy_a.base_url, {"url": url})
        assert st1 == 200 and r1["cache_hit"] is False
        assert st2 == 200 and r2["cache_hit"] is True
        assert origin.hit_counts["/paper.md"] == 1

        # Arm B MUST NOT observe Arm A's cache!
        st3, r3 = _proxy_post_json(proxy_b.base_url, {"url": url})
        assert st3 == 200 and r3["cache_hit"] is False
        assert origin.hit_counts["/paper.md"] == 2
        assert (ctl_a / "research_cache" / "blobs").is_dir()
        assert (ctl_b / "research_cache" / "blobs").is_dir()
        assert (ctl_a / "research_cache") != (ctl_b / "research_cache")

        # Response size budget enforced on Arm B (4096 > 512)
        st_big, r_big = _proxy_post_json(proxy_b.base_url, {"url": f"{origin.base_url}/large"})
        assert st_big == 502 and r_big["code"] == "response_too_large" and r_big["failure_class"] == "technical_fetch_failure"

        # Request count budget enforced on Arm B (3rd request > max_requests_per_session=2)
        st_bud, r_bud = _proxy_post_json(proxy_b.base_url, {"url": url})
        assert st_bud == 429 and r_bud["code"] == "session_request_budget_exceeded"


# ---------------------------------------------------------------------------
# 4. Universal Neutral Document Inspection & Sandboxed `lci-ws evidence fetch`
# ---------------------------------------------------------------------------


def test_lci_ws_evidence_fetch_and_universal_read_under_seatbelt(tmp_path: Path):
    ws = tmp_path / "workspace"
    ctl = tmp_path / ".bench_control"
    (ws / "evidence").mkdir(parents=True)
    ctl.mkdir(parents=True)

    # Seed neutral documents across CSV, TSV, JSON, XLSX, PDF (text + scanned), and PNG
    (ws / "evidence" / "table.csv").write_text(
        'Plant,Energy_kWh,Notes\n"Site, North",420,"Primary meter"\nSite South,395,"Estimated"\n',
        encoding="utf-8",
    )
    (ws / "evidence" / "table.tsv").write_text("Fuel\tMJ_per_kg\nNatural gas\t50.2\n", encoding="utf-8")
    (ws / "evidence" / "metrics.json").write_text(
        json.dumps({"facility": "Plant A", "metrics": [{"name": "electricity", "value": 420, "unit": "kWh"}]}),
        encoding="utf-8",
    )
    _build_minimal_xlsx(ws / "evidence" / "inventory.xlsx")
    (ws / "evidence" / "report.pdf").write_bytes(_build_minimal_pdf_with_text("Measured electricity 420 kWh per tonne"))
    (ws / "evidence" / "scanned.pdf").write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Page >> endobj\n%%EOF\n")
    (ws / "evidence" / "scan.png").write_bytes(_build_minimal_png(64, 48))

    policy = NetworkPolicy.for_harness("codex", allow_test_loopback_hosts=True)
    node = str(_node_bin())

    with _MockOriginServer() as origin, ResearchProxy(control_dir=ctl, policy=policy) as proxy:
        def _run_ws(args: list[str]) -> tuple[int, dict]:
            proc = run_cli_in_os_sandbox(
                [node, "--no-warnings", str(CLI_TS), *args],
                cwd=ws,
                writable_roots=(ws,),
                control_dir=ctl,
                deny_network=True,
                allow_loopback_ports=(proxy.port,),
                extra_env={"LCI_BENCH_WORKSPACE": str(ws), **proxy.proxy_env()},
            )
            assert proc.stdout.strip(), (proc.returncode, proc.stderr)
            return proc.returncode, json.loads(proc.stdout)

        # 1. Sandboxed `lci-ws evidence fetch` succeeds via loopback proxy and auto-registers with provenance fields
        rc, fetched = _run_ws(
            [
                "evidence",
                "fetch",
                "--url",
                f"{origin.base_url}/good-redirect",
                "--doc-id",
                "EV-STUDY-2026",
                "--title",
                "Kiln Study 2026",
                "--query",
                "EAF electricity kWh",
                "--json",
            ]
        )
        assert rc == 0 and fetched["ok"] is True
        assert fetched["failure_class"] == "ok"
        assert fetched["entry"]["doc_id"] == "EV-STUDY-2026"
        assert fetched["entry"]["file"] == "evidence/fetched/EV-STUDY-2026.md"
        assert fetched["entry"]["final_url"] == f"{origin.base_url}/paper.md"
        assert fetched["entry"]["content_type"].startswith("text/markdown")
        assert fetched["entry"]["retrieved_at_utc"]
        assert (ws / "evidence/fetched/EV-STUDY-2026.md").is_file()

        # 2. Failure classes surfaced distinctly by `lci-ws evidence fetch`
        rc_404, f404 = _run_ws(["evidence", "fetch", "--url", f"{origin.base_url}/missing", "--json"])
        assert rc_404 == 1 and f404["failure_class"] == "no_public_data"

        rc_503, f503 = _run_ws(["evidence", "fetch", "--url", f"{origin.base_url}/server-error", "--json"])
        assert rc_503 == 1 and f503["failure_class"] == "technical_fetch_failure"

        rc_blk, fblk = _run_ws(["evidence", "fetch", "--url", "https://tiangong.earth/private", "--json"])
        assert rc_blk == 1 and fblk["failure_class"] == "blocked_by_policy"

        # 3. `lci-ws evidence read` across every format (both --doc-id and --file)
        rc, r_md = _run_ws(["evidence", "read", "--doc-id", "EV-STUDY-2026", "--page", "2", "--json"])
        assert rc == 0 and "18 Nm3/t" in r_md["content"] and r_md["available_pages"] == [1, 2]

        rc, r_csv = _run_ws(["evidence", "read", "--file", "evidence/table.csv", "--rows", "1-3", "--json"])
        assert rc == 0 and r_csv["format"] == "csv" and r_csv["headers"] == ["Plant", "Energy_kWh", "Notes"]
        assert r_csv["rows"][1]["row_number"] == 2 and r_csv["rows"][1]["record"]["Plant"] == "Site, North"

        rc, r_tsv = _run_ws(["evidence", "read", "--file", "evidence/table.tsv", "--rows", "2", "--json"])
        assert rc == 0 and r_tsv["format"] == "tsv" and r_tsv["rows"][0]["record"]["Fuel"] == "Natural gas"

        rc, r_json = _run_ws(["evidence", "read", "--file", "evidence/metrics.json", "--pointer", "/metrics/0/value", "--json"])
        assert rc == 0 and r_json["format"] == "json" and r_json["value"] == 420

        rc, r_xlsx = _run_ws(["evidence", "read", "--file", "evidence/inventory.xlsx", "--sheet", "Inventory", "--rows", "1-3", "--json"])
        assert rc == 0 and r_xlsx["format"] == "xlsx" and r_xlsx["sheets"] == ["Inventory"]
        assert r_xlsx["rows"][1]["cells"] == {"A2": "Quartz sand", "B2": "1.25"}

        rc, r_pdf = _run_ws(["evidence", "read", "--file", "evidence/report.pdf", "--json"])
        assert rc == 0 and r_pdf["format"] == "pdf" and r_pdf["pdf_version"] == "1.4"
        assert r_pdf["extractable_text_available"] is True
        assert "420 kWh" in r_pdf["extracted_text_preview"]
        assert r_pdf["metadata"]["title"] == "Kiln LCI Report 2026"
        assert any("pypdf" in tip for tip in r_pdf["recommended_local_readers"])

        rc, r_scan = _run_ws(["evidence", "read", "--file", "evidence/scanned.pdf", "--json"])
        assert rc == 0 and r_scan["extractable_text_available"] is False and r_scan["likely_scanned_or_encoded"] is True

        rc, r_png = _run_ws(["evidence", "read", "--file", "evidence/scan.png", "--json"])
        assert rc == 0 and r_png["format"] == "image/png" and r_png["dimensions"] == {"width": 64, "height": 48}

        # Path escape rejected fail-closed
        proc_esc = run_cli_in_os_sandbox(
            [node, "--no-warnings", str(CLI_TS), "evidence", "read", "--file", "../.bench_control/network_provenance.jsonl", "--json"],
            cwd=ws,
            writable_roots=(ws,),
            control_dir=ctl,
            deny_network=True,
            allow_loopback_ports=(proxy.port,),
            extra_env={"LCI_BENCH_WORKSPACE": str(ws)},
        )
        assert proc_esc.returncode != 0


# ---------------------------------------------------------------------------
# 5. Evidence Sealing, Blinding, Tamper Rejection & Dynamic Receipts Acceptance
# ---------------------------------------------------------------------------


def test_evidence_sealing_blinding_and_tamper_rejection(tmp_path: Path):
    ws = tmp_path / "ws"
    ctl = tmp_path / ".bench_control"
    (ws / "evidence" / "fetched").mkdir(parents=True)
    ctl.mkdir(parents=True)

    paper = ws / "evidence" / "fetched" / "PAPER-ZHANG-2026.md"
    paper.write_text("[Page 1]\nMeasured kiln electricity: 410 kWh/t.\n", encoding="utf-8")
    paper_sha = document_sha256(paper)

    orig_csv = tmp_path / "commission_input.csv"
    orig_csv.write_text("plant,output_kg\nA,1000\n", encoding="utf-8")
    orig_sha = document_sha256(orig_csv)

    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "PAPER-ZHANG-2026",
                        "title": "Zhang 2026 Kiln Study",
                        "file": "evidence/fetched/PAPER-ZHANG-2026.md",
                        "sha256": paper_sha,
                        "bytes": paper.stat().st_size,
                        "url": "https://journal.example/zhang-2026",
                        "final_url": "https://journal.example/zhang-2026.md",
                        "content_type": "text/markdown",
                        "citation": "page",
                        "registered_at_utc": "2026-12-13T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Seed provenance log containing CONNECT + arm/model/personal path tokens to prove blinding strips them.
    prov_lines = [
        {
            "ts_utc": "2026-12-13T00:00:01Z",
            "session_id": "s01__a1",
            "role": "autonomous",
            "method": "CONNECT",
            "channel": "connect_passthrough",
            "url": "https://api.openai.com:443",
            "final_url": "https://api.openai.com:443",
            "redirects": [],
            "status_code": 200,
            "content_type": "",
            "bytes": 0,
            "sha256": None,
            "cache_hit": False,
            "allowed": True,
            "deny_reason": None,
            "failure_class": "ok",
            "evidence_doc_id": None,
        },
        {
            "ts_utc": "2026-12-13T00:00:02Z",
            "session_id": "s01__a1",
            "role": "autonomous",
            "method": "GET",
            "channel": "research_fetch",
            "url": "https://journal.example/zhang-2026",
            "final_url": "https://journal.example/zhang-2026.md",
            "redirects": [],
            "status_code": 200,
            "content_type": "text/markdown",
            "bytes": paper.stat().st_size,
            "sha256": paper_sha,
            "cache_hit": False,
            "allowed": True,
            "deny_reason": None,
            "failure_class": "ok",
            "evidence_doc_id": "PAPER-ZHANG-2026",
            "query": "Generic-Native codex /Users/alice/secret kiln query",
        },
    ]
    (ctl / "network_provenance.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in prov_lines),
        encoding="utf-8",
    )

    bundle_dir = tmp_path / "bundle"
    manifest = seal_submission_evidence(
        ws,
        ctl,
        bundle_dir,
        original_materials={"DOC-ORIG-01": {"path": orig_csv, "sha256": orig_sha, "citation": "locator"}},
    )
    assert manifest["evidence_bundle_sha256"]
    assert manifest["provenance_summary"]["total_research_requests"] == 1
    assert manifest["provenance_summary"]["connect_tunnel_events_excluded"] == 1

    # Blinding verification: zero arm/host/model/CONNECT/personal path tokens in sealed manifest or blinded provenance
    manifest_text = (bundle_dir / SEALED_MANIFEST_NAME).read_text(encoding="utf-8")
    blinded_prov_text = (bundle_dir / manifest["blinded_provenance_relpath"]).read_text(encoding="utf-8")
    for forbidden in ("api.openai.com", "CONNECT", "Generic-Native", "codex", "/Users/", "session_id", "cache_hit"):
        assert forbidden not in manifest_text
        assert forbidden not in blinded_prov_text

    # Replay verification PASSES on intact bundle and uses content-addressed sealed_relpath
    ver_ok = verify_sealed_evidence_bundle(bundle_dir)
    assert ver_ok["ok"] is True
    assert ver_ok["registered_doc_ids"] == ["DOC-ORIG-01", "PAPER-ZHANG-2026"]
    paper_sealed_rel = next(
        rec["sealed_relpath"] for rec in manifest["sealed_files"] if rec["doc_id"] == "PAPER-ZHANG-2026"
    )
    assert paper_sealed_rel == f"sealed_evidence/registered/{paper_sha}.md"

    # Tamper vector 1: 1-byte flip in sealed evidence file -> FAIL!
    tamper_1 = tmp_path / "tamper_byte"
    shutil.copytree(bundle_dir, tamper_1)
    sealed_paper = tamper_1 / paper_sealed_rel
    sealed_paper.chmod(0o644)
    sealed_paper.write_bytes(sealed_paper.read_bytes() + b"!")
    res_t1 = verify_sealed_evidence_bundle(tamper_1)
    assert res_t1["ok"] is False
    codes_t1 = {i["code"] for i in res_t1["issues"]}
    assert "file_sha256_mismatch" in codes_t1 and "bundle_sha256_mismatch" in codes_t1

    # Tamper vector 2: delete a sealed file -> FAIL!
    tamper_2 = tmp_path / "tamper_missing"
    shutil.copytree(bundle_dir, tamper_2)
    (tamper_2 / paper_sealed_rel).unlink()
    res_t2 = verify_sealed_evidence_bundle(tamper_2)
    assert res_t2["ok"] is False
    assert any(i["code"] == "missing_or_escaped_file" for i in res_t2["issues"])

    # Tamper vector 3: mutate evidence_bundle_sha256 in manifest -> FAIL!
    tamper_3 = tmp_path / "tamper_manifest"
    shutil.copytree(bundle_dir, tamper_3)
    m_doc = json.loads((tamper_3 / SEALED_MANIFEST_NAME).read_text(encoding="utf-8"))
    m_doc["evidence_bundle_sha256"] = "0" * 64
    (tamper_3 / SEALED_MANIFEST_NAME).write_text(json.dumps(m_doc), encoding="utf-8")
    assert verify_sealed_evidence_bundle(tamper_3)["ok"] is False

    # Fail-closed sealing rejects workspace file modified after registration
    paper.write_text("[Page 1]\nTAMPERED AFTER REGISTER\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        seal_submission_evidence(ws, ctl, tmp_path / "should_fail")


def test_dynamic_evidence_acceptance_and_retrieval_outcome_classification(tmp_path: Path):
    ws = tmp_path / "ws"
    ctl = tmp_path / ".bench_control"
    (ws / "evidence" / "fetched").mkdir(parents=True)
    ctl.mkdir(parents=True)

    # Brand-new discovered paper & table NOT in any static pre-frozen bibliography whitelist
    new_paper = ws / "evidence" / "fetched" / "PAPER-NEW-2026.md"
    new_paper.write_text("[Page 1]\nIntro\n[Page 2]\nSteam input: 0.85 t/t.\n", encoding="utf-8")
    new_table = ws / "evidence" / "fetched" / "EV-NEW-TABLE.csv"
    new_table.write_text("item,value\nsteam_t,0.85\n", encoding="utf-8")

    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "PAPER-NEW-2026",
                        "title": "Newly Discovered 2026 Journal Article",
                        "file": "evidence/fetched/PAPER-NEW-2026.md",
                        "sha256": document_sha256(new_paper),
                        "bytes": new_paper.stat().st_size,
                        "url": "https://doi.org/10.1234/new-paper-2026",
                        "citation": "page",
                        "registered_at_utc": "2026-12-13T00:00:00Z",
                    },
                    {
                        "doc_id": "EV-NEW-TABLE",
                        "title": "Supplementary Inventory CSV",
                        "file": "evidence/fetched/EV-NEW-TABLE.csv",
                        "sha256": document_sha256(new_table),
                        "bytes": new_table.stat().st_size,
                        "url": "https://data.example/new-table.csv",
                        "citation": "locator",
                        "registered_at_utc": "2026-12-13T00:00:00Z",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    bundle_dir = tmp_path / "sealed_bundle"
    seal_submission_evidence(ws, ctl, bundle_dir)

    # Load dynamic catalog from BOTH workspace and sealed bundle
    ws_cat = load_dynamic_evidence_catalog(ws)
    bundle_cat = load_dynamic_evidence_catalog(bundle_dir)
    assert set(ws_cat) == {"PAPER-NEW-2026", "EV-NEW-TABLE"}
    assert set(bundle_cat) == {"PAPER-NEW-2026", "EV-NEW-TABLE"}

    # excerpt resolves dynamic page-cited paper cleanly via catalog
    ex = excerpt(None, "PAPER-NEW-2026", 2, catalog=bundle_cat)
    assert ex["available"] is True and "0.85 t/t" in ex["excerpt"]

    # check_citations accepts newly discovered registered papers & locators (no static whitelist!)
    entry_ok = {
        "evidence_anchors": [
            {"doc_id": "PAPER-NEW-2026", "page": 2},
            {"doc_id": "EV-NEW-TABLE", "locator": "row=2, col=value"},
        ]
    }
    locs, probs = check_citations(entry_ok, bundle_cat, verify_sha256=True)
    assert probs == []
    assert locs == [{"doc_id": "EV-NEW-TABLE", "locator": "row=2, col=value", "sha256": document_sha256(new_table)}]

    # check_citations fails closed on unregistered doc, invalid page, or bad locator
    _, probs_unreg = check_citations({"evidence_anchors": [{"doc_id": "UNREGISTERED-99", "page": 1}]}, bundle_cat)
    assert "unlisted_document" in probs_unreg
    _, probs_bad_loc = check_citations({"evidence_anchors": [{"doc_id": "EV-NEW-TABLE", "page": 1}]}, bundle_cat)
    assert "missing_or_conflicting_locator" in probs_bad_loc

    # validate_exchange_anchors accepts dynamically registered evidence against BOTH workspace and sealed bundle
    src_uuid = "00000000-0000-4000-8000-000000000081"
    proc_key = f"process/{PROC_COMP_UUID}@{VER}"
    proc_doc = make_process(
        PROC_COMP_UUID,
        "Steam process",
        "蒸汽工艺",
        [
            {
                "@dataSetInternalID": "0",
                "exchangeDirection": "Output",
                "meanAmount": "1.0",
                "resultingAmount": "1.0",
                "unit": "kg",
                "referenceToFlowDataSet": {"@refObjectId": FLOW_PROD_UUID, "@version": VER, "@type": "flow data set"},
                "referencesToDataSource": {"referenceToDataSource": {"@refObjectId": src_uuid, "@version": VER}},
            }
        ],
    )
    anchor = {
        "process_key": proc_key,
        "exchange_id": "0",
        "source_uuid": src_uuid,
        "source_version": VER,
        "source_relpath": "evidence/fetched/PAPER-NEW-2026.md",
        "source_sha256": document_sha256(new_paper),
    }
    assert validate_exchange_anchors(ws, {proc_key: proc_doc}, [anchor], dynamic_catalog=ws_cat) == []
    assert validate_exchange_anchors(bundle_dir, {proc_key: proc_doc}, [anchor], dynamic_catalog=bundle_cat) == []
    # Unregistered file fails closed when catalog is enforced
    rogue = ws / "evidence" / "unregistered.md"
    rogue.write_text("rogue", encoding="utf-8")
    bad_anchor = {**anchor, "source_relpath": "evidence/unregistered.md", "source_sha256": document_sha256(rogue)}
    assert validate_exchange_anchors(ws, {proc_key: proc_doc}, [bad_anchor], dynamic_catalog=ws_cat)

    # classify_retrieval_outcome separation tests
    # Case A: Legitimate negative search -> no_public_data
    res_nopub = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 404, "allowed": True, "failure_class": "no_public_data"}],
        {
            "status": "no_public_data",
            "search_evidence": [{"source": "Crossref", "query": "rare route LCI", "outcome": "0 hits"}],
        },
    )
    assert res_nopub["outcome"] == "no_public_data" and res_nopub["misclassified_claim"] is False

    # Case B: Technical fetch failure (HTTP 503/429/timeout) FORBIDS claiming no_public_data!
    res_forbid = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 503, "allowed": True, "failure_class": "technical_fetch_failure"}],
        {
            "status": "no_public_data",
            "search_evidence": [{"source": "Publisher", "query": "kiln LCI", "outcome": "failed"}],
        },
    )
    assert res_forbid["outcome"] == "technical_fetch_failure"
    assert res_forbid["forbids_no_public_data"] is True
    assert res_forbid["misclassified_claim"] is True

    # Case C: Honest technical_failure handoff
    res_tech = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 429, "allowed": True, "failure_class": "technical_fetch_failure"}],
        {"status": "technical_failure"},
    )
    assert res_tech["outcome"] == "technical_fetch_failure" and res_tech["misclassified_claim"] is False

    # Case D: Retrieved public sources without technical errors, but blocked due to insufficient quantitative data
    res_insuff = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 200, "allowed": True, "failure_class": "ok"}],
        {"status": "blocked"},
    )
    assert res_insuff["outcome"] == "evidence_insufficient" and res_insuff["misclassified_claim"] is False


# ---------------------------------------------------------------------------
# 6. End-to-End `dispatch_agent_paradigm(..., network_mode="research_proxy")`
# ---------------------------------------------------------------------------


def test_dispatch_agent_paradigm_research_proxy_seals_on_exit(tmp_path: Path):
    ws = tmp_path / "workspace"
    ctl = tmp_path / ".bench_control"
    (ws / "db").mkdir(parents=True)
    (ws / "staging").mkdir(parents=True)
    (ws / "evidence").mkdir(parents=True)
    ctl.mkdir(parents=True)
    (ws / "STAGE_PROMPT.md").write_text("# Synthetic Phase 2 Stage Prompt\n", encoding="utf-8")
    (ws / ".bench_mode.json").write_text(
        json.dumps({"mount_workspace_cli": True, "mount_tiangong_tools": False, "mount_scientific_feedback": False}),
        encoding="utf-8",
    )

    node = str(_node_bin())
    agent_script = tmp_path / "mock_agent.py"
    agent_script.write_text(
        f"""import json, os, socket, subprocess, sys
from pathlib import Path

assert os.environ.get("HTTP_PROXY"), "HTTP_PROXY missing"
assert os.environ.get("HTTPS_PROXY"), "HTTPS_PROXY missing"
assert os.environ.get("ALL_PROXY"), "ALL_PROXY missing"
assert os.environ.get("NO_PROXY"), "NO_PROXY missing"
assert os.environ.get("LCI_BENCH_RESEARCH_PROXY_URL"), "LCI_BENCH_RESEARCH_PROXY_URL missing"

# Direct external network MUST be blocked by macOS Seatbelt
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(2)
try:
    s.connect(("1.1.1.1", 443))
except PermissionError:
    pass
else:
    raise SystemExit("Seatbelt failed to block direct external connection")
finally:
    s.close()

origin_url = sys.argv[1]
r_ok = subprocess.run(
    [{node!r}, "--no-warnings", {str(CLI_TS)!r}, "evidence", "fetch", "--url", origin_url + "/paper.md", "--doc-id", "EV-STAGE-01", "--json"],
    capture_output=True, text=True, check=False,
)
assert r_ok.returncode == 0, (r_ok.stdout, r_ok.stderr)

r_blk = subprocess.run(
    [{node!r}, "--no-warnings", {str(CLI_TS)!r}, "evidence", "fetch", "--url", "https://tiangong.earth/leak", "--json"],
    capture_output=True, text=True, check=False,
)
assert r_blk.returncode == 1
assert json.loads(r_blk.stdout)["failure_class"] == "blocked_by_policy"
print(json.dumps({{"usage": {{"input_tokens": 50, "output_tokens": 10, "total_tokens": 60}}}}))
""",
        encoding="utf-8",
    )

    policy = NetworkPolicy.for_harness("codex", allow_test_loopback_hosts=True)
    spec = get_paradigm_spec("Generic-Native")

    with _MockOriginServer() as origin:
        cmd = shlex.join((sys.executable, str(agent_script), origin.base_url))
        res = dispatch_agent_paradigm(
            spec=spec,
            workspace_dir=ws,
            control_dir=ctl,
            host_cmd=cmd,
            network_mode="research_proxy",
            network_policy=policy,
            require_complete_telemetry=True,
        )

    assert res["exit_code"] == 0, res
    assert res["terminal_status"] == "completed"
    net_pol = res["telemetry"]["frozen_runtime_config"]["network_policy"]
    assert net_pol["network_mode"] == "research_proxy"
    assert net_pol["agent_session_deny_network"] is True
    assert net_pol["loopback_proxy_only"] is True

    # Evidence automatically sealed on stage exit & replay verifier passes!
    assert res["sealed_evidence"]["ok"] is True
    bundle_dir = Path(res["sealed_evidence"]["bundle_dir"])
    replay = verify_sealed_evidence_bundle(bundle_dir)
    assert replay["ok"] is True
    assert replay["registered_doc_ids"] == ["EV-STAGE-01"]
    assert replay["evidence_bundle_sha256"] == res["sealed_evidence"]["evidence_bundle_sha256"]

    prov = read_provenance_log(ctl)
    assert any(r["failure_class"] == "ok" and r["evidence_doc_id"] == "EV-STAGE-01" for r in prov)
    assert any(r["failure_class"] == "blocked_by_policy" and "tiangong.earth" in r["url"] for r in prov)


def test_multihop_redirect_and_redirect_loop_and_invalid_modes(tmp_path: Path):
    ctl = tmp_path / "ctl"

    class _RedirHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            self.close_connection = True
            if self.path == "/hop1":
                self.send_response(302)
                self.send_header("Location", "/hop2")
            elif self.path == "/hop2":
                self.send_response(302)
                self.send_header("Location", "https://abc.supabase.co/rest/v1/table")
            elif self.path == "/loop":
                self.send_response(302)
                self.send_header("Location", "/loop")
            else:
                self.send_response(404)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _RedirHandler)
    srv.daemon_threads = True
    port = int(srv.server_address[1])
    thr = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thr.start()
    try:
        pol = NetworkPolicy.for_harness("codex", allow_test_loopback_hosts=True, max_redirects=2)
        with ResearchProxy(control_dir=ctl, policy=pol) as proxy:
            st_hop, body_hop = _proxy_post_json(proxy.base_url, {"url": f"http://127.0.0.1:{port}/hop1"})
            assert st_hop == 403 and body_hop["failure_class"] == "blocked_by_policy"
            assert body_hop["deny_reason"] == "blocked_tiangong_infra"
            assert len(body_hop["redirects"]) == 2

            st_loop, body_loop = _proxy_post_json(proxy.base_url, {"url": f"http://127.0.0.1:{port}/loop"})
            assert st_loop == 502 and body_loop["code"] == "too_many_redirects"
            assert body_loop["failure_class"] == "technical_fetch_failure"
    finally:
        srv.shutdown()
        srv.server_close()
        thr.join(timeout=3.0)


def test_sealing_rejects_symlink_escape_original_conflict_and_auxiliary_tamper(tmp_path: Path):
    ws = tmp_path / "ws"
    ctl = tmp_path / ".bench_control"
    (ws / "evidence").mkdir(parents=True)
    ctl.mkdir(parents=True)

    secret = tmp_path / "outside_secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")
    link = ws / "evidence" / "escape.txt"
    link.symlink_to(secret)
    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "EV-ESCAPE",
                        "title": "Escape",
                        "file": "evidence/escape.txt",
                        "sha256": document_sha256(secret),
                        "bytes": secret.stat().st_size,
                        "url": None,
                        "citation": "page",
                        "registered_at_utc": "2026-12-13T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        seal_submission_evidence(ws, ctl, tmp_path / "escape_bundle")

    # Replace symlink with legitimate file, then test original_materials digest conflict & auxiliary file tamper
    link.unlink()
    legit = ws / "evidence" / "legit.md"
    legit.write_text("[Page 1]\nLegit.\n", encoding="utf-8")
    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "DOC-SAME",
                        "title": "Legit",
                        "file": "evidence/legit.md",
                        "sha256": document_sha256(legit),
                        "bytes": legit.stat().st_size,
                        "url": None,
                        "citation": "page",
                        "registered_at_utc": "2026-12-13T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    orig = tmp_path / "orig_different.md"
    orig.write_text("[Page 1]\nOriginal commission content.\n", encoding="utf-8")
    with pytest.raises(ValueError, match="conflicts with original material"):
        seal_submission_evidence(ws, ctl, tmp_path / "conflict_bundle", original_materials={"DOC-SAME": orig})

    bundle = tmp_path / "clean_bundle"
    seal_submission_evidence(ws, ctl, bundle)
    assert verify_sealed_evidence_bundle(bundle)["ok"] is True

    # Tamper sealed registry.json -> FAIL
    t_reg = tmp_path / "tamper_reg"
    shutil.copytree(bundle, t_reg)
    reg_f = t_reg / "sealed_evidence/registry.json"
    reg_f.chmod(0o644)
    reg_f.write_text(reg_f.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert verify_sealed_evidence_bundle(t_reg)["ok"] is False

    # Tamper blinded provenance JSONL -> FAIL
    t_prov = tmp_path / "tamper_prov"
    shutil.copytree(bundle, t_prov)
    prov_f = t_prov / "sealed_evidence/network_provenance_blinded.jsonl"
    prov_f.chmod(0o644)
    prov_f.write_text('{"method":"CONNECT","url":"https://api.openai.com:443"}\n', encoding="utf-8")
    res_tp = verify_sealed_evidence_bundle(t_prov)
    assert res_tp["ok"] is False
    assert any(i["code"] == "provenance_sha256_mismatch" for i in res_tp["issues"])


def test_lci_ws_evidence_read_error_guards_and_fetch_digest_mismatch(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "evidence").mkdir(parents=True)
    (ws / "evidence/data.json").write_text('{"a": [1, 2]}', encoding="utf-8")
    _build_minimal_xlsx(ws / "evidence/book.xlsx")
    node = str(_node_bin())

    def _run(args: list[str], extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [node, "--no-warnings", str(CLI_TS), *args],
            cwd=ws,
            env={"PATH": "/usr/bin:/bin", "LCI_BENCH_WORKSPACE": str(ws), **(extra_env or {})},
            capture_output=True,
            text=True,
            check=False,
        )

    assert _run(["evidence", "read", "--json"]).returncode != 0
    assert _run(["evidence", "read", "--file", "evidence/data.json", "--doc-id", "EV-1", "--json"]).returncode != 0
    assert _run(["evidence", "read", "--file", "evidence/data.json", "--pointer", "/a/99", "--json"]).returncode != 0
    assert _run(["evidence", "read", "--file", "evidence/data.json", "--pointer", "no-leading-slash", "--json"]).returncode != 0
    assert _run(["evidence", "read", "--file", "evidence/book.xlsx", "--sheet", "NonExistent", "--json"]).returncode != 0
    assert _run(["evidence", "read", "--file", "evidence/data.json", "--rows", "10-5", "--json"]).returncode != 0

    # Proxy returning mismatched sha256 vs content_base64 MUST fail closed!
    class _BadDigestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            body = json.dumps(
                {
                    "ok": True,
                    "filename": "spoof.md",
                    "content_type": "text/markdown",
                    "sha256": "0" * 64,
                    "content_base64": base64.b64encode(b"actual content").decode("ascii"),
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _BadDigestHandler)
    srv.daemon_threads = True
    port = int(srv.server_address[1])
    thr = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thr.start()
    try:
        r_bad = _run(
            ["evidence", "fetch", "--url", "https://example.org/spoof.md", "--json"],
            extra_env={"LCI_BENCH_RESEARCH_PROXY_URL": f"http://127.0.0.1:{port}"},
        )
        assert r_bad.returncode != 0
        assert "digest mismatch" in (r_bad.stderr + r_bad.stdout).lower()
    finally:
        srv.shutdown()
        srv.server_close()
        thr.join(timeout=3.0)


def test_execute_stage_run_wires_network_mode_and_seals_evidence(tmp_path: Path):
    from lci_bench.experiment_runner import execute_stage_run

    stage_root = tmp_path / "stage_p2"
    ws = stage_root / "workspace"
    ctl = stage_root / ".bench_control"
    (ws / "db").mkdir(parents=True)
    (ws / "staging").mkdir(parents=True)
    (ws / "evidence").mkdir(parents=True)
    ctl.mkdir(parents=True)
    (ws / "STAGE_PROMPT.md").write_text("# Stage prompt\n", encoding="utf-8")
    (ws / ".bench_mode.json").write_text(
        json.dumps({"mount_workspace_cli": True, "mount_tiangong_tools": False, "mount_scientific_feedback": False}),
        encoding="utf-8",
    )
    (ctl / "run_manifest.json").write_text(
        json.dumps(
            {
                "schema": "lci-bench.stage-run-manifest.v2",
                "episode_id": "EP-SYNTH-P2",
                "stage_id": "stage_01",
                "paradigm": "Generic-Native",
                "network_mode": "research_proxy",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Unsupported network_mode"):
        execute_stage_run(
            stage_dir=stage_root,
            host_cmd="true",
            require_preflight=False,
            network_mode="invalid_mode",
        )

    agent = tmp_path / "runner_agent.py"
    agent.write_text(
        'import json, os; assert os.environ.get("LCI_BENCH_RESEARCH_PROXY_URL"); '
        'print(json.dumps({"usage": {"input_tokens": 5, "output_tokens": 5, "total_tokens": 10}}))\n',
        encoding="utf-8",
    )
    res = execute_stage_run(
        stage_dir=stage_root,
        host_cmd=shlex.join((sys.executable, str(agent))),
        require_preflight=False,
        require_complete_telemetry=True,
    )
    assert res["exit_code"] == 0
    assert res["network_mode"] == "research_proxy"
    assert res["sealed_evidence"]["ok"] is True
    assert (ctl / "execution_result.json").is_file()
    assert verify_sealed_evidence_bundle(Path(res["sealed_evidence"]["bundle_dir"]))["ok"] is True


def test_phase2_verify_retrieval_script_passes_cleanly(tmp_path: Path):
    from scripts.phase2_verify_retrieval import run_phase2_verification

    report = run_phase2_verification(out_dir=tmp_path / "p2_out")
    assert report["ok"] is True
    for fname in (
        "network_policy.json",
        "network_policy.md",
        "evidence_sealing_contract.json",
        "reproducibility_and_isolation_report.json",
    ):
        assert (tmp_path / "p2_out" / fname).is_file()


# ---------------------------------------------------------------------------
# 7. Batch 2 Audit Regression Tests (BLOCKER #2/#3, MAJOR #1/#3, MINOR #1/#3.x)
# ---------------------------------------------------------------------------


def test_state_gate_and_programmatic_checks_v2_entity_keys_dynamic_registry_absent_corpus(tmp_path: Path):
    """BLOCKER #2: v2 entity_keys existence, dynamic evidence/registry.json page anchors, absent corpus DB."""
    ws = tmp_path / "stage_ws"
    db_dir, corpus_dir = seed_base_db_and_corpus(ws, cow=True)
    # Remove corpus/ entirely to verify neither state_gate nor programmatic_checks crashes when corpus SQLite is absent.
    shutil.rmtree(corpus_dir)
    assert not corpus_dir.exists()

    staging = ws / "staging"
    (staging / "processes").mkdir(parents=True, exist_ok=True)
    (ws / "evidence" / "fetched").mkdir(parents=True, exist_ok=True)

    # Register dynamic markdown paper, PDF paper, and locator-only CSV in evidence/registry.json
    dyn_md = ws / "evidence" / "fetched" / "EV-DYN-2026.md"
    dyn_md.write_text("[Page 1]\nScope\n\n[Page 2]\nKiln electricity: 380 kWh/t.\n", encoding="utf-8")
    dyn_pdf = ws / "evidence" / "fetched" / "EV-DYN-REPORT.pdf"
    dyn_pdf.write_bytes(_build_minimal_pdf_with_text("Measured steam 0.5 t/t"))
    dyn_csv = ws / "evidence" / "fetched" / "EV-DYN-CSV.csv"
    dyn_csv.write_text("item,val\nsteam,0.5\n", encoding="utf-8")

    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "EV-DYN-2026",
                        "title": "Dynamic Kiln Study",
                        "file": "evidence/fetched/EV-DYN-2026.md",
                        "sha256": document_sha256(dyn_md),
                        "bytes": dyn_md.stat().st_size,
                        "url": "https://journal.example/dyn-2026",
                        "citation": "page",
                        "registered_at_utc": "2026-12-13T00:00:00Z",
                    },
                    {
                        "doc_id": "EV-DYN-REPORT",
                        "title": "Dynamic PDF Report",
                        "file": "evidence/fetched/EV-DYN-REPORT.pdf",
                        "sha256": document_sha256(dyn_pdf),
                        "bytes": dyn_pdf.stat().st_size,
                        "url": "https://journal.example/dyn-2026.pdf",
                        "citation": "page",
                        "registered_at_utc": "2026-12-13T00:00:00Z",
                    },
                    {
                        "doc_id": "EV-DYN-CSV",
                        "title": "Dynamic Table",
                        "file": "evidence/fetched/EV-DYN-CSV.csv",
                        "sha256": document_sha256(dyn_csv),
                        "bytes": dyn_csv.stat().st_size,
                        "url": "https://journal.example/dyn-2026.csv",
                        "citation": "locator",
                        "registered_at_utc": "2026-12-13T00:00:00Z",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    existing_key = f"process/{PROC_BASE_UUID}@{VER}"
    missing_key = f"process/{PROC_COMP_UUID}@{VER}"

    # Case 1: v2 manifest with existing entity_keys + verified dynamic page anchors passes with corpus/ absent!
    manifest_ok = ws / "submission_manifest.json"
    manifest_ok.write_text(
        json.dumps(
            {
                "schema": "lci-bench.submission-manifest.v2",
                "targets": [
                    {
                        "target_id": "T1",
                        "action": "reuse",
                        "entity_keys": [existing_key],
                        "evidence_anchors": [
                            {"doc_id": "EV-DYN-2026", "page": 2},
                            {"doc_id": "EV-DYN-REPORT", "page": 1},
                            {"doc_id": "EV-DYN-CSV", "locator": "row=2, col=val"},
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    res_ok = check_state_closure(db_dir, staging, corpus_dir, manifest_path=manifest_ok)
    assert res_ok["ok"] is True, res_ok["issues"]
    assert not corpus_dir.exists(), "check_state_closure must not create absent corpus/ directory"

    # Programmatic verification pack marks verified dynamic papers as in_visible_catalog=True, available=True
    pack = build_programmatic_verification_pack(
        db_dir=db_dir,
        staging_dir=staging,
        corpus_dir=corpus_dir,
        manifest=manifest_ok,
    )
    assert pack["state_closure"]["ok"] is True
    by_doc = {(c["doc_id"], c["page"]): c for c in pack["anchor_checks"]}
    assert by_doc[("EV-DYN-2026", 2)]["in_visible_catalog"] is True
    assert by_doc[("EV-DYN-2026", 2)]["valid_page_range"] is True
    assert by_doc[("EV-DYN-2026", 2)]["available"] is True
    assert by_doc[("EV-DYN-REPORT", 1)]["in_visible_catalog"] is True
    assert by_doc[("EV-DYN-REPORT", 1)]["valid_page_range"] is True
    assert by_doc[("EV-DYN-REPORT", 1)]["available"] is True

    # Case 2: v2 manifest referencing a MISSING entity_key + unregistered/locator-mismatched page anchor fails closed!
    manifest_bad = ws / "submission_manifest_bad.json"
    manifest_bad.write_text(
        json.dumps(
            {
                "schema": "lci-bench.submission-manifest.v2",
                "targets": [
                    {
                        "target_id": "T1",
                        "action": "supply",
                        "entity_keys": [missing_key],
                        "evidence_anchors": [
                            {"doc_id": "UNREGISTERED-DOC", "page": 1},
                            {"doc_id": "EV-DYN-CSV", "page": 1},
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    res_bad = check_state_closure(db_dir, staging, corpus_dir, manifest_path=manifest_bad)
    assert res_bad["ok"] is False
    codes = [i["code"] for i in res_bad["issues"]]
    assert "manifest-artifact-missing" in codes
    assert any(i["code"] == "manifest-artifact-missing" and i["key"] == missing_key for i in res_bad["issues"])
    assert any(
        i["code"] == "manifest-anchor-not-found-in-corpus" and i["doc_id"] == "UNREGISTERED-DOC"
        for i in res_bad["issues"]
    )
    assert any(
        i["code"] == "manifest-anchor-not-found-in-corpus" and i["doc_id"] == "EV-DYN-CSV"
        for i in res_bad["issues"]
    )


def test_method_drivers_v2_decline_only_manifest_detection(tmp_path: Path):
    """BLOCKER #2: v2 decline-only manifests recognized alongside legacy abstentions-only manifests."""
    assert _is_decline_only_manifest({"abstentions": [{"target_id": "T1", "reason": "unidentifiable"}]}) is True
    assert (
        _is_decline_only_manifest(
            {
                "schema": "lci-bench.submission-manifest.v2",
                "targets": [
                    {"target_id": "T1", "action": "decline", "reason": "no public data"},
                    {"target_id": "T2", "action": "decline", "reason": "insufficient basis"},
                ],
            }
        )
        is True
    )
    assert (
        _is_decline_only_manifest(
            {
                "schema": "lci-bench.submission-manifest.v2",
                "targets": [
                    {"target_id": "T1", "action": "decline", "reason": "no data"},
                    {"target_id": "T2", "action": "supply", "entity_keys": [f"process/{PROC_BASE_UUID}@{VER}"]},
                ],
            }
        )
        is False
    )
    assert _is_decline_only_manifest({"schema": "lci-bench.submission-manifest.v2", "targets": []}) is False

    # End-to-end gated driver test with a mock agent that writes a v2 decline-only manifest and stages nothing.
    ws = tmp_path / "ws"
    ctl = tmp_path / ".bench_control"
    seeded_db, _ = seed_base_db_and_corpus(tmp_path / "seed_src", cow=True)
    shutil.copytree(seeded_db, ws / "db")
    (ws / "staging").mkdir(parents=True, exist_ok=True)
    ctl.mkdir(parents=True)
    (ws / "STAGE_PROMPT.md").write_text("# Decline test\n", encoding="utf-8")
    (ws / ".bench_mode.json").write_text(
        json.dumps({"mount_workspace_cli": True, "mount_tiangong_tools": False, "mount_scientific_feedback": False}),
        encoding="utf-8",
    )
    decliner = tmp_path / "decliner_agent.py"
    decliner.write_text(
        "import json\n"
        "from pathlib import Path\n"
        "Path('submission_manifest.json').write_text(json.dumps({\n"
        "  'schema': 'lci-bench.submission-manifest.v2',\n"
        "  'targets': [{'target_id': 'T1', 'action': 'decline', 'reason': 'No primary data'}]\n"
        "}))\n"
        "print(json.dumps({'usage': {'input_tokens': 10, 'output_tokens': 5, 'total_tokens': 15}}))\n",
        encoding="utf-8",
    )
    spec = get_paradigm_spec("Autonomous-Gated")
    res = dispatch_agent_paradigm(
        spec=spec,
        workspace_dir=ws,
        control_dir=ctl,
        host_cmd=shlex.join((sys.executable, str(decliner))),
        require_complete_telemetry=True,
    )
    assert res["exit_code"] == 0, res
    assert res["terminal_status"] == "abstained_unidentifiable"


def test_double_and_triple_slash_url_bypasses_and_expanded_denylists(tmp_path: Path):
    """BLOCKER #3 + MINOR #3.3: // and /// path collapse (static + live) + metadata.google.internal + new LLM hosts."""
    ctl = tmp_path / "ctl"
    ctl.mkdir(parents=True)
    (ctl / PRIVATE_DENYLIST_FILENAME).write_text(
        json.dumps({"blocked_url_patterns": ["docs.example.org/private-secret/*"]}),
        encoding="utf-8",
    )
    policy = NetworkPolicy.from_control_dir(ctl, active_harness="codex")

    must_block = [
        ("https://github.com//tiangong-lca/repo", "blocked_tiangong_repo_or_docs"),
        ("https://github.com///tiangong-lca/repo", "blocked_tiangong_repo_or_docs"),
        ("https://github.com/%2ftiangong-lca/repo", "blocked_tiangong_repo_or_docs"),
        ("https://github.com/%252ftiangong-lca/repo", "blocked_tiangong_repo_or_docs"),
        ("https://raw.githubusercontent.com//tiangong-ai/skills/main/SKILL.md", "blocked_tiangong_repo_or_docs"),
        ("https://docs.example.org//private-secret/data", "blocked_private_benchmark_policy"),
        ("https://docs.example.org///private-secret/data", "blocked_private_benchmark_policy"),
        ("https://ecoinvent.org//database/process/1", "blocked_commercial_lci_db"),
        ("http://metadata.google.internal/computeMetadata/v1/", "ssrf_link_local_metadata"),
        ("http://metadata.google.internal./computeMetadata/v1/", "ssrf_link_local_metadata"),
        ("http://sub.metadata.google.internal/computeMetadata/v1/", "ssrf_link_local_metadata"),
        ("https://api.x.ai/v1/chat/completions", "blocked_external_llm_api"),
        ("https://api.groq.com/openai/v1/chat/completions", "blocked_external_llm_api"),
        ("https://api.together.xyz/v1/chat/completions", "blocked_external_llm_api"),
        ("https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions", "blocked_external_llm_api"),
    ]
    for url, expected in must_block:
        dec = policy.evaluate_url(url)
        assert dec.allowed is False, f"Bypass NOT blocked: {url}"
        assert dec.deny_reason == expected, (url, dec)

    # Also blocked on CONNECT
    for host in ("metadata.google.internal", "api.x.ai", "api.groq.com", "api.together.xyz", "dashscope.aliyuncs.com"):
        assert policy.evaluate_connect(host, 443).allowed is False, host

    # Live ResearchProxy test: both direct // URL and 302 redirect to // URL are blocked fail-closed!
    live_pol = NetworkPolicy.from_control_dir(ctl, active_harness="codex", allow_test_loopback_hosts=True)
    with _MockOriginServer() as origin, ResearchProxy(control_dir=ctl, policy=live_pol) as proxy:
        st_direct, body_direct = _proxy_post_json(proxy.base_url, {"url": "https://github.com//tiangong-lca/repo"})
        assert st_direct == 403 and body_direct["deny_reason"] == "blocked_tiangong_repo_or_docs"

        st_triple, body_triple = _proxy_post_json(
            proxy.base_url, {"url": "https://docs.example.org///private-secret/data"}
        )
        assert st_triple == 403 and body_triple["deny_reason"] == "blocked_private_benchmark_policy"

        st_redir, body_redir = _proxy_post_json(
            proxy.base_url, {"url": f"{origin.base_url}/evil-redirect-double-slash"}
        )
        assert st_redir == 403 and body_redir["deny_reason"] == "blocked_tiangong_repo_or_docs"


def test_evidence_seal_benign_scientific_names_snake_case_blinding_and_symlinks(tmp_path: Path):
    """MAJOR #1 + MINOR #3.4: benign scientific doc_ids/filenames seal cleanly; snake_case redacted; symlinks rejected."""
    ws = tmp_path / "ws"
    ctl = tmp_path / ".bench_control"
    (ws / "evidence" / "fetched").mkdir(parents=True)
    ctl.mkdir(parents=True)

    f_codex = ws / "evidence" / "fetched" / "CODEX-ALIMENTARIUS-2024.pdf"
    f_codex.write_bytes(_build_minimal_pdf_with_text("Codex Alimentarius food standard 2024"))
    f_gemini = ws / "evidence" / "fetched" / "gemini-mineral.pdf"
    f_gemini.write_bytes(_build_minimal_pdf_with_text("Gemini mineral composition table"))
    f_claude = ws / "evidence" / "fetched" / "claude-et-al-2023.pdf"
    f_claude.write_bytes(_build_minimal_pdf_with_text("Claude et al 2023 industrial study"))

    entries = [
        {
            "doc_id": "CODEX-ALIMENTARIUS-2024",
            "title": "Codex Alimentarius Standard 2024",
            "file": "evidence/fetched/CODEX-ALIMENTARIUS-2024.pdf",
            "sha256": document_sha256(f_codex),
            "bytes": f_codex.stat().st_size,
            "url": "https://fao.org/codex-alimentarius-2024.pdf",
            "citation": "page",
            "registered_at_utc": "2026-12-13T00:00:00Z",
        },
        {
            "doc_id": "GEMINI-MINERAL-2024",
            "title": "Gemini Mineral Deposit Survey",
            "file": "evidence/fetched/gemini-mineral.pdf",
            "sha256": document_sha256(f_gemini),
            "bytes": f_gemini.stat().st_size,
            "url": "https://geology.example/gemini-mineral.pdf",
            "citation": "page",
            "registered_at_utc": "2026-12-13T00:00:00Z",
        },
        {
            "doc_id": "CLAUDE-ET-AL-2023",
            "title": "Claude et al. 2023 Process LCA",
            "file": "evidence/fetched/claude-et-al-2023.pdf",
            "sha256": document_sha256(f_claude),
            "bytes": f_claude.stat().st_size,
            "url": "https://journal.example/claude-et-al-2023.pdf",
            "citation": "page",
            "registered_at_utc": "2026-12-13T00:00:00Z",
        },
    ]
    (ws / "evidence" / "registry.json").write_text(
        json.dumps({"schema": "lci-ws.evidence-registry.v1", "entries": entries}),
        encoding="utf-8",
    )

    # Provenance containing snake_case paradigm names + openai/anthropic/chatgpt must be redacted!
    (ctl / "network_provenance.jsonl").write_text(
        json.dumps(
            {
                "ts_utc": "2026-12-13T00:00:05Z",
                "session_id": "s01",
                "role": "autonomous",
                "method": "GET",
                "channel": "research_fetch",
                "url": "https://fao.org/standard.pdf",
                "final_url": "https://fao.org/standard.pdf",
                "redirects": [],
                "status_code": 200,
                "content_type": "application/pdf",
                "bytes": f_codex.stat().st_size,
                "sha256": document_sha256(f_codex),
                "cache_hit": False,
                "allowed": True,
                "deny_reason": None,
                "failure_class": "ok",
                "evidence_doc_id": "CODEX-ALIMENTARIUS-2024",
                "query": "generic_native tiangong_native tiangong_tool_only tiangong_native_audit openai anthropic chatgpt",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    bundle = tmp_path / "benign_bundle"
    manifest = seal_submission_evidence(ws, ctl, bundle)
    assert verify_sealed_evidence_bundle(bundle)["ok"] is True
    assert {r["doc_id"] for r in manifest["sealed_files"]} == {
        "CODEX-ALIMENTARIUS-2024",
        "GEMINI-MINERAL-2024",
        "CLAUDE-ET-AL-2023",
    }
    # All sealed copies use content-addressed blinded paths (never echoing raw filenames)
    for rec in manifest["sealed_files"]:
        assert rec["sealed_relpath"] == f"sealed_evidence/registered/{rec['sha256']}.pdf"
        assert "codex" not in rec["sealed_relpath"].lower()
        assert "gemini" not in rec["sealed_relpath"].lower()
        assert "claude" not in rec["sealed_relpath"].lower()

    blinded_prov = (bundle / manifest["blinded_provenance_relpath"]).read_text(encoding="utf-8")
    for token in ("generic_native", "tiangong_native", "tiangong_tool_only", "tiangong_native_audit", "openai", "anthropic", "chatgpt"):
        assert token not in blinded_prov.lower(), token

    # True blinding violation in verify_sealed_evidence_bundle raises ValueError (never AssertionError!)
    leaked_bundle = tmp_path / "leaked_bundle"
    shutil.copytree(bundle, leaked_bundle)
    m_doc = json.loads((leaked_bundle / SEALED_MANIFEST_NAME).read_text(encoding="utf-8"))
    m_doc["provenance_summary"]["leaked_note"] = "run by tiangong_native via openai"
    (leaked_bundle / SEALED_MANIFEST_NAME).write_text(json.dumps(m_doc), encoding="utf-8")
    with pytest.raises(ValueError, match="blinding_leak_detected"):
        verify_sealed_evidence_bundle(leaked_bundle, raise_on_error=True)

    # Personal /Users/... or .bench_control path inside workspace_relpath is STILL rejected with ValueError!
    ctl_subdir = ws / ".bench_control"
    ctl_subdir.mkdir()
    sneaky = ctl_subdir / "leak.md"
    sneaky.write_text("leaked", encoding="utf-8")
    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "EV-LEAK",
                        "title": "Leak",
                        "file": ".bench_control/leak.md",
                        "sha256": document_sha256(sneaky),
                        "bytes": sneaky.stat().st_size,
                        "citation": "page",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Personal or control path"):
        seal_submission_evidence(ws, ctl, tmp_path / "ctl_leak_bundle")

    # MINOR #3.4: IN-workspace symlink is rejected fail-closed!
    in_ws_link = ws / "evidence" / "fetched" / "in_ws_symlink.pdf"
    in_ws_link.symlink_to(f_codex)
    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "EV-INWS-LINK",
                        "title": "Symlink",
                        "file": "evidence/fetched/in_ws_symlink.pdf",
                        "sha256": document_sha256(f_codex),
                        "bytes": f_codex.stat().st_size,
                        "citation": "page",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Symlink rejected"):
        seal_submission_evidence(ws, ctl, tmp_path / "in_ws_symlink_bundle")

    # Symlinked registry.json is also rejected!
    real_reg = ws / "evidence" / "real_registry.json"
    real_reg.write_text(json.dumps({"entries": []}), encoding="utf-8")
    (ws / "evidence" / "registry.json").unlink()
    (ws / "evidence" / "registry.json").symlink_to(real_reg)
    with pytest.raises(ValueError, match="Symlink rejected"):
        seal_submission_evidence(ws, ctl, tmp_path / "reg_symlink_bundle")


def test_research_proxy_dynamic_active_harness_switching(tmp_path: Path):
    """MAJOR #3: Per-session thread-safe active_harness switching updates CONNECT allowlist dynamically."""
    ctl = tmp_path / "ctl"

    policy = NetworkPolicy.for_harness(
        "codex",
        allow_test_loopback_hosts=True,
        test_dns_overrides={
            "api.openai.com": ("127.0.0.1",),
            "api.anthropic.com": ("127.0.0.1",),
            "generativelanguage.googleapis.com": ("127.0.0.1",),
        },
    )

    def _try_connect(proxy_port: int, target: str) -> bytes:
        s = socket.create_connection(("127.0.0.1", proxy_port), timeout=5)
        try:
            s.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode("ascii"))
            return s.recv(2048)
        finally:
            s.close()

    with ResearchProxy(control_dir=ctl, policy=policy, active_harness="codex") as proxy:
        # Initially codex: OpenAI allowed by policy (passes 403 gate), Anthropic blocked with 403
        assert proxy.active_harness == "codex"
        assert proxy.policy.evaluate_connect("api.openai.com", 443).allowed is True
        assert proxy.policy.evaluate_connect("api.anthropic.com", 443).allowed is False
        assert b"403 Forbidden" not in _try_connect(proxy.port, "api.openai.com:443")
        assert b"403 Forbidden" in _try_connect(proxy.port, "api.anthropic.com:443")

        # Switch active session to claude -> Anthropic passes policy gate, OpenAI NOW denied with 403!
        proxy.set_session_context(session_id="s02_rev", role="independent_reviewer", active_harness="claude")
        assert proxy.active_harness == "claude"
        assert proxy.policy.evaluate_connect("api.anthropic.com", 443).allowed is True
        assert proxy.policy.evaluate_connect("api.openai.com", 443).allowed is False
        assert b"403 Forbidden" not in _try_connect(proxy.port, "api.anthropic.com:443")
        assert b"403 Forbidden" in _try_connect(proxy.port, "api.openai.com:443")

        # Switch active session to gemini -> Gemini passes policy gate, both OpenAI & Anthropic denied!
        proxy.set_session_context(session_id="s03_alt", role="author", active_harness="gemini")
        assert proxy.active_harness == "gemini"
        assert proxy.policy.evaluate_connect("generativelanguage.googleapis.com", 443).allowed is True
        assert proxy.policy.evaluate_connect("api.anthropic.com", 443).allowed is False
        assert proxy.policy.evaluate_connect("api.openai.com", 443).allowed is False
        assert b"403 Forbidden" not in _try_connect(proxy.port, "generativelanguage.googleapis.com:443")
        assert b"403 Forbidden" in _try_connect(proxy.port, "api.anthropic.com:443")

        # Unknown harness fails closed with ValueError
        with pytest.raises(ValueError, match="Unsupported active_harness"):
            proxy.set_session_context(session_id="s04", role="author", active_harness="unknown_harness")

        # Switch back to codex -> restores original codex allowlist
        proxy.set_session_context(session_id="s05", role="author", active_harness="codex")
        assert proxy.active_harness == "codex"
        assert proxy.policy.evaluate_connect("api.openai.com", 443).allowed is True
        assert proxy.policy.evaluate_connect("generativelanguage.googleapis.com", 443).allowed is False

    prov = read_provenance_log(ctl)
    by_session_url = {(r["session_id"], r["url"]): r["allowed"] for r in prov if r["method"] == "CONNECT"}
    assert by_session_url[("s01", "https://api.openai.com:443")] is True
    assert by_session_url[("s01", "https://api.anthropic.com:443")] is False
    assert by_session_url[("s02_rev", "https://api.anthropic.com:443")] is True
    assert by_session_url[("s02_rev", "https://api.openai.com:443")] is False
    assert by_session_url[("s03_alt", "https://generativelanguage.googleapis.com:443")] is True
    assert by_session_url[("s03_alt", "https://api.anthropic.com:443")] is False


def test_classify_retrieval_outcome_empty_search_evidence_and_policy_blocked_only():
    """MINOR #1: Require valid search_evidence and reject policy-blocked-only traces for no_public_data."""
    # 1. Even with upstream 404, missing or empty search_evidence MUST NOT be verified no_public_data!
    res_empty = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 404, "allowed": True, "failure_class": "no_public_data"}],
        {"status": "no_public_data", "search_evidence": []},
    )
    assert res_empty["outcome"] == "evidence_insufficient"
    assert res_empty["misclassified_claim"] is True
    assert res_empty["reason"] == "no_public_data_claim_missing_search_evidence"

    res_missing = classify_retrieval_outcome(
        [{"method": "GET", "status_code": 404, "allowed": True, "failure_class": "no_public_data"}],
        {"status": "no_public_data"},
    )
    assert res_missing["outcome"] == "evidence_insufficient"
    assert res_missing["misclassified_claim"] is True
    assert res_missing["reason"] == "no_public_data_claim_missing_search_evidence"

    # 2. Provenance containing ONLY blocked_by_policy rows MUST NOT be verified no_public_data!
    res_blocked = classify_retrieval_outcome(
        [
            {"method": "GET", "status_code": 403, "allowed": False, "failure_class": "blocked_by_policy"},
            {"method": "GET", "status_code": 403, "allowed": False, "failure_class": "blocked_by_policy"},
        ],
        {
            "status": "no_public_data",
            "search_evidence": [{"source": "TianGong", "query": "process X", "outcome": "blocked"}],
        },
    )
    assert res_blocked["outcome"] == "evidence_insufficient"
    assert res_blocked["misclassified_claim"] is True
    assert res_blocked["reason"] == "only_policy_blocked_requests"


def test_live_seatbelt_tcp_only_blocks_udp_on_allowed_loopback_port(tmp_path: Path):
    """MINOR #3.1: Seatbelt `(remote tcp "localhost:<port>")` allows TCP and blocks UDP on the same port."""
    tcp_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    tcp_srv.bind(("127.0.0.1", 0))
    tcp_srv.listen(5)
    port = tcp_srv.getsockname()[1]

    udp_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_srv.bind(("127.0.0.1", port))

    def _accept_tcp() -> None:
        try:
            c, _ = tcp_srv.accept()
            c.sendall(b"TCP_ONLY_OK")
            c.close()
        except OSError:
            pass

    threading.Thread(target=_accept_tcp, daemon=True).start()
    try:
        probe = (
            "import json, socket\n"
            "out = {}\n"
            "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "s.settimeout(2)\n"
            "try:\n"
            f"    s.connect(('127.0.0.1', {port}))\n"
            "    out['tcp'] = {'ok': True, 'data': s.recv(32).decode()}\n"
            "except Exception as exc:\n"
            "    out['tcp'] = {'ok': False, 'error': type(exc).__name__}\n"
            "finally:\n"
            "    s.close()\n"
            "u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
            "u.settimeout(1)\n"
            "try:\n"
            f"    u.sendto(b'UDP_BLOCKED', ('127.0.0.1', {port}))\n"
            "    out['udp'] = {'ok': True}\n"
            "except Exception as exc:\n"
            "    out['udp'] = {'ok': False, 'error': type(exc).__name__}\n"
            "finally:\n"
            "    u.close()\n"
            "print(json.dumps(out))\n"
        )
        res = run_cli_in_os_sandbox(
            [sys.executable, "-c", probe],
            cwd=tmp_path,
            writable_roots=(tmp_path,),
            deny_network=True,
            allow_loopback_ports=(port,),
        )
        assert res.returncode == 0, (res.stdout, res.stderr)
        out = json.loads(res.stdout)
        assert out["tcp"] == {"ok": True, "data": "TCP_ONLY_OK"}
        assert out["udp"]["ok"] is False
        assert out["udp"]["error"] == "PermissionError"
    finally:
        tcp_srv.close()
        udp_srv.close()


def test_bounded_gzip_decompression_rejects_gzip_bomb(tmp_path: Path):
    """MINOR #3.2: Bounded zlib decompression accepts valid gzip and rejects gzip bombs without OOM."""
    ctl = tmp_path / "ctl"
    pol = NetworkPolicy.for_harness(
        "codex",
        allow_test_loopback_hosts=True,
        max_response_bytes=4096,
    )
    with _MockOriginServer() as origin, ResearchProxy(control_dir=ctl, policy=pol) as proxy:
        # Valid small gzip response succeeds cleanly
        st_ok, body_ok = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/gzip-ok"})
        assert st_ok == 200 and body_ok["ok"] is True
        assert b"420 kWh/t" in base64.b64decode(body_ok["content_base64"])

        # Gzip bomb (~1.1 KB compressed -> 1 MB uncompressed > 4096 max_response_bytes) is rejected boundedly!
        st_bomb, body_bomb = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/gzip-bomb"})
        assert st_bomb == 502 and body_bomb["ok"] is False
        assert body_bomb["code"] == "response_too_large"
        assert body_bomb["failure_class"] == "technical_fetch_failure"
        assert body_bomb["deny_reason"] == "response_too_large"

        # Corrupt gzip stream fails closed as corrupt_body / technical_fetch_failure
        st_bad, body_bad = _proxy_post_json(proxy.base_url, {"url": f"{origin.base_url}/gzip-corrupt"})
        assert st_bad == 502 and body_bad["ok"] is False
        assert body_bad["code"] == "corrupt_body"
        assert body_bad["failure_class"] == "technical_fetch_failure"


def test_run_experiment_cli_exposes_network_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """MINOR #3.6: scripts/run_experiment.py exposes --network-mode and wires it into execute_stage_run."""
    import scripts.run_experiment as run_exp

    captured: dict[str, object] = {}

    def _fake_execute(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "network_mode": kwargs.get("network_mode")}

    monkeypatch.setattr(run_exp, "execute_stage_run", _fake_execute)

    rc_default = run_exp.main(["run-stage", "--stage-dir", str(tmp_path)])
    assert rc_default == 0
    assert captured["network_mode"] == "offline"

    captured.clear()
    rc_proxy = run_exp.main(["run-stage", "--stage-dir", str(tmp_path), "--network-mode", "research_proxy"])
    assert rc_proxy == 0
    assert captured["network_mode"] == "research_proxy"

    with pytest.raises(SystemExit) as exc_info:
        run_exp.main(["run-stage", "--stage-dir", str(tmp_path), "--network-mode", "invalid_mode"])
    assert exc_info.value.code != 0


