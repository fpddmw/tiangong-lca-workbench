"""Headless engine commands. No shell, inherited project credentials or hooks."""
from pathlib import Path
import json
import os
import shlex

from execution_lease import atomic_json
from ._common import inside, read_json, safe_name, task_run_dir, validate_schema
from .models import ROLES, AttemptSpec

SAFE_ENV_KEYS = ("PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "TERM",
                 "SSL_CERT_FILE", "SSL_CERT_DIR")
DISABLED_FEATURES = ("hooks", "plugins", "apps", "computer_use", "browser_use",
                     "multi_agent", "multi_agent_v2")
DEFAULT_MODELS = {"codex": "gpt-6.1-sol", "gemini": "gemini-2.5-pro", "dsh": "deepseek-chat"}


def safe_environment():
    return {key: os.environ[key] for key in SAFE_ENV_KEYS if key in os.environ}


def build_engine_command(root: Path, spec: AttemptSpec, attempt_dir: Path,
                         answer_path: Path) -> tuple[list[str], Path, dict[str, str]]:
    root = Path(root).resolve()
    run_dir = task_run_dir(root, spec.task_id)
    attempt_dir = inside(run_dir, attempt_dir)
    answer_path = inside(attempt_dir, answer_path)
    if spec.role not in ROLES:
        raise ValueError("Unknown execution role")
    if spec.engine not in DEFAULT_MODELS:
        raise ValueError("Unsupported synchronous engine")
    writable = spec.role == "author"
    cwd = inside(run_dir, spec.work_dir or run_dir / "work") if writable else inside(
        run_dir, spec.snapshot_dir or run_dir / "input")
    cwd.mkdir(parents=True, exist_ok=True)
    env = safe_environment()
    config = spec.extra_config or {}
    unknown = set(config) - {"runner_cli"}
    if unknown:
        raise ValueError(f"Unsupported adapter config keys: {', '.join(sorted(unknown))}")
    cli = config.get("runner_cli", spec.engine)
    cli = shlex.split(cli) if isinstance(cli, str) else list(cli)
    if not cli or not all(isinstance(item, str) and item for item in cli):
        raise ValueError("runner_cli must be an executable or a non-empty argv list")
    schema_path = attempt_dir / "output-schema.json"
    schema = None
    if spec.output_schema is not None:
        schema = spec.output_schema if isinstance(spec.output_schema, dict) else read_json(spec.output_schema)
        # Check the schema without requiring any particular response shape.
        validate_schema_definition(schema)
        atomic_json(schema_path, schema)
    model = spec.model or DEFAULT_MODELS[spec.engine]
    if spec.engine == "codex":
        home = Path(spec.codex_home) if spec.codex_home else root / ".harness-local/codex-homes" / safe_name(spec.pool or spec.role)
        home = home if home.is_absolute() else root / home
        if spec.codex_home is None:
            home = inside(root, home)
        if home.is_symlink():
            raise ValueError("CODEX_HOME must not be a symlink")
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        env["CODEX_HOME"] = str(home.resolve())
        cmd = cli + ["exec", "--ignore-user-config", "-m", model, "-c", 'approval_policy="never"']
        if spec.reasoning_effort:
            cmd += ["-c", "model_reasoning_effort=" + json.dumps(spec.reasoning_effort)]
        if spec.web_search:
            if spec.web_search not in ("disabled", "cached", "live"):
                raise ValueError("web_search must be disabled, cached or live")
            cmd += ["-c", "web_search=" + json.dumps(spec.web_search)]
        for feature in DISABLED_FEATURES:
            cmd += ["--disable", feature]
        cmd += ["-s", "workspace-write" if writable else "read-only"]
        if not writable:
            cmd += ["--ephemeral"]
        cmd += ["-C", str(cwd), "--skip-git-repo-check", "--json", "-o", str(answer_path)]
        if schema is not None:
            cmd += ["--output-schema", str(schema_path)]
        if spec.resume_from:
            cmd += ["resume", spec.resume_from]
        cmd += [spec.prompt]
    elif spec.engine == "gemini":
        # Deny mutations explicitly; do not rely on the experimental plan mode.
        policy = attempt_dir / "gemini-policy.toml"
        denied = ["run_shell_command", "write_file", "replace", "activate_skill", "delegate_to_agent"]
        if writable:
            denied = ["activate_skill", "delegate_to_agent"]
        policy_body = '[[rule]]\ntoolName = ' + json.dumps(denied) + '\ndecision = "deny"\npriority = 999\n'
        if not writable:
            policy_body += ('\n[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 990\n'
                            '\n[[rule]]\ntoolName = ["read_file", "read_many_files", "list_directory", "glob", "grep_search"]\n'
                            'decision = "allow"\npriority = 999\n')
        policy.write_text(policy_body, encoding="utf-8")
        prompt = spec.prompt
        if schema is not None:
            prompt += "\nReturn only JSON matching this schema:\n" + json.dumps(schema, ensure_ascii=False)
        cmd = cli + ["-p", prompt, "--output-format", "json", "--model", model,
                     "--approval-mode", "auto_edit" if writable else "default", "--policy", str(policy)]
        if writable:
            cmd += ["--sandbox"]
        if spec.resume_from:
            cmd += ["--resume", spec.resume_from]
    else:
        cmd = cli + ["--profile", "headless", "--permission-mode",
                     "workspace-write" if writable else "read-only", "--approval-policy", "never", "-"]
        if spec.resume_from:
            raise ValueError("DSH adapter does not support session resume")
    return cmd, cwd, env


def validate_schema_definition(schema):
    import jsonschema
    # Validate refs through the same offline guard, without assuming an instance.
    try:
        validate_schema(None, schema)
    except jsonschema.ValidationError:
        pass
