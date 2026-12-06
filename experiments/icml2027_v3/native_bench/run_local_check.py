"""Execute a bounded quantitative Python check against a frozen public review packet."""

import argparse
import ast
import hashlib
import io
import json
import math
import sys
from contextlib import redirect_stdout
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

FORBIDDEN = (ast.ClassDef, ast.Global, ast.Nonlocal, ast.Delete)
SAFE_MODULES = {"fractions", "decimal", "math", "json", "statistics"}
BLOCKED_ATTRS = {"mro", "format", "format_map"}


def _strip_safe_imports(tree):
    kept = []
    for stmt in tree.body:
        if isinstance(stmt, ast.Import) and all(a.name in SAFE_MODULES and a.asname in (None, a.name) for a in stmt.names):
            continue
        if isinstance(stmt, ast.ImportFrom) and stmt.level == 0 and stmt.module in SAFE_MODULES:
            continue
        kept.append(stmt)
    tree.body = kept
    return tree


def run(packet, script, expected_sha):
    body, source = packet.read_bytes(), script.read_bytes()
    digest = hashlib.sha256(body).hexdigest()
    if digest != expected_sha:
        raise ValueError("Review packet digest mismatch")
    if len(source) > 12000:
        raise ValueError("Check exceeds the source length limit")
    tree = _strip_safe_imports(ast.parse(source))
    nodes = list(ast.walk(tree))
    for node in nodes:
        if (isinstance(node, (ast.Import, ast.ImportFrom, *FORBIDDEN))
            or isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr in BLOCKED_ATTRS)
            or isinstance(node, ast.Name) and node.id.startswith("_")):
            raise ValueError("Use the supplied quantitative primitives only")
    if not (any(isinstance(node, ast.Name) and node.id == "packet" for node in nodes)
            and any(isinstance(node, (ast.BinOp, ast.Compare, ast.Assert))
                    for node in nodes)):
        raise ValueError("The script must use the packet and perform a quantitative check")
    safe = dict(abs=abs, all=all, any=any, bool=bool, dict=dict, enumerate=enumerate, float=float,
                int=int, len=len, list=list, max=max, min=min, print=print, range=range, round=round,
                set=set, sorted=sorted, str=str, sum=sum, tuple=tuple, zip=zip)
    scope = dict(__builtins__=safe, packet=json.loads(body), Fraction=Fraction, Decimal=Decimal,
                 math=math, json=json, sqrt=math.sqrt, log10=math.log10, isclose=math.isclose)
    output = io.StringIO()
    failure = None
    try:
        with redirect_stdout(output):
            exec(compile(tree, "<review check>", "exec"), scope)
    except AssertionError as exc:
        failure = str(exc)[:1000] or "Quantitative assertion failed"
    return {"status": "executed", "passed": failure is None, "assertion_failure": failure, "packet_sha256": digest,
            "script_sha256": hashlib.sha256(source).hexdigest(), "stdout": output.getvalue()[-4000:]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--packet", type=Path, required=True)
    cli.add_argument("--sha256", required=True)
    cli.add_argument("--script", type=Path, required=True)
    args = cli.parse_args()
    try:
        print(json.dumps(run(args.packet, args.script, args.sha256), sort_keys=True))
    except Exception as exc:
        print(f"Check failed: {exc}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
