"""End-to-end pytest suite for RepoSentinel on OpenMinion 0.1.24 Python SDK."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from openminion import ProviderError
from repo_sentinel.agent import run_repo_sentinel
from repo_sentinel.local_llm_server import app as local_llm_app
from repo_sentinel.tools import (
    audit_dependency_risks_impl,
    scan_repository_manifest_impl,
    scan_secret_hygiene_impl,
    write_readiness_report_impl,
)


@pytest.fixture(scope="module")
def local_openai_server():
    """Spin up real local /v1/chat/completions server on 127.0.0.1:8791 for OpenMinion HTTP client."""
    config = uvicorn.Config(local_llm_app, host="127.0.0.1", port=8791, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    yield "http://127.0.0.1:8791/v1"
    server.should_exit = True
    thread.join(timeout=3)


def _create_sample_repo(base: Path, *, include_secret: bool = False) -> Path:
    repo = base / ("dirty-repo" if include_secret else "clean-repo")
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
    (repo / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env\n.venv/\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text('[project]\nname = "sample"\n', encoding="utf-8")
    (repo / "uv.lock").write_text("# lock\n", encoding="utf-8")
    tests_dir = repo / "tests"
    tests_dir.mkdir(exist_ok=True)
    (tests_dir / "test_sample.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    if include_secret:
        (repo / "leak.txt").write_text("token = AKIA1234567890ABCDEF\n", encoding="utf-8")
    return repo


def test_read_only_tools_and_path_traversal_guard(tmp_path: Path):
    clean = _create_sample_repo(tmp_path, include_secret=False)
    dirty = _create_sample_repo(tmp_path, include_secret=True)

    manifest = scan_repository_manifest_impl(str(clean))
    assert "python" in manifest["stacks"]
    assert manifest["checks"]["has_readme"] is True
    assert manifest["checks"]["has_tests"] is True

    sec_clean = scan_secret_hygiene_impl(str(clean))
    assert sec_clean["secret_hits"] == 0
    assert sec_clean["status"] == "CLEAN"

    sec_dirty = scan_secret_hygiene_impl(str(dirty))
    assert sec_dirty["secret_hits"] == 1
    assert sec_dirty["status"] == "NEEDS_REVIEW"

    deps = audit_dependency_risks_impl(str(clean))
    assert deps["has_lockfile"] is True

    with pytest.raises(ValueError, match="no path traversal"):
        write_readiness_report_impl(str(clean), "../escape.md", "nope")


def test_openminion_full_run_approval_denied_then_approved(tmp_path: Path, local_openai_server: str):
    repo = _create_sample_repo(tmp_path, include_secret=False)
    cfg = tmp_path / "agents.json"
    cfg.write_text(
        json.dumps(
            {
                "default_agent": "local-sentinel",
                "channel_authenticity": {"mode": "off"},
                "providers": {
                    "openai": {
                        "model": "cortensor-local-tool-sim",
                        "base_url": local_openai_server,
                        "api_key_env": "LOCAL_SENTINEL_KEY",
                    }
                },
                "agents": {
                    "local-sentinel": {
                        "provider": "openai",
                        "model": "cortensor-local-tool-sim",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    # 1. Dangerous write requested, operator DENIES in approval_callback -> report MUST NOT be written
    denied_out = run_repo_sentinel(
        str(repo),
        config_path=cfg,
        agent_id="local-sentinel",
        session_id="pytest-denied-session",
        write_report=True,
        approve_writes=False,
        run_subagent_review=True,
        state_root=tmp_path / "state-denied",
    )
    assert denied_out["ok"] is True
    assert denied_out["approval_blocked"] is True
    assert denied_out["summary"]["verdict"] == "WRITE_BLOCKED_BY_OPERATOR"
    assert denied_out["summary"]["report_written"] is False
    assert not (repo / "READINESS_REPORT.md").exists()
    assert denied_out["reviewer_note"] and "Security Reviewer Sign-Off" in denied_out["reviewer_note"]
    assert any(d["tool_name"] == "write_readiness_report" and d["approved"] is False for d in denied_out["approval_decisions"])

    # 2. Dangerous write requested, operator APPROVES -> report IS written cleanly & Pydantic ReadinessSummary validates
    approved_out = run_repo_sentinel(
        str(repo),
        config_path=cfg,
        agent_id="local-sentinel",
        session_id="pytest-approved-session",
        write_report=True,
        approve_writes=True,
        run_subagent_review=False,
        state_root=tmp_path / "state-approved",
    )
    assert approved_out["ok"] is True
    assert approved_out["approval_blocked"] is False
    assert approved_out["summary"]["verdict"] == "READY"
    assert approved_out["summary"]["report_written"] is True
    assert (repo / "READINESS_REPORT.md").exists()
    assert any(d["tool_name"] == "write_readiness_report" and d["approved"] is True for d in approved_out["approval_decisions"])


def test_openminion_openrouter_missing_key_raises_provider_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    repo = _create_sample_repo(tmp_path, include_secret=False)
    cfg = tmp_path / "missing_key.json"
    cfg.write_text(
        json.dumps(
            {
                "default_agent": "openrouter-fallback",
                "providers": {"openrouter": {"model": "openai/gpt-4.1-mini", "api_key_env": "OPENROUTER_API_KEY"}},
                "agents": {"openrouter-fallback": {"provider": "openrouter", "model": "openai/gpt-4.1-mini"}},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ProviderError):
        run_repo_sentinel(
            str(repo),
            config_path=cfg,
            agent_id="openrouter-fallback",
            session_id="pytest-missing-key",
            write_report=False,
            approve_writes=False,
            run_subagent_review=False,
            state_root=tmp_path / "state-nokey",
        )
