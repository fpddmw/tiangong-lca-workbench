"""Verify the Skill files shipped with this checkout."""
from hashlib import sha256
import json
from pathlib import Path
import stat


def sha256_file(path):
    digest = sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _mode_matches(actual, expected):
    """Accept Git checkout modes while retaining executable and safety checks."""
    if actual & 0o7022:  # No special bits or group/world-writable files.
        return False
    if expected is None:
        return True
    try:
        want_exec = bool(int(str(expected), 8) & 0o100)
    except ValueError:
        return False
    return bool(actual & 0o100) == want_exec and (want_exec or not actual & 0o111)


def skill_binding(root):
    root = Path(root).resolve()
    lock = root / "skills-lock.json"
    if lock.is_symlink():
        return {"status": "lock_invalid", "lock_sha256": None}
    if not lock.is_file():
        return {"status": "lock_missing"}
    try:
        spec = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "lock_invalid", "lock_sha256": sha256_file(lock)}
    if not isinstance(spec, dict):
        return {"status": "lock_invalid", "lock_sha256": sha256_file(lock)}
    items = [(Path(s["path"]) / f["path"], f) for s in spec.get("skills", []) for f in s.get("files", [])]
    items.extend((Path(f["path"]), f) for f in spec.get("support_files", []))
    if not items:
        return {"status": "lock_invalid", "lock_sha256": sha256_file(lock)}
    allowed_roots = (
        (root / "infra/acquisition-skills").resolve(),
        (root / "methods/tiangong-multiproduct/.agents/skills").resolve(),
        (root / ".agents/skills").resolve(),
    )
    mismatched, verified = [], 0
    for rel, meta in items:
        path = root / rel
        actual, mode = None, None
        if (
            path.is_file()
            and not path.is_symlink()
            and any(path.resolve().is_relative_to(sr) for sr in allowed_roots)
        ):
            actual = sha256_file(path)
            mode = stat.S_IMODE(path.stat().st_mode)
        if actual and "bytes" in meta and path.stat().st_size != meta["bytes"]:
            actual = None
        if actual and actual == meta.get("sha256") and _mode_matches(mode, meta.get("mode")):
            verified += 1
        else:
            mismatched.append(str(rel))
    return {
        "status": "lock_verified" if verified == len(items) else "installation_incomplete_or_changed",
        "locked_files": len(items),
        "verified_files": verified,
        "mismatched_files": mismatched,
        "lock_sha256": sha256_file(lock),
    }


def main():
    res = skill_binding(Path(__file__).resolve().parents[2])
    if res["status"] != "lock_verified":
        detail = ", ".join(res.get("mismatched_files", [])) or res["status"]
        raise SystemExit(f"Skill lock {res['status']}: {detail}")
    print(f"Verified {res['verified_files']} locked Skill files.")


if __name__ == "__main__":
    main()
