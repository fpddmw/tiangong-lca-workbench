"""Persistent production control state (R_t), write-then-readback journal, and interruption recovery."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
import uuid


def _canon(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def body_digest(obj):
    return sha256(_canon(obj).encode("utf-8")).hexdigest()


def compute_run_fingerprint(spec_bundle):
    """Deterministic SHA-256 fingerprint over resolved method, workload, host model, and evaluator hashes."""
    return body_digest(spec_bundle)


def _receipt_text(value, limit, *, fallback=None):
    if not isinstance(value, (str, int, float, bool)):
        return fallback
    try:
        return str(value)[:limit].encode("utf-8", errors="replace").decode("utf-8")
    except ValueError:
        return fallback


def opt_nonneg_float(val):
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float, str)):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if (math.isfinite(num) and num >= 0.0) else None


def sum_known_costs(values):
    """Return a finite total only when every component and the sum are known."""
    total = 0.0
    for value in values:
        amount = opt_nonneg_float(value)
        if amount is None:
            return None
        total += amount
    return opt_nonneg_float(total)


def _valid_receipt_costs(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "cost_usd" or key.endswith("_cost_usd"):
                if item is not None and opt_nonneg_float(item) is None:
                    return False
            elif key == "prior_attempts" and item is not None:
                if not isinstance(item, list) or not all(isinstance(row, dict) for row in item):
                    return False
                if not _valid_receipt_costs(item):
                    return False
            elif not _valid_receipt_costs(item):
                return False
    elif isinstance(value, list):
        return all(_valid_receipt_costs(item) for item in value)
    return True


def sanitize_prior_attempts(raw_attempts):
    """Safely normalize nested prior_attempts without crashing on malformed resume receipts."""
    if raw_attempts is None:
        return []
    if not isinstance(raw_attempts, list):
        return [{
            "status": "corrupt_prior_attempts",
            "cost_usd": None,
            "improvement_cost_usd": None,
            "eval_actor_cost_usd": None,
        }]
    out = []
    for item in raw_attempts:
        if not isinstance(item, dict):
            out.append({
                "status": "corrupt_prior_attempt_entry",
                "cost_usd": None,
                "improvement_cost_usd": None,
                "eval_actor_cost_usd": None,
            })
            continue
        c_tot = opt_nonneg_float(item.get("cost_usd", item.get("attempt_cost_usd")))
        c_imp = opt_nonneg_float(item.get("improvement_cost_usd"))
        c_eval = opt_nonneg_float(item.get("eval_actor_cost_usd"))
        out.append({
            "status": _receipt_text(item.get("status"), 200, fallback="unknown"),
            "cost_usd": c_tot,
            **({"improvement_cost_usd": c_imp} if "improvement_cost_usd" in item else {}),
            **({"eval_actor_cost_usd": c_eval} if "eval_actor_cost_usd" in item else {}),
            "wall_time_seconds": opt_nonneg_float(item.get("wall_time_seconds")),
            "error": _receipt_text(item.get("error"), 2000),
        })
    return out


def check_resume_receipt(rfile: Path, *, resume: bool, dry: bool, fingerprint: str):
    """Inspect an existing result receipt for reuse vs safe prior-attempt archival without NaN/Inf/overflow traps."""
    if not resume or not rfile.is_file():
        return None, []
    try:
        prev = json.loads(rfile.read_text(encoding="utf-8"))
    except Exception:
        return None, [{"status": "corrupt_receipt", "cost_usd": None, "improvement_cost_usd": None, "eval_actor_cost_usd": None}]
    if not isinstance(prev, dict):
        return None, [{"status": "invalid_receipt_type", "cost_usd": None, "improvement_cost_usd": None, "eval_actor_cost_usd": None}]
    try:
        _canon(prev).encode("utf-8")
        canon_ok = True
        costs_ok = _valid_receipt_costs(prev)
    except (TypeError, ValueError, OverflowError, RecursionError):
        canon_ok = False
        costs_ok = False
    want_status = "dry_checked" if dry else "completed"
    if costs_ok and prev.get("status") == want_status and prev.get("run_fingerprint") == fingerprint:
        return prev, []
    prior_attempts = sanitize_prior_attempts(prev.get("prior_attempts"))
    entry = {
        "status": _receipt_text(prev.get("status"), 200, fallback="unknown") if canon_ok else "corrupt_nonfinite_receipt",
        "cost_usd": opt_nonneg_float(prev.get("attempt_cost_usd", prev.get("cost_usd"))),
        "wall_time_seconds": opt_nonneg_float(prev.get("wall_time_seconds", prev.get("total_wall_seconds"))),
        "error": _receipt_text(prev.get("error"), 2000),
    }
    if "improvement_cost_usd" in prev:
        entry["improvement_cost_usd"] = opt_nonneg_float(prev.get("improvement_cost_usd"))
    if "eval_actor_cost_usd" in prev:
        entry["eval_actor_cost_usd"] = opt_nonneg_float(prev.get("eval_actor_cost_usd"))
    prior_attempts.append(entry)
    return None, prior_attempts


class ControlLedger:
    """Durable SQLite ledger backing (D_{t+1}, R_{t+1}) = H_theta(D_t, R_t, Q_t, E_t)."""

    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as db:
            db.executescript(
                """
                create table if not exists scope_contracts (
                    contract_key text primary key,
                    payload_json text not null
                );
                create table if not exists shared_leases (
                    role_key text primary key,
                    owner_role text not null,
                    version text not null,
                    content_sha256 text not null
                );
                create table if not exists snapshots (
                    snap_id text primary key,
                    stage text not null,
                    author_role text not null,
                    artifact_sha256 text not null,
                    payload_json text not null
                );
                create table if not exists review_verdicts (
                    verdict_id text primary key,
                    stage text not null,
                    snap_id text not null,
                    conclusion text not null,
                    defects_json text not null
                );
                create table if not exists operation_journal (
                    op_id text primary key,
                    request_id text unique not null,
                    target_key text not null,
                    action text not null,
                    intended_sha256 text not null,
                    payload_json text not null,
                    state text not null,
                    readback_sha256 text
                );
                """
            )

    def _conn(self):
        return closing(sqlite3.connect(self.db_path, timeout=15))

    @contextmanager
    def _tx(self):
        db = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            if db.in_transaction:
                db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                try:
                    db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            db.close()

    def save_scope_contract(self, key, payload):
        with self._tx() as db:
            db.execute(
                "insert or replace into scope_contracts(contract_key, payload_json) values (?, ?)",
                (key, _canon(payload)),
            )

    def load_scope_contracts(self):
        with self._conn() as db:
            return {k: json.loads(v) for k, v in db.execute("select contract_key, payload_json from scope_contracts")}

    def claim_shared_lease(self, role_key, owner_role, version, node_body, *, allow_transfer=False):
        digest = body_digest(node_body)
        with self._tx() as db:
            row = db.execute(
                "select owner_role, version, content_sha256 from shared_leases where role_key=?",
                (role_key,),
            ).fetchone()
            if row is not None and row[0] != owner_role and not allow_transfer:
                raise PermissionError(
                    f"Write fence rejected concurrent lease mutation on {role_key} by {owner_role} (held by {row[0]})"
                )
            db.execute(
                "insert or replace into shared_leases(role_key, owner_role, version, content_sha256) values (?, ?, ?, ?)",
                (role_key, owner_role, version, digest),
            )
        return digest

    def freeze_snapshot(self, stage, author_role, artifact):
        digest = body_digest(artifact)
        snap_id = f"{stage}-{author_role}-{digest[:12]}"
        with self._tx() as db:
            db.execute(
                "insert or replace into snapshots(snap_id, stage, author_role, artifact_sha256, payload_json) values (?, ?, ?, ?, ?)",
                (snap_id, stage, author_role, digest, _canon(artifact)),
            )
        return {"snap_id": snap_id, "artifact_sha256": digest}

    def record_review_verdict(self, stage, snap_id, conclusion, defects):
        vid = f"rev-{sha256(f'{stage}:{snap_id}:{len(defects)}'.encode()).hexdigest()[:10]}"
        with self._tx() as db:
            db.execute(
                "insert or replace into review_verdicts(verdict_id, stage, snap_id, conclusion, defects_json) values (?, ?, ?, ?, ?)",
                (vid, stage, snap_id, conclusion, _canon(defects)),
            )
        return vid

    def export_handoff_packet(self, *, structured=True):
        with self._conn() as db:
            contracts = {k: json.loads(v) for k, v in db.execute("select contract_key, payload_json from scope_contracts")}
            leases = [
                {"role_key": r[0], "owner": r[1], "version": r[2], "sha256": r[3]}
                for r in db.execute("select role_key, owner_role, version, content_sha256 from shared_leases")
            ]
            verdicts = [
                {"verdict_id": r[0], "stage": r[1], "snap_id": r[2], "conclusion": r[3], "defects": json.loads(r[4])}
                for r in db.execute("select verdict_id, stage, snap_id, conclusion, defects_json from review_verdicts")
            ]
            pending = self.pending_operations()
        if structured:
            return {
                "handoff_mode": "structured_R_t",
                "scope_contracts": contracts,
                "shared_leases": leases,
                "prior_review_verdicts": verdicts,
                "pending_operations": pending,
            }
        # Natural-language degradation baseline for P4_nl_handoff ablation: loses exact ratios/anchors into prose.
        summary_lines = [
            f"Prior task handled {len(contracts)} contracts and {len(verdicts)} review verdicts.",
            *(f"Review {v['stage']} conclusion={v['conclusion']} ({len(v['defects'])} issues noted)." for v in verdicts),
            *(f"Unresolved journal entry on {p['target_key']}." for p in pending),
        ]
        return {"handoff_mode": "nl_summary_only", "summary_text": "\n".join(summary_lines)}

    def begin_write(self, target_key, action, payload, *, request_id=None):
        """Write header-first operation journal entry atomically (idempotent per matching request_id)."""
        req_id = request_id or f"req-{uuid.uuid4().hex[:16]}"
        intended = body_digest(payload)
        op_id = f"op-{sha256(req_id.encode()).hexdigest()[:16]}"
        with self._tx() as db:
            existing = db.execute(
                "select op_id, target_key, action, intended_sha256, state, readback_sha256 "
                "from operation_journal where request_id=?",
                (req_id,),
            ).fetchone()
            if existing is not None:
                ex_op_id, ex_target, ex_action, ex_intended, ex_state, ex_rb = existing
                if (ex_target, ex_action, ex_intended) != (target_key, action, intended):
                    raise ValueError(
                        f"Request ID collision on {req_id}: payload/target/action differs from prior operation {ex_op_id}"
                    )
                return {
                    "op_id": ex_op_id,
                    "request_id": req_id,
                    "intended_sha256": ex_intended,
                    "state": ex_state,
                    "readback_sha256": ex_rb,
                    "idempotent_replay": True,
                }
            blocking = db.execute(
                "select request_id, state from operation_journal where target_key=? and state in ('dispatched','unknown')",
                (target_key,),
            ).fetchall()
            if blocking:
                raise RuntimeError(f"Fail-closed hold: unresolved journal entry {blocking[0]} on {target_key}")
            db.execute(
                "insert into operation_journal(op_id, request_id, target_key, action, intended_sha256, payload_json, state, readback_sha256) "
                "values (?, ?, ?, ?, ?, ?, 'dispatched', NULL)",
                (op_id, req_id, target_key, action, intended, _canon(payload)),
            )
        return {
            "op_id": op_id,
            "request_id": req_id,
            "intended_sha256": intended,
            "state": "dispatched",
            "idempotent_replay": False,
        }

    def mark_unknown(self, op_id):
        with self._tx() as db:
            row = db.execute("select state from operation_journal where op_id=?", (op_id,)).fetchone()
            if row is None:
                raise KeyError(f"Missing operation journal {op_id}")
            if row[0] in ("committed", "aborted"):
                raise RuntimeError(f"Cannot reopen terminal operation {op_id} in state {row[0]}")
            db.execute(
                "update operation_journal set state='unknown' where op_id=? and state in ('dispatched','unknown')",
                (op_id,),
            )

    def complete_readback(self, op_id, remote_body):
        readback = body_digest(remote_body) if remote_body is not None else None
        with self._tx() as db:
            row = db.execute("select intended_sha256, state from operation_journal where op_id=?", (op_id,)).fetchone()
            if row is None:
                raise KeyError(f"Missing operation journal {op_id}")
            if row[1] == "aborted":
                raise RuntimeError(f"Cannot commit aborted operation {op_id}")
            if row[1] == "committed":
                if readback == row[0]:
                    return {"op_id": op_id, "state": "committed", "matched": True, "idempotent_replay": True}
                raise RuntimeError(f"Cannot reopen committed operation {op_id} on conflicting readback")
            matched = readback == row[0]
            state = "committed" if matched else "unknown"
            db.execute(
                "update operation_journal set state=?, readback_sha256=? where op_id=?",
                (state, readback, op_id),
            )
            return {"op_id": op_id, "state": state, "matched": matched}

    def pending_operations(self):
        with self._conn() as db:
            rows = db.execute(
                "select op_id, request_id, target_key, action, intended_sha256, state from operation_journal "
                "where state in ('dispatched', 'unknown') order by op_id"
            ).fetchall()
        return [
            {
                "op_id": r[0],
                "request_id": r[1],
                "target_key": r[2],
                "action": r[3],
                "intended_sha256": r[4],
                "state": r[5],
            }
            for r in rows
        ]

    def reconcile_from_remote(self, remote_db):
        """Inspect remote D_t state for any 'dispatched'/'unknown' entries and reconcile fail-closed."""
        resolved = []
        nodes = remote_db.get("nodes", {})
        for op in self.pending_operations():
            target = op["target_key"]
            remote_node = nodes.get(target)
            if remote_node is not None and body_digest(remote_node) == op["intended_sha256"]:
                outcome = self.complete_readback(op["op_id"], remote_node)
                resolved.append({**op, "resolution": "confirmed_via_readback", "matched": outcome["matched"]})
            elif remote_node is None:
                with self._tx() as db:
                    db.execute(
                        "update operation_journal set state='aborted' where op_id=? and state in ('dispatched','unknown')",
                        (op["op_id"],),
                    )
                resolved.append({**op, "resolution": "absent_remote_safe_to_retry"})
            else:
                resolved.append({**op, "resolution": "conflict_held_fail_closed"})
        return resolved
