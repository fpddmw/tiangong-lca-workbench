"""Small allowlisted summaries of visible tool records. Never retain raw streams."""

import hashlib
import json
import re
from pathlib import PurePosixPath

SENSITIVE = re.compile(
    r"(?i)password|passwd|token|key\b|secret|auth|credential|cookie|bearer|session|private|sk-|gh[pousr]_|https?://|[?&=]|[\w.+-]+@[\w.-]+"
)
SAFE_PROGRAMS = {
    "python",
    "python3",
    "node",
    "rg",
    "grep",
    "cat",
    "ls",
    "head",
    "tail",
    "sed",
    "git",
    "tiangong-lca",
    "tiangong-ai",
    "lca-work",
    "uv",
    "jq",
    "pdftotext",
    "wc",
    "find",
    "make",
}


def fingerprint(value):
    raw = (
        value
        if isinstance(value, str)
        else json.dumps(value, sort_keys=True, ensure_ascii=False)
    ).encode()
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def summary(record):
    result = {}
    args = next(
        (
            record[k]
            for k in ("arguments", "args", "input", "parameters")
            if k in record
        ),
        None,
    )
    if args is None and any(k in record for k in ("command", "query", "path")):
        args = {k: record[k] for k in ("command", "query", "path") if k in record}
    if args is not None:
        result["input"] = fingerprint(args)
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if isinstance(args, dict):
            safe = {}
            for k, v in args.items():
                key = k.lower().replace("_", "")
                if (
                    key in ("startline", "endline", "limit", "offset", "maxresults")
                    and type(v) == int
                ):
                    safe[key] = v
                if not isinstance(v, str):
                    continue
                if key in ("command", "commandline", "cmd"):
                    program = v.strip().split(" ", 1)[0].rsplit("/", 1)[-1]
                    if program in SAFE_PROGRAMS:
                        safe["program"] = program
                elif key in (
                    "file",
                    "path",
                    "targetfile",
                    "filepath",
                    "absolutepath",
                    "inputfile",
                    "outputfile",
                ):
                    name = PurePosixPath(v).name
                    if not SENSITIVE.search(v) and re.fullmatch(
                        r"[\w-][\w.-]{0,80}\.(?:json|csv|xlsx|pdf|md|txt|py)", name
                    ):
                        safe[key] = name
                elif (
                    key in ("query", "searchquery")
                    and len(v) <= 150
                    and not SENSITIVE.search(v)
                    and re.fullmatch(r"[\w .()，。-]+", v)
                    and not re.search(r"[a-zA-Z0-9_-]{22,}|\d{8,}", v)
                ):
                    safe["query"] = v
            result["parameters"] = safe
    out = next(
        (
            record[k]
            for k in ("output", "result", "aggregated_output", "response")
            if k in record
        ),
        None,
    )
    if out is not None:
        result["output"] = fingerprint(out)
        if isinstance(out, str):
            result["output"]["lines"] = len(out.splitlines())
            try:
                out = json.loads(out)
            except ValueError:
                pass
        if isinstance(out, list):
            result["output"]["items"] = len(out)
        if isinstance(out, dict):
            for key in ("items", "results", "rows", "matches"):
                if isinstance(out.get(key), list):
                    result["output"][key] = len(out[key])
    for obj in (out, record):
        if not isinstance(obj, dict):
            continue
        if obj.get("status") in (
            "success",
            "completed",
            "failed",
            "error",
            "cancelled",
            "ok",
            "done",
        ):
            result["status"] = obj["status"]
        if type(obj.get("exit_code")) == int:
            result["exit_code"] = obj["exit_code"]
    return {"evidence": result} if result else {}
