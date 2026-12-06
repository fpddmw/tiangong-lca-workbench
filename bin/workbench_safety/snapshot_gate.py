"""Content-addressed candidate snapshots bound to an independent PASS verdict."""
from pathlib import Path
import hashlib
import json
import re
import shutil
import tempfile

from execution_lease import atomic_json


class SnapshotGateError(RuntimeError):
    pass


def _digest(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def create_signed_snapshot(run_dir, candidate_paths) -> dict:
    run_dir = Path(run_dir).resolve()
    files, bodies, names = [], {}, set()
    for raw in candidate_paths:
        path = Path(raw)
        path = path if path.is_absolute() else run_dir / path
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(run_dir):
            raise SnapshotGateError(f"Candidate must be a regular file inside run_dir: {path}")
        path = path.resolve()
        if path.name in names or path.name == "manifest.json":
            raise SnapshotGateError(f"Duplicate or reserved candidate basename: {path.name}")
        names.add(path.name)
        body = path.read_bytes()
        bodies[path.name] = body
        files.append({"relative_path": path.relative_to(run_dir).as_posix(),
                      "basename": path.name, "snapshot_path": path.name,
                      "sha256": hashlib.sha256(body).hexdigest()})
    if not files:
        raise SnapshotGateError("Snapshot requires at least one candidate")
    files.sort(key=lambda f: f["relative_path"])
    sha = _digest(files)
    manifest = {"snapshot_sha256": sha, "files": files}
    snapshots = run_dir / "snapshots"
    if snapshots.is_symlink() or not snapshots.resolve().is_relative_to(run_dir):
        raise SnapshotGateError("Snapshot storage must remain inside run_dir")
    snapshots.mkdir(parents=True, exist_ok=True)
    destination = snapshots / sha[:16]
    if destination.exists():
        _verify_manifest(destination, sha)
        return manifest
    # Publish complete bytes and manifest together; never overwrite an existing snapshot.
    temp = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=snapshots))
    try:
        for name, body in bodies.items():
            (temp / name).write_bytes(body)
        atomic_json(temp / "manifest.json", manifest)
        try:
            temp.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
            _verify_manifest(destination, sha)
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    return manifest


def _verify_manifest(directory, sha):
    if directory.is_symlink():
        raise SnapshotGateError("Snapshot directory must not be a symlink")
    try:
        manifest_path = directory / "manifest.json"
        if manifest_path.is_symlink():
            raise SnapshotGateError("Snapshot manifest must not be a symlink")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        files = manifest["files"]
        if not isinstance(files, list) or not files or manifest["snapshot_sha256"] != sha or _digest(files) != sha:
            raise SnapshotGateError("Snapshot manifest digest mismatch")
        names = set()
        for entry in files:
            name = entry["snapshot_path"]
            if not isinstance(name, str) or Path(name).name != name or name in (".", "..", "manifest.json") or name in names:
                raise SnapshotGateError("Unsafe or duplicate snapshot file mapping")
            names.add(name)
            if entry["basename"] != name:
                raise SnapshotGateError("Snapshot basename mismatch")
            path = directory / name
            if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
                raise SnapshotGateError(f"Snapshot file digest mismatch: {name}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SnapshotGateError(f"Invalid snapshot manifest or file: {exc}") from exc
    return files


def verify_review_snapshot_binding(run_dir, *, verdict_path=None, require_heterogeneous=False,
                                   author_model=None, author_family=None) -> dict:
    run_dir = Path(run_dir).resolve()
    verdict_path = Path(verdict_path) if verdict_path is not None else run_dir / "review-verdict.json"
    try:
        verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SnapshotGateError(f"Missing or invalid review verdict: {exc}") from exc
    if not isinstance(verdict, dict) or verdict.get("verdict") != "PASS":
        raise SnapshotGateError("Snapshot requires a PASS review verdict")
    sha = verdict.get("snapshot_sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        raise SnapshotGateError("Verdict requires snapshot_sha256 (64 hex digits)")
    sha = sha.lower()
    directory = run_dir / "snapshots" / sha[:16]
    if not directory.resolve().is_relative_to(run_dir):
        raise SnapshotGateError("Snapshot escapes run directory")
    files = _verify_manifest(directory, sha)
    if require_heterogeneous:
        for key, author in (("family", author_family), ("model", author_model)):
            author = author or verdict.get(f"author_{key}")
            reviewer = verdict.get(f"reviewer_{key}")
            if not isinstance(author, str) or not author.strip() or not isinstance(reviewer, str) or not reviewer.strip():
                raise SnapshotGateError(f"Missing author/reviewer {key} for heterogeneous review")
            if author.strip().casefold() == reviewer.strip().casefold():
                raise SnapshotGateError(f"Author and reviewer share the same {key}")
    return {"snapshot_dir": str(directory), "snapshot_sha256": sha, "files": files, "verdict": verdict}
