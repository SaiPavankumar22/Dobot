"""Read-only text previews and conditional, non-destructive undo for fs_write."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from contextlib import ExitStack, suppress
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool

from app.agents.sandbox import SandboxDenied
from app.api.deps import ServicesDep

router = APIRouter(prefix="/tasks/{task_id}/outputs", tags=["tasks"])
PREVIEW_BYTES = 64 * 1024
CHANGED = "This file was edited, replaced or linked after Dobot wrote it. No changes made."


class UndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: StrictBool


def _check(info: os.stat_result, record: dict) -> None:
    if not (
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_dev == record["device"]
        and info.st_ino == record["inode"]
        and info.st_size == record["bytes"]
        and info.st_mtime_ns == record["mtime_ns"]
    ):
        raise HTTPException(409, CHANGED)


def _inspect(path: Path, target: Path, record: dict, undo: bool) -> dict:
    # Never follow a substituted path. Hash through an open handle, then recheck
    # the directory entry immediately before the same-volume rename.
    if path.resolve() != path:
        raise HTTPException(409, CHANGED)
    _check(path.lstat(), record)
    flags = (
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    )
    with os.fdopen(os.open(path, flags), "rb") as stream:
        _check(os.fstat(stream.fileno()), record)
        preview = stream.read(PREVIEW_BYTES)
        digest = hashlib.sha256(preview)
        while chunk := stream.read(PREVIEW_BYTES):
            digest.update(chunk)
        _check(os.fstat(stream.fileno()), record)
        if digest.hexdigest() != record["sha256"]:
            raise HTTPException(409, CHANGED)
    if not undo:
        return {
            "path": str(path),
            "text": preview.decode("utf-8", errors="replace"),
            "truncated": record["bytes"] > PREVIEW_BYTES,
        }

    _move(path, target, record)
    try:
        _check(target.lstat(), record)
    except (HTTPException, OSError) as exc:
        raise HTTPException(409, f"File changed during the move. Inspect recovery at {target}") from exc
    return {"recovery_path": str(target)}


def _move(path: Path, target: Path, record: dict) -> None:
    # Exclusive directory creation serializes repeated requests, including from
    # other workers. Pin both directories where supported so parent path swaps
    # cannot redirect the rename. Windows rename already refuses to replace.
    with ExitStack() as stack:
        parent = recovery = None
        directory = target.parent
        source = path
        destination = target
        if os.rename in os.supports_dir_fd:
            flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
            parent = os.open(path.parent, flags)
            stack.callback(os.close, parent)
            directory = Path(directory.name)
            source = destination = Path(path.name)
        if path.resolve() != path or target.resolve() != target:
            raise HTTPException(409, CHANGED)
        _check(os.lstat(source, dir_fd=parent), record)
        os.mkdir(directory, mode=0o700, dir_fd=parent)
        try:
            if parent is not None:
                recovery = os.open(directory, flags, dir_fd=parent)
                stack.callback(os.close, recovery)
                if os.listdir(recovery):
                    raise HTTPException(409, "Recovery folder already in use.")
            if target.resolve() != target or path.resolve() != path:
                raise HTTPException(409, CHANGED)
            _check(os.lstat(source, dir_fd=parent), record)
            os.rename(source, destination, src_dir_fd=parent, dst_dir_fd=recovery)
        except (OSError, HTTPException):
            with suppress(OSError):
                os.rmdir(directory, dir_fd=parent)  # Only remove an empty reservation.
            raise


async def _output(task_id: str, output_id: str, services: ServicesDep, *, undo: bool) -> dict:
    task = await services.store.get("tasks", task_id)
    record = await services.store.get("file_outputs", output_id)
    if not task or not record or record["task_id"] != task_id:
        raise HTTPException(404, "No such output for this task.")
    if undo and task["status"] not in {"COMPLETED", "FAILED", "CANCELLED"}:
        raise HTTPException(409, "Stop the task or wait for it to finish first.")
    if undo and record["replaced_existing"]:
        raise HTTPException(409, "An existing file was overwritten. Undo is unavailable.")
    path = Path(record["path"])
    target = path.parent / f"Dobot Recovery {record['id']}" / path.name
    try:
        if await services.sandbox.check_path(str(path), write=undo) != path:
            raise HTTPException(409, CHANGED)
        if await services.sandbox.check_path(str(target), write=undo) != target:
            raise HTTPException(409, "The recovery path changed.")
        if target.exists():
            if undo:
                raise HTTPException(409, f"Recovery already exists at {target}")
            _check(target.lstat(), record)
            return {"recovery_path": str(target)}
        return await asyncio.to_thread(_inspect, path, target, record, undo)
    except SandboxDenied as exc:
        raise HTTPException(403, "This location is no longer permitted.") from exc
    except FileNotFoundError as exc:
        raise HTTPException(409, "The file has moved or is missing.") from exc
    except OSError as exc:
        raise HTTPException(409, "Could not access the file or reserve a new recovery folder.") from exc


@router.get("/{output_id}")
async def preview_output(task_id: str, output_id: str, services: ServicesDep) -> dict:
    return await _output(task_id, output_id, services, undo=False)


@router.post("/{output_id}/undo")
async def undo_output(task_id: str, output_id: str, request: UndoRequest, services: ServicesDep) -> dict:
    if not request.confirm:
        raise HTTPException(400, "Confirm the move to recovery first.")
    return await _output(task_id, output_id, services, undo=True)
