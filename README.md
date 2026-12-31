<div align="center">

<img src="desktop/public/branding/dobot-icon.png" alt="" width="76">

# Dobot

**A personal AI assistant for Windows that can work with your files, browser and screen.**

[Download for Windows](https://github.com/SaiPavankumar22/Dobot/releases/latest) · [Run from source](#run-from-source) · [Screenshots](docs/screenshots/README.md) · [Documentation](#documentation)

[![CI](https://github.com/SaiPavankumar22/Dobot/actions/workflows/ci.yml/badge.svg)](https://github.com/SaiPavankumar22/Dobot/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/SaiPavankumar22/Dobot?label=Windows)](https://github.com/SaiPavankumar22/Dobot/releases/latest)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

</div>

Ask Dobot to compare quotes, turn meeting notes into action items, or explain an error on your screen. Review proposed changes before they run, then open **Tasks** to see the results and what Dobot could verify.

![Dobot chat with an editable prompt, screen selection, execution modes and four ways to start a task](docs/screenshots/chat.png)

## Get started

**Windows x64:** Open the [latest release](https://github.com/SaiPavankumar22/Dobot/releases/latest), download the `.exe` or `.msi` installer under **Assets**, and run the installer. The standard installer bundles the local backend. You don't need a separate Python or Node.js installation.

> The screenshots show `main`. The six-action dot and task receipts were added after v3.7.0. To try them before they reach the installer, [run from source](#run-from-source).

### Try a task without an API key

1. Select **Assist** in chat. Ask: **“Create a file called project-notes.md in my home folder.”** Use a fresh filename if it already exists.
2. Review the path and contents. Choose **Approve once** to create the file, or **Reject** to leave your folder unchanged.
3. Open **Tasks → Open result** to inspect the file. **Undo** moves an unchanged file created by Dobot into a recovery folder beside it. It cannot restore an overwrite or undo someone else's edits.

| Before approval | After approval |
| --- | --- |
| [![Proposed file path and contents with approval controls](docs/screenshots/approval.png)](docs/screenshots/approval.png) | [![Completed task with file preview, verification receipt and Undo](docs/screenshots/receipt.png)](docs/screenshots/receipt.png) |

## The floating dot

Turn on **Floating dot** in the chat header to keep Dobot above other Windows apps. The browser preview stays inside its tab.

<p align="center">
  <a href="docs/screenshots/floating-dot.png"><img src="docs/screenshots/wheel.png" alt="Dobot quick actions: Chat, Snip, Voice, Tasks, Review and Settings" width="260"></a>
</p>

- **Click** to open the six shortcuts. Select the center or press `Esc` to dismiss them.
- **Double-click** to toggle [Quick chat](docs/screenshots/quick-chat.png) without switching apps.
- **Right-click** to review pending approvals, or open Tasks if there are none.
- **Drag** to move the dot. Dobot remembers its position.
- **Use the keyboard** with the wheel open: arrow keys and `Enter`, or `C` Chat, `S` Snip, `V` Voice, `T` Tasks, `A` Review, `G` Settings.

The amber count shows pending approvals. A green waveform indicates microphone activity. The offline indicator is separate, so it doesn't cover the count.

## What you can ask

| Try asking | How it works |
| --- | --- |
| “Explain this error and suggest a next step.” | Choose **Snip**, select a region and review the capture before sending it. Screen understanding needs OCR or a vision model. |
| “Find the owners and deadlines in these notes.” | Attach a text PDF, DOCX or XLSX, up to 4 MiB per document. The local reader returns page, paragraph, table or cell references. It doesn't run macros or calculate formulas. |
| “Rank these quotes by price plus shipping and export a CSV.” | A reasoning model interprets the request. Local code calculates totals and flags missing values. Review the source figures as well as the result. |
| “Compare the latest reviews and cite the sources.” | Use **Research** for a sourced web answer. Browser interaction uses Playwright and is separate from web search. |
| “Draft a reply explaining the shortlist.” | The messaging tool saves a local draft after approval. It does **not** send mail or messages. |

In [**Workspace**](docs/screenshots/workspace.png) → **Memory**, save a preference for the current chat, correct it or set an expiry. In **Automations**, turn a completed task into a routine, edit its instructions and preview upcoming runs. A routine doesn't inherit the original task's approvals.

## Permissions and privacy

| Mode | What happens to proposed actions |
| --- | --- |
| **Ask** | Show the answer or proposed plan without running the plan's tools. |
| **Assist** | Ask before medium-risk and higher-risk steps. Good for a first run. |
| **Agent** | Run permitted lower-risk steps automatically. Higher-risk actions still need review. |

Policy rules can block actions in any mode. Write confirmation can be stricter than the selected mode. **Ask is not an offline switch.** Generating an answer can still use an enabled provider.

Dobot keeps records in SQLite and a local vector index. For remote AI services on `main`, add the relevant key in **Workspace → Settings → Your API keys**, then enable the matching category under **Provider privacy**. Keys alone don't grant permission. [**Doctor**](docs/local-runtime.md#runtime-inspection) shows which capabilities are available.

| Capability | What you need |
| --- | --- |
| Basic file tasks and reminders | No model key. The built-in rules handle a limited set of requests. |
| General chat and planning | A local model, or a Nebius key with **Reasoning** enabled. |
| Web research | Tavily with **Web research** enabled. Deep research also needs reasoning. |
| Speech and vision | Local transcription and OCR need their respective dependencies. Remote speech and image processing require separate permissions. |
| Controlling other desktop apps | A configured [Hermes runtime](docs/hermes.md). File tools and browser automation don't require Hermes. |

Provider controls do not block network access by browsers, downloads or external tools. Local commands run under your account by default, not inside an OS sandbox. Start with a test folder and review any changes to files you care about. See [Security](docs/security.md).

<details>
<summary><strong>Windows keyboard shortcuts</strong></summary>

| Shortcut | Action |
| --- | --- |
| `Ctrl+Shift+Space` | Hold to talk and release to send. Use the composer mic instead to review a transcript first. |
| `Ctrl+Shift+S` | Select part of the screen. |
| `Ctrl+Alt+L` | Capture the active window for review. |
| `Ctrl+Alt+D` | Open the dashboard. |
| `Ctrl+Shift+Esc` | Request cancellation of running tasks. If Windows reserves the shortcut, use **Stop** in Dobot. |

</details>

## Run from source

Dobot uses React and TypeScript in a Tauri 2 shell, with a Python FastAPI backend on `127.0.0.1:8756`. For development, start both processes separately.

Install [uv](https://docs.astral.sh/uv/), Python 3.11+, and Node.js 22 with npm. The native Windows app also needs [Tauri's Windows prerequisites](https://v2.tauri.app/start/prerequisites/), including Rust, Microsoft C++ Build Tools and WebView2.

```powershell
git clone https://github.com/SaiPavankumar22/Dobot.git
cd Dobot
```

**Terminal 1 · Backend** — from the repository root:

```powershell
cd backend
uv sync --locked --extra dev --extra browser
uv run --no-sync uvicorn app.main:app --host 127.0.0.1 --port 8756
```

**Terminal 2 · Frontend** — from the repository root:

```powershell
cd desktop
npm ci
npm run tauri dev
```

For a browser preview without Rust, use `npm run dev` instead of `npm run tauri dev` and open [127.0.0.1:1420](http://127.0.0.1:1420). The system tray, global shortcuts and always-on-top windows require Tauri.

<details>
<summary><strong>Local reasoning and optional dependencies</strong></summary>

To use an existing OpenAI-compatible model server on your machine, set these values in `.env` at the repository root and restart the backend. Replace the model name with one your server actually provides.

```dotenv
REASONING_PROVIDER=local
LOCAL_MODEL_BASE_URL=http://127.0.0.1:11434/v1
LOCAL_MODEL=your-installed-model
```

This selects the reasoning endpoint; it does not install a model. To add voice, OCR and deep research packages, run the following from `backend/`:

```powershell
uv sync --locked --extra dev --extra browser --extra voice --extra ocr --extra deepresearch
```

Some features also need system software such as FFmpeg or Tesseract. See the [installation guide](docs/install.md) for details.

</details>

<details>
<summary><strong>Run the checks</strong></summary>

After the setup above, start at the repository root:

```powershell
cd backend
uv run --no-sync pytest -q
uv run --no-sync python -m evals.runner
cd ../desktop
npm run build
cargo check --manifest-path src-tauri/Cargo.toml
```

The [floating dot smoke test](docs/development.md#floating-dot-checks) exercises the built frontend with simulated audio and events. The [Windows validation guide](docs/windows-baseline.md) covers installed behavior and multi-app workflows separately.

</details>

## Documentation

[Installation](docs/install.md) · [Local runtime](docs/local-runtime.md) · [Architecture](docs/architecture.md) · [Skills and tools](docs/agent.md) · [Memory](docs/memory.md) · [Development](docs/development.md) · [Prior art](docs/prior-art.md)

Licensed under [Apache 2.0](LICENSE).
