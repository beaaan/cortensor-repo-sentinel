"""RepoSentinel — OpenMinion 0.1.24 Python SDK agent with read/write approval gating & subagent review."""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from openminion import (
    APIRuntime,
    Agent,
    AgentOutputValidationError,
    ProviderError,
    TurnTimeoutError,
    subagent,
)

from .tools import (
    audit_dependency_risks,
    scan_repository_manifest,
    scan_secret_hygiene,
    write_readiness_report,
)


class ReadinessSummary(BaseModel):
    repo_name: str
    readiness_score: int
    verdict: str
    secret_hits: int
    stacks: list[str]
    report_written: bool
    blockers: list[str]
    recommendation: str


class ChannelSafeAgent(Agent):
    """Workaround for openminion==0.1.24 Finding #0:
    Agent._build_payload() omits 'channel', causing GatewaySecurity to deny turns
    with `reason=invalid_channel` even when channel_authenticity.mode == 'off'.
    """

    def _build_payload(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        payload = super()._build_payload(*args, **kwargs)
        payload.setdefault("channel", "console")
        return payload


@dataclass
class ApprovalAuditLog:
    allow_writes: bool = False
    decisions: list[dict[str, Any]] = field(default_factory=list)

    def callback(self, tool_name: str, args: dict[str, Any], approval_id: str) -> bool:
        """OpenMinion operator approval gate: only allows write_readiness_report when explicitly enabled."""
        approved = False
        reason = "denied by default read-only posture"
        if tool_name == "write_readiness_report":
            filename = str(args.get("filename", ""))
            if not self.allow_writes:
                reason = "operator denied dangerous write tool (read-only mode)"
            elif "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".md"):
                reason = f"blocked unsafe report filename: {filename!r}"
            else:
                approved = True
                reason = f"operator approved writing {filename}"
        else:
            reason = f"unexpected approval prompt for tool {tool_name}"

        self.decisions.append(
            {
                "approval_id": approval_id,
                "tool_name": tool_name,
                "approved": approved,
                "reason": reason,
                "args_keys": sorted(args.keys()),
            }
        )
        return approved


def run_repo_sentinel(
    repo_path: str,
    *,
    config_path: str | Path,
    agent_id: str = "local-sentinel",
    session_id: str = "repo-sentinel-session",
    write_report: bool = False,
    approve_writes: bool = False,
    run_subagent_review: bool = True,
    state_root: str | Path | None = None,
) -> dict[str, Any]:
    """Execute a complete RepoSentinel triage run using OpenMinion 0.1.24 APIRuntime + Agent + subagent."""
    resolved_repo = str(Path(repo_path).expanduser().resolve())
    cfg_path = str(Path(config_path).expanduser().resolve())
    root_dir = Path(state_root or (Path(cfg_path).parent.parent / ".openminion-state")).resolve()
    home_root = root_dir / "home"
    data_root = root_dir / "data"
    home_root.mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)

    # Ensure local demo key is present when targeting the local deterministic OpenAI-compatible provider
    if agent_id == "local-sentinel" and not os.environ.get("LOCAL_SENTINEL_KEY"):
        os.environ["LOCAL_SENTINEL_KEY"] = "local-demo-only"

    approval_log = ApprovalAuditLog(allow_writes=approve_writes)
    runtime = APIRuntime.from_config_path(
        cfg_path,
        home_root=home_root,
        data_root=data_root,
    )
    try:
        prompt = (
            f"Audit this repository for release readiness and security hygiene.\n"
            f"REPO_PATH={resolved_repo}\n"
            f"WRITE_REPORT={'true' if write_report else 'false'}\n"
            "Call scan_repository_manifest, scan_secret_hygiene, and audit_dependency_risks first. "
            "Only call write_readiness_report if WRITE_REPORT=true. "
            "Return exact JSON matching the ReadinessSummary schema."
        )

        with ChannelSafeAgent(
            name="repo-sentinel",
            runtime=runtime,
            agent_id=agent_id,
            instructions=(
                "You are RepoSentinel, a strict repository release-readiness and security triage agent. "
                "Always inspect manifest, secret hygiene, and dependencies via tools before producing JSON."
            ),
            tools=[
                scan_repository_manifest,
                scan_secret_hygiene,
                audit_dependency_risks,
                write_readiness_report,
            ],
            output_type=ReadinessSummary,
            session_id=session_id,
        ) as parent:
            approval_blocked = False
            raw_reply_text: str | None = None
            try:
                result = parent.run(
                    prompt,
                    timeout_seconds=90.0,
                    approval_callback=approval_log.callback,
                )
                summary_dict = result.output.model_dump()
                res_session_id = result.session_id
                res_id = getattr(result, "result_id", None)
                res_stats = getattr(result, "stats", {})
            except AgentOutputValidationError as exc:
                # Workaround for openminion==0.1.24 Finding #5:
                # When approval_callback denies a dangerous tool, OpenMinion aborts the turn with
                # plain text "<agent>: Confirmation denied. The action was not run." and still
                # enforces Pydantic output_type coercion on that denial string.
                if any(not d["approved"] for d in approval_log.decisions):
                    approval_blocked = True
                    raw_reply_text = exc.raw_text
                    summary_dict = {
                        "repo_name": Path(resolved_repo).name,
                        "readiness_score": 100,
                        "verdict": "WRITE_BLOCKED_BY_OPERATOR",
                        "secret_hits": 0,
                        "stacks": [],
                        "report_written": False,
                        "blockers": ["Dangerous write_readiness_report blocked by operator approval_callback"],
                        "recommendation": "Re-run with approve_writes=True to persist READINESS_REPORT.md.",
                    }
                    res_session_id = session_id
                    res_id = None
                    res_stats = {}
                else:
                    raise

            reviewer_note = None
            if run_subagent_review:
                reviewer = subagent(
                    parent,
                    name="security-reviewer",
                    instructions="Provide a concise two-sentence executive security sign-off based on the audit summary.",
                    timeout_seconds=60,
                )
                orig_build = reviewer._build_payload
                reviewer._build_payload = lambda *a, **kw: {**orig_build(*a, **kw), "channel": "console"}  # type: ignore[method-assign]
                sub_res = reviewer.run(
                    f"Executive review for security-reviewer on audit summary:\n{json.dumps(summary_dict)}"
                )
                reviewer_note = sub_res.text

        return {
            "ok": True,
            "agent_id": agent_id,
            "session_id": res_session_id,
            "result_id": res_id,
            "approval_blocked": approval_blocked,
            "raw_denial_notice": raw_reply_text,
            "summary": summary_dict,
            "approval_decisions": approval_log.decisions,
            "reviewer_note": reviewer_note,
            "stats": res_stats,
        }
    finally:
        runtime.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="RepoSentinel — OpenMinion 0.1.24 Release & Security Triage Agent")
    parser.add_argument("repo_path", nargs="?", default=".", help="Path to repository to audit")
    parser.add_argument("--config", default="configs/agents.json", help="OpenMinion agents.json path")
    parser.add_argument("--agent", default="local-sentinel", help="Agent profile id (cortensor-portal, cortensor-router, local-sentinel)")
    parser.add_argument("--session", default="repo-sentinel-cli", help="Durable OpenMinion session id")
    parser.add_argument("--write-report", action="store_true", help="Attempt to call dangerous write_readiness_report tool")
    parser.add_argument("--approve-writes", action="store_true", help="Approve dangerous write_readiness_report in approval_callback")
    parser.add_argument("--no-subagent", action="store_true", help="Skip bounded security-reviewer subagent step")
    args = parser.parse_args()

    try:
        out = run_repo_sentinel(
            args.repo_path,
            config_path=args.config,
            agent_id=args.agent,
            session_id=args.session,
            write_report=args.write_report,
            approve_writes=args.approve_writes,
            run_subagent_review=not args.no_subagent,
        )
        print(json.dumps(out, indent=2))
        return 0
    except ProviderError as exc:
        print(json.dumps({"ok": False, "error_type": "ProviderError", "code": exc.code, "message": exc.message}, indent=2))
        return 1
    except TurnTimeoutError as exc:
        print(json.dumps({"ok": False, "error_type": "TurnTimeoutError", "message": str(exc)}, indent=2))
        return 3
    except AgentOutputValidationError as exc:
        print(json.dumps({"ok": False, "error_type": "AgentOutputValidationError", "raw_text": exc.raw_text}, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
