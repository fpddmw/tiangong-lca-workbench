"""Neutral read-only evidence corpus CLI (`lci-corpus`) shared across P1, P2, and P3."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .store import CorpusStore


def dispatch_corpus_command(
    stage_root: Path,
    command: str,
    *,
    query: str = "",
    doc_id: str | None = None,
    page: int | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    store = CorpusStore(Path(stage_root).resolve() / "corpus")
    if command == "list":
        return {"ok": True, "documents": store.list_docs()}
    if command == "search":
        return {"ok": True, "hits": store.search(query, limit=limit)}
    if command == "toc":
        if not doc_id:
            raise ValueError("'toc' requires doc_id")
        return {"ok": True, **store.get_toc(doc_id)}
    if command == "read-page":
        if not doc_id or page is None:
            raise ValueError("'read-page' requires doc_id and page")
        return {"ok": True, **store.read_page(doc_id, page)}
    raise ValueError(f"Unknown lci-corpus command: {command!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-root", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list")

    p_search = sub.add_parser("search")
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--limit", type=int, default=20)

    p_toc = sub.add_parser("toc")
    p_toc.add_argument("--doc-id", required=True)

    p_page = sub.add_parser("read-page")
    p_page.add_argument("--doc-id", required=True)
    p_page.add_argument("--page", type=int, required=True)

    args = parser.parse_args(argv)
    kwargs: dict[str, Any] = {}
    if hasattr(args, "query"):
        kwargs["query"] = args.query
    if hasattr(args, "limit"):
        kwargs["limit"] = args.limit
    if hasattr(args, "doc_id"):
        kwargs["doc_id"] = args.doc_id
    if hasattr(args, "page"):
        kwargs["page"] = args.page
    res = dispatch_corpus_command(args.stage_root, args.command, **kwargs)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
