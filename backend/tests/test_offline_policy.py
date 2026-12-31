"""Provider opt-in: stop before transport, including direct and cached clients."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.agents.call.session import VoiceCallSession
from app.agents.call.tts import SarvamTts, TtsError
from app.agents.deep_agent import deepagents_ready
from app.agents.nemotron import NemotronClient, Reasoner
from app.agents.transcriber import Transcriber
from app.api.settings import update_settings
from app.core.outbound import ProcessingDenied, permitted, restore, save, summary
from app.memory.embeddings import HashingEmbedder, NebiusEmbedder
from app.security.autotrust import AutoTrustClient, AutoTrustError
from app.tools.screen import vision_transcribe
from app.tools.tavily import TavilyClient


@pytest.fixture
def attempts(monkeypatch):
    requests = []

    async def send(self, request, **kwargs):
        requests.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return requests


async def test_keys_alone_cannot_send(settings, attempts, tmp_path):
    settings.nebius_api_key = settings.tavily_api_key = settings.novita_api_key = settings.sarvam_api_key = (
        "fixture"
    )
    settings.deepagents_enabled = True
    secret = "fictional-invoice-491"
    reasoning = Reasoner(settings)
    assert (await reasoning.text(secret)).degraded
    assert not await reasoning.health()
    with pytest.raises(ProcessingDenied):
        await reasoning.client.chat([{"role": "user", "content": secret}])
    search = TavilyClient(settings)
    with pytest.raises(ProcessingDenied):
        await search.search(secret)
    with pytest.raises(ProcessingDenied):
        await search.extract(["https://example.invalid/" + secret])
    assert not deepagents_ready(settings)[0]
    assert await vision_transcribe(b"fixture", settings, secret) == ("", "unavailable")
    judge = AutoTrustClient(settings)
    assert not (await judge.health())["ok"]
    with pytest.raises(AutoTrustError):
        await judge.decide(kind="noul", question="ok?", state=secret)
    embedder = NebiusEmbedder(settings)
    assert await embedder.embed([secret]) == await HashingEmbedder().embed([secret])
    await embedder.aclose()
    call = VoiceCallSession(settings, detector=object())
    call.history = [{"role": "user", "content": secret}]
    await call._respond(0)
    with pytest.raises(TtsError):
        await anext(SarvamTts(settings).synth(secret, cancel=asyncio.Event()))
    transcriber = Transcriber(settings)
    assert transcriber.provider == "local"
    audio = tmp_path / "fixture.wav"
    audio.write_bytes(b"fixture")
    result = await transcriber._transcribe_sarvam(audio, language=None, started=time.perf_counter())
    assert not result["ok"]
    assert attempts == []


async def test_hybrid_is_selective_and_revocation_immediate(settings, attempts):
    settings.nebius_api_key = settings.tavily_api_key = "fixture"
    model = NemotronClient(settings)
    search = TavilyClient(settings)
    save(settings, ["research"])
    await search.search("daylight")
    assert len(attempts) == 1 and attempts[0].url.host == "api.tavily.com"
    with pytest.raises(ProcessingDenied):
        await model.chat([{"role": "user", "content": "private-fixture"}])
    with pytest.raises(ProcessingDenied):
        await search.search("password=private-fixture")
    save(settings, ["reasoning"])
    with pytest.raises(ProcessingDenied):
        await search.search("private-fixture")
    with pytest.raises(ProcessingDenied):
        await model.chat(
            [
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}],
                }
            ]
        )
    with pytest.raises(ProcessingDenied):
        await model.chat([{"role": "user", "content": "medical private-fixture"}])
    await model.chat([{"role": "user", "content": "hello"}])
    save(settings, [])
    with pytest.raises(ProcessingDenied):
        await model.chat([{"role": "user", "content": "private-fixture"}])
    assert len(attempts) == 2 and all(b"private-fixture" not in req.content for req in attempts)
    await search.aclose()
    await model.aclose()


async def test_local_model_requires_loopback_and_no_cloud_key(settings, attempts):
    settings.reasoning_provider = "local"
    settings.nebius_api_key = "cloud-fixture"
    settings.local_model = "test"
    settings.local_model_base_url = "https://localhost@outside.invalid/v1"
    model = NemotronClient(settings)
    assert not await model.health()
    with pytest.raises(ProcessingDenied):
        await model.chat([])
    assert not attempts
    settings.local_model_base_url = "http://127.0.0.1:11434/v1"
    await model.chat([{"role": "user", "content": "local text"}])
    assert len(attempts) == 1 and "authorization" not in attempts[0].headers
    await model.aclose()


async def test_policy_settings_are_atomic_and_bound_to_destination(settings):
    services = SimpleNamespace(settings=settings)
    result = await update_settings({"remote_processing": ["research"]}, services)
    assert result["settings"]["provider_privacy"]["allowed"] == ["research"]
    for invalid in ["research", ["unknown"], [1], None]:
        with pytest.raises(HTTPException) as exc:
            await update_settings({"remote_processing": invalid}, services)
        assert exc.value.status_code == 422
    settings.remote_processing = frozenset()
    restore(settings)
    assert permitted(settings, "research")
    assert (settings.state_dir / "processing.json").resolve() in settings.protected_paths_resolved
    settings.tavily_base_url = "https://other.invalid/hidden-path"
    restore(settings)
    assert not permitted(settings, "research")
    assert "hidden-path" not in str(summary(settings))
    settings.multi_user = True
    with pytest.raises(HTTPException) as exc:
        await update_settings({"remote_processing": ["research"]}, services)
    assert exc.value.status_code == 403


async def test_stale_settings_cannot_restore_a_revoked_permission(settings):
    services = SimpleNamespace(settings=settings)
    save(settings, ["reasoning"])
    snapshot = summary(settings)
    save(settings, [])
    with pytest.raises(HTTPException) as exc:
        await update_settings(
            {"expected_privacy": snapshot, "remote_processing": ["reasoning", "images"]}, services
        )
    assert exc.value.status_code == 409
    assert not settings.remote_processing


def test_structured_secrets_and_images_need_independent_checks(settings):
    save(settings, ["review"])
    assert not permitted(settings, "review", [{"password": "fixture"}])
    assert not permitted(settings, "review", [{"image": "data:image/jpeg;base64,AAA="}])
    assert not permitted(settings, "review", "screenshot: data:image/jpeg;base64,AAA=")
    save(settings, ["review", "images"])
    assert permitted(settings, "review", [{"image": "data:image/jpeg;base64,AAA="}])
    assert not permitted(settings, "reasoning", "hello")
    assert not permitted(settings, "speech")
    assert not permitted(settings, "memory")
    (settings.state_dir / "processing.json").write_text("{incomplete", encoding="utf-8")
    restore(settings)
    assert not settings.remote_processing
