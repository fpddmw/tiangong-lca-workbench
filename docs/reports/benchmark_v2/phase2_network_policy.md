# Phase 2 Controlled Open-Web Retrieval Network Policy

- **Schema**: `lci-bench.network-policy.v1`
- **Default Active Harness**: `codex`
- **OS Confinement**: macOS Seatbelt `(deny network*)` + `(allow network-outbound (remote tcp "localhost:<proxy_port>"))`
- **Per-Arm Isolated Cache**: `<stage>/.bench_control/research_cache/` (content-addressed by SHA-256; never shared across arms)
- **Append-Only Provenance Log**: `<stage>/.bench_control/network_provenance.jsonl`

## 1. Dual Channels

1. **`CONNECT` Passthrough (Active Model API Only)**: Opaque TLS tunnel permitted strictly to active-harness model API hosts on TCP 443 with zero prompt/body inspection. All other `CONNECT` targets are rejected with HTTP 403 (`blocked_by_policy`).
   - Default `codex` allowlist: `chatgpt.com`, `api.openai.com`, `auth.openai.com`
2. **Research Retrieval (`POST /research/fetch`, `GET /research/fetch`, read-only `GET`/`HEAD` HTTP proxy)**: Enforces fail-closed policy on initial URL, every manual HTTP 3xx redirect hop, and every resolved DNS IP (DNS-pinned sockets prevent DNS rebinding). Upstream write methods (`POST`/`PUT`/`DELETE`/`PATCH`) are unconditionally blocked.

## 2. Anti-Leakage Denylist

### TianGong Infrastructure, Repositories & Collaboration Platforms
- `tiangong.earth`
- `*.tiangong.earth`
- `supabase.co`
- `*.supabase.co`
- `feishu.cn`
- `*.feishu.cn`
- `larksuite.com`
- `*.larksuite.com`
- `github.com/tiangong-lca/*`
- `raw.githubusercontent.com/tiangong-lca/*`
- `api.github.com/repos/tiangong-lca/*`
- `codeload.github.com/tiangong-lca/*`
- `github.com/tiangong-ai/*`
- `raw.githubusercontent.com/tiangong-ai/*`
- `api.github.com/repos/tiangong-ai/*`
- `codeload.github.com/tiangong-ai/*`

### External LLM / Agent APIs (Preventing Cross-Model Delegation)
- `api.anthropic.com`
- `generativelanguage.googleapis.com`
- `api.deepseek.com`
- `openrouter.ai`
- `api.mistral.ai`
- `api.cohere.ai`
- `api.x.ai`
- `api.groq.com`
- `api.together.xyz`
- `dashscope.aliyuncs.com`
- *Note*: Research fetches (`POST /research/fetch` and plain HTTP proxy) block all LLM API hosts, including the active harness's own model API.

### Restricted Commercial LCI Databases
- `ecoquery.ecoinvent.org`
- `*.ecoquery.ecoinvent.org`
- `gabi.sphera.com`
- `*.gabi.sphera.com`
- `*.ecoinvent.org/database/*`
- `ecoinvent.org/database/*`

### Anti-SSRF Blocked IP Ranges
- `127.0.0.0/8 (IPv4 loopback)`
- `10.0.0.0/8 (RFC1918 private)`
- `172.16.0.0/12 (RFC1918 private)`
- `192.168.0.0/16 (RFC1918 private)`
- `169.254.0.0/16 (IPv4 link-local & cloud metadata)`
- `metadata.google.internal (GCP cloud metadata hostname)`
- `100.64.0.0/10 (RFC6598 CGNAT shared)`
- `0.0.0.0/8 (unspecified)`
- `::1/128 (IPv6 loopback)`
- `fc00::/7 (IPv6 ULA)`
- `fe80::/10 (IPv6 link-local)`
- `::ffff:0:0/96 (IPv4-mapped IPv6 checked against IPv4 rules)`

### Private Benchmark Denylist
- Optional private URL/host/keyword deny rules load from `<stage>/.bench_control/private_network_denylist.json` (host-only, never mounted in workspaces).

## 3. Distinct Retrieval Failure Classes

| `failure_class` | Meaning |
|---|---|
| `ok` | Upstream HTTP 2xx retrieved intact and SHA-256 cached. |
| `blocked_by_policy` | Blocked fail-closed by anti-leakage, commercial LCI, external LLM, write-method, redirect, or anti-SSRF policy. |
| `no_public_data` | Upstream HTTP 404/410 indicating target public resource was not found. |
| `technical_fetch_failure` | Upstream timeout, DNS failure, connection error, HTTP 429/5xx, upstream 401/403, redirect overflow, budget exceeded, or truncated/corrupt body. |

## 4. Session Limits

- `max_redirects`: `5`
- `max_requests_per_session`: `200`
- `max_response_bytes`: `26214400`
- `max_session_bytes`: `104857600`
- `upstream_timeout_seconds`: `20.0`
