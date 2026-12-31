# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the Dobot backend sidecar.
#
# Produces backend/dist/dobot-backend.exe — a single self-contained FastAPI server that the desktop
# installer places next to Dobot.exe (Tauri externalBin). Build it with
# scripts/build-backend-exe.bat, or directly:  cd backend && uv pip install pyinstaller &&
# uv run pyinstaller --noconfirm --clean dobot-backend.spec
#
# Known trade-off (measured): onefile unpacks to a temp dir on every launch, which adds a few
# seconds to first paint. The app connects lazily and shows "backend starting…" meanwhile, so the
# wait is cosmetic rather than blocking.

import os

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

block_cipher = None

# Ship the built-in skills inside the exe. At runtime app.config prefers a writable skills/ folder
# next to the executable (the desktop bundler provides one) and falls back to this embedded copy.
skills_src = os.path.abspath(os.path.join(SPECPATH, "..", "skills"))
voice_datas, voice_binaries, voice_hidden = collect_all("faster_whisper")
ct2_datas, ct2_binaries, ct2_hidden = collect_all("ctranslate2")
onnx_datas, onnx_binaries, onnx_hidden = collect_all("onnxruntime")
playwright_datas, playwright_binaries, playwright_hidden = collect_all("playwright")
deepagent_datas, deepagent_binaries, deepagent_hidden = collect_all("deepagents")
langchain_openai_datas, langchain_openai_binaries, langchain_openai_hidden = collect_all("langchain_openai")

a = Analysis(
    ["runner.py"],
    pathex=[os.path.join(os.getcwd(), "app")],
    datas=[
        (skills_src, "skills"),
        *copy_metadata("pypdf"),  # BSD-3-Clause, including license
        *copy_metadata("defusedxml"),  # PSFL, including license
        *voice_datas,
        *ct2_datas,
        *onnx_datas,
        *playwright_datas,
        *deepagent_datas,
        *langchain_openai_datas,
    ],
    binaries=[
        *voice_binaries,
        *ct2_binaries,
        *onnx_binaries,
        *playwright_binaries,
        *deepagent_binaries,
        *langchain_openai_binaries,
    ],
    # These packages use dynamic imports for the selected event loop, protocol and graph
    # implementations. Collect the installed package layout instead of pinning module names that
    # change between compatible releases.
    hiddenimports=[
        *collect_submodules("uvicorn"),
        *collect_submodules("pypdf"),
        "defusedxml.ElementTree",
        *collect_submodules("langgraph"),
        *voice_hidden,
        *ct2_hidden,
        *onnx_hidden,
        *playwright_hidden,
        *deepagent_hidden,
        *langchain_openai_hidden,
        "app.api.chat",
        "app.api.screen",
        "app.api.research",
        "app.api.tasks",
        "app.api.automations",
        "app.api.approvals",
        "app.api.memory",
        "app.api.skills",
        "app.api.settings",
        "app.api.security",
        "app.api.activity",
        "app.api.system",
        "app.api.ws",
    ],
    hookspath=[],
    runtime_hooks=[os.path.join(SPECPATH, "app", "tools", "document_worker.py")],
    excludes=["tkinter", "matplotlib"],
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="dobot-backend",
    console=True,  # the shell captures stdout/stderr for diagnostics; a window would hide them
    disable_windowed_traceback=False,
    upx=False,
    icon=None,
)
