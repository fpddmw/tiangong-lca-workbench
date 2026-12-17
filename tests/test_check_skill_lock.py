import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import check_skill_lock

ROOT = Path(__file__).resolve().parents[1]


class SkillLockTests(unittest.TestCase):
    def make_lock(self, root, **overrides):
        sf = root / ".agents/skills/demo/SKILL.md"
        sf.parent.mkdir(parents=True)
        sf.write_bytes(b"hello")
        sf.chmod(0o644)
        meta = {"path": "SKILL.md", "bytes": 5, "sha256": hashlib.sha256(b"hello").hexdigest(), "mode": "0o644"}
        meta.update(overrides)
        (root / "skills-lock.json").write_text(json.dumps({
            "skills": [{"name": "demo", "path": ".agents/skills/demo", "files": [meta]}]
        }), encoding="utf-8")
        return sf

    def test_repo_lock_verifies_and_detects_tamper(self):
        res = check_skill_lock.skill_binding(ROOT)
        self.assertEqual(res["status"], "lock_verified", res)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sf = self.make_lock(root)
            self.assertEqual(check_skill_lock.skill_binding(root)["status"], "lock_verified")
            sf.write_bytes(b"other")  # Same length: the hash still has to match.
            bad = check_skill_lock.skill_binding(root)
            self.assertEqual(bad["status"], "installation_incomplete_or_changed")
            self.assertEqual(bad["mismatched_files"], [".agents/skills/demo/SKILL.md"])

    def test_checkout_modes_preserve_executability_and_safety(self):
        cases = ((0o600, 0o644, True), (0o644, 0o600, True), (0o700, 0o755, True),
                 (0o600, 0o755, False), (0o700, 0o644, False), (0o644, 0o654, False),
                 (0o644, 0o664, False), (0o644, 0o666, False), (0o644, 0o4644, False),
                 (0o644, 0o2644, False), (0o644, 0o1644, False))
        for expected, actual, allowed in cases:
            with self.subTest(expected=oct(expected), actual=oct(actual)), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sf = self.make_lock(root, mode=oct(expected))
                sf.chmod(actual)
                self.assertEqual(check_skill_lock.skill_binding(root)["status"] == "lock_verified", allowed)

    def test_wrong_size_and_missing_sha_do_not_verify(self):
        for overrides in ({"bytes": 6}, {"sha256": None}, {"sha256": ""}):
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.make_lock(root, **overrides)
                self.assertEqual(check_skill_lock.skill_binding(root)["status"], "installation_incomplete_or_changed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sf = self.make_lock(root)
            lock = root / "skills-lock.json"
            spec = json.loads(lock.read_text())
            del spec["skills"][0]["files"][0]["sha256"]
            lock.write_text(json.dumps(spec))
            sf.unlink()  # Neither missing file nor missing hash may compare as None == None.
            self.assertEqual(check_skill_lock.skill_binding(root)["status"], "installation_incomplete_or_changed")

    def test_symlinked_skill_and_lock_do_not_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sf = self.make_lock(root)
            target = sf.with_name("real.md")
            sf.rename(target)
            sf.symlink_to(target)
            self.assertEqual(check_skill_lock.skill_binding(root)["status"], "installation_incomplete_or_changed")
            lock = root / "skills-lock.json"
            lock_target = root / "real-lock.json"
            lock.rename(lock_target)
            lock.symlink_to(lock_target)
            self.assertEqual(check_skill_lock.skill_binding(root)["status"], "lock_invalid")


if __name__ == "__main__":
    unittest.main()
