#!/usr/bin/env python3
"""Unified, idempotent single-card and serial-batch state=0 persistence & close runner."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
from functools import wraps
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from check_package_closure import check_package_closure  # noqa: E402
from dataset_checks.content_hygiene import (  # noqa: E402
    CANONICAL_INITIAL_VERSION,
    check_source_citation_waf_warnings,
)
from demand import _load_dotenv  # noqa: E402
from demand_archive import demand_path  # noqa: E402
from env_run import load_accounts_config, read_env, resolve_role_account  # noqa: E402
from execution_lease import ExecutionBusy, FileLock, atomic_json  # noqa: E402
from work_modes import is_package_managed_item  # noqa: E402
from workbench_safety.snapshot_gate import verify_review_snapshot_binding, SnapshotGateError  # noqa: E402
from workbench_safety.write_journal import (  # noqa: E402
    load_journal, record_step, mark_pending_reconcile, has_pending_reconcile,
)

SCHEMA = "tiangong-lca-workbench.persist-card.v1"
NON_CANDIDATE_TOKENS = (
    "request",
    "readback",
    "receipt",
    "validation",
    "meta",
    "references",
    "summary",
    "closure-report",
)
TRANSIENT_READONLY_ERROR_CODES = frozenset(
    {
        "DATASET_READ_FAILED",
        "REFERENCE_CHECK_FAILED",
        "PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED",
        "AUTH_IDENTITY_REMOTE_REQUEST_FAILED",
        "SUPABASE_OAUTH_REFRESH_UNAVAILABLE",
        "SUPABASE_OAUTH_SESSION_CHANGED",
        "STATE_LOCK_TIMEOUT",
        "SERVICE_UNAVAILABLE",
        "TIMEOUT",
        "ETIMEDOUT",
        "ECONNRESET",
    }
)
PRE_DISPATCH_AUTH_ERROR_CODES = frozenset(
    {
        "AUTH_IDENTITY_REMOTE_REQUEST_FAILED",
        "SUPABASE_OAUTH_REFRESH_UNAVAILABLE",
        "SUPABASE_OAUTH_SESSION_CHANGED",
    }
)
PRE_DISPATCH_LOOKUP_ERROR_CODES = frozenset(
    {
        "PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED",
        "DATASET_READ_FAILED",
        "STATE_LOCK_TIMEOUT",
    }
)


class PersistCardError(RuntimeError):
    """Deterministic or exhausted failure during card validation, persistence, or close."""


class PersistReconcileRequiredError(PersistCardError):
    """Partial or unknown effects must be reconciled before the card can be replayed."""


class PersistWriteUnknownError(PersistReconcileRequiredError):
    """Remote write outcome is unknown; NEVER replay automatically."""


def _persist_delivery_dir(root: Path, run_dir: Path, close_doc: dict | None = None) -> Path:
    outcome = (close_doc or {}).get("outcome") or {}
    reported = outcome.get("delivery_dir") or (close_doc or {}).get("archived_to")
    if reported:
        directory = demand_path(root, root / reported)
        if directory.is_dir():
            return directory
    if run_dir.is_dir():
        return run_dir

    archive = root / "workspace/archive"
    cards = [archive / bucket / run_dir.name for bucket in ("draft-saved", "completed", "abandoned")]
    candidates = [path for card in cards for path in (card, *sorted((card / "runs").glob("*")))]
    receipt_id = outcome.get("receipt_id")
    if receipt_id:
        for path in candidates:
            receipt = path / ".outcomes" / f"{receipt_id}.json"
            if receipt.is_file():
                return demand_path(root, path)
    journaled = [path for path in candidates if (path / "receipts/persist-journal.json").is_file()]
    if len(journaled) == 1:
        return demand_path(root, journaled[0])
    if close_doc is not None:
        raise PersistCardError(f"{run_dir.name} confirmed close has no unambiguous persistence directory")
    return run_dir


def _journaled_persistence(method):
    @wraps(method)
    def guarded(self, demand_id, *args, **kwargs):
        run_dir = self.root / "workspace/runs" / demand_id
        if has_pending_reconcile(run_dir):
            raise PersistReconcileRequiredError(f"{demand_id} has pending_reconcile; inspect original effects before replay")
        start = len(load_journal(run_dir).get("history", []))
        try:
            return method(self, demand_id, *args, **kwargs)
        except Exception as exc:
            # close may already have archived the run before its response failed.
            journal_dir = _persist_delivery_dir(self.root, run_dir)
            doc = load_journal(journal_dir)
            events = doc.get("history", [])[start:]
            latest = {e["step"]: e for e in events}
            mutated = any(e["step"] in ("source_create", "flow_create", "process_create")
                          and e["status"] in ("in_progress", "succeeded")
                          and not (e.get("detail") or {}).get("reused") for e in latest.values())
            pending = isinstance(exc, PersistReconcileRequiredError) or mutated or has_pending_reconcile(journal_dir)
            if pending:
                step = events[-1]["step"] if events else "preflight"
                mark_pending_reconcile(journal_dir, step, str(exc))
            if events:
                record_step(journal_dir, events[-1]["step"], "failed", {"reason": str(exc)})
            if pending:
                if isinstance(exc, PersistReconcileRequiredError):
                    raise
                raise PersistReconcileRequiredError(f"{demand_id} partial remote persistence requires reconciliation: {exc}") from exc
            raise
    return guarded


def _default_python(root: Path) -> str:
    venv_py = root / ".venv" / "bin" / "python"
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable


def _read_env_map(root: Path) -> dict[str, str]:
    env_path = root / ".env"
    if env_path.is_file():
        try:
            return read_env(env_path)
        except ValueError:
            _load_dotenv(env_path)
    return {}


def _resolve_actor(root: Path, explicit: str | None) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    accounts, _ = load_accounts_config(root)
    actor = str(resolve_role_account(accounts, "editor").get("user_id") or "").strip()
    if not actor:
        raise PersistCardError("Editor user_id missing in .control/accounts(.local).json")
    return actor


def _normalize_env_origin(raw: str) -> str:
    stripped = (raw or "").strip().rstrip("/")
    if not stripped:
        return ""
    parsed = urlsplit(stripped)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return stripped


def _resolve_env_url(root: Path, env_map: dict[str, str], explicit: str | None) -> str:
    if explicit and explicit.strip():
        return _normalize_env_origin(explicit)
    val = str(env_map.get("TIANGONG_LCA_API_BASE_URL") or os.environ.get("TIANGONG_LCA_API_BASE_URL") or "").strip()
    if val:
        return _normalize_env_origin(val)
    try:
        accounts, _ = load_accounts_config(root)
    except (OSError, ValueError):
        accounts = {}
    pref = str(accounts.get("project_ref") or "").strip()
    if pref and not pref.startswith("<"):
        return f"https://{pref}.supabase.co"
    raise PersistCardError("Missing TIANGONG_LCA_API_BASE_URL or project_ref (pass --expected-env or set in .env)")


def _resolve_assignee_arg(env_map: dict[str, str], explicit: str | None) -> str | None:
    if explicit and explicit.strip():
        return explicit.strip()
    val = str(env_map.get("DEMAND_ASSIGNEE") or os.environ.get("DEMAND_ASSIGNEE") or "").strip()
    return val or None


def _parse_json_maybe(text: str) -> dict[str, Any] | None:
    stripped = (text or "").strip()
    if not stripped or not stripped.startswith("{"):
        return None
    try:
        parsed = json.loads(stripped)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _extract_error_code_and_outcome(res: subprocess.CompletedProcess[str]) -> tuple[str, str, str]:
    for stream in (res.stdout, res.stderr):
        doc = _parse_json_maybe(stream)
        if not doc:
            continue
        err = doc.get("error")
        err_code = ""
        err_msg = ""
        if isinstance(err, dict):
            err_code = str(err.get("code") or "").strip()
            err_msg = str(err.get("message") or "").strip()
        elif isinstance(err, str):
            err_code = err.strip()
            err_msg = str(doc.get("message") or "").strip()
        outcome = str(doc.get("outcome") or "").strip()
        if err_code or outcome:
            return err_code, outcome, err_msg
    return "", "", ""


def _is_transient_readonly_failure(res: subprocess.CompletedProcess[str]) -> bool:
    err_code, _, err_msg = _extract_error_code_and_outcome(res)
    if err_code in TRANSIENT_READONLY_ERROR_CODES:
        return True
    if "timed out" in err_msg.lower():
        return True
    if not err_code:
        # Process crashed without structured JSON (e.g. wrapper timeout / empty stdout)
        stderr_lower = (res.stderr or "").lower()
        if "timed out" in stderr_lower or "econnreset" in stderr_lower:
            return True
    return False


def _is_write_outcome_unknown(res: subprocess.CompletedProcess[str]) -> bool:
    err_code, outcome, _ = _extract_error_code_and_outcome(res)
    if err_code == "WRITE_OUTCOME_UNKNOWN" or outcome == "write_outcome_unknown":
        return True
    for stream in (res.stdout, res.stderr):
        doc = _parse_json_maybe(stream)
        if doc and str(doc.get("status") or "").strip().lower() == "unknown":
            return True
    return False


def _is_pre_dispatch_auth_failure(res: subprocess.CompletedProcess[str]) -> bool:
    if _is_write_outcome_unknown(res):
        return False
    err_code, outcome, _ = _extract_error_code_and_outcome(res)
    return err_code in PRE_DISPATCH_AUTH_ERROR_CODES and outcome == "authentication"


def _is_pre_dispatch_reference_check_failure(res: subprocess.CompletedProcess[str]) -> bool:
    if _is_write_outcome_unknown(res):
        return False
    err_code, outcome, err_msg = _extract_error_code_and_outcome(res)
    if err_code != "REFERENCE_CHECK_FAILED" or outcome != "precondition":
        return False
    return "no mutation was dispatched" in err_msg.lower()


def _is_pre_dispatch_lookup_failure(res: subprocess.CompletedProcess[str]) -> bool:
    if _is_write_outcome_unknown(res):
        return False
    err_code, outcome, _ = _extract_error_code_and_outcome(res)
    if err_code not in PRE_DISPATCH_LOOKUP_ERROR_CODES or outcome == "service_rejected":
        return False
    if err_code == "STATE_LOCK_TIMEOUT":
        return outcome in ("service", "precondition", "authentication", "")
    return outcome in ("service", "")


def _extract_auth_actor(doc: dict[str, Any]) -> tuple[str, str, str]:
    data = doc.get("data") if isinstance(doc.get("data"), dict) else {}
    receipt = data.get("receipt") if isinstance(data.get("receipt"), dict) else {}
    if receipt:
        status = str(receipt.get("status") or "").strip()
        live = receipt.get("live") if isinstance(receipt.get("live"), dict) else {}
        ident = live.get("identity") if isinstance(live.get("identity"), dict) else receipt.get("identity")
        session = live.get("session") if isinstance(live.get("session"), dict) else receipt.get("session")
        actor_id = str((ident or {}).get("user_id") or "").strip()
        expires = str((session or {}).get("expires_at_utc") or "").strip()
        if actor_id:
            return actor_id, status, expires
    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    actor = context.get("actor")
    actor_id = ""
    if isinstance(actor, dict):
        actor_id = str(actor.get("id") or actor.get("user_id") or "").strip()
    elif isinstance(actor, str):
        actor_id = actor.strip()
    if actor_id:
        outcome = str(doc.get("outcome") or "").strip()
        status = "passed" if outcome in ("identity_verified", "passed") else outcome
        return actor_id, status, ""
    return "", "", ""


def _validation_root(doc: dict[str, Any]) -> dict[str, Any]:
    data = doc.get("data")
    if isinstance(data, dict) and isinstance(data.get("validation"), dict):
        return data["validation"]
    return doc


def _extract_dataset_identity(doc: dict[str, Any], kind: str) -> tuple[str, str]:
    root_map = {
        "source": ("sourceDataSet", "sourceInformation"),
        "flow": ("flowDataSet", "flowInformation"),
        "process": ("processDataSet", "processInformation"),
    }
    root_key, info_key = root_map[kind]
    body = doc.get(root_key) if isinstance(doc.get(root_key), dict) else {}
    info = body.get(info_key) if isinstance(body.get(info_key), dict) else {}
    dsi = info.get("dataSetInformation") if isinstance(info.get("dataSetInformation"), dict) else {}
    admin = body.get("administrativeInformation") if isinstance(body.get("administrativeInformation"), dict) else {}
    pub = admin.get("publicationAndOwnership") if isinstance(admin.get("publicationAndOwnership"), dict) else {}
    uid = str(dsi.get("common:UUID") or dsi.get("UUID") or "").strip().lower()
    ver = str(pub.get("common:dataSetVersion") or pub.get("dataSetVersion") or "").strip()
    return uid, ver


def _extract_flow_unit_and_type(doc: dict[str, Any]) -> tuple[str, str, str, str]:
    fds = doc.get("flowDataSet") if isinstance(doc.get("flowDataSet"), dict) else {}
    info = fds.get("flowInformation") if isinstance(fds.get("flowInformation"), dict) else {}
    dsi = info.get("dataSetInformation") if isinstance(info.get("dataSetInformation"), dict) else {}
    name = dsi.get("name") if isinstance(dsi.get("name"), dict) else {}
    base_name = name.get("baseName")
    name_zh, name_en = "", ""
    if isinstance(base_name, list):
        for entry in base_name:
            if isinstance(entry, dict):
                lang = str(entry.get("@xml:lang") or "").strip()
                txt = str(entry.get("#text") or "").strip()
                if lang == "zh":
                    name_zh = txt
                elif lang == "en":
                    name_en = txt
    mod = fds.get("modellingAndValidation") if isinstance(fds.get("modellingAndValidation"), dict) else {}
    lci = mod.get("LCIMethod") if isinstance(mod.get("LCIMethod"), dict) else {}
    flow_type = str(lci.get("typeOfDataSet") or "Product flow").strip()

    unit = str(doc.get("ref_unit") or "").strip()
    if not unit:
        from check_package_closure import _extract_tidas_flow_ref_unit  # local import reuse
        unit = _extract_tidas_flow_ref_unit(fds)
    return unit, flow_type, name_zh, name_en


def discover_process_candidates(run_dir: Path) -> list[Path]:
    """Return non-auxiliary process_<uuid>.json candidate paths, preferring valid processDataSet wrappers."""
    cands = [
        p
        for p in sorted(run_dir.glob("process_*.json"))
        if "-" in p.stem and not any(tok in p.name.lower() for tok in NON_CANDIDATE_TOKENS)
    ]
    with_wrapper: list[Path] = []
    for cand in cands:
        try:
            doc = json.loads(cand.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(doc, dict) and isinstance(doc.get("processDataSet"), dict):
            with_wrapper.append(cand)
    return with_wrapper or cands


def discover_card_datasets(run_dir: Path) -> dict[str, Path | None]:
    def _pick(prefix: str, *, required: bool) -> Path | None:
        cands = [
            p
            for p in sorted(run_dir.glob(f"{prefix}_*.json"))
            if "-" in p.stem and not any(tok in p.name.lower() for tok in NON_CANDIDATE_TOKENS)
        ]
        if required and len(cands) != 1:
            raise PersistCardError(f"Expected exactly 1 {prefix}_<uuid>.json in {run_dir}, found {len(cands)}: {cands}")
        if not required and len(cands) > 1:
            raise PersistCardError(f"Expected at most 1 {prefix}_<uuid>.json in {run_dir}, found {len(cands)}: {cands}")
        return cands[0] if cands else None

    return {
        "source": _pick("source", required=True),
        "flow": _pick("flow", required=False),
        "process": _pick("process", required=True),
    }


def _resolve_reference_documents(root: Path, run_dir: Path, explicit: Path | None) -> Path | None:
    if explicit is not None:
        if not explicit.exists():
            raise PersistCardError(f"Reference documents path not found: {explicit}")
        return explicit.resolve()
    for cand in (run_dir / "reference-documents.json", root / "workspace" / "sources" / run_dir.name / "reference-documents.json"):
        if cand.is_file():
            return cand.resolve()
    return None


class CardPersister:
    """Orchestrate preflight, idempotent state=0 persistence, readback, validation, and close."""

    def __init__(
        self,
        root: Path,
        *,
        expected_actor: str | None = None,
        expected_env: str | None = None,
        assignee: str | None = None,
        adapter: str | None = None,
        board: str | None = None,
        python_bin: str | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        remote_lock_enabled: bool = True,
        remote_lock_timeout_seconds: float = 600.0,
        remote_lock_poll_seconds: float = 0.5,
        require_snapshot_verdict: bool = False,
        lock_mode: str = "target",
    ) -> None:
        if lock_mode not in ("target", "actor"):
            raise ValueError("lock_mode must be target or actor")
        self.lock_mode = lock_mode
        self.require_snapshot_verdict = require_snapshot_verdict
        if remote_lock_timeout_seconds < 0:
            raise ValueError("remote_lock_timeout_seconds must be >= 0")
        if remote_lock_poll_seconds <= 0:
            raise ValueError("remote_lock_poll_seconds must be > 0")
        self.root = root.resolve()
        self.env_map = _read_env_map(self.root)
        self.expected_actor = _resolve_actor(self.root, expected_actor)
        self.expected_env = _resolve_env_url(self.root, self.env_map, expected_env)
        self.assignee = _resolve_assignee_arg(self.env_map, assignee)
        self.adapter = adapter
        self.board = board
        self.python_bin = python_bin or _default_python(self.root)
        launch_cand = self.root / "bin" / "launch.py"
        demand_cand = self.root / "bin" / "demand.py"
        self.launch_script = str(launch_cand if launch_cand.is_file() else (BIN_DIR / "launch.py"))
        self.demand_script = str(demand_cand if demand_cand.is_file() else (BIN_DIR / "demand.py"))
        self._runner = runner or subprocess.run
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self.remote_lock_enabled = remote_lock_enabled
        self.remote_lock_timeout_seconds = float(remote_lock_timeout_seconds)
        self.remote_lock_poll_seconds = float(remote_lock_poll_seconds)
        self._remote_lock_depth = 0

    @contextmanager
    def _remote_persist_lock(self) -> Iterator[None]:
        """Serialize remote TianGong CLI auth/validate/create calls across local sessions."""
        if not self.remote_lock_enabled or self._remote_lock_depth > 0:
            self._remote_lock_depth += 1
            try:
                yield
            finally:
                self._remote_lock_depth -= 1
            return

        lock = FileLock(self.root, ["remote-persist", self.expected_env, self.expected_actor])
        deadline = self._monotonic() + self.remote_lock_timeout_seconds
        while True:
            try:
                lock.__enter__()
                break
            except ExecutionBusy as exc:
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    raise PersistCardError(
                        f"Timed out after {self.remote_lock_timeout_seconds}s waiting for local remote-persist lock "
                        f"({lock.path}) for actor={self.expected_actor} env={self.expected_env}."
                    ) from exc
                self._sleep(min(self.remote_lock_poll_seconds, remaining))
        self._remote_lock_depth += 1
        try:
            yield
        finally:
            self._remote_lock_depth -= 1
            lock.__exit__(None, None, None)

    def _exec(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return self._runner(cmd, capture_output=True, text=True, cwd=str(self.root), check=False)

    @contextmanager
    def _acquire_target_locks(self, targets: list[tuple[str, str, str]]) -> Iterator[None]:
        if not self.remote_lock_enabled:
            yield
            return
        with ExitStack() as stack:
            deadline = self._monotonic() + self.remote_lock_timeout_seconds
            for kind, uid, ver in sorted(set(targets)):
                lock = FileLock(self.root, ["target-lock", self.expected_env, f"{kind}:{uid}@{ver}"])
                while True:
                    try:
                        lock.__enter__()
                        break
                    except ExecutionBusy as exc:
                        remaining = deadline - self._monotonic()
                        if remaining <= 0:
                            raise PersistCardError(f"Timed out waiting for target-lock ({lock.path})") from exc
                        self._sleep(min(self.remote_lock_poll_seconds, remaining))
                stack.callback(lock.__exit__, None, None, None)
            yield

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._exec([self.python_bin, self.launch_script, "--role", "editor", "cli", *args])

    def run_demand(self, *args: str) -> subprocess.CompletedProcess[str]:
        cmd = [self.python_bin, self.demand_script, "--root", str(self.root)]
        if self.adapter:
            cmd.extend(["--adapter", self.adapter])
        if self.board:
            cmd.extend(["--board", self.board])
        cmd.extend(args)
        return self._exec(cmd)

    def run_cli_readonly_with_retry(self, *args: str, attempts: int = 5) -> subprocess.CompletedProcess[str]:
        res: subprocess.CompletedProcess[str] | None = None
        for attempt in range(attempts):
            res = self.run_cli(*args)
            if res.returncode == 0 or not _is_transient_readonly_failure(res) or attempt + 1 >= attempts:
                return res
            self._sleep(min(20.0, 4.0 * (attempt + 1)))
        assert res is not None
        return res

    def run_cli_create_with_pre_dispatch_retry(
        self, *args: str, attempts: int = 5, max_pre_ref_retries: int = 2
    ) -> subprocess.CompletedProcess[str]:
        """Retry formal dataset create only on explicit pre-dispatch validation/auth errors; never replay unknown writes."""
        res: subprocess.CompletedProcess[str] | None = None
        pre_ref_retries = 0
        for attempt in range(attempts):
            res = self.run_cli(*args)
            if _is_write_outcome_unknown(res):
                raise PersistWriteUnknownError(
                    f"Remote create returned WRITE_OUTCOME_UNKNOWN; NEVER replay blindly: {res.stdout}\n{res.stderr}"
                )
            if res.returncode == 0:
                return res
            if attempt + 1 >= attempts:
                return res
            if _is_pre_dispatch_auth_failure(res) or _is_pre_dispatch_lookup_failure(res):
                self._sleep(min(20.0, 5.0 * (attempt + 1)))
                continue
            if _is_pre_dispatch_reference_check_failure(res) and pre_ref_retries < max_pre_ref_retries:
                pre_ref_retries += 1
                self._sleep(min(20.0, 5.0 * (attempt + 1)))
                continue
            return res
        assert res is not None
        return res

    def run_cli_create_with_auth_retry(self, *args: str, attempts: int = 5) -> subprocess.CompletedProcess[str]:
        return self.run_cli_create_with_pre_dispatch_retry(*args, attempts=attempts)

    def run_demand_close_with_retry(self, args: list[str], *, attempts: int = 4) -> subprocess.CompletedProcess[str]:
        res: subprocess.CompletedProcess[str] | None = None
        for attempt in range(attempts):
            res = self.run_demand(*args)
            if res.returncode == 0:
                return res
            err_code, _, err_msg = _extract_error_code_and_outcome(res)
            if err_code == "DemandEffectUnknownError" or "DemandEffectUnknownError" in (res.stderr or ""):
                raise PersistWriteUnknownError(
                    f"demand.py close returned DemandEffectUnknownError; inspect board state before retrying: {res.stderr}"
                )
            if err_code == "DemandError" and ("timed out" in err_msg.lower() or "network" in err_msg.lower()) and attempt + 1 < attempts:
                self._sleep(min(20.0, 5.0 * (attempt + 1)))
                continue
            return res
        assert res is not None
        return res

    def ensure_auth(self, *, attempts: int = 6) -> dict[str, Any]:
        last_err = ""
        for attempt in range(attempts):
            with self._remote_persist_lock():
                for cmd in (("auth", "doctor-auth", "--json"), ("auth", "whoami", "--json")):
                    res = self.run_cli(*cmd)
                    doc = _parse_json_maybe(res.stdout)
                    if res.returncode == 0 and doc:
                        actor_id, status, expires = _extract_auth_actor(doc)
                        if actor_id == self.expected_actor and status == "passed":
                            return {"actor": actor_id, "status": status, "expires_at_utc": expires, "via": cmd[1]}
                        last_err = f"Auth mismatch via {cmd[1]}: actor={actor_id!r}, status={status!r}"
                    else:
                        last_err = f"{cmd[1]} exit={res.returncode}: {res.stdout}\n{res.stderr}"
            if attempt + 1 < attempts:
                self._sleep(min(15.0, 3.0 * (attempt + 1)))
        raise PersistCardError(f"Authentication verification failed after {attempts} attempts: {last_err}")

    def _refresh_conflicting_ref_flows(
        self,
        *,
        ref_docs: Path,
        issues: list[dict[str, Any]],
        pending_missing: set[tuple[str, str]],
        rcpt_dir: Path,
    ) -> bool:
        targets: list[tuple[str, str]] = []
        for iss in issues:
            if iss.get("code") != "flow_reference_evidence_conflict":
                continue
            params = iss.get("params") if isinstance(iss.get("params"), dict) else {}
            uid = str(params.get("uuid") or "").strip().lower()
            ver = str(params.get("version") or "").strip()
            if uid and ver and ("flows", uid) not in pending_missing and (uid, ver) not in targets:
                targets.append((uid, ver))
        if not targets or not ref_docs.is_file():
            return False

        raw = json.loads(ref_docs.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("documents"), list):
            rows = list(raw["documents"])
            container: str | None = "documents"
        elif isinstance(raw, dict) and isinstance(raw.get("rows"), list):
            rows = list(raw["rows"])
            container = "rows"
        elif isinstance(raw, list):
            rows = list(raw)
            container = None
        else:
            return False

        updated_any = False
        for uid, ver in targets:
            tmp_flow = (rcpt_dir / f".refresh-flow-{uid}.json").resolve()
            tmp_flow.unlink(missing_ok=True)
            r_get = self.run_cli_readonly_with_retry(
                "dataset", "flow", "get", "--id", uid, "--version", ver, "--output", str(tmp_flow), "--force", "--json"
            )
            if r_get.returncode != 0 or not tmp_flow.is_file():
                tmp_flow.unlink(missing_ok=True)
                continue
            fresh_doc = json.loads(tmp_flow.read_text(encoding="utf-8"))
            tmp_flow.unlink(missing_ok=True)
            replaced = False
            for idx, entry in enumerate(rows):
                if not isinstance(entry, dict):
                    continue
                eu, ev = _extract_dataset_identity(entry, "flow")
                if eu == uid and (not ver or ev == ver):
                    rows[idx] = fresh_doc
                    replaced = True
            if not replaced:
                rows.append(fresh_doc)
            updated_any = True

        if not updated_any:
            return False
        new_payload: Any = {**raw, container: rows} if container else rows
        fd, tmp_name = tempfile.mkstemp(dir=str(ref_docs.parent), prefix=f".{ref_docs.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(new_payload, ensure_ascii=False, indent=2) + "\n")
            os.replace(tmp_name, ref_docs)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        return True

    def _preflight_online_references(
        self,
        *,
        demand_id: str,
        prc_path: Path,
        prc_rb_dir: Path,
        pending_missing: set[tuple[str, str]],
        ref_docs: Path | None,
        attempts: int = 4,
    ) -> dict[str, Any]:
        out_path = (prc_rb_dir / "process-preflight-online.json").resolve()
        cmd = [
            "dataset",
            "process",
            "validate",
            "--input",
            str(prc_path.resolve()),
            "--checks",
            "schema,business,references",
            "--output",
            str(out_path),
            "--force",
            "--json",
        ]
        if ref_docs is not None:
            cmd.extend(["--reference-documents", str(ref_docs.resolve())])

        last_err = ""
        refreshed_flows = False
        pending_flows = {uid for table, uid in pending_missing if table == "flows"}
        for attempt in range(attempts):
            out_path.unlink(missing_ok=True)
            res = self.run_cli(*cmd)
            raw_doc = None
            if out_path.is_file():
                raw_doc = _parse_json_maybe(out_path.read_text(encoding="utf-8"))
            if raw_doc is None:
                raw_doc = _parse_json_maybe(res.stdout)
                if raw_doc is not None:
                    out_path.write_text(json.dumps(raw_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            if raw_doc is not None:
                val = _validation_root(raw_doc)
                has_validation_body = isinstance(val.get("local"), dict) or isinstance(val.get("references"), dict)
                if not has_validation_body:
                    if _is_transient_readonly_failure(res) and attempt + 1 < attempts:
                        self._sleep(min(20.0, 5.0 * (attempt + 1)))
                        continue
                    last_err = f"exit={res.returncode}: {res.stdout}\n{res.stderr}"
                    break
                local_issues = (val.get("local") or {}).get("issue_count", 0)
                if local_issues != 0:
                    raise PersistCardError(f"{demand_id} preflight local validation failed: {json.dumps(val.get('local'), ensure_ascii=False)}")
                refs = val.get("references") or {}
                blockers = refs.get("blockers") or []
                bad_blockers = [
                    b
                    for b in blockers
                    if not (
                        b.get("code") == "missing_dataset"
                        and (str(b.get("table") or ""), str(b.get("id") or "").lower()) in pending_missing
                    )
                ]
                if bad_blockers:
                    if all(b.get("code") == "lookup_failed" for b in bad_blockers) and attempt + 1 < attempts:
                        self._sleep(min(20.0, 5.0 * (attempt + 1)))
                        continue
                    raise PersistCardError(
                        f"{demand_id} online reference preflight blocked BEFORE remote write: "
                        f"{json.dumps(bad_blockers, ensure_ascii=False)}"
                    )

                frn = val.get("flow_reference_names") or {}
                frn_issues = frn.get("issues") or []
                frn_status = frn.get("status")
                if frn.get("issue_count", 0) != 0 or (frn_status and frn_status != "passed"):
                    unresolved = [entry for entry in frn.get("coverage") or [] if entry.get("status") == "unresolved"]
                    if (
                        pending_flows
                        and frn_status in (None, "", "passed", "unresolved")
                        and (frn_issues or unresolved)
                        and all(
                            issue.get("code") == "flow_reference_evidence_unavailable"
                            and str((issue.get("params") or {}).get("uuid") or "").lower() in pending_flows
                            for issue in frn_issues
                        )
                        and all(str(entry.get("uuid") or "").lower() in pending_flows for entry in unresolved)
                    ):
                        return val
                    if (
                        not refreshed_flows
                        and ref_docs is not None
                        and attempt + 1 < attempts
                        and self._refresh_conflicting_ref_flows(
                            ref_docs=ref_docs,
                            issues=frn_issues,
                            pending_missing=pending_missing,
                            rcpt_dir=prc_rb_dir,
                        )
                    ):
                        refreshed_flows = True
                        continue
                    raise PersistCardError(
                        f"{demand_id} flow_reference_names preflight blocked BEFORE remote write: "
                        f"{json.dumps(frn, ensure_ascii=False)}"
                    )
                return val

            if _is_transient_readonly_failure(res) and attempt + 1 < attempts:
                self._sleep(min(20.0, 5.0 * (attempt + 1)))
                continue
            last_err = f"exit={res.returncode}: {res.stdout}\n{res.stderr}"
            break
        raise PersistCardError(f"{demand_id} preflight validate did not return structured JSON: {last_err}")

    def _persist_one_dataset(
        self,
        *,
        demand_id: str,
        kind: str,
        uid: str,
        version: str,
        content: dict[str, Any],
        rcpt_dir: Path,
        rb_dir: Path,
        dry_run_only: bool,
    ) -> dict[str, Any]:
        rb_path = (rb_dir / f"{kind}-readback.json").resolve()
        meta_path = (rcpt_dir / f"{kind}-get-meta.json").resolve()
        req_path = (rcpt_dir / f"{kind}-create-request.json").resolve()
        dry_path = (rcpt_dir / f"{kind}-create-dryrun.json").resolve()
        create_rcpt_path = (rcpt_dir / f"{kind}-create-receipt.json").resolve()
        run_dir = rcpt_dir.parent

        # 1. Check if identical state=0 dataset already exists remotely (idempotent reuse)
        r_chk = self.run_cli_readonly_with_retry(
            "dataset", kind, "get", "--id", uid, "--version", version, "--output", str(rb_path), "--force", "--json"
        )
        chk_doc = _parse_json_maybe(r_chk.stdout)
        if r_chk.returncode == 0 and chk_doc:
            subj = ((chk_doc.get("data") or {}).get("subject") or {})
            if subj.get("stateCode") == 0 and subj.get("owner") == self.expected_actor and rb_path.is_file():
                existing = json.loads(rb_path.read_text(encoding="utf-8"))
                if existing == content:
                    meta_path.write_text(r_chk.stdout, encoding="utf-8")
                    record_step(run_dir, f"{kind}_create", "succeeded", {"reused": True, "uuid": uid, "version": version})
                    record_step(run_dir, f"{kind}_readback", "succeeded", {"reused": True})
                    return {"uuid": uid, "version": version, "stateCode": 0, "reused": True, "readback_path": str(rb_path)}

        req_payload = {
            "expectedActor": self.expected_actor,
            "expectedEnvironment": self.expected_env,
            "id": uid,
            "version": version,
            "requestId": f"persist-card-{demand_id}-{kind}-create-v1",
            "content": content,
        }
        req_path.write_text(json.dumps(req_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        r_dry = self.run_cli_readonly_with_retry(
            "dataset", kind, "create", "--input", str(req_path), "--dry-run", "--json"
        )
        dry_path.write_text(r_dry.stdout, encoding="utf-8")
        if r_dry.returncode != 0:
            raise PersistCardError(f"{demand_id} {kind} create --dry-run failed: {r_dry.stdout}\n{r_dry.stderr}")

        if dry_run_only:
            record_step(run_dir, f"{kind}_create", "dry_run", {"uuid": uid, "version": version})
            record_step(run_dir, f"{kind}_readback", "skipped")
            return {"uuid": uid, "version": version, "stateCode": None, "reused": False, "dry_run_passed": True}

        record_step(run_dir, f"{kind}_create", "in_progress", {"uuid": uid, "version": version, "request": str(req_path)})
        try:
            r_create = self.run_cli_create_with_pre_dispatch_retry("dataset", kind, "create", "--input", str(req_path), "--json")
        except (OSError, subprocess.SubprocessError) as exc:
            raise PersistWriteUnknownError(f"{demand_id} {kind} create interrupted; inspect original request") from exc
        if r_create.returncode == 0:
            record_step(run_dir, f"{kind}_create", "succeeded", {"reused": False, "uuid": uid, "version": version})
        else:
            record_step(run_dir, f"{kind}_create", "failed", {"returncode": r_create.returncode})
        create_rcpt_path.write_text(r_create.stdout, encoding="utf-8")
        if r_create.returncode != 0:
            raise PersistCardError(f"{demand_id} {kind} create failed: {r_create.stdout}\n{r_create.stderr}")
        create_doc = _parse_json_maybe(r_create.stdout)
        if not create_doc or create_doc.get("data", {}).get("readback", {}).get("contentMatchesIntent") is not True:
            raise PersistCardError(f"{demand_id} {kind} create readback contentMatchesIntent != True: {r_create.stdout}")

        record_step(run_dir, f"{kind}_readback", "in_progress")
        r_get = self.run_cli_readonly_with_retry(
            "dataset", kind, "get", "--id", uid, "--version", version, "--output", str(rb_path), "--force", "--json"
        )
        meta_path.write_text(r_get.stdout, encoding="utf-8")
        if r_get.returncode != 0:
            raise PersistCardError(f"{demand_id} {kind} readback get failed: {r_get.stdout}\n{r_get.stderr}")
        get_doc = _parse_json_maybe(r_get.stdout)
        subj = ((get_doc or {}).get("data") or {}).get("subject") or {}
        if subj.get("id") != uid or subj.get("version") != version or subj.get("stateCode") != 0 or subj.get("owner") != self.expected_actor:
            raise PersistCardError(f"{demand_id} {kind} readback metadata mismatch: {subj}")
        if not rb_path.is_file() or json.loads(rb_path.read_text(encoding="utf-8")) != content:
            raise PersistCardError(f"{demand_id} {kind} full readback content mismatch")
        record_step(run_dir, f"{kind}_readback", "succeeded")
        return {"uuid": uid, "version": version, "stateCode": 0, "reused": False, "readback_path": str(rb_path)}

    def _append_telemetry_args(
        self,
        cmd: list[str],
        *,
        human_minutes: float | None = None,
        human_interventions: int | None = None,
        review_rounds: int | None = None,
        first_pass: str | None = None,
        host_profile: str | None = None,
        blocker_category: str | None = None,
        allow_package_override: bool = False,
        override_reason: str | None = None,
    ) -> list[str]:
        if human_minutes is not None:
            cmd.extend(["--human-minutes", str(human_minutes)])
        if human_interventions is not None:
            cmd.extend(["--human-interventions", str(human_interventions)])
        if review_rounds is not None:
            cmd.extend(["--review-rounds", str(review_rounds)])
        if first_pass is not None:
            cmd.extend(["--first-pass", str(first_pass).lower()])
        if host_profile:
            cmd.extend(["--host-profile", host_profile])
        if blocker_category:
            cmd.extend(["--blocker-category", blocker_category])
        if allow_package_override:
            cmd.extend(["--allow-package-override", "--override-reason", str(override_reason or "").strip()])
        return cmd

    @staticmethod
    def _validate_package_override(allow_package_override: bool, override_reason: str | None) -> str | None:
        if not allow_package_override:
            return None
        reason_clean = str(override_reason or "").strip()
        if not reason_clean:
            raise ValueError("Explicit --override-reason is required when using --allow-package-override")
        return reason_clean

    @_journaled_persistence
    def persist_buildable_card(
        self,
        demand_id: str,
        summary: str,
        *,
        reference_documents: Path | None = None,
        overlay: Path | None = None,
        allow_revision: bool = False,
        strict_waf: bool = False,
        dry_run_only: bool = False,
        human_minutes: float | None = None,
        human_interventions: int | None = None,
        review_rounds: int | None = None,
        first_pass: str | None = None,
        host_profile: str | None = None,
        blocker_category: str | None = None,
        allow_package_override: bool = False,
        override_reason: str | None = None,
        require_snapshot_verdict: bool = False,
    ) -> dict[str, Any]:
        override_clean = self._validate_package_override(allow_package_override, override_reason)
        run_dir = (self.root / "workspace" / "runs" / demand_id).resolve()
        if not (run_dir / "demand.json").is_file():
            raise PersistCardError(f"Missing {run_dir / 'demand.json'}")
        demand_meta = json.loads((run_dir / "demand.json").read_text(encoding="utf-8"))
        if (is_package_managed_item(demand_meta) or demand_meta.get("package_managed") is True) and not allow_package_override:
            raise PersistCardError(f"{demand_id} is package-managed; pass --allow-package-override with --override-reason to persist via card runner")
        record_step(run_dir, "preflight", "in_progress")

        candidate_dir = run_dir
        snapshot_files = None
        verdict_path = run_dir / "review-verdict.json"
        verdict = json.loads(verdict_path.read_text(encoding="utf-8")) if verdict_path.is_file() else {}
        if self.require_snapshot_verdict or require_snapshot_verdict or "snapshot_sha256" in verdict:
            try:
                verified = verify_review_snapshot_binding(run_dir)
            except SnapshotGateError as exc:
                raise PersistCardError(str(exc)) from exc
            candidate_dir = Path(verified["snapshot_dir"])
            snapshot_files = {f["snapshot_path"]: f["sha256"] for f in verified["files"]}
        paths = discover_card_datasets(candidate_dir)
        src_path = paths["source"]
        flow_path = paths["flow"]
        prc_path = paths["process"]
        assert src_path is not None and prc_path is not None

        def read_candidate(path):
            raw = path.read_bytes()
            if snapshot_files is not None:
                if path.is_symlink() or hashlib.sha256(raw).hexdigest() != snapshot_files.get(path.name):
                    raise PersistCardError(f"Candidate differs from reviewed snapshot: {path.name}")
            return json.loads(raw)

        sdata = read_candidate(src_path)
        pdata = read_candidate(prc_path)
        fdata = read_candidate(flow_path) if flow_path is not None else None

        suid, sver = _extract_dataset_identity(sdata, "source")
        puid, pver = _extract_dataset_identity(pdata, "process")
        fuid, fver = _extract_dataset_identity(fdata, "flow") if fdata is not None else ("", "")

        if not suid or not puid or (fdata is not None and not fuid):
            raise PersistCardError(f"{demand_id}: missing UUID in candidate dataset(s)")
        if not allow_revision:
            if sver != CANONICAL_INITIAL_VERSION or pver != CANONICAL_INITIAL_VERSION or (fdata is not None and fver != CANONICAL_INITIAL_VERSION):
                raise PersistCardError(
                    f"{demand_id}: net-new version must be {CANONICAL_INITIAL_VERSION} (got source={sver}, process={pver}, flow={fver or '-'})"
                )

        waf_warnings = check_source_citation_waf_warnings(sdata, str(src_path))
        if waf_warnings and strict_waf:
            raise PersistCardError(f"{demand_id}: strict-waf rejected sourceCitation: {waf_warnings[0]['detail']}")

        ref_docs = _resolve_reference_documents(self.root, run_dir, reference_documents)
        with ExitStack() as closure_context:
            closure_dir = candidate_dir
            if snapshot_files is not None:
                # The gate also checks card-bound QRef/Flow governance. Keep that
                # context when only dataset candidates were signed; never let the
                # gate inspect mutable working dataset bodies instead.
                closure_dir = Path(closure_context.enter_context(tempfile.TemporaryDirectory(prefix="snapshot-closure-")))
                for kind, body in (("source", sdata), ("flow", fdata), ("process", pdata)):
                    if body is not None:
                        (closure_dir / paths[kind].name).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
                (closure_dir / "demand.json").write_text(json.dumps(demand_meta, ensure_ascii=False), encoding="utf-8")
                console = run_dir / "console_action_needed.json"
                if console.is_file():
                    (closure_dir / console.name).write_bytes(console.read_bytes())
            closure = check_package_closure(
                closure_dir,
                reference_documents_paths=[ref_docs] if ref_docs is not None else None,
                overlay_path=overlay,
            )
        if not closure["ok"]:
            raise PersistCardError(f"{demand_id} offline check_package_closure failed: {json.dumps(closure['issues'], ensure_ascii=False)}")

        rb_dir = run_dir / "readbacks"
        rcpt_dir = run_dir / "receipts"
        rb_dir.mkdir(parents=True, exist_ok=True)
        rcpt_dir.mkdir(parents=True, exist_ok=True)

        pending_missing = {("sources", suid)}
        if fuid:
            pending_missing.add(("flows", fuid))

        # Legacy actor mode retains its broader serialization for existing callers.
        # Target mode keeps read-only preflight outside all target write locks.
        with ExitStack() as write_locks:
            if self.lock_mode == "actor":
                write_locks.enter_context(self._remote_persist_lock())
            self._preflight_online_references(
                demand_id=demand_id,
                prc_path=prc_path,
                prc_rb_dir=rcpt_dir,
                pending_missing=pending_missing,
                ref_docs=ref_docs,
            )
            record_step(run_dir, "preflight", "succeeded")
            targets = [("source", suid, sver), ("process", puid, pver)]
            if fuid:
                targets.append(("flow", fuid, fver))
            if self.lock_mode == "target":
                write_locks.enter_context(self._acquire_target_locks(targets))

            if fdata is None:
                for step in ("flow_create", "flow_readback", "register_flow"):
                    record_step(run_dir, step, "skipped")

            src_res = self._persist_one_dataset(
                demand_id=demand_id,
                kind="source",
                uid=suid,
                version=sver,
                content=sdata,
                rcpt_dir=rcpt_dir,
                rb_dir=rb_dir,
                dry_run_only=dry_run_only,
            )

            flow_res = None
            if fdata is not None:
                flow_res = self._persist_one_dataset(
                    demand_id=demand_id,
                    kind="flow",
                    uid=fuid,
                    version=fver,
                    content=fdata,
                    rcpt_dir=rcpt_dir,
                    rb_dir=rb_dir,
                    dry_run_only=dry_run_only,
                )
                if not dry_run_only:
                    cid = str(demand_meta.get("canonical_flow_id") or "").strip()
                    if cid:
                        unit, ftype, n_zh, n_en = _extract_flow_unit_and_type(fdata)
                        reg_cmd = [
                            "register-flow",
                            "--canonical-id",
                            cid,
                            "--flow-key",
                            f"{fuid}@{fver}",
                            "--unit",
                            unit or "kg",
                            "--demand-id",
                            demand_id,
                            "--status",
                            "state0_saved",
                            "--flow-type",
                            ftype,
                            "--readback",
                            flow_res["readback_path"],
                        ]
                        if n_zh:
                            reg_cmd.extend(["--name-zh", n_zh])
                        if n_en:
                            reg_cmd.extend(["--name-en", n_en])
                        if self.assignee:
                            reg_cmd.extend(["--registered-by", self.assignee])
                        if overlay is not None:
                            reg_cmd.extend(["--overlay", str(overlay.resolve())])
                        record_step(run_dir, "register_flow", "in_progress")
                        r_reg = self.run_demand(*reg_cmd)
                        if r_reg.returncode != 0:
                            raise PersistCardError(f"{demand_id} register-flow failed: {r_reg.stdout}\n{r_reg.stderr}")
                        record_step(run_dir, "register_flow", "succeeded")
                    else:
                        record_step(run_dir, "register_flow", "skipped")

            if dry_run_only:
                return {
                    "schema": SCHEMA,
                    "demand_id": demand_id,
                    "disposition": "dry_run_only",
                    "source": src_res,
                    "flow": flow_res,
                    "waf_warnings": waf_warnings,
                }

            prc_res = self._persist_one_dataset(
                demand_id=demand_id,
                kind="process",
                uid=puid,
                version=pver,
                content=pdata,
                rcpt_dir=rcpt_dir,
                rb_dir=rb_dir,
                dry_run_only=False,
            )
            prc_rb = Path(prc_res["readback_path"])
            record_step(run_dir, "online_validate", "in_progress")

            r_lref = self.run_cli_readonly_with_retry(
                "dataset", "process", "list-references", "--id", puid, "--version", pver, "--limit", "100", "--json"
            )
            (rcpt_dir / "process-list-references-online.json").write_text(r_lref.stdout, encoding="utf-8")
            if r_lref.returncode != 0:
                raise PersistCardError(f"{demand_id} list-references failed: {r_lref.stdout}\n{r_lref.stderr}")

            val_out = (rcpt_dir / "process-validation-online.json").resolve()
            val_cmd = [
                "dataset",
                "process",
                "validate",
                "--input",
                str(prc_rb),
                "--checks",
                "schema,business,references",
                "--output",
                str(val_out),
                "--force",
                "--json",
            ]
            if ref_docs is not None:
                val_cmd.extend(["--reference-documents", str(ref_docs)])
            r_val = self.run_cli_readonly_with_retry(*val_cmd)
            val_raw = _parse_json_maybe(val_out.read_text(encoding="utf-8")) if val_out.is_file() else None
            if val_raw is None:
                val_raw = _parse_json_maybe(r_val.stdout)
                if val_raw is not None:
                    val_out.write_text(json.dumps(val_raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            if r_val.returncode != 0 or not val_raw:
                raise PersistCardError(f"{demand_id} online validate failed: {r_val.stdout}\n{r_val.stderr}")
            val_body = _validation_root(val_raw)
            stdout_doc = _parse_json_maybe(r_val.stdout) or {}
            if stdout_doc.get("outcome") and stdout_doc.get("outcome") != "validation_passed":
                raise PersistCardError(f"{demand_id} online validate outcome != validation_passed: {stdout_doc}")
            if (val_body.get("local") or {}).get("issue_count", 0) != 0:
                raise PersistCardError(f"{demand_id} online local validation failed: {val_body.get('local')}")
            refs_obj = val_body.get("references") or {}
            if refs_obj.get("status") != "passed_remote_verification" or (refs_obj.get("counts") or {}).get("blockers", 0) != 0:
                raise PersistCardError(f"{demand_id} online reference check failed: {refs_obj}")
            frn_status = (val_body.get("flow_reference_names") or {}).get("status")
            if frn_status != "passed":
                raise PersistCardError(f"{demand_id} flow_reference_names check failed: {val_body.get('flow_reference_names')}")
            record_step(run_dir, "online_validate", "succeeded")

            sub_req = (rcpt_dir / "review-submit-request.json").resolve()
            sub_req.write_text(
                json.dumps(
                    {
                        "expectedActor": self.expected_actor,
                        "expectedEnvironment": self.expected_env,
                        "requestId": f"persist-card-{demand_id}-review-submit-v1",
                        "targets": [{"type": "process", "id": puid, "version": pver}],
                        "includeRelated": True,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            record_step(run_dir, "dry_run_submit", "in_progress")
            r_dry_sub = self.run_cli_readonly_with_retry("review", "submit", "--input", str(sub_req), "--dry-run", "--json")
            (rcpt_dir / "review-submit-dryrun.json").write_text(r_dry_sub.stdout, encoding="utf-8")
            if r_dry_sub.returncode != 0:
                raise PersistCardError(f"{demand_id} review submit --dry-run failed: {r_dry_sub.stdout}\n{r_dry_sub.stderr}")
            sub_doc = _parse_json_maybe(r_dry_sub.stdout) or {}
            if sub_doc.get("outcome") != "preview_completed":
                raise PersistCardError(f"{demand_id} review submit --dry-run outcome != preview_completed: {sub_doc}")
            record_step(run_dir, "dry_run_submit", "succeeded")

        counts = refs_obj.get("counts") or {}
        refs_ok = (counts.get("by_status") or {}).get("ok", counts.get("checked", 0))
        refs_total = counts.get("references", refs_ok)
        full_summary = (
            f"{summary.strip()} Persisted state=0 Source {suid}@{sver}"
            f"{f', Flow {fuid}@{fver}' if fuid else ''} & Process {puid}@{pver}; "
            f"readback stateCode=0 verified; closure & online schema/business/references "
            f"({refs_ok}/{refs_total} ok, 0 blockers), review submit --dry-run passed."
        )
        close_cmd = [
            "close",
            demand_id,
            "--status",
            "draft_for_review",
            "--reason-code",
            "draft_saved:ready-for-submit",
            "--result-ref",
            f"{puid}@{pver}",
            "--summary",
            full_summary,
        ]
        if self.assignee:
            close_cmd.extend(["--assignee", self.assignee])
        self._append_telemetry_args(
            close_cmd,
            human_minutes=human_minutes,
            human_interventions=human_interventions,
            review_rounds=review_rounds,
            first_pass=first_pass,
            host_profile=host_profile,
            blocker_category=blocker_category,
            allow_package_override=allow_package_override,
            override_reason=override_clean,
        )
        record_step(run_dir, "board_close", "in_progress")
        rc_close = self.run_demand_close_with_retry(close_cmd)
        if rc_close.returncode != 0:
            raise PersistCardError(f"{demand_id} demand.py close failed: {rc_close.stdout}\n{rc_close.stderr}")
        close_doc = _parse_json_maybe(rc_close.stdout)
        if not close_doc or not (close_doc.get("outcome") or {}).get("board_confirmed"):
            raise PersistCardError(f"{demand_id} board close unconfirmed: {rc_close.stdout}")

        record = {
            "schema": SCHEMA,
            "demand_id": demand_id,
            "disposition": "draft_for_review",
            "source_uuid": suid,
            "source_version": sver,
            "source_reused": src_res["reused"],
            "flow_uuid": fuid or None,
            "flow_version": fver or None,
            "process_uuid": puid,
            "process_version": pver,
            "process_reused": prc_res["reused"],
            "online_refs_ok": refs_ok,
            "online_refs_total": refs_total,
            "online_blockers": counts.get("blockers", 0),
            "review_submit_dryrun_digest": ((sub_doc.get("data") or {}).get("request") or {}).get("bodyDigest"),
            "feishu_status": (close_doc.get("demand") or {}).get("status"),
            "result_ref": (close_doc.get("demand") or {}).get("result_ref"),
            "archived_to": close_doc.get("archived_to"),
            "telemetry": (close_doc.get("outcome") or {}).get("telemetry"),
            "waf_warnings": waf_warnings,
        }
        # Share the archive lock with demand.py so the delivery directory cannot
        # move between resolution and the final journal and summary writes.
        close_locks = demand_path(self.root, self.root / "workspace/.demand-close/locks")
        close_lock = FileLock(self.root, ["demand-close", demand_id], directory=close_locks)
        deadline = time.monotonic() + 30
        while True:
            try:
                close_lock.__enter__()
                break
            except ExecutionBusy:
                if time.monotonic() >= deadline:
                    raise
                self._sleep(0.05)
        try:
            delivery_dir = _persist_delivery_dir(self.root, run_dir, close_doc)
            if delivery_dir != run_dir:
                record["archived_to"] = str(delivery_dir.relative_to(self.root))
            atomic_json(delivery_dir / "remote-persistence-summary.json", record)
            record_step(delivery_dir, "board_close", "succeeded")
        finally:
            close_lock.__exit__(None, None, None)
        return record

    def close_nonbuild_card(
        self,
        demand_id: str,
        *,
        status: str,
        summary: str,
        reason_code: str | None = None,
        result_ref: str | None = None,
        human_minutes: float | None = None,
        human_interventions: int | None = None,
        review_rounds: int | None = None,
        first_pass: str | None = None,
        host_profile: str | None = None,
        blocker_category: str | None = None,
        allow_package_override: bool = False,
        override_reason: str | None = None,
    ) -> dict[str, Any]:
        override_clean = self._validate_package_override(allow_package_override, override_reason)
        run_dir = self.root / "workspace" / "runs" / demand_id
        if not (run_dir / "demand.json").is_file():
            raise PersistCardError(f"Missing {run_dir / 'demand.json'}")
        if (run_dir / "console_action_needed.json").is_file():
            r_exp = self.run_demand("export-console-issue", demand_id)
            if r_exp.returncode != 0:
                raise PersistCardError(f"{demand_id} export-console-issue failed: {r_exp.stdout}\n{r_exp.stderr}")
        close_cmd = ["close", demand_id, "--status", status, "--summary", summary]
        if reason_code:
            close_cmd.extend(["--reason-code", reason_code])
        if result_ref:
            close_cmd.extend(["--result-ref", result_ref])
        if self.assignee:
            close_cmd.extend(["--assignee", self.assignee])
        self._append_telemetry_args(
            close_cmd,
            human_minutes=human_minutes,
            human_interventions=human_interventions,
            review_rounds=review_rounds,
            first_pass=first_pass,
            host_profile=host_profile,
            blocker_category=blocker_category,
            allow_package_override=allow_package_override,
            override_reason=override_clean,
        )
        rc_close = self.run_demand_close_with_retry(close_cmd)
        if rc_close.returncode != 0:
            raise PersistCardError(f"{demand_id} nonbuild close failed: {rc_close.stdout}\n{rc_close.stderr}")
        close_doc = _parse_json_maybe(rc_close.stdout)
        if not close_doc or not (close_doc.get("outcome") or {}).get("board_confirmed"):
            raise PersistCardError(f"{demand_id} nonbuild close unconfirmed: {rc_close.stdout}")
        return {
            "schema": SCHEMA,
            "demand_id": demand_id,
            "disposition": status,
            "reason_code": reason_code,
            "feishu_status": (close_doc.get("demand") or {}).get("status"),
            "result_ref": (close_doc.get("demand") or {}).get("result_ref"),
            "archived_to": close_doc.get("archived_to"),
            "telemetry": (close_doc.get("outcome") or {}).get("telemetry"),
        }

    def persist_batch(self, manifest_path: Path, *, auth_refresh_interval: int = 4) -> list[dict[str, Any]]:
        items = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise PersistCardError(f"Batch manifest must be a JSON array: {manifest_path}")
        results: list[dict[str, Any]] = []
        has_build = any(item.get("mode", "build") == "build" for item in items)
        if has_build:
            self.ensure_auth()
        build_count = 0
        for item in items:
            cid = str(item["demand_id"])
            mode = item.get("mode", "build")
            if mode == "build":
                if build_count > 0 and auth_refresh_interval > 0 and build_count % auth_refresh_interval == 0:
                    self.ensure_auth()
                ref_docs = Path(item["reference_documents"]) if item.get("reference_documents") else None
                overlay = Path(item["overlay"]) if item.get("overlay") else None
                results.append(
                    self.persist_buildable_card(
                        cid,
                        item["summary"],
                        reference_documents=ref_docs,
                        overlay=overlay,
                        allow_revision=bool(item.get("allow_revision", False)),
                        strict_waf=bool(item.get("strict_waf", False)),
                        dry_run_only=bool(item.get("dry_run_only", False)),
                        human_minutes=item.get("human_minutes"),
                        human_interventions=item.get("human_interventions"),
                        review_rounds=item.get("review_rounds"),
                        first_pass=item.get("first_pass"),
                        host_profile=item.get("host_profile"),
                        blocker_category=item.get("blocker_category"),
                    )
                )
                build_count += 1
            elif mode == "nonbuild":
                results.append(
                    self.close_nonbuild_card(
                        cid,
                        status=item["status"],
                        summary=item["summary"],
                        reason_code=item.get("reason_code"),
                        result_ref=item.get("result_ref"),
                        human_minutes=item.get("human_minutes"),
                        human_interventions=item.get("human_interventions"),
                        review_rounds=item.get("review_rounds"),
                        first_pass=item.get("first_pass"),
                        host_profile=item.get("host_profile"),
                        blocker_category=item.get("blocker_category"),
                    )
                )
            else:
                raise PersistCardError(f"Unknown manifest mode '{mode}' for {cid}")
        out_path = manifest_path.with_suffix(".results.json")
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--expected-actor")
    parser.add_argument("--expected-env")
    parser.add_argument("--assignee")
    parser.add_argument("--adapter", choices=("file", "feishu", "github", "console"))
    parser.add_argument("--board")
    parser.add_argument("--lock-timeout-seconds", type=float, default=600.0)
    sub = parser.add_subparsers(dest="command", required=True)

    p_card = sub.add_parser("card", help="Persist and/or close one demand card")
    p_card.add_argument("demand_id")
    p_card.add_argument("--mode", choices=("build", "nonbuild"), default="build")
    p_card.add_argument("--summary", required=True)
    p_card.add_argument("--status", default="blocked")
    p_card.add_argument("--reason-code")
    p_card.add_argument("--result-ref")
    p_card.add_argument("--reference-documents", type=Path)
    p_card.add_argument("--overlay", type=Path)
    p_card.add_argument("--allow-revision", action="store_true")
    p_card.add_argument("--strict-waf", action="store_true")
    p_card.add_argument("--dry-run-only", action="store_true")
    p_card.add_argument("--require-snapshot-verdict", action="store_true")
    p_card.add_argument("--human-minutes", type=float)
    p_card.add_argument("--human-interventions", type=int)
    p_card.add_argument("--review-rounds", type=int)
    p_card.add_argument("--first-pass", choices=("true", "false"))
    p_card.add_argument("--host-profile")
    p_card.add_argument("--blocker-category")
    p_card.add_argument("--allow-package-override", action="store_true")
    p_card.add_argument("--override-reason")

    p_batch = sub.add_parser("batch", help="Serially persist and close a JSON manifest of cards")
    p_batch.add_argument("manifest", type=Path)
    p_batch.add_argument("--auth-refresh-interval", type=int, default=4)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        persister = CardPersister(
            args.root,
            expected_actor=args.expected_actor,
            expected_env=args.expected_env,
            assignee=args.assignee,
            adapter=args.adapter,
            board=args.board,
            remote_lock_timeout_seconds=args.lock_timeout_seconds,
        )
        if args.command == "card":
            if args.mode == "build":
                persister.ensure_auth()
                res = persister.persist_buildable_card(
                    args.demand_id,
                    args.summary,
                    reference_documents=args.reference_documents,
                    overlay=args.overlay,
                    allow_revision=args.allow_revision,
                    strict_waf=args.strict_waf,
                    dry_run_only=args.dry_run_only,
                    require_snapshot_verdict=args.require_snapshot_verdict,
                    human_minutes=args.human_minutes,
                    human_interventions=args.human_interventions,
                    review_rounds=args.review_rounds,
                    first_pass=args.first_pass,
                    host_profile=args.host_profile,
                    blocker_category=args.blocker_category,
                    allow_package_override=args.allow_package_override,
                    override_reason=args.override_reason,
                )
            else:
                res = persister.close_nonbuild_card(
                    args.demand_id,
                    status=args.status,
                    summary=args.summary,
                    reason_code=args.reason_code,
                    result_ref=args.result_ref,
                    human_minutes=args.human_minutes,
                    human_interventions=args.human_interventions,
                    review_rounds=args.review_rounds,
                    first_pass=args.first_pass,
                    host_profile=args.host_profile,
                    blocker_category=args.blocker_category,
                    allow_package_override=args.allow_package_override,
                    override_reason=args.override_reason,
                )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        results = persister.persist_batch(args.manifest, auth_refresh_interval=args.auth_refresh_interval)
        print(json.dumps({"schema": SCHEMA, "count": len(results), "results": results}, ensure_ascii=False, indent=2))
        return 0
    except (PersistCardError, FileNotFoundError, ValueError, OSError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
