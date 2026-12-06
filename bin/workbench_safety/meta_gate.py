"""Local integrity baseline for the workbench's L0 implementation."""
from pathlib import Path
import hashlib
import os


L0_PROTECTED_RELPATHS = (
    ".control/policy.json", ".control/autopilot.json",
    "bin/check_package_closure.py", "bin/persist_card.py", "bin/env_run.py",
    "bin/launch.py", "bin/dataset_checks/write_authority.py",
    "bin/workbench_safety/__init__.py", "bin/workbench_safety/meta_gate.py",
    "bin/workbench_safety/circuit_breaker.py", "bin/workbench_safety/snapshot_gate.py",
    "bin/workbench_safety/write_journal.py",
)


class MetaGateViolation(RuntimeError):
    """An L0 path or its bytes no longer match the trusted local baseline."""


def capture_l0_digests(root) -> dict[str, str]:
    root = Path(root).resolve()
    paths = set(L0_PROTECTED_RELPATHS)
    paths.update(p.relative_to(root).as_posix() for p in (root / "bin/workbench_safety").rglob("*.py"))
    result = {}
    for rel in sorted(paths):
        path = root / rel
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
            raise MetaGateViolation(f"Missing or unsafe L0 file: {rel}")
        result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def verify_l0_integrity(root, baseline_digests) -> dict:
    actual = capture_l0_digests(root)
    changed = sorted(k for k in actual.keys() | baseline_digests.keys()
                     if actual.get(k) != baseline_digests.get(k))
    if changed:
        raise MetaGateViolation(f"L0 integrity mismatch: {', '.join(changed)}")
    return {"ok": True, "digests": actual}


def assert_path_not_l0_protected(root, target_path):
    root = Path(root).resolve()
    raw = Path(target_path)
    path = raw if raw.is_absolute() else root / raw
    # Check both the lexical path and symlink destination.
    for candidate in (Path(os.path.abspath(path)), path.resolve()):
        if not candidate.is_relative_to(root):
            raise MetaGateViolation("Target path escapes workspace")
        rel = candidate.relative_to(root).as_posix()
        if rel in L0_PROTECTED_RELPATHS or (rel.startswith("bin/workbench_safety/") and rel.endswith(".py")):
            raise MetaGateViolation(f"L0 path is protected: {rel}")
