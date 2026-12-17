from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import env_run


class EnvRunTests(unittest.TestCase):
    def test_read_env_enforces_0600_and_non_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ".env"
            p.write_text('TIANGONG_SCI_APIKEY="secret-k"\n# comment\nexport DATA_AUTHOR_SESSION_FILE=/tmp/a.json\n', encoding="utf-8")
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                env_run.read_env(p)
            p.chmod(0o600)
            vals = env_run.read_env(p)
            self.assertEqual(vals["TIANGONG_SCI_APIKEY"], "secret-k")
            self.assertEqual(vals["DATA_AUTHOR_SESSION_FILE"], "/tmp/a.json")
            link = Path(tmp) / ".env.link"
            link.symlink_to(p)
            with self.assertRaises(ValueError):
                env_run.read_env(link)

    def test_profiles_and_slot_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vals = {
                "TIANGONG_SCI_APIKEY": "sci-1",
                "TIANGONG_AI_APIKEY": "ai-1",
                "UNSTRUCTURED_API_BASE_URL": "https://mineru.example",
                "UNSTRUCTURED_AUTH_TOKEN": "tok",
                "TIANGONG_LCA_API_BASE_URL": "https://api.tiangong.example",
                "DATA_AUTHOR_SESSION_FILE": "/tmp/author.json",
                "DATA_READONLY_SESSION_FILE": "/tmp/ro.json",
            }
            res = env_run.build_env("research", vals, root=root, slot="codex-0")
            self.assertEqual(res["TIANGONG_SCI_APIKEY"], "sci-1")
            self.assertEqual(res["TIANGONG_AI_APIKEY"], "ai-1")
            self.assertEqual(res["UNSTRUCTURED_AUTH_TOKEN"], "tok")
            self.assertNotIn("TIANGONG_LCA_SESSION_FILE", res)
            self.assertTrue(res["XDG_STATE_HOME"].endswith(".harness-local/slots/codex-0/state"))

            auth = env_run.build_env("author", vals, root=root)
            self.assertEqual(auth["TIANGONG_LCA_SESSION_FILE"], "/tmp/author.json")
            self.assertEqual(auth["TIANGONG_LCA_AUTH_MODE"], "oauth")
            self.assertNotIn("TIANGONG_SCI_APIKEY", auth)

            ro = env_run.build_env("readonly", vals, root=root)
            self.assertEqual(ro["TIANGONG_LCA_SESSION_FILE"], "/tmp/ro.json")
            self.assertEqual(ro["TIANGONG_LCA_AUTH_MODE"], "oauth")
            self.assertEqual(ro["WORKBENCH_READONLY"], "1")

            with self.assertRaises(ValueError):
                env_run.build_env("author", vals, root=root, slot="../escape")

    def test_session_paths_use_repo_root_and_expand_home(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(env_run.os.environ, {"HOME": tmp}, clear=True):
            root = Path(tmp) / "repo"
            for profile, key in env_run.SESSION_ENV.items():
                for value, expected in ((" sessions/role.json ", root.resolve() / "sessions/role.json"),
                                        ("~/sessions/role.json", Path(tmp) / "sessions/role.json"),
                                        ("/tmp/role.json", Path("/tmp/role.json"))):
                    with self.subTest(profile=profile, value=value):
                        env = env_run.build_env(profile, {key: value}, root=root)
                        self.assertEqual(env["TIANGONG_LCA_SESSION_FILE"], str(expected))
                for value in ("", "   "):
                    with self.subTest(profile=profile, value=value), self.assertRaises(ValueError):
                        env_run.build_env(profile, {key: value}, root=root)

    def test_unrelated_environment_is_not_forwarded(self):
        with patch.dict(env_run.os.environ, {"XDG_CONFIG_HOME": "/private-config", "XDG_CACHE_HOME": "/private-cache",
                                           "TIANGONG_LCA_SESSION_FILE": "/ambient-session"}, clear=True):
            for profile in ("research", "readonly", "author"):
                with self.subTest(profile=profile):
                    values = {"DATA_READONLY_SESSION_FILE": "/tmp/ro.json", "DATA_AUTHOR_SESSION_FILE": "/tmp/author.json"}
                    env = env_run.build_env(profile, values)
                    self.assertNotIn("XDG_CONFIG_HOME", env)
                    self.assertNotIn("XDG_CACHE_HOME", env)
                    self.assertNotEqual(env.get("TIANGONG_LCA_SESSION_FILE"), "/ambient-session")


class WorkerEnvironmentTests(unittest.TestCase):
    def test_worker_cannot_select_author_or_lose_slot(self):
        with patch.dict(env_run.os.environ, WORKBENCH_WORKER="1", WORKBENCH_READONLY="1", XDG_STATE_HOME="/isolated"):
            values = {"DATA_READONLY_SESSION_FILE": "readonly", "DATA_AUTHOR_SESSION_FILE": "author"}
            for profile in ("research", "readonly"):
                env = env_run.build_env(profile, values)
                self.assertEqual(env["XDG_STATE_HOME"], "/isolated")
                self.assertEqual(env["WORKBENCH_WORKER"], "1")
            with self.assertRaises(ValueError):
                env_run.build_env("author", values)
            with self.assertRaises(ValueError):
                env_run.build_env("research", values, slot="replacement")


if __name__ == "__main__":
    unittest.main()
