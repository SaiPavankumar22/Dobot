"""Productivity tools: remembering, task and reminder creation, automations, skills, outbound drafts.

These are the tools that make Dobot more than a chat window, so their verification matters: each one
reads back the record it claims to have created.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.schemas import (
    AutomationKind,
    AutomationRecord,
    CheckResult,
    ExecutionResult,
    MemoryType,
    RiskLevel,
    TaskRecord,
    TaskStatus,
    VerificationResult,
)
from app.tools.base import Tool, ToolContext


class RememberTool(Tool):
    name = "remember"
    description = (
        "Store a durable memory about the user: a preference, project, person, fact or workflow. "
        "Use when the user says 'remember…' or when a durable fact is clearly established."
    )
    risk_floor = RiskLevel.LOW
    proactive_ok = True
    parameters = {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "The fact to remember, in one sentence"},
            "type": {
                "type": "string",
                "enum": [member.value for member in MemoryType],
                "default": MemoryType.FACT.value,
            },
            "importance": {"type": "number", "default": 0.6},
            "tags": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["content"],
    }

    async def run(self, params: dict[str, Any], ctx: ToolContext) -> ExecutionResult:
        started = time.perf_counter()
        ctx.check_cancelled()
        content = self.require(params, "content")
        if ctx.memory is None:
            return self.fail(self.name, "memory service unavailable", started)
        try:
            memory_type = MemoryType(str(params.get("type", MemoryType.FACT.value)))
        except ValueError:
            memory_type = MemoryType.FACT
        record = await ctx.memory.remember(
            content,
            type=memory_type,
            importance=float(params.get("importance", 0.6) or 0.6),
            tags=[str(tag) for tag in (params.get("tags") or [])],
            source="agent",
        )
        return self.ok(
            self.name,
            {"memory_id": record.id, "type": record.type.value, "content": record.content},
            started,
        )

    async def verify(
        self, params: dict[str, Any], result: ExecutionResult, ctx: ToolContext
    ) -> VerificationResult:
        memory_id = str((result.output or {}).get("memory_id", ""))
        found = await ctx.memory.get(memory_id) if ctx.memory and memory_id else None
        checks = [
            CheckResult(name="memory_persisted", passed=found is not None, detail=memory_id),
            CheckResult(
                name="retrievable_by_semantics",
                passed=bool(
                    found
                    and await ctx.memory.recall(found.content, limit=1)
                )
                if ctx.memory and found
                else False,
            ),
        ]
        return VerificationResult(verified=all(check.passed for check in checks), checks=checks)


class TaskCreateTool(Tool):
    name = "task_create"
    description = "Create a tracked task so long-running work is visible in the dashboard."
    risk_floor = RiskLevel.LOW
    proactive_ok = True
    parameters = {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "description": {"type": "string"},
            "priority": {"type": "string", "enum": ["low", "normal", "high"], "default": "normal"},
            "deadline": {"type": "string", "description": "ISO 8601 timestamp"},
        },
        "required": ["title"],
    }

    async def run(self, params: dict[str, Any], ctx: ToolContext) -> ExecutionResult:
        started = time.perf_counter()
        ctx.check_cancelled()
        if ctx.store is None:
            return self.fail(self.name, "task store unavailable", started)
        deadline = None
        if params.get("deadline"):
            try:
                deadline = datetime.fromisoformat(str(params["deadline"]))
            except ValueError:
                deadline = None
        record = TaskRecord(
            title=self.require(params, "title"),
            description=str(params.get("description", "")),
            priority=str(params.get("priority", "normal")),
            status=TaskStatus.PENDING,
            deadline=deadline,
            source="agent",
        )
        await ctx.store.insert("tasks", record.model_dump(mode="json"))
        return self.ok(self.name, record.model_dump(mode="json"), started)

    async def verify(
        self, params: dict[str, Any], result: ExecutionResult, ctx: ToolContext
    ) -> VerificationResult:
        task_id = str((result.output or {}).get("id", ""))
        stored = await ctx.store.get("tasks", task_id) if ctx.store and task_id else None
        checks = [CheckResult(name="task_stored", passed=stored is not None, detail=task_id)]
        return VerificationResult(verified=all(check.passed for check in checks), checks=checks)


class ReminderCreateTool(Tool):
    name = "reminder_create"
    description = "Create a one-shot reminder that fires once at the given local time."
    risk_floor = RiskLevel.LOW
    parameters = {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "What to remind the user about"},
            "when": {"type": "string", "description": "ISO 8601 timestamp, or a delay like '2h'"},
        },
        "required": ["text", "when"],
    }

    async def run(self, params: dict[str, Any], ctx: ToolContext) -> ExecutionResult:
        started = time.perf_counter()
        ctx.check_cancelled()
        if ctx.scheduler is None:
            return self.fail(self.name, "scheduler unavailable", started)
        text = self.require(params, "text")
        when = self.require(params, "when")
        try:
            record = await ctx.scheduler.create_reminder(text, when)
        except Exception as exc:  # noqa: BLE001
            return self.fail(self.name, f"invalid schedule: {exc}", started)
        return self.ok(self.name, record.model_dump(mode="json"), started)

    async def verify(
        self, params: dict[str, Any], result: ExecutionResult, ctx: ToolContext
    ) -> VerificationResult:
        output = result.output or {}
        automation_id = str(output.get("id", ""))
        record = await ctx.scheduler.get(automation_id) if ctx.scheduler and automation_id else None
        checks = [
            CheckResult(name="reminder_scheduled", passed=record is not None, detail=automation_id),
            CheckResult(
                name="next_run_computed",
                passed=bool(record and record.next_run_at),
                detail=str(record.next_run_at if record else ""),
            ),
        ]
        return VerificationResult(verified=all(check.passed for check in checks), checks=checks)


class AutomationCreateTool(Tool):
    name = "automation_create"
    description = (
        "Create something that runs on a schedule: a cron expression ('0 18 * * 5'), a natural "
        "phrase the user said out loud ('every monday 9am', 'weekdays at 9am', 'every day at 8pm'), "
        "a recurring interval ('every 30m', 'every 2h') or a one-off ('in 30m'). Missed runs are "
        "caught up on the next start when they are still fresh."
    )
    risk_floor = RiskLevel.MEDIUM
    parameters = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "schedule": {
                "type": "string",
                "description": "Cron, natural phrase, interval or one-shot — exactly what the user said",
            },
            "task": {"type": "string", "description": "The instruction Dobot should run each time"},
        },
        "required": ["name", "schedule", "task"],
    }

    async def run(self, params: dict[str, Any], ctx: ToolContext) -> ExecutionResult:
        started = time.perf_counter()
        ctx.check_cancelled()
        if ctx.scheduler is None:
            return self.fail(self.name, "scheduler unavailable", started)
        try:
            record = await ctx.scheduler.create_automation(
                name=self.require(params, "name"),
                schedule=self.require(params, "schedule"),
                prompt=self.require(params, "task"),
            )
        except Exception as exc:  # noqa: BLE001
            return self.fail(self.name, f"invalid schedule: {exc}", started)
        return self.ok(self.name, record.model_dump(mode="json"), started)

    async def verify(
        self, params: dict[str, Any], result: ExecutionResult, ctx: ToolContext
    ) -> VerificationResult:
        output = result.output or {}
        automation_id = str(output.get("id", ""))
        record: AutomationRecord | None = (
            await ctx.scheduler.get(automation_id) if ctx.scheduler and automation_id else None
        )
        checks = [
            CheckResult(name="automation_stored", passed=record is not None, detail=automation_id),
            CheckResult(
                name="next_run_computed",
                passed=bool(record and record.next_run_at),
                detail=str(record.next_run_at if record else ""),
            ),
            CheckResult(
                name="status_active",
                passed=bool(record and record.status == "active" and record.kind is AutomationKind.CRON),
            ),
        ]
        return VerificationResult(verified=all(check.passed for check in checks), checks=checks)

    async def preview(self, params: dict[str, Any], ctx: ToolContext) -> list[str]:
        return [
            f"Create recurring automation: {params.get('name')}",
            f"Schedule: {params.get('schedule')}",
            f"Runs: {params.get('task')}",
        ]


class SkillViewTool(Tool):
    name = "skill_view"
    description = (
        "Read a saved skill's complete instructions by name (progressive disclosure): the full "
        "SKILL.md, plus optionally one reference file from that skill's folder. Call this before "
        "skill_run whenever you need the exact steps, and whenever a skill's description is too "
        "thin to decide whether it fits the task."
    )
    risk_floor = RiskLevel.LOW
    proactive_ok = True
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Skill name, as listed in the planner prompt"},
            "file": {
                "type": "string",
                "description": "Optional file inside that skill's folder, e.g. 'references/api.md'",
            },
        },
        "required": ["name"],
    }
    #: Long enough for the biggest imported skill, short enough not to blow up a plan's context.
    MAX_BODY = 30_000
    MAX_FILE = 60_000

    async def run(self, params: dict[str, Any], ctx: ToolContext) -> ExecutionResult:
        started = time.perf_counter()
        ctx.check_cancelled()
        if ctx.skills is None:
            return self.fail(self.name, "skill library unavailable", started)
        name = self.require(params, "name")
        skill = ctx.skills.get(name)
        if skill is None:
            available = ", ".join(ctx.skills.names()) or "none"
            return self.fail(self.name, f"unknown skill '{name}' (available: {available})", started)

        output: dict[str, Any] = {
            "skill": skill.name,
            "description": skill.description,
            "required_tools": skill.required_tools,
            "body": skill.body[: self.MAX_BODY],
            "truncated": len(skill.body) > self.MAX_BODY,
        }

        requested = str(params.get("file") or "").strip().strip("/\\")
        if requested:

            # A skill folder is the boundary: the name may not walk out of it, and only a file
            # that exists is worth returning — a missing reference is reported, not guessed at.
            root = Path(skill.path).resolve()
            target = (root / requested).resolve()
            if not target.is_relative_to(root) or target == root:
                return self.fail(
                    self.name,
                    f"'{requested}' is outside the {skill.name} skill folder",
                    started,
                )
            if not target.is_file():
                return self.fail(self.name, f"no such file in {skill.name}: {requested}", started)
            try:
                text = target.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                return self.fail(self.name, f"could not read {requested}: {exc}", started)
            output["file"] = requested
            output["content"] = text[: self.MAX_FILE]
            output["file_truncated"] = len(text) > self.MAX_FILE

        return self.ok(self.name, output, started)


class SkillRunTool(Tool):
    name = "skill_run"
    description = (
        "Run a saved Dobot skill (a reusable workflow) by name. The skill's workflow is loaded so its "
        "steps can be planned and executed under the same safety checks."
    )
    risk_floor = RiskLevel.MEDIUM
    parameters = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "inputs": {"type": "object"},
        },
        "required": ["name"],
    }

    async def run(self, params: dict[str, Any], ctx: ToolContext) -> ExecutionResult:
        started = time.perf_counter()
        ctx.check_cancelled()
        if ctx.skills is None:
            return self.fail(self.name, "skill library unavailable", started)
        name = self.require(params, "name")
        skill = ctx.skills.get(name)
        if skill is None:
            available = ", ".join(ctx.skills.names()) or "none"
            return self.fail(self.name, f"unknown skill '{name}' (available: {available})", started)
        output: dict[str, Any] = {
            "skill": skill.name,
            "instruction": skill.body[:4000],
            "workflow": skill.workflow,
            "inputs": params.get("inputs") or {},
            "replan": True,
        }
        if len(skill.body) > 4000:
            # Imported skills run past 14 KB. Half a procedure is worse than none, so say the
            # document was cut rather than let a plan follow a severed list of steps.
            output["note"] = (
                f"'{skill.name}' holds {len(skill.body)} characters of instructions and only the "
                "first 4000 are here — call skill_view(name) for the whole document before acting."
            )
        return self.ok(self.name, output, started)

    async def verify(
        self, params: dict[str, Any], result: ExecutionResult, ctx: ToolContext
    ) -> VerificationResult:
        output = result.output or {}
        checks = [
            CheckResult(name="skill_found", passed=bool(output.get("skill")), detail=str(output.get("skill", ""))),
            CheckResult(
                name="workflow_loaded",
                passed=bool(output.get("workflow")) or bool(output.get("instruction")),
            ),
        ]
        return VerificationResult(verified=all(check.passed for check in checks), checks=checks)


class MessageSendTool(Tool):
    name = "message_send"
    description = (
        "Save a local, unsent draft only. Requires approval. Set draft_only=true for a draft request; "
        "omit to if the draft has no recipient. No provider sends messages."
    )
    risk_floor = RiskLevel.HIGH
    parameters = {
        "type": "object",
        "properties": {
            "to": {"type": "string"},
            "subject": {"type": "string"},
            "body": {"type": "string"},
            "draft_only": {"type": "boolean", "default": False},
            "channel": {"type": "string", "enum": ["email", "chat"], "default": "email"},
        },
        "required": ["body"],
    }

    @staticmethod
    def _draft(params: dict[str, Any]) -> tuple[str, str, bytes]:
        recipient = params.get("to", "")
        subject = params.get("subject", "")
        body = params.get("body")
        if not isinstance(body, str) or not body.strip():
            raise ValueError("Draft requires a body")
        for header in (recipient, subject):
            if not isinstance(header, str) or any(not c.isprintable() for c in header):
                raise ValueError("Draft headers must be plain single-line text")
        if not recipient.strip() and params.get("draft_only") is not True:
            raise ValueError("Recipient required unless explicitly drafting")
        payload = f"To: {recipient}\nSubject: {subject}\n\n{body}\n".encode()
        return recipient, subject, payload

    async def run(self, params: dict[str, Any], ctx: ToolContext) -> ExecutionResult:
        started = time.perf_counter()
        ctx.check_cancelled()
        drafts = ctx.settings.state_dir / "drafts"
        path = drafts / f"draft_{uuid4().hex}.md"
        try:
            recipient, subject, payload = self._draft(params)
            drafts.mkdir(parents=True, exist_ok=True)
            if drafts.resolve() != ctx.settings.state_dir.resolve() / "drafts" or drafts.is_symlink():
                raise ValueError("Invalid draft directory")
            with path.open("xb") as stream:
                stream.write(payload)
        except (ValueError, OSError, RuntimeError) as exc:
            return self.fail(self.name, f"Draft could not be saved: {exc}", started)
        return self.ok(
            self.name,
            {
                "draft_path": str(path),
                "to": recipient,
                "subject": subject,
                "sent": False,
                "notice": "Local draft only. No message was sent.",
            },
            started,
            side_effects=[str(path)],
        )

    async def verify(
        self, params: dict[str, Any], result: ExecutionResult, ctx: ToolContext
    ) -> VerificationResult:
        output = result.output if isinstance(result.output, dict) else {}
        path = Path(str(output.get("draft_path", "")))
        drafts = ctx.settings.state_dir / "drafts"
        matches = False
        try:
            recipient, subject, payload = self._draft(params)
            if (
                result.ok and result.side_effects == [str(path)]
                and path.parent == drafts and not path.is_symlink() and path.is_file()
                and path.resolve().parent == ctx.settings.state_dir.resolve() / "drafts"
                and output.get("to") == recipient and output.get("subject") == subject
                and output.get("sent") is False
            ):
                with path.open("rb") as stream:
                    matches = stream.read(len(payload) + 1) == payload
        except (OSError, ValueError, RuntimeError):
            pass
        checks = [CheckResult(name="draft_written", passed=matches, detail=str(path))]
        draft_only = params.get("draft_only") is True
        if not draft_only:
            checks.append(CheckResult(name="actually_sent", passed=False, detail="No outbound provider"))
        return VerificationResult(
            verified=matches and draft_only,
            checks=checks,
            notes="Local draft only; no delivery.",
            skipped_reason="" if draft_only or not matches else "message was drafted, not sent",
        )

    async def preview(self, params: dict[str, Any], ctx: ToolContext) -> list[str]:
        return [
            "Save local draft only; nothing will be sent.",
            f"To: {params.get('to') or '(unaddressed)'}",
            f"Subject: {params.get('subject', '(none)')}",
            "Body preview: " + str(params.get("body", ""))[:240].replace("\n", " "),
        ]
