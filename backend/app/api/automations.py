"""Automation endpoints: recurring schedules and reminders."""

from __future__ import annotations

from datetime import UTC, datetime

from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import ServicesDep
from app.core.scheduler import _current_user, validate_cron
from app.core.workflow_contract import WorkflowContract, render_prompt, reviewed_workflow
from app.schemas import AutomationCreateRequest, AutomationRecord, TaskStatus

router = APIRouter(prefix="/automations", tags=["automations"])


@router.get("", response_model=list[AutomationRecord])
async def list_automations(services: ServicesDep) -> list[AutomationRecord]:
    return await services.scheduler.list()


@router.post("", response_model=AutomationRecord)
async def create_automation(request: AutomationCreateRequest, services: ServicesDep) -> AutomationRecord:
    try:
        return await services.scheduler.create_automation(
            name=request.name,
            schedule=request.schedule,
            prompt=request.task or request.name,
            kind=request.kind,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_SCHEDULE", "message": str(exc), "recoverable": True},
        ) from exc


class RoutineDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    source_id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=120)
    schedule: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=8000)
    folder: str = Field(default="", max_length=1024)


class RoutineConfirmation(RoutineDraft):
    review_id: str


class RoutinePreview(BaseModel):
    review_id: str
    next_runs: list[datetime]
    timezone: str
    instructions: str


async def _review(draft: RoutineDraft, services: ServicesDep) -> tuple[WorkflowContract, RoutinePreview]:
    # services.store is request-scoped; never read another user's source via the scheduler.
    source = await services.store.get("tasks", draft.source_id)
    if not source or source.get("status") != TaskStatus.COMPLETED:
        raise HTTPException(422, detail={"code": "NOT_COMPLETED", "message": "Choose a completed task."})
    try:
        trigger = CronTrigger.from_crontab(validate_cron(draft.schedule))
        contract = reviewed_workflow(
            owner=_current_user(),
            name=draft.name,
            prompt=draft.prompt,
            schedule=draft.schedule,
            source_id=draft.source_id,
            folder=draft.folder,
            allowed_paths=services.scheduler.settings.allowed_paths,
        )
        runs: list[datetime] = []
        now = datetime.now(UTC)
        for _ in range(3):
            due = trigger.get_next_fire_time(runs[-1] if runs else None, now)
            if due is None:
                break
            runs.append(due)
            now = due
        if not runs:
            raise ValueError("This schedule has no upcoming dates.")
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "INVALID_ROUTINE", "message": str(exc)}) from exc
    return contract, RoutinePreview(
        review_id=f"{contract.idempotency_key}:{runs[0].isoformat()}",
        next_runs=runs,
        timezone=str(trigger.timezone),
        instructions=render_prompt(draft.prompt, contract.as_dict(), runs[0]),
    )


@router.post("/routines/preview")
async def preview_routine(draft: RoutineDraft, services: ServicesDep) -> RoutinePreview:
    _, preview = await _review(draft, services)
    return preview


@router.post("/routines")
async def schedule_routine(draft: RoutineConfirmation, services: ServicesDep) -> AutomationRecord:
    contract, preview = await _review(draft, services)
    if draft.review_id != preview.review_id:
        raise HTTPException(
            409, detail={"code": "STALE_REVIEW", "message": "The routine changed. Preview it again."}
        )
    try:
        return await services.scheduler.create_automation(
            name=draft.name,
            schedule=draft.schedule,
            prompt=draft.prompt,
            workflow=contract,
        )
    except ValueError as exc:
        raise HTTPException(409, detail={"code": "ROUTINE_CONFLICT", "message": str(exc)}) from exc


@router.post("/{automation_id}/run")
async def run_automation(automation_id: str, services: ServicesDep) -> dict:
    try:
        await services.scheduler.run_now(automation_id)
    except ValueError as exc:
        raise HTTPException(409, detail={"code": "INACTIVE", "message": str(exc)}) from exc
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "AUTOMATION_NOT_FOUND", "message": automation_id, "recoverable": False},
        ) from exc
    return {"started": True, "automation_id": automation_id}


@router.patch("/{automation_id}", response_model=AutomationRecord)
async def update_automation(automation_id: str, payload: dict, services: ServicesDep) -> AutomationRecord:
    status = str(payload.get("status", "")).lower()
    if status not in {"active", "paused"}:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_STATUS",
                "message": "status must be 'active' or 'paused'",
                "recoverable": True,
            },
        )
    try:
        record = await services.scheduler.set_status(automation_id, status)
    except ValueError as exc:
        raise HTTPException(409, detail={"code": "REVIEW_REQUIRED", "message": str(exc)}) from exc
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "AUTOMATION_NOT_FOUND", "message": automation_id, "recoverable": False},
        )
    return record


@router.delete("/{automation_id}")
async def delete_automation(automation_id: str, services: ServicesDep) -> dict:
    deleted = await services.scheduler.delete(automation_id)
    return {"deleted": deleted, "automation_id": automation_id}
