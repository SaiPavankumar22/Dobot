"""Explicit consent at provider boundaries. Not a network sandbox for tools or downloads."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from app.core.data_policy import allows_remote, classify

if TYPE_CHECKING:
    from app.config import Settings


class ProcessingDenied(PermissionError):
    """Never include private request content in this exception."""


def loopback(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme in {"http", "https"}
            and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
            and parsed.username is None
            and "\\" not in url
            and not parsed.query
            and not parsed.fragment
            and parsed.port != 0
        )
    except ValueError:
        return False


def destinations(settings: Settings) -> dict[str, list[str]]:
    """Only origins are displayed; never expose URL credentials or path components."""

    def origin(url: str) -> str:
        try:
            parsed = urlsplit(url)
            if parsed.scheme == "https" and parsed.hostname and parsed.username is None and "\\" not in url:
                return parsed.hostname + (f":{parsed.port}" if parsed.port else "")
        except ValueError:
            pass
        return ""

    nebius = origin(settings.nebius_base_url)
    return {
        "reasoning": [nebius],
        "images": sorted({nebius, origin(settings.novita_base_url)}),
        "memory": [nebius],
        "research": [origin(settings.tavily_base_url)],
        "speech": sorted(
            {
                origin(settings.sarvam_stt_base_url),
                origin(settings.sarvam_tts_base_url),
                origin(settings.voice_llm_base_url.strip() or settings.nebius_base_url),
            }
        ),
        "review": [origin(settings.novita_base_url)],
    }


def summary(settings: Settings) -> dict[str, Any]:
    return {
        "allowed": sorted(settings.remote_processing),
        "destinations": destinations(settings),
        "editable": not settings.multi_user,
    }


def restore(settings: Settings) -> None:
    """Do not carry a desktop user's consent to a different provider or shared deployment."""
    if settings.multi_user:
        return
    try:
        saved = json.loads((settings.state_dir / "processing.json").read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise ValueError
        settings.remote_processing = frozenset(
            name for name, hosts in destinations(settings).items() if all(hosts) and saved.get(name) == hosts
        )
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        settings.remote_processing = frozenset()


def save(settings: Settings, allowed: list[str]) -> None:
    hosts = destinations(settings)
    if settings.multi_user or any(name not in hosts or not all(hosts[name]) for name in allowed):
        raise ValueError("Unknown category or invalid provider destination")
    path = settings.state_dir / "processing.json"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        pending = Path(temp.name)
    try:
        pending.write_text(json.dumps({name: hosts[name] for name in allowed}), encoding="utf-8")
        os.replace(pending, path)
        settings.remote_processing = frozenset(allowed)
    finally:
        pending.unlink(missing_ok=True)


def _safe(value: Any, images: bool) -> bool:
    if isinstance(value, dict):
        if not images and (
            value.get("type") in ("image", "image_url", "input_image")
            or "image" in value
            or "image_url" in value
        ):
            return False
        return all(allows_remote(classify(f"{key}=")) and _safe(item, images) for key, item in value.items())
    if isinstance(value, (tuple, list)):
        return all(_safe(item, images) for item in value)
    if isinstance(value, str):
        if "data:image/" in value.lower():
            if not images:
                return False
            # Classifying encoded pixels as prose produces spurious matches in large files.
            if re.fullmatch(r"data:image/(?:jpeg|png|webp|gif);base64,[A-Za-z0-9+/]+=*", value):
                return True
        return allows_remote(classify(value))
    return True


def permitted(settings: Settings, category: str, content: Any = None) -> bool:
    if category not in getattr(settings, "remote_processing", ()):
        return False
    hosts = destinations(settings).get(category)
    return bool(hosts and all(hosts) and _safe(content, "images" in settings.remote_processing))


def require(settings: Settings, category: str, content: Any = None) -> None:
    if not permitted(settings, category, content):
        raise ProcessingDenied(
            f"Remote {category} blocked by Settings → Provider privacy or sensitive content."
        )
