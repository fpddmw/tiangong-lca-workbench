from pathlib import Path


class CapabilityUnavailable(RuntimeError):
    pass


def scientific_path(root: Path, value: str, *, must_exist: bool = True) -> Path:
    root = root.resolve()
    path = (root / value).resolve(strict=must_exist)
    if not path.is_relative_to(root):
        raise ValueError("Path is outside the workspace")
    names = path.relative_to(root).parts
    if any(part in {".control", ".bench_control", ".review", "private_eval", ".secrets", ".git"}
           or part.startswith(".env") for part in names):
        raise ValueError("Path is in a protected directory")
    return path
