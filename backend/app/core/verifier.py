"""Verification engine.

Dobot never reports "Done." on the strength of its own execution log. Each tool knows how to check the
real world (does the file exist, does the page have the confirmation text, did the process appear), and
the verifier runs those checks, classifies failures, and produces the user-facing summary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.core.next_action import AMBIGUOUS
from app.events import EventBus, EventType, get_event_bus
from app.logging_setup import get_logger
from app.schemas import (
    CheckResult,
    ExecutionResult,
    Goal,
    PlanStep,
    Receipt,
    ReceiptOutput,
    StepStatus,
    TaskStatus,
    VerificationResult,
)
from app.tools.base import Tool, ToolContext
from app.tools.registry import ToolRegistry

logger = get_logger(__name__)

TRANSIENT_HINTS = re.compile(
    r"(?i)(timed? ?out|timeout|temporarily|rate limit|429|503|connection reset|"
    r"network|try again|took too long)"
)
PERMISSION_HINTS = re.compile(r"(?i)(permission denied|access is denied|not authorized|403|401|eperm)")
MISSING_HINTS = re.compile(r"(?i)(not found|no such file|does not exist|enoent|404)")
USER_HINTS = re.compile(r"(?i)(requires login|sign in|authentication|approval|captcha|2fa)")


@dataclass
class FailureAnalysis:
    recoverable: bool
    category: str
    suggestion: str = ""
    ask_user: str = ""
    retry_recommended: bool = False
    retries: int = 0


class TaskVerification(BaseModel):
    """Aggregate verification result for a whole task (serialised into the task record)."""

    verified: bool
    total_checks: int = 0
    failed_checks: list[str] = Field(default_factory=list)
    unverifiable: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    def summary_line(self) -> str:
        if self.unverifiable and not self.failed_checks:
            return f"completed, but {len(self.unverifiable)} step(s) could not be independently verified"
        if self.verified and not self.total_checks:
            return "no independent checks"
        if self.verified:
            return f"verified ({self.total_checks} checks passed)"
        return f"{len(self.failed_checks)} verification check(s) failed"


class Verifier:
    def __init__(self, registry: ToolRegistry, bus: EventBus | None = None) -> None:
        self.registry = registry
        self.bus = bus or get_event_bus()

    async def verify_step(
        self,
        step: PlanStep,
        result: ExecutionResult,
        ctx: ToolContext,
        *,
        task_id: str = "",
    ) -> VerificationResult:
        tool = self.registry.get(step.action.tool)
        if tool is None:
            return VerificationResult(
                verified=False,
                checks=[CheckResult(name="tool_known", passed=False, detail=step.action.tool)],
                skipped_reason="unknown tool",
            )
        try:
            verification = await tool.verify(step.action.params, result, ctx)
        except Exception as exc:  # noqa: BLE001 - a verifier bug must not fake success
            logger.warning("verification failed for %s (%s)", step.action.tool, exc)
            verification = VerificationResult(
                verified=False,
                checks=[CheckResult(name="verification_error", passed=False, detail=str(exc)[:200])],
                skipped_reason="verifier raised",
            )
        await self.bus.emit(
            EventType.VERIFICATION,
            message=(
                f"{step.action.tool}: {verification.summary or verification.skipped_reason}"
                if (verification.summary or verification.skipped_reason)
                else f"{step.action.tool}: verified"
            ),
            task_id=task_id,
            step_id=step.id,
            verified=verification.verified,
            checks=[check.model_dump() for check in verification.checks],
        )
        return verification

    @staticmethod
    def analyse_failure(result: ExecutionResult) -> FailureAnalysis:
        message = f"{result.error or ''} {result.raw_output or ''}"
        if AMBIGUOUS.search(message):
            return FailureAnalysis(
                recoverable=False,
                category="ambiguous",
                ask_user="Please identify the exact target before continuing.",
            )
        if USER_HINTS.search(message):
            return FailureAnalysis(
                recoverable=True,
                category="needs_user",
                ask_user="This requires you to sign in or approve something before I can continue.",
                suggestion="wait for the user, then retry the same step",
            )
        if PERMISSION_HINTS.search(message):
            return FailureAnalysis(
                recoverable=False,
                category="permission",
                suggestion="the action is outside what the sandbox permits",
            )
        if MISSING_HINTS.search(message):
            return FailureAnalysis(
                recoverable=False,
                category="missing",
                suggestion="the target does not exist; re-check the path or URL",
            )
        if TRANSIENT_HINTS.search(message):
            return FailureAnalysis(
                recoverable=True,
                category="transient",
                suggestion="network hiccup — retry once with backoff",
                retry_recommended=True,
                retries=1,
            )
        return FailureAnalysis(
            recoverable=False,
            category="unknown",
            suggestion="report the failure and let the user decide",
        )

    @staticmethod
    async def verify_task(
        steps: list[PlanStep],
        *,
        memory_written: bool = False,
        sources: list[dict[str, Any]] | None = None,
    ) -> TaskVerification:
        failed: list[str] = []
        unverifiable: list[str] = []
        notes: list[str] = []
        total = 0
        for step in steps:
            verification = step.verification or {}
            checks = verification.get("checks") or []
            total += len(checks)
            if verification.get("skipped_reason") and not checks and not verification.get("verified"):
                unverifiable.append(f"{step.action.tool}: {verification['skipped_reason']}")
                continue
            for check in checks:
                if not check.get("passed"):
                    failed.append(f"{step.action.tool}:{check.get('name')}")
        if memory_written:
            notes.append("memory updated")
        if sources:
            notes.append(f"{len(sources)} source(s) cited")
        verified = not failed
        return TaskVerification(
            verified=verified,
            total_checks=total,
            failed_checks=failed,
            unverifiable=unverifiable,
            notes=notes,
        )

    def goal_for(self, steps: list[PlanStep], message: str, workspace: str) -> Goal:
        """Accept only registered checks, never claims supplied in a model's `expected` text."""
        goal = Goal(workspace=workspace)
        no_send = re.search(r"\b(?:do not|don['’]t|never) send\b|\bdraft only\b", message, re.I)
        drafting = re.search(r"\bdraft(?:ing)?\b", message, re.I)
        delivery = re.search(r"\b(?:send|deliver|dispatch)\b", message, re.I)
        if no_send or (drafting and not delivery):
            goal.constraints.append("draft only")
        for step in steps:
            action = step.action
            label = action.tool
            if action.tool == "fs_write":
                label = str(action.params.get("path") or "file")
            elif action.tool == "message_send":
                label = "draft" if goal.constraints else "delivery"
            goal.outputs.append(label)
            tool = self.registry.get(action.tool)
            if tool and type(tool).verify is not Tool.verify:
                goal.checks.append(f"{action.tool}.verify")
        # A planner may omit the requested artifact entirely. Don't let unrelated read
        # checks substitute for explicit file creation, even on an answer-only plan.
        asks_csv = re.search(r"\b(?:save|export|write|create)\b[^.!?\n]{0,70}\bcsv\b", message, re.I)
        if asks_csv and not any(
            step.action.tool == "fs_write"
            and str(step.action.params.get("path", "")).lower().endswith(".csv")
            for step in steps
        ):
            goal.outputs.append("CSV file")
        return goal

    @staticmethod
    def receipt_for(steps: list[PlanStep], status: TaskStatus, goal: Goal | None) -> Receipt:
        """Separate tool completion from independently supported outcomes."""
        receipt = Receipt()
        for index, step in enumerate(steps):
            tool = step.action.tool
            label = goal.outputs[index] if goal and index < len(goal.outputs) else tool
            raw = (step.result or {}).get("output")
            output = raw if isinstance(raw, dict) else {}
            verification = step.verification or {}
            checks = verification.get("checks") or []
            passed = [c["name"] for c in checks if c.get("passed") and c.get("name") != "tool_succeeded"]
            item = ReceiptOutput(step_id=step.id, tool=tool, status="unknown", detail="No independent check")
            if step.status in {StepStatus.BLOCKED, StepStatus.SKIPPED}:
                item.status, item.detail = "blocked", "Blocked or not run"
            elif step.status is StepStatus.FAILED:
                item.detail = "Execution or verification failed"
            elif (
                step.status is StepStatus.COMPLETED
                and verification.get("verified")
                and passed
                and all(c.get("passed") for c in checks)
            ):
                item.status, item.detail = "verified", ", ".join(passed)
            if tool == "table_ops" and item.status == "verified" and output.get("issues"):
                item.status = "partial"
                item.detail = f"Recomputed from supplied rows; {len(output['issues'])} issue(s) need review"
            if tool == "fs_write" and step.result:
                item.path = str(output.get("path") or "") or None
                if not item.path or not Path(item.path).is_file() or "content_matches" not in passed:
                    item.status, item.detail = "unknown", "File missing or contents unconfirmed"
            if tool == "message_send" and not output.get("sent") and output.get("draft_path"):
                item.path = str(output["draft_path"])
                if "draft_written" in passed and Path(item.path).is_file():
                    item.status = "verified" if label == "draft" else "partial"
                    item.detail = "Draft saved; not sent"
                else:
                    item.status, item.detail = "unknown", "Draft missing; not sent"
            if item.status != "verified":
                receipt.missing.append(label)
            receipt.outputs.append(item)
        if goal:
            receipt.missing.extend(goal.outputs[len(steps) :])
        if status is TaskStatus.CANCELLED:
            receipt.status = "cancelled"
        elif receipt.outputs and not receipt.missing and status is TaskStatus.COMPLETED:
            receipt.status = "verified"
        elif any(o.status in {"partial", "verified"} for o in receipt.outputs):
            receipt.status = "partial"
        elif any(o.status == "blocked" for o in receipt.outputs):
            receipt.status = "blocked"
        return receipt
