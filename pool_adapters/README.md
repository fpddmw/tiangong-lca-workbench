# Stateless Worker Pool Adapters (`pool_adapters/`)

`pool_adapters/` preserves only the lightweight, stateless execution adapters extracted from the former multi-agent runtime so low-cost headless workers remain available without any board, task ledger, or Lead daemon coupling:

- `dsh_headless.py` + `dsh/` (`runner.mjs`, `policy.mjs`, `delivery.mjs`, `dsh_goal.mjs`, `dsh_native.mjs`, `dsh_sse_diagnostics.mjs`): DeepSeek Harness headless adapter.
- `devin_acp.py`: Devin ACP streaming client adapter.
- `safe_diagnostics.py` / `safe_diagnostics.mjs`: Redacted execution diagnostics helpers.
- `profiles/`: Template pool/profile JSON configs (`dsh*.json`, `devin*.json`, `openai-responses-grant.example.json`), containing zero credentials or private user paths.
- `_common.py`: Minimal shared helpers without any dependency on `demand`, `worker`, `ledger`, or `workbench.sqlite`.

See `docs/METHOD_AND_HARNESS_DESIGN.md` for how `lci_bench/host_routing.py` binds routing profiles (`homo-codex`, `homo-dsh`, etc.) to these adapters.
