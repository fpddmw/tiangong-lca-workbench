"""Host-isolated client forwarding helper for sandboxed CLI entry points."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
import uuid


def forward_command(command: str, arguments: list[str] | None = None) -> int | None:
    """Forward an approved CLI command to the host scientific queue and return its exit code."""
    directory = os.environ.get("LCI_BENCH_COMMAND_QUEUE")
    if directory is None:
        return None
    base = Path(directory) / uuid.uuid4().hex
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = os.environ.get("PWD")
    request = {"command": command, "args": sys.argv[1:] if arguments is None else arguments, "cwd": cwd}
    incoming = base.with_suffix(".incoming")
    incoming.write_text(json.dumps(request))
    incoming.rename(base.with_suffix(".request"))
    response = base.with_suffix(".response")
    deadline = time.monotonic() + 120
    while not response.is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError("Science command response timed out")
        time.sleep(0.025)
    result = json.loads(response.read_text())
    sys.stdout.write(result["stdout"])
    sys.stderr.write(result["stderr"])
    return result["returncode"]
