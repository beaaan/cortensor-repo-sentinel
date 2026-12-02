# RepoSentinel — Release & Security Readiness Triage Agent (`openminion 0.1.24`)

Built for **[Cortensor Hackathon #5 (DoraHacks `2418`)](https://dorahacks.io/hackathon/2418/detail)** using the official **[OpenMinion 0.1 Python SDK](https://github.com/openminion/openminion)** (`openminion==0.1.24`).

**RepoSentinel** is a small, repeatable, safety-gated Python agent that audits any local repository for release readiness and credential hygiene—strictly separating read-only inspection tools from human-approved file writes—plus a reproducible **[`FINDINGS.md`](FINDINGS.md)** documenting 4 concrete `openminion 0.1.24` SDK rough edges discovered during hands-on development.

---

## Core OpenMinion 0.1.24 Features Demonstrated

1. **Read-Only vs. Dangerous Write `@tool` Separation (`src/repo_sentinel/tools.py`):**
   - `@tool(min_scope="READ_ONLY", idempotent=True)`: `scan_repository_manifest`, `scan_secret_hygiene`, `audit_dependency_risks`.
   - `@tool(min_scope="WRITE_SAFE", dangerous=True)`: `write_readiness_report` (enforces root containment & rejects path traversal).
2. **Human-in-the-Loop `approval_callback` Gate (`src/repo_sentinel/agent.py`):**
   - Intercepts every `write_readiness_report` invocation; denies by default in read-only mode (`approved: false`, file never created) and permits only when operator explicitly approves safe `.md` filenames.
3. **Structured Pydantic Output + Bounded `subagent` Delegation:**
   - Validates final triage into typed `ReadinessSummary` (`output_type=ReadinessSummary`), then delegates executive sign-off to `subagent(parent, name="security-reviewer", ...)`.
4. **Multi-Provider `configs/agents.json` (Cortensor Portal, Cortensor Router, OpenRouter & Local CI Harness):**
   - Switch providers with `--agent cortensor-portal` (`https://api.cortensor.app/v1`, `oss-20b`), `--agent cortensor-router` (`http://127.0.0.1:8080/api/v2/completions`), or `--agent local-sentinel` (zero-key local OpenAI-compatible tool-calling server that exercises 100% of OpenMinion's real HTTP/tool/approval/SQLite runtime in CI).
5. **Reproducible SDK Feedback ([`FINDINGS.md`](FINDINGS.md)):**
   - 4 verified, file-and-line-cited `openminion==0.1.24` findings (`setup --list-providers` vs `factory.py` mismatch, `cortensor` missing-key fail-fast gap, 106 eager built-in tool imports causing ~35–42s Windows cold start, and multi-endpoint `base_url` scoping).

---

## Quickstart

### 1. Install (`uv` + Python 3.12)
```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

### 2. Run Automated Tests (`pytest`)
```bash
PYTHONPATH=src .venv/bin/pytest -v
```

### 3. Run Interactive Web Workbench (Single Process)
```bash
PYTHONPATH=src .venv/bin/python -m repo_sentinel.web
# Open http://127.0.0.1:8790
```

### 4. Run Against Live Cortensor Portal (`oss-20b`)
```bash
export CORTENSOR_API_KEY="<your-cortensor-key>"
PYTHONPATH=src .venv/bin/python -m repo_sentinel.agent . --config configs/agents.json --agent cortensor-portal
```

---

## License
MIT License ([LICENSE](LICENSE)). Built on [`openminion`](https://github.com/openminion/openminion) (Apache-2.0).
