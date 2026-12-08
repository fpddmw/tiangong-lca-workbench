"""Filesystem primitives shared by native adapters and redline gates."""
import hashlib
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent

CREDENTIAL_PARTS = frozenset({'.secret', '.secrets', '.ssh', '.aws'})
CREDENTIAL_FILES = frozenset({
    'credentials', 'credentials.json', 'auth.json', 'oauth.json',
    'token.json', 'tokens.json', 'session.json', 'sessions.json',
    'private-session.json', 'editor-session.json', 'manager-session.json',
    'cookies.json', '.npmrc', '.netrc', '.pypirc',
})
PRIVATE_CONTROL_PARTS = frozenset({
    '.control', '.secret', '.secrets', '.private', '.state',
    '.foundry', '.runtime', '.claude', '.codex', '.toolchain',
})
PUBLIC_CONTROL_RELPATHS = frozenset({
    '.control/policy.json',
    '.control/flow-guardrails.json',
})
PUBLIC_CONTROL_PREFIXES = (
    '.control/reference-indexes/',
)


class ProductionError(ValueError):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_credential_filename(name):
    name = name.lower()
    return (name in CREDENTIAL_FILES or name.endswith(('.pem', '.key', '.p12', '.pfx'))
            or (name.startswith(('cookies', 'storage-state')) and name.endswith('.json')))


def is_credential_path(path):
    """True when any component names credential or session material."""
    path = Path(path)
    return (any(p.lower() in CREDENTIAL_PARTS or p.lower() == '.env' or p.lower().startswith('.env.') for p in path.parts)
            or is_credential_filename(path.name))


def is_public_control_path(rel_path):
    """True only for tracked, non-secret guardrail/reference files under .control/."""
    rel = PurePosixPath(str(rel_path).replace('\\', '/')).as_posix()
    while rel.startswith('./'):
        rel = rel[2:]
    rel = rel.lstrip('/')
    return rel in PUBLIC_CONTROL_RELPATHS or any(rel.startswith(prefix) for prefix in PUBLIC_CONTROL_PREFIXES)


def safe_path(root, value, *, must_exist=True):
    """Resolve a workspace location and check its actual filesystem boundary."""
    root = Path(root).resolve(strict=True)
    raw = Path(value)
    path = raw if raw.is_absolute() else root / raw
    path = path.resolve()
    if not path.is_relative_to(root):
        raise ProductionError("Resolved path must stay inside this workspace.")
    if must_exist and not path.is_file():
        raise ProductionError("The exact original file is missing or is not a regular file.")
    return path


def scientific_path(root, value, *, must_exist=True):
    """Resolve a non-secret workspace path, allowing public .control policy/reference files."""
    root_path = Path(root).resolve(strict=True)
    path = safe_path(root_path, value, must_exist=False)
    if must_exist and not path.is_file():
        raise ProductionError('The exact original file is unavailable.')
    rel = path.relative_to(root_path)
    if is_credential_path(rel):
        raise ProductionError('Cannot access credential or session storage.')
    if not is_public_control_path(rel) and any(part in PRIVATE_CONTROL_PARTS for part in rel.parts):
        raise ProductionError('Cannot access private control or native state storage.')
    return path


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
