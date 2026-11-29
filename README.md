# HomeTasker for Home Assistant (Unofficial)

Home Assistant custom integration (HACS-compatible) for managing your [HomeTasker](https://hometasker.io) houses, zones, and household chores.

> **Disclaimer:** This is an unofficial, unaffiliated, vibe-coded (AI-assisted) project provided as-is for managing your own [HomeTasker](https://hometasker.io) account in accordance with [HomeTasker's Terms of Use](https://hometasker.io/terms-of-use).

## Features

- **Check-off-only To-do lists (`todo`):** Per-Member lists (enabled by default) plus optional Per-Zone and Per-House (`All Tasks`) lists (off by default; each scope can be toggled independently in setup or **Options**). Checking off an item completes the chore in HomeTasker (crediting that member automatically on Per-Member lists) while keeping task creation, editing, and deletion safely in the HomeTasker app.
- **Sensors (`sensor`):**
  - **Per House:** `Overdue Tasks`, `Due Today Tasks`, `Total Tasks`, `Next Due Task`
  - **Per Zone:** `Overdue Tasks`, `Due Today Tasks`, `Total Tasks`
  - **Per Member:** `<Member> Overdue Tasks`, `<Member> Due Today Tasks`, `<Member> Assigned Tasks`
- **Binary Sensors (`binary_sensor`):**
  - **Per House:** `Has Overdue Tasks` (`problem`)
- **Actions (`services`):**
  - `hometasker.complete_task` — Complete one or more tasks (with optional explicit `completer_id`, great for NFC tags or per-person buttons)
  - `hometasker.skip_task` — Skip the current occurrence of a task
  - `hometasker.uncomplete_task` — Undo a task completion by `log_id`
  - `hometasker.refresh` — Immediately poll HomeTasker for updated data
- **Polling & Immediate Sync:** Polls every **15 minutes** by default (configurable `1–60` minutes in **Configure / Options**) and **immediately refreshes** after every To-do check-off or mutating HomeTasker action.

## Installation via HACS

Requires **Home Assistant 2024.12.0+** and [HACS](https://hacs.xyz/).

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=eric-schmieg&repository=ha-hometasker&category=integration)

Or add it manually:

1. In Home Assistant, open **HACS** → menu (`⋮`) → **Custom repositories**.
2. Add `https://github.com/eric-schmieg/ha-hometasker` with category **Integration**, then click **Add**.
3. Search for **HomeTasker**, click **Download**, and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration**, search for **HomeTasker**, and complete the setup flow.

## Authentication & Options

- **Google Sign-In:** The setup dialog displays a clickable Google Sign-In URL. Sign in with the Google account linked to HomeTasker and paste the full redirect URL from your browser's address bar (containing `#id_token=...`, even if the page looks blank).
- **Refresh Token:** Alternatively, paste an existing HomeTasker backend `refresh_token`.
- **Re-authentication:** Automatic token refresh runs in the background; if both HomeTasker and Firebase refresh tokens expire, Home Assistant prompts you to re-authenticate without losing entity IDs.
- **Options:** Adjust monitored houses, polling interval (`1–60` min, default `15`), default completer member, and Per-Zone / Per-House / Per-Member To-do list toggles anytime from **Configure**.

## Development & Unit Tests

Run the unit tests locally:

```bash
python -m unittest discover -s tests -v
```
