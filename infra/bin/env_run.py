#!/usr/bin/env python3
"""Inject role-scoped credentials and slot state from an owner-only .env file."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
BASE_ENV_KEYS = (
    "PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "TERM",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    "XDG_STATE_HOME", "WORKBENCH_WORKER", "WORKBENCH_READONLY",
    "TIANGONG_LCA_PROJECTS_DIR", "LCA_PROJECTS_DIR", "TIANGONG_LCA_BIN",
    "CODEX_HOME", "AGY_HOME", "ANTIGRAVITY_APP_DATA_DIR", "ANTIGRAVITY_CONVERSATION_ID",
)
RESEARCH_KEYS = (
    "TIANGONG_SCI_APIKEY", "TIANGONG_AI_APIKEY", "TIANGONG_SCI_SEARCH_URL",
    "TIANGONG_RESEARCH_API_BASE_URL", "TIANGONG_AI_SEARCH_API_BASE_URL",
    "TIANGONG_AI_API_BASE_URL", "TIANGONG_REGION", "TIANGONG_RESEARCH_TIMEOUT",
    "UNSTRUCTURED_API_BASE_URL", "UNSTRUCTURED_AUTH_TOKEN",
    "UNSTRUCTURED_PROVIDER", "UNSTRUCTURED_MODEL",
)
PUBLIC_LCA_KEYS = (
    "TIANGONG_LCA_API_BASE_URL", "TIANGONG_LCA_REGION",
    "TIANGONG_LCA_SUPABASE_PUBLISHABLE_KEY", "TIANGONG_LCA_OAUTH_CLIENT_ID",
    "TIANGONG_LCA_OAUTH_REDIRECT_URI",
)
SESSION_ENV = {"readonly": "DATA_READONLY_SESSION_FILE", "author": "DATA_AUTHOR_SESSION_FILE"}


def read_env(path):
    """Parse owner-only (0600) non-symlink dotenv key=value pairs."""
    info = Path(path).lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
        raise ValueError("Env file must be an owned regular file with 0600 permissions")
    out = {}
    for lineno, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, val = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(f"Invalid env entry on line {lineno}")
        val = val.strip()
        if val.startswith('"'):
            val = json.loads(val)
        elif val.startswith("'") and val.endswith("'") and len(val) >= 2:
            val = val[1:-1]
        out[key] = val
    return out


def build_env(profile, values, *, root=ROOT, slot=None):
    """Build an isolated environment dict for research, readonly, or author."""
    if profile not in ("research", "readonly", "author"):
        raise ValueError(f"Unknown env profile: {profile}")
    env = {k: os.environ[k] for k in BASE_ENV_KEYS if k in os.environ}
    if profile == "author" and ("1" in (env.get("WORKBENCH_WORKER"), env.get("WORKBENCH_READONLY"))):
        raise ValueError("A worker or readonly session cannot select the author profile")
    if slot:
        if slot in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]+", slot):
            raise ValueError(f"Invalid slot identifier: {slot}")
        if env.get("WORKBENCH_WORKER") == "1":
            raise ValueError("The pool already owns the worker slot")
        state_dir = (Path(root).resolve() / ".harness-local/slots" / slot / "state")
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        env["XDG_STATE_HOME"] = str(state_dir)
    if profile == "research":
        for key in RESEARCH_KEYS:
            if values.get(key):
                env[key] = values[key]
        return env
    for key in PUBLIC_LCA_KEYS:
        if values.get(key):
            env[key] = values[key]
    session_file = values.get(SESSION_ENV[profile], "").strip()
    if not session_file:
        raise ValueError(f"Missing {SESSION_ENV[profile]} in env file for profile {profile}")
    session_path = Path(session_file).expanduser()
    if not session_path.is_absolute():
        session_path = Path(root).resolve() / session_path
    env["TIANGONG_LCA_AUTH_MODE"] = "oauth"
    env["TIANGONG_LCA_SESSION_FILE"] = str(session_path)
    if profile == "readonly":
        env["WORKBENCH_READONLY"] = "1"
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("research", "readonly", "author"))
    parser.add_argument("--slot")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    cmd = args.command[1:] if args.command and args.command[0] == "--" else args.command
    if not cmd:
        parser.error("Missing command after profile/--")
    if os.environ.get("WORKBENCH_WORKER") == "1":
        if args.profile == "author" or args.env_file != ".env":
            parser.error("Worker cannot switch to author or override the environment file")
        if args.profile == "readonly":
            allowed = (cmd[1:3] in (["auth", "status"], ["auth", "doctor-auth"], ["auth", "identity-receipt"])
                       or len(cmd) >= 4 and cmd[1] == "dataset" and cmd[3] in
                       ("get", "search", "list", "list-references", "versions", "statistics", "contract", "validate", "diff"))
            lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
            if cmd[0] not in ("tiangong-lca", lca_bin) or not allowed:
                parser.error("Worker readonly profile only supports read-only tiangong-lca commands")
    env_path = Path(args.env_file) if Path(args.env_file).is_absolute() else ROOT / args.env_file
    env = build_env(args.profile, read_env(env_path), root=ROOT, slot=args.slot)
    return subprocess.call(cmd, env=env)


if __name__ == "__main__":
    sys.exit(main())
