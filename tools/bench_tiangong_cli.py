#!/usr/bin/env python3
import os
import sys

if __name__ == "__main__":
    if os.environ.get("LCI_BENCH_COMMAND_QUEUE"):
        from _lci_bench_boundary import forward_command

        raise SystemExit(forward_command("tiangong-lca", sys.argv[1:]))
    from lci_bench.cli_tools import main

    raise SystemExit(main())
