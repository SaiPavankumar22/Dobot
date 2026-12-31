import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.agents.sandbox import LocalSandbox
from app.api.outputs import router
from app.memory.sqlite_store import SQLiteRecordStore
from app.tools.base import ToolContext
from app.tools.filesystem import FsWriteTool


@pytest.fixture
async def output(tmp_path):
    workspace = tmp_path / "files"
    settings = SimpleNamespace(allowed_paths=[workspace], allowed_hosts=[])
    ctx = ToolContext(
        settings=settings,
        sandbox=LocalSandbox(settings),
        task_id="one",
        store=SQLiteRecordStore(tmp_path / "store.sqlite"),
    )
    await ctx.store.insert("tasks", {"id": "one", "status": "COMPLETED"})
    await ctx.store.insert("tasks", {"id": "two", "status": "COMPLETED"})
    path = workspace / "text.txt"
    params = {"path": str(path), "content": "hello"}
    result = await FsWriteTool().run(params, ctx)
    app = FastAPI()
    app.state.services = ctx
    app.include_router(router)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, ctx, path, "/tasks/one/outputs/" + result.output["output_id"]
    finally:
        await ctx.store.close()


async def test_confirm_and_recover_once(output):
    client, _, path, url = output
    assert (await client.get(url)).json()["text"] == "hello"
    assert (await client.get(url.replace("one", "two"))).status_code == 404
    for body in ({}, {"confirm": False}, {"confirm": 1}, {"confirm": True, "path": "x"}):
        assert (await client.post(url + "/undo", json=body)).status_code in (400, 422)
    assert path.exists()
    replies = await asyncio.gather(*(client.post(url + "/undo", json={"confirm": True}) for _ in range(2)))
    assert sorted(r.status_code for r in replies) == [200, 409]
    recovered = Path((await client.get(url)).json()["recovery_path"])
    assert not path.exists() and recovered.read_text() == "hello"


@pytest.mark.parametrize("change", ["edit", "replace", "symlink", "revoked", "running", "overwrite"])
async def test_refuse_unsafe_undo(output, change):
    client, ctx, path, url = output
    if change == "edit":
        before = path.stat()
        path.write_text("world")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    elif change == "replace":
        path.rename(path.with_suffix(".old"))
        path.write_text("hello")
    elif change == "symlink":
        try:
            path.symlink_to(path.rename(path.with_suffix(".old")))
        except PermissionError:
            pytest.skip("Symlinks not permitted on this system")
    elif change == "revoked":
        ctx.sandbox.allowed_paths = []
    elif change == "running":
        await ctx.store.update("tasks", "one", {"status": "IN_PROGRESS"})
    else:
        result = await FsWriteTool().run({"path": str(path), "content": "world", "overwrite": True}, ctx)
        url = "/tasks/one/outputs/" + result.output["output_id"]
    text = path.read_text()
    reply = await client.post(url + "/undo", json={"confirm": True})
    assert reply.status_code in (403, 409)
    assert path.read_text() == text


@pytest.mark.parametrize("collision", ["hardlink", "recovery", "redirect"])
async def test_no_overwrite_or_redirect(output, collision):
    client, _, path, url = output
    target = path.parent / ("Dobot Recovery " + url.rsplit("/", 1)[1])
    if collision == "hardlink":
        path.with_suffix(".second").hardlink_to(path)
    elif collision == "recovery":
        target.mkdir()
        (target / path.name).write_text("existing")
    else:
        try:
            target.symlink_to(path.parent.parent, target_is_directory=True)
        except PermissionError:
            pytest.skip("Symlinks not permitted on this system")
    reply = await client.post(url + "/undo", json={"confirm": True})
    assert reply.status_code in (403, 409)
    assert path.read_text() == "hello"
    if collision == "recovery":
        assert (target / path.name).read_text() == "existing"
