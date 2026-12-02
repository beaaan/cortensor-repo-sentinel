# OpenMinion 0.1.24 SDK Builder Findings (`FINDINGS.md`)

**Tested Package:** `openminion==0.1.24` (installed via `uv pip install openminion` from PyPI)  
**Environment:** Windows 11 x86_64 · CPython `3.12.15` · `pydantic==2.14.4` · `sqlalchemy==2.1.9` · `sophiagraph==0.0.12`  
**Agent Built:** `RepoSentinel` (`src/repo_sentinel/`) — Release & Security Readiness Triage Agent using `APIRuntime`, `Agent`, `@tool(min_scope=..., dangerous=...)`, `approval_callback`, `subagent`, structured `output_type`, and multi-provider `agents.json`.

---

## What Worked Smoothly

1. **Ergonomic `@tool` Decorator + Scope Separation (`openminion.tool`):**
   - Separating read-only inspection (`@tool(min_scope="READ_ONLY", idempotent=True)`) from state-mutating actions (`@tool(min_scope="WRITE", dangerous=True)`) is crystal-clear and cleanly integrates with `Agent.run(..., approval_callback=...)`.
2. **Typed Structured Outputs (`output_type=ReadinessSummary`):**
   - Pydantic v2 model validation on `AgentRunResult.output` worked reliably out-of-the-box with explicit `AgentOutputValidationError` handling.
3. **Bounded Delegation (`subagent(parent, name=..., timeout_seconds=...)`):**
   - Spawning a scoped child reviewer agent sharing the parent's runtime worked cleanly without leaking custom tools to the subagent.
4. **Isolated Runtime Roots (`APIRuntime.from_config_path(..., home_root=..., data_root=...)`):**
   - Isolating SQLite sessions & home state per project/test directory made automated `pytest` verification reproducible without polluting `~/.openminion`.

---

## Reproducible Rough Edges & Bugs Discovered

### Finding #0 (Critical SDK Bug) — `Agent.run()` Omits `channel`, Triggering `RuntimeError: inbound authenticity denied (reason=invalid_channel, mode=warn)`
- **Where:** `openminion/api/agent.py:171-176` (`Agent._build_payload`) + `openminion/services/gateway/security.py:78-135` (`GatewaySecurity.enforce_inbound_authenticity`).
- **What Happened:** `OpenMinionConfig().channel_authenticity` defaults to `ChannelAuthenticityConfig(mode='warn', trusted_channels=['console'])`. However, the public Python SDK `Agent._build_payload(...)` constructs the turn payload without setting `"channel"`, so the gateway receives `channel=""` and **hard-denies** the turn even in `mode='warn'` with:
  ```text
  RuntimeError: inbound authenticity denied (reason=invalid_channel, mode=warn)
  ```
- **Workaround Used in RepoSentinel:** Subclass `Agent` (`ChannelSafeAgent` in `src/repo_sentinel/agent.py`) to inject `"channel": "console"` into `_build_payload(...)` (note: setting `"channel_authenticity": {"mode": "off"}` in `agents.json` is NOT sufficient because empty `channel=""` is rejected even when `mode=off`!).
- **Suggested Fix:** Set `"channel": "console"` (or `"sdk"`) inside `Agent._build_payload(...)`, or treat empty `channel=""` from trusted in-process `APIRuntime` calls as trusted when `mode == "warn"`.

### Finding #1 — Provider ID Mismatch Between `openminion setup --list-providers --json` and `factory.py` (High DX Friction)
- **Where:** `openminion/modules/llm/providers/factory.py:28-40` (`SUPPORTED_PROVIDERS`) & `factory.py:254-381` (`_provider_settings_for_llmctl_bridge`).
- **What Happened:** Running `openminion setup --list-providers --json` outputs provider `id` values including `"cortensor-portal"`, `"cortensor-router"`, `"custom-openai-compatible"`, `"deepseek"`, `"gemini"`, `"mistral"`, etc. When a developer copies `"provider": "custom-openai-compatible"` or `"provider": "cortensor-portal"` into `agents.json` and initializes `APIRuntime.from_config_path(...)`, OpenMinion fails with:
  ```text
  ProviderError: Unknown provider 'custom-openai-compatible'. Supported: anthropic, cerebras, claude, cortensor, echo, groq, ollama, openai, openrouter
  ```
- **Root Cause:** The setup catalog exposes human-friendly preset IDs that `openminion setup` translates to `"provider": "openai"` + `providers.openai.base_url`, but `factory.py` rejects those exact IDs if authored directly in `agents.json`.
- **Workaround Used in RepoSentinel:** Use `"provider": "openai"` with `providers.openai.base_url` (e.g., `https://api.cortensor.app/v1` for Cortensor Portal) or `"provider": "cortensor"` for direct Cortensor Router.
- **Suggested Fix:** Add an alias normalization map in `factory.py` (e.g. `cortensor-portal` / `custom-openai-compatible` -> `openai` with catalog default `base_url`) OR print a `runtime_provider` field alongside `id` in `setup --list-providers --json`.

