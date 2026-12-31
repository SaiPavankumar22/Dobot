# Dobot screenshots

These captures show the React frontend from [`31a6a18`](https://github.com/SaiPavankumar22/Dobot/commit/31a6a183922d87321f81d144f73481c796818e87) running in Chromium against a local FastAPI backend with no provider keys. The full windows are 1240 × 820. The wheel, quick chat and two task cards are cropped to their controls. The example uses a temporary Linux home directory; Windows paths and native window decorations will differ.

Select an image to inspect the full-size capture.

## Chat and shortcuts

| Chat | Floating dot |
| --- | --- |
| [![Chat home with editable prompt starters](chat.png)](chat.png) | [![Open shortcut wheel over the chat window](floating-dot.png)](floating-dot.png) |

| Quick actions | Quick chat |
| --- | --- |
| [![Six-action shortcut wheel](wheel.png)](wheel.png) | [![Compact chat with starters for a screen selection, next steps and a reply](quick-chat.png)](quick-chat.png) |

## From request to result

In **Assist** mode, the request was “Create a file called project-notes.md in my home folder.” After **Approve once**, Dobot created the file. Opening the result shows its contents and the checks performed on disk.

| Approval | Verified result |
| --- | --- |
| [![Preview the destination and file contents before approval](approval.png)](approval.png) | [![Preview of the created file with verification and Undo](receipt.png)](receipt.png) |

## Workspace

| Navigation | Task history |
| --- | --- |
| [![Searchable workspace sections](workspace.png)](workspace.png) | [![Task filters and individual results](tasks.png)](tasks.png) |
| **Overview** | **Activity** |
| [![Task counts and provider status](overview.png)](overview.png) | [![Event timeline for local file tasks](activity.png)](activity.png) |
| **Skills** | **Security** |
| [![Skill library and search](skills.png)](skills.png) | [![Runtime, isolation and user controls](security.png)](security.png) |

## Settings and provider privacy

[![Provider permissions and the local backend address](settings.png)](settings.png)

## Refreshing the gallery

Follow the [source setup](../../README.md#run-from-source) in a disposable profile with a fresh state directory. Start the backend and browser preview, then open `http://127.0.0.1:1420/`. Use **Floating dot** for the wheel and quick chat, or open `#/menu` for the isolated wheel. Use `#/overview`, `#/activity`, `#/skills`, `#/security` and `#/settings` for dashboard views.

Use sample data only. Dismiss notifications and check for private paths, names, chats and account details before committing new screenshots.
