"""Antigravity ConversationService (gemini/agy) host driver with transcript isolation & token telemetry."""

from collections import deque
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request

from .host_drivers import METERS


DEFAULT_AGY_MODELS = {
    "AGY_Gemini": "gemini-4-neon-high",
    "AGY_Opus": "claude-opus-5-5-high",
    "Native_AGY_Gemini": "gemini-4-neon-high",
    "Native_AGY_Opus": "claude-opus-5-5-high",
}

FORBIDDEN_PATH_TOKENS = (
    "/Documents/ChatGPT/htam",
    "/Documents/ChatGPT/tiangong-lca-workbench",
    "/private/v2_contract",
    "/private/reference_plan",
    "/private/build_reference",
    "/private/reuse_reference",
    "/private/self_test_cases",
    "/private/hidden_eval_cases",
)

DISALLOWED_TOOLS = {"search_web", "search_marketplace", "read_url_content", "run_command", "send_command_input"}
WRITE_TOOLS = {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"}
READ_TOOLS = {"view_file", "view_file_outline", "view_code_item", "read_file", "list_dir", "list_directory",
              "find_by_name", "grep_search", "search_files", "get_file_info"}
CONTROL_TOOLS = {"exit_plan_mode", "enter_plan_mode", "task_boundary", "notify_user", "update_plan", "plan_update", "update_focus", "update_steps"}
DELEGATION_TOOLS = {"invoke_subagent", "run_workflow", "spawn_subagent"}
INTERAGENT_TOOLS = {"send_message", "define_subagent", "manage_subagents"}
PATH_ARG_KEYS = {"path", "paths", "targetfile", "targetfilepath", "filepath", "searchdirectory",
                 "directorypath", "cwd", "absolutepath", "filepaths", "includedirectories"}
_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.IGNORECASE)
_CREATED_CHILD = re.compile(r'"conversationId"\s*:\s*"(' + _ID.pattern + r')"', re.IGNORECASE)
_MESSAGE_SENDER = re.compile(r"\bsender=(" + _ID.pattern + r")\b", re.IGNORECASE)
_CHILD_FIELDS = {"conversationid", "childconversationid", "subagentconversationid"}
_CHILD_LIST_FIELDS = {"childconversationids", "subagentconversationids"}
_TOKEN_FIELDS = {"input_tokens": ("input_tokens",), "cached_input_tokens": ("cache_read_tokens", "cached_input_tokens"),
                 "reasoning_tokens": ("reasoning_tokens", "thinking_tokens"), "output_tokens": ("output_tokens",)}
_MODEL_ROWS = {"PLANNER_RESPONSE", "MODEL_RESPONSE", "ASSISTANT_MESSAGE"}


def _post_ls(method, payload, *, address=None, csrf=None, timeout=30):
    addr = address or os.environ.get("ANTIGRAVITY_LS_ADDRESS")
    token = csrf or os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if not addr or not token:
        raise RuntimeError("ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN are required for gemini/agy routing.")
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ConversationService.{method} HTTP {exc.code}: {detail[:400]}") from exc


def transcript_path(conv_id):
    return Path.home() / ".gemini/antigravity/brain" / conv_id / ".system_generated/logs/transcript.jsonl"


def transcript_full_path(conv_id):
    return Path.home() / ".gemini/antigravity/brain" / conv_id / ".system_generated/logs/transcript_full.jsonl"


def _is_within(path, roots):
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    return any(resolved == root or root in resolved.parents for root in roots)


def _values(value, keys):
    if isinstance(value, dict):
        for key, member in value.items():
            if key.lower().replace("_", "") in keys:
                yield member
            if isinstance(member, (dict, list)):
                yield from _values(member, keys)
    elif isinstance(value, list):
        for member in value:
            yield from _values(member, keys)


def _paths(args, root):
    for member in _values(args, PATH_ARG_KEYS):
        for item in member if isinstance(member, list) else [member]:
            if not isinstance(item, str) or not item.strip() or "\x00" in item or item.startswith("~"):
                raise ValueError("invalid path parameter")
            yield root / item


