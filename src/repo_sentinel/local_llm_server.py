"""Lightweight OpenAI-compatible /v1/chat/completions server for deterministic CI & zero-key local demos.

Exercises 100% of OpenMinion 0.1.24's real HTTP client, real tool-calling loop, real approval_callback
enforcement, durable SQLite sessions, and subagent delegation without requiring a paid API key.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="RepoSentinel Local OpenAI-Compatible Test Provider")


class ChatRequest(BaseModel):
    model: str = "cortensor-local-tool-sim"
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any = None


def _extract_repo_path(messages: list[dict[str, Any]]) -> str:
    for m in messages:
        if m.get("role") != "user":
            continue
        content = m.get("content")
        if isinstance(content, str):
            match = re.search(r"REPO_PATH=([^\r\n\"'`,;]+)", content)
            if match:
                return match.group(1).strip()
    return "."


def _wants_write(messages: list[dict[str, Any]]) -> bool:
    for m in messages:
        content = m.get("content")
        if isinstance(content, str) and "WRITE_REPORT=true" in content:
            return True
    return False


def _called_tool_names(messages: list[dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for m in messages:
        if m.get("role") == "assistant" and isinstance(m.get("tool_calls"), list):
            for tc in m["tool_calls"]:
                fn = tc.get("function", {}).get("name")
                if fn:
                    names.add(fn)
    return names


def _tool_outputs_by_name(messages: list[dict[str, Any]]) -> dict[str, str]:
    id_to_name: dict[str, str] = {}
    outputs: dict[str, str] = {}
    for m in messages:
        if m.get("role") == "assistant" and isinstance(m.get("tool_calls"), list):
            for tc in m["tool_calls"]:
                id_to_name[tc.get("id", "")] = tc.get("function", {}).get("name", "")
        elif m.get("role") == "tool":
            tc_id = m.get("tool_call_id", "")
            name = m.get("name") or id_to_name.get(tc_id, "")
            if name:
                outputs[name] = str(m.get("content", ""))
    return outputs


def _tool_call_response(model: str, call_id: str, fn_name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"chatcmpl-{call_id}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": fn_name, "arguments": json.dumps(args)},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 120, "completion_tokens": 28, "total_tokens": 148},
    }


def _text_response(model: str, content: str) -> dict[str, Any]:
    return {
        "id": f"chatcmpl-{int(time.time() * 1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 220, "completion_tokens": 90, "total_tokens": 310},
    }


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "provider": "local-openai-compatible"}


@app.post("/v1/chat/completions")
def chat_completions(req: ChatRequest) -> dict[str, Any]:
    available_tools = {
        t.get("function", {}).get("name")
        for t in (req.tools or [])
        if isinstance(t, dict) and isinstance(t.get("function"), dict)
    }
    called = _called_tool_names(req.messages)
    outputs = _tool_outputs_by_name(req.messages)
    repo_path = _extract_repo_path(req.messages)

    # Subagent or plain synthesis prompt (no tools attached)
    if not available_tools:
        joined = "\n".join(str(m.get("content", "")) for m in req.messages if m.get("role") == "user")
        if "security-reviewer" in joined.lower() or "executive review" in joined.lower():
            return _text_response(
                req.model,
                "Security Reviewer Sign-Off: Secret hygiene scan returned 0 leaked credentials, .gitignore protects .env, and write actions remain strictly gated behind operator approval.",
            )
        return _text_response(req.model, "OpenMinion session turn acknowledged.")

    # Step 1..3: Execute read-only inspection tools deterministically through OpenMinion's tool loop
    if "scan_repository_manifest" in available_tools and "scan_repository_manifest" not in called:
        return _tool_call_response(req.model, "call_manifest_1", "scan_repository_manifest", {"repo_path": repo_path})
    if "scan_secret_hygiene" in available_tools and "scan_secret_hygiene" not in called:
        return _tool_call_response(req.model, "call_secrets_2", "scan_secret_hygiene", {"repo_path": repo_path})
    if "audit_dependency_risks" in available_tools and "audit_dependency_risks" not in called:
        return _tool_call_response(req.model, "call_deps_3", "audit_dependency_risks", {"repo_path": repo_path})

    # Step 4: Optional dangerous write tool (tests OpenMinion's approval_callback gate!)
    if _wants_write(req.messages) and "write_readiness_report" in available_tools and "write_readiness_report" not in called:
        md = (
            "# Release Readiness Report (Generated by RepoSentinel / OpenMinion 0.1)\n\n"
            f"- **Target:** `{repo_path}`\n"
            "- **Secret Hygiene:** Verified via `scan_secret_hygiene`\n"
            "- **Dependencies:** Verified via `audit_dependency_risks`\n"
        )
        return _tool_call_response(
            req.model,
            "call_write_4",
            "write_readiness_report",
            {"repo_path": repo_path, "filename": "READINESS_REPORT.md", "markdown_content": md},
        )

    def _unwrap_tool_json(raw: str) -> dict[str, Any]:
        if not raw:
            return {}
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and isinstance(obj.get("outputs"), dict) and isinstance(obj["outputs"].get("data"), str):
                inner = json.loads(obj["outputs"]["data"])
                return inner if isinstance(inner, dict) else {}
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    manifest = _unwrap_tool_json(outputs.get("scan_repository_manifest", ""))
    secrets = _unwrap_tool_json(outputs.get("scan_secret_hygiene", ""))
    deps = _unwrap_tool_json(outputs.get("audit_dependency_risks", ""))
    write_obj = _unwrap_tool_json(outputs.get("write_readiness_report", ""))
    report_written = bool(write_obj.get("written")) or (
        Path(repo_path).exists() and (Path(repo_path) / "READINESS_REPORT.md").exists()
    )

    secret_hits = int(secrets.get("secret_hits", 0))
    checks = manifest.get("checks", {})
    score = 100
    blockers: list[str] = []
    if secret_hits > 0:
        score -= 40
        blockers.append(f"Found {secret_hits} potential secret hit(s)")
    if not checks.get("has_readme", True):
        score -= 15
        blockers.append("Missing README.md")
    if not checks.get("has_license", True):
        score -= 10
        blockers.append("Missing LICENSE")
    if not checks.get("has_tests", True):
        score -= 15
        blockers.append("No test files detected")
    if not deps.get("has_lockfile", False):
        score -= 5

    verdict = "READY" if score >= 80 and secret_hits == 0 else "NEEDS_FIXES"
    summary_obj = {
        "repo_name": manifest.get("repo", "unknown"),
        "readiness_score": max(0, score),
        "verdict": verdict,
        "secret_hits": secret_hits,
        "stacks": manifest.get("stacks", []),
        "report_written": report_written,
        "blockers": blockers,
        "recommendation": (
            "Repository passed release-readiness and secret-hygiene checks."
            if verdict == "READY"
            else "Resolve listed blockers before tagging a public release."
        ),
    }
    return _text_response(req.model, json.dumps(summary_obj, indent=2))
