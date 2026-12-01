"""Pure data-parsing and classification helpers for HomeTasker."""

from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any

_TRAILING_PAREN_RE = re.compile(r"\([^()]+\)\s*$")


def parse_iso_date(value: Any) -> date | None:
    """Parse a YYYY-MM-DD or ISO-8601 datetime string into a date."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    date_part = raw.split("T", 1)[0].split(" ", 1)[0]
    try:
        return date.fromisoformat(date_part)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def parse_int(value: Any) -> int | None:
    """Safely convert a value to int, returning None if invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def extract_items_list(payload: Any, *keys: str) -> list[dict[str, Any]]:
    """Normalize API list or wrapped dict payloads into a list of dicts."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in (*keys, "data", "items", "results"):
            val = payload.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


def extract_executor_ids(task: dict[str, Any]) -> list[int]:
    """Extract active assignee house_user IDs for a task.

    For rotating tasks (``is_rotation_enabled=True``), HomeTasker keeps the full
    rotation queue in ``task_executors`` and stores the currently assigned
    member in ``executor_id`` (falling back to the first queued executor).
    For non-rotating/shared tasks, all assigned ``task_executors`` are returned
    (falling back to ``executor_id`` if ``task_executors`` is empty or absent).
    """
    raw = task.get("task_executors")
    if raw is None:
        raw = task.get("executors")
    ids: list[int] = []
    seen: set[int] = set()
    if isinstance(raw, list):
        for item in raw:
            candidate: int | None = None
            if isinstance(item, dict):
                for key in ("house_user_id", "id", "user_id"):
                    candidate = parse_int(item.get(key))
                    if candidate is not None:
                        break
            else:
                candidate = parse_int(item)
            if candidate is not None and candidate not in seen:
                seen.add(candidate)
                ids.append(candidate)

    active_executor = parse_int(task.get("executor_id"))
    if task.get("is_rotation_enabled") is True:
        if active_executor is not None:
            return [active_executor]
        return [ids[0]] if ids else []

    if ids:
        return ids
    return [active_executor] if active_executor is not None else []


def is_task_completed(task: dict[str, Any]) -> bool:
    """Return True if a task is marked completed."""
    if task.get("is_completed") is True:
        return True
    status = task.get("status")
    if isinstance(status, str) and status.strip().upper() == "COMPLETED":
        return True
    return False


def classify_task_due(task: dict[str, Any], today: date) -> tuple[bool, bool]:
    """Return (is_overdue, is_due_today) for an active task."""
    if is_task_completed(task):
        return (False, False)
    due = parse_iso_date(task.get("deadline"))
    if due is None:
        return (False, False)
    if due < today:
        return (True, False)
    if due == today:
        return (False, True)
    return (False, False)


def resolve_default_completer_id(
    members: dict[int, dict[str, Any]],
    configured_completer: int | None,
    profile_user_id: Any = None,
    profile_name: str | None = None,
) -> int | None:
    """Resolve the best house_user ID to use when completing tasks from HA."""
    if not members:
        return None
    if configured_completer is not None and configured_completer in members:
        return configured_completer

    if profile_user_id is not None:
        target_uid = str(profile_user_id)
        for member_id, member in members.items():
            for key in ("user_id", "uid", "account_id"):
                val = member.get(key)
                if val is not None and str(val) == target_uid:
                    return member_id

    if profile_name:
        target_name = profile_name.strip().casefold()
        if target_name:
            for member_id, member in members.items():
                name = member.get("name")
                if isinstance(name, str) and name.strip().casefold() == target_name:
                    return member_id

    return next(iter(members))


def _normalize_text(value: str) -> str:
    """Normalize text for case- and apostrophe-insensitive substring checks."""
    return value.replace("\u2018", "'").replace("\u2019", "'").casefold()


def format_task_summary(
    task: dict[str, Any],
    zone_name: str | None = None,
    *,
    include_zone: bool = False,
) -> str:
    """Format a task summary for a Home Assistant To-do item.

    When ``include_zone`` is True and ``zone_name`` is provided, appends
    `` (<zone_name>)`` unless the task name already contains the zone name
    (case- and apostrophe-insensitively) or already ends with a parenthesized
    qualifier (e.g. ``Run Kreacher (Entry Way)``).
    """
    raw_name = task.get("name")
    name = str(raw_name).strip() if raw_name is not None else ""
    if not name:
        name = f"Task {task.get('id')}"

    if include_zone and isinstance(zone_name, str):
        clean_zone = zone_name.strip()
        if (
            clean_zone
            and _normalize_text(clean_zone) not in _normalize_text(name)
            and not _TRAILING_PAREN_RE.search(name)
        ):
            return f"{name} ({clean_zone})"

    return name
