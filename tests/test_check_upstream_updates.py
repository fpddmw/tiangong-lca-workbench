import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import check_upstream_updates as updater  # noqa: E402


class CheckUpstreamUpdatesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".control").mkdir(parents=True)

        cli_dir = self.root / "tools/cli/node_modules/@tiangong-lca/cli"
        (cli_dir / "bin").mkdir(parents=True)
        (cli_dir / "bin/tiangong-lca.js").write_text("console.log('ok');\n", encoding="utf-8")
        (cli_dir / "package.json").write_text(
            json.dumps({"name": "@tiangong-lca/cli", "version": "0.4.5"}), encoding="utf-8"
        )
        sdk_dir = cli_dir / "node_modules/@tiangong-lca/tidas-sdk"
        sdk_dir.mkdir(parents=True)
        (sdk_dir / "package.json").write_text(
            json.dumps({"name": "@tiangong-lca/tidas-sdk", "version": "0.8.0"}), encoding="utf-8"
        )
        (self.root / ".control/runtime.local.json").write_text(
            json.dumps({"cli": "tools/cli/node_modules/@tiangong-lca/cli/bin/tiangong-lca.js"}),
            encoding="utf-8",
        )
        (self.root / "skills-lock.json").write_text(
            json.dumps(
                {
                    "schema": "data-workspace.skills-lock.v1",
                    "source": {"repository": "tiangong-lca/agent-skills", "commit": "1111111111111111111111111111111111111111"},
                    "additional_sources": [
                        {"repository": "tiangong-ai/agent-skills", "commit": "2222222222222222222222222222222222222222"}
                    ],
                }
            ),
            encoding="utf-8",
        )

    def test_launcher_pins_and_local_override(self):
        runtime = self.root / ".control/runtime.local.json"
        original = json.loads(runtime.read_text())
        install = self.root / "installation"
        install.mkdir()
        pins = {name: {"path": "unused"} for name in ("node", "ai_cli", "foundry_runtime_cli")}
        pins.update(cli={"path": original["cli"]}, foundry_manifest={"sha256": "a" * 64})
        (install / "toolchain.json").write_text(json.dumps(pins))
        runtime.write_text("{}")
        self.assertEqual(updater._resolve_local_cli_and_sdk(self.root), ("0.4.5", "0.8.0"))
        runtime.write_text(json.dumps({"cli": "missing-local-entry"}))
        self.assertEqual(updater._resolve_local_cli_and_sdk(self.root), (None, None))
        report = updater.check_upstream_updates(self.root, fetch_git_head=lambda _: "1" * 40,
                                                fetch_git_compare=lambda *_: 0)
        self.assertFalse(report["all_checks_succeeded"])

    def test_all_up_to_date(self):
        report = updater.check_upstream_updates(
            self.root,
            fetch_npm_latest=lambda pkg: {"@tiangong-lca/cli": "0.4.5", "@tiangong-lca/tidas-sdk": "0.8.0"}[pkg],
            fetch_git_head=lambda repo: {
                "tiangong-lca/agent-skills": "1111111111111111111111111111111111111111",
                "tiangong-ai/agent-skills": "2222222222222222222222222222222222222222",
            }[repo],
        )
        self.assertEqual(report["schema"], updater.SCHEMA)
        self.assertFalse(report["updates_available"])
        self.assertTrue(report["all_checks_succeeded"])
        self.assertEqual([item["status"] for item in report["items"]], ["up_to_date"] * 4)

    def test_outdated_packages_and_fail_on_update_with_report_write(self):
        report_file = self.root / ".harness-local/upstream-updates/latest.json"
        with (
            patch.object(
                updater,
                "default_fetch_npm_latest",
                side_effect=lambda pkg, timeout=10.0: {"@tiangong-lca/cli": "0.4.6", "@tiangong-lca/tidas-sdk": "0.9.0"}[pkg],
            ),
            patch.object(
                updater,
                "default_fetch_git_head",
                side_effect=lambda repo, timeout=10.0: {
                    "tiangong-lca/agent-skills": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "tiangong-ai/agent-skills": "2222222222222222222222222222222222222222",
                }[repo],
            ),
            patch.object(updater, "default_fetch_git_compare", return_value=19),
        ):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = updater.main(
                    ["--root", str(self.root), "--write-report", str(report_file), "--fail-on-update"]
                )
        self.assertEqual(rc, 10)
        parsed = json.loads(out.getvalue())
        self.assertTrue(parsed["updates_available"])
        self.assertTrue(parsed["all_checks_succeeded"])
        by_name = {item["name"]: item for item in parsed["items"]}
        self.assertEqual(by_name["@tiangong-lca/cli"]["status"], "update_available")
        self.assertEqual(by_name["@tiangong-lca/tidas-sdk"]["status"], "update_available")
        self.assertEqual(by_name["tiangong-lca/agent-skills"]["ahead_by"], 19)
        self.assertEqual(by_name["tiangong-ai/agent-skills"]["status"], "up_to_date")
        self.assertTrue(report_file.is_file())
        md_file = report_file.with_suffix(".md")
        self.assertTrue(md_file.is_file())
        self.assertIn("ahead_by=19", md_file.read_text(encoding="utf-8"))

    def test_graceful_partial_network_failure(self):
        def fake_npm(pkg: str) -> str:
            if pkg == "@tiangong-lca/cli":
                raise OSError("timeout")
            return "0.8.0"

        def fake_git(repo: str) -> str:
            if repo == "tiangong-ai/agent-skills":
                raise RuntimeError("offline")
            return "1111111111111111111111111111111111111111"

        report = updater.check_upstream_updates(
            self.root,
            fetch_npm_latest=fake_npm,
            fetch_git_head=fake_git,
        )
        self.assertFalse(report["all_checks_succeeded"])
        self.assertFalse(report["updates_available"])
        by_name = {item["name"]: item for item in report["items"]}
        self.assertEqual(by_name["@tiangong-lca/cli"]["status"], "check_failed")
        self.assertEqual(by_name["@tiangong-lca/tidas-sdk"]["status"], "up_to_date")
        self.assertEqual(by_name["tiangong-ai/agent-skills"]["status"], "check_failed")

    def test_launchd_plist_contents(self):
        plist = updater.render_launchd_plist(self.root, hour=9, minute=0)
        self.assertIn(f"<string>{updater.LAUNCHD_LABEL}</string>", plist)
        self.assertIn("--write-report", plist)
        self.assertIn("--notify-macos", plist)
        self.assertIn("<key>Hour</key><integer>9</integer>", plist)
        self.assertIn("<key>Minute</key><integer>0</integer>", plist)
        self.assertIn(str((self.root / ".harness-local/upstream-updates/latest.json").resolve()), plist)

    def _lock_alpha_skill(self, commit: str = "1" * 40) -> Path:
        import hashlib

        skill_file = self.root / ".agents/skills/alpha/SKILL.md"
        skill_file.parent.mkdir(parents=True, exist_ok=True)
        content = b"# alpha skill\n"
        skill_file.write_bytes(content)
        skill_file.chmod(0o644)
        (self.root / "skills-lock.json").write_text(
            json.dumps(
                {
                    "schema": "data-workspace.skills-lock.v1",
                    "source": {"repository": "tiangong-lca/agent-skills", "commit": commit},
                    "additional_sources": [
                        {"repository": "tiangong-ai/agent-skills", "commit": "2" * 40}
                    ],
                    "skills": [
                        {
                            "name": "alpha",
                            "path": ".agents/skills/alpha",
                            "files": [
                                {
                                    "path": "SKILL.md",
                                    "bytes": len(content),
                                    "sha256": hashlib.sha256(content).hexdigest(),
                                    "mode": "0o644",
                                }
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return skill_file

    def test_cached_freshness_ttl_backoff_and_fingerprint_invalidation(self):
        from datetime import datetime, timedelta, timezone

        npm_calls = 0
        git_calls = 0
        git_heads = {
            "tiangong-lca/agent-skills": "1" * 40,
            "tiangong-ai/agent-skills": "2" * 40,
        }

        def fake_npm(pkg: str) -> str:
            nonlocal npm_calls
            npm_calls += 1
            return {"@tiangong-lca/cli": "0.4.5", "@tiangong-lca/tidas-sdk": "0.8.0"}[pkg]

        def fake_git(repo: str) -> str:
            nonlocal git_calls
            git_calls += 1
            return git_heads[repo]

        t0 = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)
        first = updater.check_cached_freshness(
            self.root, now=t0, fetch_npm_latest=fake_npm, fetch_git_head=fake_git
        )
        self.assertEqual(first["cache_status"], "refreshed")
        self.assertEqual(first["status"], "up_to_date")
        self.assertEqual((npm_calls, git_calls), (2, 2))
        self.assertTrue((self.root / ".harness-local/upstream-updates/latest.json").is_file())
        self.assertTrue((self.root / ".harness-local/upstream-updates/latest.md").is_file())

        cached = updater.check_cached_freshness(
            self.root, now=t0 + timedelta(hours=1), fetch_npm_latest=fake_npm, fetch_git_head=fake_git
        )
        self.assertEqual(cached["cache_status"], "cached")
        self.assertEqual((npm_calls, git_calls), (2, 2))

        forced = updater.check_cached_freshness(
            self.root,
            force_refresh=True,
            now=t0 + timedelta(hours=2),
            fetch_npm_latest=fake_npm,
            fetch_git_head=fake_git,
        )
        self.assertEqual(forced["cache_status"], "refreshed")
        self.assertEqual((npm_calls, git_calls), (4, 4))

        expired = updater.check_cached_freshness(
            self.root, now=t0 + timedelta(hours=27), fetch_npm_latest=fake_npm, fetch_git_head=fake_git
        )
        self.assertEqual(expired["cache_status"], "refreshed")
        self.assertEqual((npm_calls, git_calls), (6, 6))

        git_heads["tiangong-lca/agent-skills"] = "3" * 40
        self._lock_alpha_skill(commit="3" * 40)
        invalidated = updater.check_cached_freshness(
            self.root,
            now=t0 + timedelta(hours=27, minutes=1),
            fetch_npm_latest=fake_npm,
            fetch_git_head=fake_git,
        )
        self.assertEqual(invalidated["cache_status"], "refreshed")
        self.assertEqual((npm_calls, git_calls), (8, 8))

        def fail_npm(_pkg: str) -> str:
            raise RuntimeError("offline")

        t1 = t0 + timedelta(hours=28)
        failed = updater.check_cached_freshness(
            self.root, force_refresh=True, now=t1, fetch_npm_latest=fail_npm, fetch_git_head=fake_git
        )
        self.assertEqual(failed["cache_status"], "refreshed")
        self.assertEqual(failed["status"], "check_failed")
        self.assertFalse(failed["all_checks_succeeded"])
        self.assertEqual((npm_calls, git_calls), (8, 10))

        backoff_hit = updater.check_cached_freshness(
            self.root, now=t1 + timedelta(minutes=5), fetch_npm_latest=fake_npm, fetch_git_head=fake_git
        )
        self.assertEqual(backoff_hit["cache_status"], "cached")
        self.assertEqual((npm_calls, git_calls), (8, 10))

        retried = updater.check_cached_freshness(
            self.root, now=t1 + timedelta(minutes=16), fetch_npm_latest=fake_npm, fetch_git_head=fake_git
        )
        self.assertEqual(retried["cache_status"], "refreshed")
        self.assertEqual(retried["status"], "up_to_date")
        self.assertEqual((npm_calls, git_calls), (10, 12))

    def test_skill_path_filtering_advisory_sdk_and_local_pin_floor(self):
        self._lock_alpha_skill()
        npm_with_sdk_bump = lambda p: {"@tiangong-lca/cli": "0.4.5", "@tiangong-lca/tidas-sdk": "0.9.0"}[p]
        git_ahead = lambda r: {"tiangong-lca/agent-skills": "a" * 40, "tiangong-ai/agent-skills": "2" * 40}[r]

        report = updater.check_upstream_updates(
            self.root,
            fetch_npm_latest=npm_with_sdk_bump,
            fetch_git_head=git_ahead,
            fetch_git_compare=lambda *_: 2,
            fetch_git_compare_files=lambda *_: [".github/workflows/ci.yml", "README.md"],
        )
        self.assertEqual(report["blocking_updates"], [])
        self.assertEqual([x["name"] for x in report["advisory_updates"]], ["@tiangong-lca/tidas-sdk"])
        git_item = next(x for x in report["items"] if x["name"] == "tiangong-lca/agent-skills")
        self.assertEqual(git_item["status"], "up_to_date")
        self.assertTrue(git_item.get("non_skill_commits_only"))

        gate = updater.enforce_freshness_gate(
            self.root,
            operation="claim",
            force_refresh=True,
            fetch_npm_latest=npm_with_sdk_bump,
            fetch_git_head=git_ahead,
            fetch_git_compare=lambda *_: 2,
            fetch_git_compare_files=lambda *_: [".github/workflows/ci.yml", "README.md"],
        )
        self.assertEqual(gate["gate_status"], "up_to_date_with_advisories")

        with patch("subprocess.run", side_effect=AssertionError("unexpected notification for advisory-only update")):
            updater._notify_macos_best_effort(report)

        report_skill_change = updater.check_upstream_updates(
            self.root,
            fetch_npm_latest=npm_with_sdk_bump,
            fetch_git_head=git_ahead,
            fetch_git_compare=lambda *_: 2,
            fetch_git_compare_files=lambda *_: ["alpha/SKILL.md", "README.md"],
        )
        self.assertEqual([x["name"] for x in report_skill_change["blocking_updates"]], ["tiangong-lca/agent-skills"])
        self.assertEqual(report_skill_change["blocking_updates"][0]["changed_skill_files"], ["alpha/SKILL.md"])

        with self.assertRaises(updater.StaleToolchainError):
            updater.enforce_freshness_gate(
                self.root,
                operation="claim",
                force_refresh=True,
                fetch_npm_latest=npm_with_sdk_bump,
                fetch_git_head=git_ahead,
                fetch_git_compare=lambda *_: 2,
                fetch_git_compare_files=lambda *_: ["alpha/SKILL.md", "README.md"],
            )

        bypassed = updater.enforce_freshness_gate(
            self.root, operation="claim", allow_stale=True
        )
        self.assertEqual(bypassed["gate_status"], "bypassed_explicitly")

        pin_dir = self.root / "installation/cli"
        pin_dir.mkdir(parents=True)
        (pin_dir / "package.json").write_text(
            json.dumps({"dependencies": {"@tiangong-lca/cli": "0.4.6"}}), encoding="utf-8"
        )
        with self.assertRaises(updater.StaleToolchainError) as pin_ctx:
            updater.enforce_freshness_gate(
                self.root,
                operation="claim",
                force_refresh=True,
                fetch_npm_latest=lambda _: (_ for _ in ()).throw(RuntimeError("offline")),
                fetch_git_head=lambda _: (_ for _ in ()).throw(RuntimeError("offline")),
            )
        self.assertEqual(pin_ctx.exception.blocking_updates[0]["name"], "@tiangong-lca/cli")
        self.assertTrue(pin_ctx.exception.blocking_updates[0]["local_behind_pinned"])

    def test_enforce_freshness_gate_offline_fail_open_and_local_lock_tamper(self):
        skill_file = self._lock_alpha_skill()
        gate_offline = updater.enforce_freshness_gate(
            self.root,
            operation="claim",
            force_refresh=True,
            fetch_npm_latest=lambda _: (_ for _ in ()).throw(RuntimeError("offline")),
            fetch_git_head=lambda _: (_ for _ in ()).throw(RuntimeError("offline")),
        )
        self.assertEqual(gate_offline["gate_status"], "check_failed_warning")

        warm = updater.check_cached_freshness(
            self.root,
            force_refresh=True,
            fetch_npm_latest=lambda p: {"@tiangong-lca/cli": "0.4.5", "@tiangong-lca/tidas-sdk": "0.8.0"}[p],
            fetch_git_head=lambda r: {"tiangong-lca/agent-skills": "1" * 40, "tiangong-ai/agent-skills": "2" * 40}[r],
        )
        self.assertEqual(warm["status"], "up_to_date")

        skill_file.write_text("# tampered\n", encoding="utf-8")
        with self.assertRaises(updater.StaleToolchainError) as lock_ctx:
            updater.enforce_freshness_gate(self.root, operation="claim")
        self.assertEqual(lock_ctx.exception.blocking_updates[0]["kind"], "local_lock")
        self.assertEqual(lock_ctx.exception.blocking_updates[0]["name"], "skills-lock.json")


if __name__ == "__main__":
    unittest.main()
