"""Local artifact and schema operations shared by the execution package."""
from pathlib import Path
import hashlib
import json
import os
import re
import tempfile

import jsonschema

SCHEMA_ROOT = Path(__file__).resolve().parents[2] / "schemas"


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def read_json(path):
    def reject_constant(value):
        raise ValueError(f"Non-JSON number: {value}")
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=reject_constant)


def safe_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?!\.{1,2}$)[A-Za-z0-9._-]+", value):
        raise ValueError("Identifier must contain only letters, digits, '.', '_' or '-'")
    return value


def inside(base, path):
    """Reject symlinks in the whole relative chain, even when they point inside."""
    base = Path(base).resolve()
    path = Path(path)
    path = path if path.is_absolute() else base / path
    if not path.is_relative_to(base) or not path.resolve().is_relative_to(base):
        raise ValueError("Path must remain inside its isolated directory")
    current = base
    for part in path.relative_to(base).parts:
        if part == "..":
            raise ValueError("Parent path traversal is forbidden")
        current /= part
        if current.is_symlink():
            raise ValueError("Symlinks are forbidden in execution artifacts")
    return path


def task_run_dir(root, task_id):
    return inside(root, Path("workspace/runs") / safe_name(task_id))


def atomic_text(path, body):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def validate_schema(value, schema):
    """Schemas are local contracts: never fetch remote references during a gate."""
    def check_refs(node):
        if isinstance(node, dict):
            for key, child in node.items():
                if key in ("$ref", "$dynamicRef") and not str(child).startswith("#"):
                    raise ValueError("Output schema references must be local fragments")
                check_refs(child)
        elif isinstance(node, list):
            for child in node:
                check_refs(child)
    check_refs(schema)
    validator = jsonschema.validators.validator_for(schema)
    validator.check_schema(schema)
    validator(schema, format_checker=jsonschema.FormatChecker()).validate(value)