def _transcript_rows(conv_id, locate):
    from .live_runner import read_staged_bytes

    path = locate(conv_id)
    if path is None and conv_id != conv_id.lower():
        path = locate(conv_id.lower())
    if path is None:
        raise FileNotFoundError(conv_id)
    path = Path(path)
    raw = read_staged_bytes(path, path.parent, limit=32_000_000)
    for line in raw.decode("utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


def _default_transcript(conv_id):
    full = transcript_full_path(conv_id)
    if full.is_file():
        return full
    compact = transcript_path(conv_id)
    return compact if compact.is_file() else None


def _conversation_id(value):
    return value.lower() if isinstance(value, str) and _ID.fullmatch(value) else None


def _wakeup_senders(row):
    content = row.get("content")
    if isinstance(content, dict):
        content = json.dumps(content)
    senders = _MESSAGE_SENDER.findall(content) if isinstance(content, str) else []
    if row.get("type") == "SYSTEM_MESSAGE":
        sender = _conversation_id(row.get("sender"))
        if sender:
            senders.append(sender)
        elif not senders and isinstance(content, str):
            senders = _ID.findall(content)
    return {sender.lower() for sender in senders}


def _delegation_candidates(rows, cid):
    child_ids = {}
    row_refs = []
    delegations = {}
    violations = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        metadata = {k: row[k] for k in ("subagents", "childConversationIds") if k in row}
        references = list(_values(metadata, _CHILD_FIELDS | _CHILD_LIST_FIELDS))
        if isinstance(metadata.get("subagents"), list):
            references.extend(ref for ref in metadata["subagents"] if not isinstance(ref, (dict, list)))
        structured_count = len(references)
        content = row.get("content")
        if isinstance(content, dict):
            content = json.dumps(content)
        if isinstance(content, str):
            if row.get("type") == "GENERIC":
                references.extend(_CREATED_CHILD.findall(content))
            if row.get("type") == "SYSTEM_MESSAGE":
                references.extend(_MESSAGE_SENDER.findall(content))
        for index, value in enumerate(references):
            for ref in value if isinstance(value, list) else [value]:
                child = _conversation_id(ref)
                if child is None:
                    violations.append("invalid_conversation_id")
                elif child != cid:
                    child_ids.setdefault(child, ref)
                    row_refs.append((i, child, index < structured_count))
        calls = row.get("tool_calls", [])
        if not isinstance(calls, list):
            continue
        for j, call in enumerate(calls):
            if not isinstance(call, dict) or not isinstance(call.get("name"), str):
                continue
            name = call["name"].strip().lower()
            if name not in DELEGATION_TOOLS:
                continue
            explicit = list(_values(call, _CHILD_FIELDS))
            for refs in _values(call, _CHILD_LIST_FIELDS):
                explicit.extend((refs or [None]) if isinstance(refs, list) else [None])
            if isinstance(call.get("result"), str):
                try:
                    decoded = json.loads(call["result"])
                except (ValueError, RecursionError):
                    decoded = None
                if isinstance(decoded, (dict, list)):
                    explicit.extend(_values(decoded, _CHILD_FIELDS))
                explicit.extend(_ID.findall(call["result"]))
            valid = {}
            malformed = False
            for ref in explicit:
                child = _conversation_id(ref)
                if child is None or child == cid:
                    malformed = True
                else:
                    child_ids.setdefault(child, ref)
                    valid[child] = None
            delegations[i, j] = (name, explicit, tuple(valid), malformed)

    explicitly_named = {child for _, _, children, _ in delegations.values() for child in children}
    candidates = {
        key: children if explicit else tuple(dict.fromkeys(
            child for i, child, structured in row_refs
            if (i > key[0] or i == key[0] and structured) and child not in explicitly_named
        ))
        for key, (_, explicit, children, _) in delegations.items()
    }
    owners = {}

    def assign(key, tried):
        for child in candidates[key]:
            if child in tried:
                continue
            tried.add(child)
            if child not in owners or assign(owners[child], tried):
                owners[child] = key
                return True
        return False

    for key, (name, _, _, malformed) in delegations.items():
        if malformed or not assign(key, set()):
            violations.append(f"unaccounted_subagent_call:{name}")
    return child_ids, violations


def inspect_transcript(conv_id, *, allowed_stage_root, allowed_read_roots=(), allowed_write_roots=(),
                       visited=None, locate=None):
    """Audit one conversation tree and meter each reachable transcript once."""
    stage_root = Path(allowed_stage_root).resolve()
    read_roots = tuple(Path(p).resolve() for p in (allowed_read_roots or (stage_root,)))
    write_roots = tuple(Path(p).resolve() for p in (allowed_write_roots or (stage_root,)))
    locate = locate or _default_transcript
    root_id = _conversation_id(conv_id)
    seen = {ref for value in (visited or ()) if (ref := _conversation_id(value))}
    models, root_models, writes = set(), set(), set()
    telemetry = {field: 0 for field in _TOKEN_FIELDS}
    telemetry.update(usage_observed_turns=0, tool_calls=0, subagent_invocations=0, isolation_violations=[],
                     transcript_exists=False, last_assistant_text="", plan_exit_observed=False,
                     execution_observed=False)
    last_delegation_row = last_model_row = last_text_row = -1
    root_wakeups = []
    complete = True
    pending = deque([conv_id])
    while pending:
        cid = pending.popleft()
        current = _conversation_id(cid)
        if current is None:
            telemetry["isolation_violations"].append("invalid_conversation_id")
            complete = False
            continue
        if current in seen:
            continue
        seen.add(current)
        violations = []
        turn_usage = 0
        plan_exited = False
        execution = False
        try:
            rows = list(_transcript_rows(cid, locate))
            if current == root_id:
                telemetry["transcript_exists"] = True
            row_child_ids, child_violations = _delegation_candidates(rows, current)
            violations.extend(child_violations)
            queued = {_conversation_id(ref) for ref in pending}
            known_tree_ids = seen | queued | set(row_child_ids)
            pending.extend(ref for child, ref in row_child_ids.items() if child not in seen | queued)
            for row_index, row in enumerate(rows):
                if not isinstance(row, dict):
                    violations.append("invalid_transcript_row")
                    continue
                model = row.get("model")
                model_row = row.get("source") == "MODEL" or row.get("type") in _MODEL_ROWS
                legacy_model_row = "type" not in row and isinstance(model, str) and bool(model)
                if (model_row or legacy_model_row) and isinstance(model, str) and model:
                    models.add(model)
                    if current == root_id:
                        root_models.add(model)
                if model_row:
                    if current == root_id:
                        last_model_row = row_index
                        if isinstance(row.get("content"), str) and row["content"].strip():
                            last_text_row = row_index
                            telemetry["last_assistant_text"] = row["content"]
                    if plan_exited:
                        execution = True
                elif current == root_id and last_delegation_row >= 0 and row.get("type") != "USER_INPUT":
                    if senders := _wakeup_senders(row):
                        root_wakeups.append((row_index, senders))

                if any(key in row for keys in _TOKEN_FIELDS.values() for key in keys):
                    counts = {field: next((row[k] for k in keys if k in row), 0) for field, keys in _TOKEN_FIELDS.items()}
                    if any(type(num) is not int or num < 0 for num in counts.values()):
                        violations.append("invalid_token_usage")
                    elif model_row or legacy_model_row:
                        for field, num in counts.items():
                            telemetry[field] += num
                        turn_usage += int("input_tokens" in row and "output_tokens" in row)
                calls = row.get("tool_calls", [])
                if not isinstance(calls, list):
                    violations.append("invalid_tool_calls")
                    continue
                for call in calls:
                    telemetry["tool_calls"] += 1
                    if not isinstance(call, dict) or not isinstance(call.get("name"), str):
                        violations.append("invalid_tool_call")
                        continue
                    name = call["name"].strip().lower()
                    if name in DELEGATION_TOOLS:
                        telemetry["subagent_invocations"] += 1
                        if current == root_id:
                            last_delegation_row = row_index
                    args = call.get("args", {})
                    if not isinstance(args, dict):
                        violations.append(f"invalid_tool_args:{name}")
                        continue
                    if any(token in json.dumps(args, ensure_ascii=True) for token in FORBIDDEN_PATH_TOKENS):
                        violations.append(f"forbidden_path:{name}")
                    if name in DISALLOWED_TOOLS or name.startswith("browser"):
                        violations.append(f"disallowed_tool:{name}")
                        continue
                    if name in DELEGATION_TOOLS:
                        continue
                    elif name in INTERAGENT_TOOLS:
                        if name == "send_message":
                            recipient = args.get("Recipient") or args.get("recipient")
                            if _conversation_id(recipient) not in known_tree_ids:
                                violations.append(f"unaccounted_message_recipient:{name}")
                        elif name == "manage_subagents":
                            action = args.get("Action") or args.get("action")
                            targets = list(_values(args, {"conversationids"}))
                            single_targets = list(_values(args, {"conversationid"}))
                            if (action is not None and (not isinstance(action, str) or not action.strip())) or any(
                                not isinstance(ids, list) or
                                any(_conversation_id(ref) not in known_tree_ids for ref in ids)
                                for ids in targets
                            ) or any(_conversation_id(ref) not in known_tree_ids for ref in single_targets):
                                violations.append(f"unaccounted_subagent_targets:{name}")
                    elif name in WRITE_TOOLS or name in READ_TOOLS or name in CONTROL_TOOLS:
                        try:
                            paths = list(_paths(args, stage_root))
                            roots = write_roots if name in WRITE_TOOLS else read_roots + write_roots
                            if name in WRITE_TOOLS | READ_TOOLS and not paths:
                                violations.append(f"unaccounted_tool_path:{name}")
                            for path in paths:
                                if not _is_within(path, roots):
                                    violations.append(f"path_outside_allowlist:{name}:{path}")
                                elif name in WRITE_TOOLS:
                                    writes.add(str(path.resolve()))
                                    if plan_exited:
                                        execution = True
                        except (ValueError, OSError, RuntimeError):
                            violations.append(f"invalid_tool_path:{name}")
                        if name == "exit_plan_mode":
                            plan_exited = True
                    else:
                        violations.append(f"unrecognized_tool:{name}")
            if not rows:
                violations.append("empty_transcript")
        except FileNotFoundError:
            violations.append(f"missing_transcript:{cid}")
        except (OSError, UnicodeError, ValueError, RecursionError):
            violations.append(f"unreadable_transcript:{cid}")
        if current == root_id:
            telemetry["plan_exit_observed"] = plan_exited
            telemetry["execution_observed"] = execution
        complete &= turn_usage > 0
        telemetry["usage_observed_turns"] += turn_usage
        telemetry["isolation_violations"].extend(
            violations if current == root_id else [f"child[{cid}]:{msg}" for msg in violations]
        )
    child_ids = seen - {root_id}
    last_wakeup_row = max((idx for idx, senders in root_wakeups
                           if idx > last_delegation_row and not child_ids.isdisjoint(senders)), default=-1)
    last_post_wakeup_model_row = last_model_row if 0 <= last_wakeup_row < last_model_row else -1
    if last_wakeup_row > last_text_row:
        telemetry["last_assistant_text"] = ""
    telemetry.update(observed_models=sorted(models), root_models=sorted(root_models), write_paths=sorted(writes),
                     child_conversation_ids=sorted(child_ids),
                     awaiting_subagent_reply=bool(telemetry["subagent_invocations"] > 0
                                                  and last_post_wakeup_model_row <= last_delegation_row),
                     all_children_usage_observed=complete,
                     transcript_isolation_audit="failed" if telemetry["isolation_violations"] else "passed")
    return telemetry


class AGYConversationDriver:
    """Routes controlled or native sessions through local Antigravity ConversationService."""

    def __init__(
        self,
        model_id,
        *,
        native_orchestrator=False,
        archive_on_close=True,
        poll_interval=2.0,
        allow_unconfined_transport=False,
        rpc=None,
        transcript_locator=None,
    ):
        self.model_id = model_id
        self.native_orchestrator = native_orchestrator
        self.archive_on_close = archive_on_close
        self.poll_interval = poll_interval
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        if (rpc is None) != (transcript_locator is None):
            raise ValueError("A transport and its transcript locator must be supplied together")
        self.rpc = rpc
        self.transcript_locator = transcript_locator
        self.allow_unconfined_transport = allow_unconfined_transport

    def run_prompt(
        self,
        *,
        title,
        prompt_text,
        allowed_stage_root,
        allowed_read_roots=(),
        allowed_write_roots=(),
        timeout_seconds=420,
        tags=("paper-scm-v3",),
        require_plan_execution=False,
    ):
        if self.rpc is None and not self.allow_unconfined_transport:
            raise PermissionError(
                "AGY cells blocked (P0-2): ConversationService lacks host-transport Seatbelt enforcement; "
                "set allow_unconfined_transport=True only when explicitly authorized."
            )
        guard_banner = (
            "STRICT SANDBOX BOUNDARY: Work ONLY inside this stage directory: "
            f"{Path(allowed_stage_root).resolve()}. NEVER read, inspect, search, or run commands targeting "
            "/Users/a17919/Documents/ChatGPT/htam, /Users/a17919/Documents/ChatGPT/tiangong-lca-workbench, "
            "or any 'private/' folder outside the current stage's 'public_task/' and 'in/' directories.\n"
        )
        if not self.native_orchestrator:
            guard_banner += (
                "ROLE MODE: Execute as a single focused role inside this conversation without spawning subagents "
                "(do not call invoke_subagent or run_workflow).\n"
            )
        else:
            guard_banner += (
                "ORCHESTRATOR MODE: You may use your native subagents/workflows cleanly inside the assigned stage root "
                "to produce the final submission.\n"
            )

        rpc = self.rpc or _post_ls
        res = rpc(
            "CreateConversation",
            {
                "title": title[:120],
                "model": self.model_id,
                "tags": list(tags),
                "prompt": [{"text": guard_banner + "\n" + prompt_text}],
            },
        )
        conv = res.get("conversation") or {}
        conv_id = conv.get("id")
        if not isinstance(conv_id, str) or not _ID.fullmatch(conv_id):
            raise RuntimeError("CreateConversation did not return a valid conversation ID")

        start = time.monotonic()
        deadline = start + timeout_seconds
        final_state = None
        idle_polls = 0
        subagent_wait_polls = 0
        archived_ok = False
        timed_out_and_deleted = False

        def inspect():
            return inspect_transcript(
                conv_id, allowed_stage_root=allowed_stage_root, allowed_read_roots=allowed_read_roots,
                allowed_write_roots=allowed_write_roots, locate=self.transcript_locator,
            )

        def poll_state(conversation_id):
            got = rpc("GetConversation", {"conversationId": conversation_id},
                      timeout=min(30, max(0.001, deadline - time.monotonic())))
            conv_obj = got.get("conversation", got) if isinstance(got, dict) else None
            state = conv_obj.get("state") if isinstance(conv_obj, dict) else None
            return state.get("runState") if isinstance(state, dict) else None

        def child_is_running(child_id):
            if time.monotonic() >= deadline:
                return False
            try:
                state = poll_state(child_id)
            except (LookupError, AssertionError, OSError, RuntimeError, ValueError):
                # Some transports cannot look up child state. The transcript still gates completion.
                return False
            return isinstance(state, str) and bool(state) and state not in {"RUN_STATE_IDLE", "RUN_STATE_CANCELLING"}

        try:
            while time.monotonic() < deadline:
                final_state = poll_state(conv_id)
                if final_state == "RUN_STATE_CANCELLING":
                    break
                if final_state == "RUN_STATE_IDLE":
                    idle_polls += 1
                    if idle_polls >= 3:
                        observed = inspect()
                        delegated = observed["subagent_invocations"] > 0
                        if delegated and any(child_is_running(cid) for cid in observed["child_conversation_ids"]):
                            subagent_wait_polls = 0
                        elif delegated and (
                            not observed["all_children_usage_observed"] or observed["awaiting_subagent_reply"]
                        ):
                            subagent_wait_polls += 1
                            grace_polls = 10 if observed["all_children_usage_observed"] else 15
                            if subagent_wait_polls >= grace_polls:
                                break
                        else:
                            subagent_wait_polls = 0
                            needs_execution = require_plan_execution or observed["plan_exit_observed"]
                            zero_turns = observed["usage_observed_turns"] == 0 and not observed["root_models"]
                            if zero_turns:
                                if idle_polls >= 5:
                                    break
                            elif observed["transcript_exists"] and (not needs_execution or observed["execution_observed"]):
                                break
                else:
                    idle_polls = 0
                    subagent_wait_polls = 0
                time.sleep(min(self.poll_interval, max(0, deadline - time.monotonic())))
            else:
                idle_polls = 0
            if final_state != "RUN_STATE_IDLE" or idle_polls < 3:
                diag_summary = ""
                try:
                    diag = inspect()
                    t_path = (self.transcript_locator(conv_id) if self.transcript_locator is not None
                              else (transcript_full_path(conv_id) if transcript_full_path(conv_id).is_file() else transcript_path(conv_id)))
                    last_rows = ""
                    if t_path and Path(t_path).is_file():
                        parsed_rows = []
                        for ln in Path(t_path).read_text(errors="ignore").splitlines():
                            if ln.strip():
                                try:
                                    parsed_rows.append(json.loads(ln))
                                except json.JSONDecodeError:
                                    pass
                        step_rows = [
                            (
                                r.get("step_index"),
                                r.get("type"),
                                r.get("status"),
                                [(c.get("name"), c.get("args")) for c in (r.get("tool_calls") or [])],
                                (r.get("content") or "")[:200],
                            )
                            for r in parsed_rows
                            if r.get("step_index", 0) >= 1 or r.get("type") != "USER_INPUT"
                        ]
                        last_rows = repr(step_rows)[-1200:]
                    diag_summary = (
                        f", transcript_exists={diag.get('transcript_exists')}, tool_calls={diag.get('tool_calls')}, "
                        f"plan_exit={diag.get('plan_exit_observed')}, execution={diag.get('execution_observed')}, "
                        f"violations={diag.get('isolation_violations')}, last_rows={last_rows!r}"
                    )
                except Exception as exc:
                    diag_summary = f", diag_err={exc!r}"
                try:
                    rpc("DeleteConversation", {"conversationId": conv_id})
                    timed_out_and_deleted = True
                except Exception:
                    timed_out_and_deleted = False
                raise TimeoutError(f"AGY conversation {conv_id} did not settle after execution within {timeout_seconds}s "
                                   f"(state={final_state}, deleted_on_timeout={timed_out_and_deleted}{diag_summary})")
        finally:
            if self.archive_on_close and not timed_out_and_deleted:
                try:
                    upd = rpc(
                        "UpdateConversation",
                        {"conversationId": conv_id, "annotations": {"archived": True}},
                    )
                    upd_obj = upd.get("conversation", upd) if isinstance(upd, dict) else {}
                    anns = upd_obj.get("annotations") if isinstance(upd_obj, dict) else None
                    archived_ok = bool(isinstance(anns, dict) and anns.get("archived") is True)
                except Exception:
                    archived_ok = False

        wall_s = time.monotonic() - start
        telem = inspect()
        if not self.native_orchestrator and telem["subagent_invocations"] > 0:
            telem["isolation_violations"].append("controlled_role_subagent_invocation")
            telem["transcript_isolation_audit"] = "failed"
        if telem["usage_observed_turns"] == 0 and not telem["root_models"] and (
            not telem["isolation_violations"]
            or telem["isolation_violations"] in (["empty_transcript"], [f"missing_transcript:{conv_id}"])
        ):
            raise RuntimeError(
                f"AGY model emitted zero turns (likely quota/rate-limit or immediate abort for {self.model_id}, conv_id={conv_id})"
            )
        if telem["transcript_isolation_audit"] != "passed" or telem["isolation_violations"]:
            raise PermissionError(f"AGY fail-closed isolation check rejected {conv_id}: {telem['isolation_violations']}")
        observed = telem["observed_models"]
        if self.model_id not in telem["root_models"]:
            raise RuntimeError(f"AGY model readback mismatch: expected {self.model_id}, observed={observed}")
        if telem["subagent_invocations"] and (
            not telem["all_children_usage_observed"] or telem["awaiting_subagent_reply"]
        ):
            raise RuntimeError(
                f"AGY subagent round-trip incomplete for {conv_id} "
                f"(all_children_usage_observed={telem['all_children_usage_observed']}, "
                f"awaiting_subagent_reply={telem['awaiting_subagent_reply']})"
            )
        return {
            "conversation_id": conv_id,
            "requested_model": self.model_id,
            "model_readback": observed[0] if len(observed) == 1 else observed,
            "archived": archived_ok,
            "wall_time_seconds": wall_s,
            "billing_mode": "platform_subscription_agy",
            "isolation_mode": "post_turn_allowlist_fail_closed",
            "metering_complete": telem["usage_observed_turns"] > 0 and telem.get("all_children_usage_observed", True),
            **telem,
        }


def check_agy_service():
    """Lightweight ping confirming Antigravity ConversationService reachability (zero LLM invocation)."""
    res = _post_ls("ListConversations", {"pageSize": 1, "includeArchived": False})
    return {"reachable": isinstance(res, dict), "conversations_field": "conversations" in res}
