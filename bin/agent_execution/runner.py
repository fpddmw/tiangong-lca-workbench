"""Capture one engine attempt; only the parent publishes the status receipt."""
from pathlib import Path
from datetime import datetime, timezone
import json
import math
import subprocess
import time

from execution_lease import atomic_json
from ._common import inside, json_bytes, read_json, sha256, task_run_dir, validate_schema
from .adapters import DEFAULT_MODELS, build_engine_command
from .models import AttemptResult, AttemptSpec


def parse_usage(events):
    totals = {}
    for line in events.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(event, dict) or event.get("type") != "turn.completed":
            continue
        usage = event.get("usage", {})
        if isinstance(usage, dict):
            for key, value in usage.items():
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    totals[key] = totals.get(key, 0) + value
    return totals


def _decode(value):
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else (value or "")


def _answer_from_stdout(stdout):
    try:
        value = json.loads(stdout)
        if isinstance(value, dict) and value.get("error"):
            raise ValueError("Engine returned an error response")
        if isinstance(value, dict) and "response" in value:
            return json.loads(value["response"]) if isinstance(value["response"], str) else value["response"]
        if not isinstance(value, dict) or value.get("type") not in (
                "thread.started", "turn.started", "turn.completed", "turn.failed", "item.started",
                "item.updated", "item.completed", "answer", "result", "error"):
            return value
    except json.JSONDecodeError:
        pass
    for line in reversed(stdout.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        item = event.get("item", {})
        if event.get("type") == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message":
            return json.loads(item["text"])
        if event.get("type") in ("answer", "result"):
            value = event.get("answer", event.get("result"))
            return json.loads(value) if isinstance(value, str) else value
    raise ValueError("Missing or invalid JSON answer")


def run_attempt(root: Path, spec: AttemptSpec, *, runner=subprocess.run, monotonic=time.monotonic) -> AttemptResult:
    if isinstance(spec.timeout_s, bool) or not isinstance(spec.timeout_s, (int, float)) or not math.isfinite(spec.timeout_s) or spec.timeout_s <= 0:
        raise ValueError("timeout_s must be a positive finite number")
    run_dir = task_run_dir(root, spec.task_id)
    attempts = inside(run_dir, run_dir / "attempts")
    attempts.mkdir(parents=True, exist_ok=True)
    # Exclusive mkdir is the allocation lock: racing parents retry the next slot.
    number = max((int(p.name) for p in attempts.iterdir() if p.name.isdigit()), default=0) + 1
    while True:
        attempt_dir = inside(run_dir, attempts / f"{number:03d}")
        try:
            attempt_dir.mkdir()
            break
        except FileExistsError:
            number += 1
    prompt = spec.prompt.encode("utf-8")
    (attempt_dir / "prompt.txt").write_bytes(prompt)
    atomic_json(attempt_dir / "input-manifest.json", spec.input_manifest)
    result = AttemptResult(attempt_dir, 1, input_sha256=sha256(json_bytes(spec.input_manifest)),
                           prompt_sha256=sha256(prompt), engine=spec.engine, pool=spec.pool,
                           model=spec.model or DEFAULT_MODELS.get(spec.engine))
    answer_path = attempt_dir / "answer.json"
    started = monotonic()
    stdout, stderr = "", ""
    expected_schema_sha = None
    try:
        cmd, cwd, env = build_engine_command(root, spec, attempt_dir, answer_path)
        schema_path = attempt_dir / "output-schema.json"
        if schema_path.is_file():
            expected_schema_sha = sha256(schema_path.read_bytes())
        stdin = spec.prompt if spec.engine == "dsh" else None
        if spec.engine == "dsh" and spec.output_schema is not None:
            stdin += "\nReturn only JSON matching:\n" + (attempt_dir / "output-schema.json").read_text(encoding="utf-8")
        completed = runner(cmd, cwd=cwd, env=env, input=stdin, capture_output=True,
                           text=True, timeout=spec.timeout_s, check=False)
        result.returncode = completed.returncode
        stdout, stderr = _decode(completed.stdout), _decode(completed.stderr)
        if result.returncode:
            result.errors.append(f"Engine exited with code {result.returncode}")
    except subprocess.TimeoutExpired as exc:
        result.returncode = 124
        stdout, stderr = _decode(exc.stdout), _decode(exc.stderr)
        result.errors.append("Engine timeout")
    except Exception as exc:
        result.errors.append(f"Engine dispatch failed: {exc}")
    result.elapsed_s = max(0, monotonic() - started)
    for filename, body in (("events.jsonl", stdout), ("stderr.txt", stderr)):
        path = attempt_dir / filename
        # Replace a child-created link instead of following it outside the attempt.
        if path.is_symlink():
            path.unlink()
            result.errors.append(f"Child replaced {filename} with a symlink")
        path.write_text(body, encoding="utf-8")
    result.usage = parse_usage(stdout)
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
            if isinstance(event, dict) and event.get("type") in ("thread.started", "session"):
                result.session_id = event.get("thread_id", event.get("sessionId"))
        except ValueError:
            pass
    try:
        inside(attempt_dir, answer_path)
        if not answer_path.exists():
            atomic_json(answer_path, _answer_from_stdout(stdout))
        raw = answer_path.read_bytes()
        result.answer_sha256 = sha256(raw)
        result.answer = read_json(answer_path)
        schema_path = attempt_dir / "output-schema.json"
        inside(attempt_dir, schema_path)
        if (sha256(schema_path.read_bytes()) if schema_path.is_file() else None) != expected_schema_sha:
            raise ValueError("Output schema changed during engine execution")
        if expected_schema_sha is not None:
            validate_schema(result.answer, read_json(schema_path))
    except Exception as exc:
        # Capture invalid replies and schema errors as data, preserving raw bytes.
        result.errors.append(f"Answer validation failed: {exc}")
    schema_path = attempt_dir / "output-schema.json"
    if schema_path.is_symlink():
        schema_path.unlink()
        result.errors.append("Child replaced output schema with a symlink")
    status = {"schema": "tiangong-lca-workbench.attempt.v1", "task_id": spec.task_id,
              "role": spec.role, "engine": spec.engine, "pool": spec.pool, "model": result.model,
              "reasoning_effort": spec.reasoning_effort, "returncode": result.returncode,
              "ok": result.ok, "errors": result.errors, "elapsed_s": result.elapsed_s,
              "usage": result.usage, "input_sha256": result.input_sha256,
              "prompt_sha256": result.prompt_sha256, "answer_sha256": result.answer_sha256,
              "session_id": result.session_id, "output_schema": "output-schema.json" if schema_path.is_file() else None,
              "schema_sha256": expected_schema_sha,
              "updated_at": datetime.now(timezone.utc).isoformat()}
    # The child is never trusted to publish its own success receipt.
    atomic_json(attempt_dir / "status.json", status)
    return result
