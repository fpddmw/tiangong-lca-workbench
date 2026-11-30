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


if __name__ == "__main__":
    unittest.main()
