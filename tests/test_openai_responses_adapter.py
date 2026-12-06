"""Unit tests for the OpenAI Responses independent review adapter."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from agent_base import CapabilityUnavailable  # noqa: E402
from harness_hosts import NativeStartRejected  # noqa: E402
from native_hosts.openai_responses_adapter import OpenAIResponsesAdapter, reject_inline_keys  # noqa: E402
from safe_diagnostics import safe_text  # noqa: E402


class OpenAIResponsesAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".control").mkdir(parents=True)
        (self.root / ".control" / "policy.json").write_text('{"rule":"public"}\n', encoding="utf-8")
        (self.root / ".control" / "accounts.local.json").write_text('{"secret":"private"}\n', encoding="utf-8")
        (self.root / ".env").write_text("SECRET=1\n", encoding="utf-8")
        (self.root / "workspace" / "runs" / "U-1").mkdir(parents=True)
        (self.root / "workspace" / "runs" / "U-1" / "long.txt").write_text(
            "\n".join(f"line-{i}" for i in range(1, 701)) + "\n",
            encoding="utf-8",
        )
        self.key_file = self.root / ".secrets" / "openai.key"
        self.key_file.parent.mkdir(parents=True)
        self.key_file.write_text("sk-test-secret-1234567890abcdef\n", encoding="utf-8")

    def _make_config(self, base_url: str, *, host_overrides: dict | None = None) -> dict:
        host = {
            "adapter": "openai-responses",
            "enabled": True,
            "base_url": base_url,
            "api_key_file": ".secrets/openai.key",
            "max_steps": 16,
            "timeout_seconds": 30,
            **(host_overrides or {}),
        }
        return {
            "role": "scientific_reviewer",
            "profile": "read-only-evidence",
            "model": "gpt-5.4",
            "provider_id": "openai",
            "host_id": "rev",
            "host": host,
        }

    def test_effective_minimums_and_read_file_permissions(self) -> None:
        adapter = OpenAIResponsesAdapter(self.root, self._make_config("https://api.openai.com/v1"))
        self.assertGreaterEqual(adapter._effective_max_steps(), 80)
        self.assertGreaterEqual(adapter._effective_timeout_seconds(), 120)

        # Public control JSON is readable while private control/env files are blocked.
        self.assertIn('"rule":"public"', adapter.read_file(".control/policy.json"))
        for secret_rel in (".env", ".control/accounts.local.json", ".secrets/openai.key"):
            with self.assertRaises(ValueError):
                adapter.read_file(secret_rel)

        # Default read_file covers lines 1..600 without prematurely truncating at 150 lines.
        chunk = adapter.read_file("workspace/runs/U-1/long.txt")
        self.assertIn("Total lines: 700", chunk)
        self.assertIn("600: line-600", chunk)
        self.assertNotIn("601: line-601", chunk)

    def test_inline_key_rejection_and_safe_diagnostics_redaction(self) -> None:
        with self.assertRaises(CapabilityUnavailable):
            reject_inline_keys({"hosts": {"rev": {"api_key": "sk-inline-secret-123456"}}})
        redacted = safe_text("Authorization: Bearer sk-verysecretkey123456 failed")
        self.assertNotIn("sk-verysecretkey123456", redacted)

    def test_parallel_tool_calls_and_429_retry_and_classification(self) -> None:
        seen_payloads: list[dict] = []
        mode = {"behavior": "retry_then_ok", "calls": 0}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                seen_payloads.append(json.loads(self.rfile.read(length)))
                mode["calls"] += 1
                if mode["behavior"] == "always_429" or (mode["behavior"] == "retry_then_ok" and mode["calls"] == 1):
                    body = json.dumps({"error": {"code": "rate_limit_exceeded", "message": "slow down"}}).encode()
                    self.send_response(429)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = json.dumps(
                    {
                        "id": "resp_ok_1",
                        "model": "gpt-5.4",
                        "output_text": '{"verdict":"pass","summary":"OK","blocking_findings":[],"advisory_notes":[]}',
                        "output": [],
                        "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        adapter = OpenAIResponsesAdapter(self.root, self._make_config(f"http://127.0.0.1:{port}/v1"))
        res = adapter.execute("Audit unit U-1")
        self.assertEqual(res["native_status"], "completed")
        self.assertEqual(mode["calls"], 2)
        self.assertTrue(seen_payloads[0]["parallel_tool_calls"])

        # When transient retries are disabled/exhausted before response creation, 429 raises NativeStartRejected('rate_limited').
        mode["behavior"] = "always_429"
        mode["calls"] = 0
        no_retry_adapter = OpenAIResponsesAdapter(
            self.root,
            self._make_config(f"http://127.0.0.1:{port}/v1", host_overrides={"retry_transient": False}),
        )
        with self.assertRaises(NativeStartRejected) as ctx:
            no_retry_adapter.execute("Audit unit U-1")
        self.assertEqual(ctx.exception.category, "rate_limited")


if __name__ == "__main__":
    unittest.main()
