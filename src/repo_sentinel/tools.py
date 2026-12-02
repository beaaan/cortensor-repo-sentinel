"""OpenMinion @tool definitions for RepoSentinel (read-only inspection + approval-gated report write)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from openminion import tool

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
    "target",
    ".openminion",
    ".openminion-state",
    "demo",
}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_pat", re.compile(r"gh[pousr]_[A-Za-z0-9_]{36,}")),
    ("openai_like_key", re.compile(r"sk-[A-Za-z0-9_-]{24,}")),
    ("private_key_pem", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]


def _resolve_repo(repo_path: str) -> Path:
    root = Path(repo_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Repository path does not exist or is not a directory: {repo_path}")
    return root


def _iter_files(root: Path, max_files: int = 300) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            found.append(Path(dirpath) / fn)
            if len(found) >= max_files:
                return found
    return found


def scan_repository_manifest_impl(repo_path: str) -> dict[str, Any]:
    root = _resolve_repo(repo_path)
    files = _iter_files(root)
    rel_names = [f.relative_to(root).as_posix() for f in files]
    top_names = {p.split("/")[0].lower() for p in rel_names}

    stacks: list[str] = []
    if "pyproject.toml" in top_names or any(p.endswith(".py") for p in rel_names):
        stacks.append("python")
    if "package.json" in top_names:
        stacks.append("node/typescript")
    if "cargo.toml" in top_names or any(p.endswith(".rs") for p in rel_names):
        stacks.append("rust")
    if any(p.endswith(".sol") for p in rel_names):
        stacks.append("solidity")

    checks = {
        "has_readme": any(n.startswith("readme") for n in top_names),
        "has_license": any(n.startswith("license") for n in top_names),
        "has_gitignore": ".gitignore" in top_names,
        "has_env_example": ".env.example" in top_names,
        "has_tests": any("test" in p.lower() for p in rel_names),
    }
    return {
        "repo": root.name,
        "file_count_scanned": len(rel_names),
        "stacks": stacks,
        "checks": checks,
        "sample_files": rel_names[:12],
    }


def scan_secret_hygiene_impl(repo_path: str) -> dict[str, Any]:
    root = _resolve_repo(repo_path)
    files = _iter_files(root)
    findings: list[dict[str, str]] = []

    gitignore_path = root / ".gitignore"
    gitignore_text = gitignore_path.read_text(encoding="utf-8", errors="ignore") if gitignore_path.exists() else ""
    env_ignored = ".env" in gitignore_text

    for f in files:
        rel = f.relative_to(root).as_posix()
        if f.name in {".env", ".env.local"}:
            findings.append({"file": rel, "rule": "unignored_env_file", "severity": "HIGH"})
            continue
        if f.suffix.lower() in {".png", ".jpg", ".mp4", ".webm", ".wasm", ".pdf", ".zip", ".lock"}:
            continue
        if f.stat().st_size > 200_000:
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        for rule_name, pat in SECRET_PATTERNS:
            if pat.search(text):
                findings.append({"file": rel, "rule": rule_name, "severity": "CRITICAL"})

    return {
        "repo": root.name,
        "env_in_gitignore": env_ignored,
        "secret_hits": len(findings),
        "findings": findings[:20],
        "status": "CLEAN" if len(findings) == 0 and env_ignored else "NEEDS_REVIEW",
    }


def audit_dependency_risks_impl(repo_path: str) -> dict[str, Any]:
    root = _resolve_repo(repo_path)
    lockfiles = [name for name in ("uv.lock", "poetry.lock", "bun.lock", "package-lock.json", "Cargo.lock") if (root / name).exists()]
    manifests = [name for name in ("pyproject.toml", "requirements.txt", "package.json", "Cargo.toml") if (root / name).exists()]
    has_ci = (root / ".github" / "workflows").exists()
    return {
        "repo": root.name,
        "manifests": manifests,
        "lockfiles": lockfiles,
        "has_lockfile": len(lockfiles) > 0,
        "has_github_actions": has_ci,
    }


def write_readiness_report_impl(repo_path: str, filename: str, markdown_content: str) -> dict[str, Any]:
    root = _resolve_repo(repo_path)
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name.endswith(".md"):
        raise ValueError("Report filename must be a plain .md filename with no path traversal.")
    target = (root / safe_name).resolve()
    if target.parent != root:
        raise ValueError("Target path escaped repository root.")
    target.write_text(markdown_content, encoding="utf-8")
    return {"written": True, "path": str(target), "bytes": len(markdown_content.encode("utf-8"))}


@tool(min_scope="READ_ONLY", idempotent=True, tags=("audit", "read-only"))
def scan_repository_manifest(repo_path: str) -> str:
    """Inspect repository structure, detected stacks, and release essentials (README, LICENSE, tests, .gitignore)."""
    return json.dumps(scan_repository_manifest_impl(repo_path), indent=2)


@tool(min_scope="READ_ONLY", idempotent=True, tags=("security", "read-only"))
def scan_secret_hygiene(repo_path: str) -> str:
    """Scan workspace files for hardcoded credentials, private keys, and .env hygiene gaps."""
    return json.dumps(scan_secret_hygiene_impl(repo_path), indent=2)


@tool(min_scope="READ_ONLY", idempotent=True, tags=("dependencies", "read-only"))
def audit_dependency_risks(repo_path: str) -> str:
    """Audit dependency manifests, lockfiles, and CI workflow presence."""
    return json.dumps(audit_dependency_risks_impl(repo_path), indent=2)


@tool(min_scope="WRITE_SAFE", dangerous=True, tags=("write", "approval-gated"))
def write_readiness_report(repo_path: str, filename: str, markdown_content: str) -> str:
    """Write a markdown release-readiness report into the repository root (requires operator approval)."""
    return json.dumps(write_readiness_report_impl(repo_path, filename, markdown_content), indent=2)