### Finding #2 — Inconsistent Missing-API-Key Fail-Fast Behavior for `provider: "cortensor"`
- **Where:** `openminion/modules/llm/providers/factory.py:368-378` vs. `factory.py:101-106` (`openai`), `135-142` (`openrouter`), `332-339` (`cerebras`), `350-355` (`groq`).
- **What Happened:** `openai`, `anthropic`, `openrouter`, `cerebras`, and `groq` all fail fast inside `_provider_settings_for_llmctl_bridge` with a helpful `ProviderError` naming the exact missing env var (`Set providers.<x>.api_key or export <ENV>`). In contrast, `if key == "cortensor":` returns `("cortensor", model, payload)` even when `payload["api_key"] == ""`, deferring failure until an actual HTTP request fails at runtime.
- **Suggested Fix:** Add an explicit check for empty `api_key` (unless targeting an unauthenticated local router) or emit a clear startup warning consistent with the other providers.

### Finding #3 — Cold-Start Latency (~35–42s on Windows) from Eager Registration of All 106 Built-in Tools
- **Where:** `openminion/api/core/infrastructure.py` -> `openminion/modules/tool/bootstrap.py` (`tools_loaded: 106`).
- **What Happened:** Initializing `APIRuntime.from_config_path(...)` for a minimal 4-tool Python SDK agent eagerly imports and registers all 106 built-in tool modules (`k8s`, `iac`, `gitops`, `cloud_ops`, `scrapling`, `firecrawl`, `tinyfish`, `serpapi`, `brave`, `gws`, `sophiagraph`, etc.), taking ~35–42 seconds on Windows CPython 3.12 before the first agent turn runs.
- **Impact:** Slows down CLI agents, serverless functions, and `pytest` iteration loops significantly.
- **Suggested Fix:** Support lazy tool-module loading or an explicit `APIRuntime.from_config_path(..., builtin_tools=False)` flag for Python SDK apps that only register their own `@tool` functions.

### Finding #4 — Per-Agent `base_url` / `api_key_env` Placement Ambiguity in `agents.json`
- **Where:** `openminion/modules/llm/providers/factory.py:264-280`.
- **What Happened:** `factory.py` reads `base_url` and `api_key_env` from `config.providers.<provider>` rather than flat keys under `config.agents.<agent_id>`. When two agents share `"provider": "openai"` (e.g., `cortensor-portal` + `local-sentinel`), putting `base_url` only under `agents.<id>` does not override `providers.openai.base_url`.
- **Suggested Fix:** Allow per-agent `base_url` / `api_key_env` overrides on `AgentConfig` to merge over `providers.<provider>`, making multi-endpoint OpenAI-compatible routing (`cortensor-portal` + local OpenAI-compatible server in one `agents.json`) seamless.

### Finding #5 — Combining `output_type=<PydanticModel>` With `approval_callback` Denial Raises `AgentOutputValidationError`
- **Where:** `openminion/api/agent.py:370` (`Agent._run_once` -> `self._coerce_output(reply_text)`).
- **What Happened:** When an operator's `approval_callback` returns `False` for a `@tool(dangerous=True)` tool, OpenMinion safely prevents execution and terminates the turn with plain text `"<agent_id>: Confirmation denied. The action was not run."`. However, `Agent._run_once()` unconditionally passes that plain-text denial banner into `self._coerce_output(reply_text)` when `output_type` is a Pydantic model, raising `AgentOutputValidationError` instead of either feeding the tool denial back to the LLM to synthesize valid JSON or returning a structured denial status.
- **Workaround Used in RepoSentinel:** Catch `AgentOutputValidationError` when `ApprovalAuditLog.decisions` records `approved == False` and surface a clean structured `approval_blocked: True` payload.
- **Suggested Fix:** Either feed the denied tool result back to the model so it can complete its structured `output_type` response, or introduce a typed `ApprovalDeniedError` / `status="approval_denied"` field on `AgentRunResult`.

---

## Summary Table

| # | Area | Severity | Reproducible? | Status / Workaround |
|---|---|---|---|---|
| 0 | `Agent._build_payload` omits `channel` -> `invalid_channel` error even in `mode=off` | **Critical** | 100% | `ChannelSafeAgent` shim sets `"channel": "console"` |
| 1 | `setup --list-providers` vs `factory.py` IDs | High (DX) | 100% | Documented + mapped via `provider: "openai"` in `configs/agents.json` |
| 2 | `cortensor` missing-key fail-fast gap | Medium | 100% | Explicit key check in CLI/web runner |
| 3 | 106 eager built-in tool imports (~35–42s Windows cold start) | High (Perf) | 100% | Shared long-lived `APIRuntime` in web server & single-session tests |
| 4 | Multi-endpoint `openai` `base_url` scoping in `agents.json` | Medium (DX) | 100% | Separate config profiles / runtime override |
| 5 | `output_type` Pydantic coercion crashes on `approval_callback` denial text | High (DX) | 100% | Handled cleanly in `run_repo_sentinel` via `approval_blocked` |
