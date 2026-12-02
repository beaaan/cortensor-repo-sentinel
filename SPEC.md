# RepoSentinel — Technical Specification & Live Gate Audit

**Hackathon:** [Cortensor Hackathon #5 (DoraHacks `2418`)](https://dorahacks.io/hackathon/2418/detail)  
**Verified Live Audit Date:** 2026-12-02 UTC  
**Prize Pool:** **$1,150 USD cash**  
**Deadline:** 2026-12-19 07:59 UTC (shipped & verified Dec 2, 2026)  
**Live Competition:** **`0` BUIDLs** / 238 hackers

---

## 1. Live Gate Audit (All Checks PASSED)

| Gate | Live Verification Result (2026-12-02 UTC) | Status |
|---|---|---|
| **Competition** | `0` BUIDLs / 238 registered hackers on DoraHacks | PASS (Ultra-low) |
| **Eligibility** | Global virtual hackathon (Vietnam eligible, `$0` upfront) | PASS |
| **Official SDK** | `openminion==0.1.24` live on PyPI (`>=3.11`, Apache-2.0); installed & verified cleanly on CPython 3.12.15 | PASS |
| **Built-in Cortensor Providers** | Verified via `openminion setup --list-providers --json`: `cortensor-portal` (`https://api.cortensor.app/v1`, `oss-20b`, `CORTENSOR_API_KEY`) & `cortensor-router` (`http://127.0.0.1:8080/api/v2/completions`, `gpt-oss-20b`) | PASS |
| **Deliverables** | Small working Python agent on OpenMinion 0.1 SDK + repeatable workflow + real model-backed run demo + honest reproducible `FINDINGS.md` bug/rough-edge report | VERIFIED |

---

## 2. Workflow & Architecture: **RepoSentinel**

**One-liner:** Repeatable Repository Release & Security Readiness Triage Agent built natively on **`openminion 0.1.24`** — separating read-only inspection tools from human-approved report writes, with durable sessions, bounded subagent review, multi-provider switching (`cortensor-portal`, `cortensor-router`, `openrouter`, and a real local OpenAI-compatible tool-calling harness for zero-key CI), plus a crisp interactive web dashboard and honest `FINDINGS.md`.

### Core OpenMinion 0.1.24 Primitives Used
1. **Read-Only `@tool(min_scope="READ_ONLY", idempotent=True)` Tools:**
   - `scan_repository_manifest(repo_path)` — inventories files, detects stack, checks README/LICENSE/`.gitignore`/tests.
   - `scan_secret_hygiene(repo_path)` — scans tracked/workspace files for leaked keys, `.env` hygiene, and private-key patterns.
   - `audit_dependency_risks(repo_path)` — verifies lockfiles, dependency pinning, and build configuration.
2. **Dangerous Write `@tool(min_scope="WRITE", dangerous=True)` Tool + `approval_callback` Gate:**
   - `write_readiness_report(repo_path, filename, markdown_content)` — strictly blocked unless operator `approval_callback` explicitly approves both the tool name and sanitized target filename inside the repository root (rejects path traversal and unapproved writes).
3. **Runtime Lifecycle & Multi-Agent Delegation:**
   - Shared `APIRuntime` + durable `session_id` continuity + bounded `subagent(parent, name="security-reviewer", ...)` + explicit `ProviderError` / `TurnTimeoutError` / `AgentOutputValidationError` handling.
4. **Honest SDK Report (`FINDINGS.md`):**
   - Documents real, reproducible observations gathered while building and testing on `openminion==0.1.24` (Windows + CPython 3.12.15), including exact reproduction commands and actionable recommendations for the Cortensor / OpenMinion team.
