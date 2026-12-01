"""Unit tests for HomeTasker integration helpers and API client."""

from __future__ import annotations

import asyncio
from datetime import date
import importlib.util
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "custom_components" / "hometasker"


def _load_helpers_module() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(
        "hometasker_helpers", PKG_DIR / "helpers.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helpers = _load_helpers_module()


def _load_api_module_with_stubs() -> types.ModuleType:
    """Load api.py cleanly even when homeassistant/aiohttp aren't installed."""
    custom_pkg = types.ModuleType("custom_components")
    custom_pkg.__path__ = [str(ROOT / "custom_components")]
    ht_pkg = types.ModuleType("custom_components.hometasker")
    ht_pkg.__path__ = [str(PKG_DIR)]

    ha_mod = types.ModuleType("homeassistant")
    ha_const = types.ModuleType("homeassistant.const")

    class _Platform:
        TODO = "todo"
        SENSOR = "sensor"
        BINARY_SENSOR = "binary_sensor"

    ha_const.Platform = _Platform
    ha_mod.const = ha_const

    aiohttp_stub = types.ModuleType("aiohttp")

    class _ClientError(Exception):
        pass

    class _ClientTimeout:
        def __init__(self, total: int = 30) -> None:
            self.total = total

    aiohttp_stub.ClientError = _ClientError
    aiohttp_stub.ClientTimeout = _ClientTimeout
    aiohttp_stub.ClientSession = object
    aiohttp_stub.ClientResponse = object

    sys.modules.setdefault("custom_components", custom_pkg)
    sys.modules.setdefault("custom_components.hometasker", ht_pkg)
    sys.modules.setdefault("homeassistant", ha_mod)
    sys.modules.setdefault("homeassistant.const", ha_const)
    sys.modules.setdefault("aiohttp", aiohttp_stub)

    from custom_components.hometasker import api  # noqa: PLC0415

    return api


class _FakeResponse:
    def __init__(self, status: int, body: str, reason: str = "OK") -> None:
        self.status = status
        self._body = body
        self.reason = reason

    async def text(self) -> str:
        return self._body

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class _FakeSession:
    def __init__(self, responder) -> None:
        self._responder = responder
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method: str, url: str, **kwargs: object) -> _FakeResponse:
        self.calls.append((method, url, dict(kwargs)))
        return self._responder(method, url, kwargs)

    def get(self, url: str, **kwargs: object) -> _FakeResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: object) -> _FakeResponse:
        return self.request("POST", url, **kwargs)


class TestHelpers(unittest.TestCase):
    """Tests for pure parsing and classification helpers."""

    def test_parse_iso_date_variants(self) -> None:
        self.assertEqual(helpers.parse_iso_date("2026-11-28"), date(2026, 11, 28))
        self.assertEqual(
            helpers.parse_iso_date("2026-11-28T14:30:00Z"), date(2026, 11, 28)
        )
        self.assertIsNone(helpers.parse_iso_date(None))
        self.assertIsNone(helpers.parse_iso_date(""))
        self.assertIsNone(helpers.parse_iso_date("invalid"))

    def test_extract_executor_ids(self) -> None:
        self.assertEqual(
            helpers.extract_executor_ids({"task_executors": [1, "2", 1]}), [1, 2]
        )
        self.assertEqual(
            helpers.extract_executor_ids(
                {"executors": [{"house_user_id": 10}, {"id": 20}]}
            ),
            [10, 20],
        )
        self.assertEqual(helpers.extract_executor_ids({}), [])

    def test_extract_executor_ids_rotation_and_shared(self) -> None:
        # Rotating task with executor_id not at index 0 returns only active executor_id
        self.assertEqual(
            helpers.extract_executor_ids(
                {
                    "is_rotation_enabled": True,
                    "executor_id": 59744,
                    "task_executors": [59743, 59744],
                }
            ),
            [59744],
        )
        # Rotating task without executor_id falls back to first queued executor
        self.assertEqual(
            helpers.extract_executor_ids(
                {
                    "is_rotation_enabled": True,
                    "executor_id": None,
                    "task_executors": [59743, 59744],
                }
            ),
            [59743],
        )
        # Rotating task with empty queue and no executor_id returns empty list
        self.assertEqual(
            helpers.extract_executor_ids(
                {
                    "is_rotation_enabled": True,
                    "task_executors": [],
                }
            ),
            [],
        )
        # Non-rotation shared task returns all assigned executors
        self.assertEqual(
            helpers.extract_executor_ids(
                {
                    "is_rotation_enabled": False,
                    "executor_id": 59743,
                    "task_executors": [59743, 59744],
                }
            ),
            [59743, 59744],
        )
        # Non-rotation task with only executor_id (no task_executors) falls back to executor_id
        self.assertEqual(
            helpers.extract_executor_ids(
                {
                    "is_rotation_enabled": False,
                    "executor_id": 59744,
                }
            ),
            [59744],
        )

    def test_classify_task_due(self) -> None:
        today = date(2026, 11, 28)
        self.assertEqual(
            helpers.classify_task_due({"deadline": "2026-11-27"}, today),
            (True, False),
        )
        self.assertEqual(
            helpers.classify_task_due({"deadline": "2026-11-28"}, today),
            (False, True),
        )
        self.assertEqual(
            helpers.classify_task_due({"deadline": "2026-11-29"}, today),
            (False, False),
        )
        self.assertEqual(
            helpers.classify_task_due(
                {"deadline": "2026-11-27", "is_completed": True}, today
            ),
            (False, False),
        )

    def test_resolve_default_completer_id(self) -> None:
        members = {
            10: {"id": 10, "name": "Alex", "user_id": "u-1"},
            20: {"id": 20, "name": "Sam", "user_id": "u-2"},
        }
        self.assertEqual(
            helpers.resolve_default_completer_id(members, 20, "u-1", "Alex"), 20
        )
        self.assertEqual(
            helpers.resolve_default_completer_id(members, None, "u-2", "Alex"), 20
        )
        self.assertEqual(
            helpers.resolve_default_completer_id(members, None, None, "sam"), 20
        )
        self.assertEqual(
            helpers.resolve_default_completer_id(members, None, None, None), 10
        )

    def test_format_task_summary(self) -> None:
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 34156088, "name": "Empty garbage"},
                zone_name="Kitchen",
                include_zone=True,
            ),
            "Empty garbage (Kitchen)",
        )
        # Per-room list leaves summary clean without repeating room name
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 34156088, "name": "Empty garbage"},
                zone_name="Kitchen",
                include_zone=False,
            ),
            "Empty garbage",
        )
        # Guard against double-tagging when room name is already present
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 34155924, "name": "Run Kreacher (Entry Way)"},
                zone_name="Entry Way",
                include_zone=True,
            ),
            "Run Kreacher (Entry Way)",
        )
        # Case-insensitive substring guard
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 34156086, "name": "Wipe kitchen surfaces"},
                zone_name="Kitchen",
                include_zone=True,
            ),
            "Wipe kitchen surfaces",
        )
        # Curly vs straight apostrophe guard
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 1, "name": "Tidy Eric's Room"},
                zone_name="Eric\u2019s Room",
                include_zone=True,
            ),
            "Tidy Eric's Room",
        )
        # Missing/blank zone_name leaves summary unchanged; blank name falls back to Task <id>
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 34156088, "name": "Empty garbage"},
                zone_name="   ",
                include_zone=True,
            ),
            "Empty garbage",
        )
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 42, "name": ""},
                zone_name="Kitchen",
                include_zone=True,
            ),
            "Task 42 (Kitchen)",
        )
        # Task names that already end with a parenthesized qualifier (even in another zone)
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 34155924, "name": "Run Kreacher (Entry Way)"},
                zone_name="Entire Home",
                include_zone=True,
            ),
            "Run Kreacher (Entry Way)",
        )
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 34155904, "name": "Run Kreacher (Upstairs)"},
                zone_name="Entire Home",
                include_zone=True,
            ),
            "Run Kreacher (Upstairs)",
        )
        # Normal task whose zone name itself contains parentheses still gets tagged
        self.assertEqual(
            helpers.format_task_summary(
                {"id": 34156167, "name": "Replace hand towel"},
                zone_name="Bathroom (Lower Level)",
                include_zone=True,
            ),
            "Replace hand towel (Bathroom (Lower Level))",
        )


class TestApiClient(unittest.TestCase):
    """Tests for async API client refresh, guards, and edit merge."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.api = _load_api_module_with_stubs()

    def test_extract_id_token_from_url(self) -> None:
        url = "https://hometaskerproject.firebaseapp.com/__/auth/handler#state=x&id_token=abc.def.ghi&token_type=Bearer"
        self.assertEqual(self.api.extract_id_token_from_url(url), "abc.def.ghi")
        self.assertEqual(
            self.api.extract_id_token_from_url("raw_token_123"), "raw_token_123"
        )

    def test_houses_zero_guard(self) -> None:
        session = _FakeSession(lambda m, u, k: _FakeResponse(200, "{}"))
        client = self.api.HomeTaskerApiClient(session, token="tok")
        with self.assertRaises(self.api.HomeTaskerError):
            asyncio.run(client.async_get_tasks(0))

    def test_401_triggers_single_refresh_and_persists_tokens(self) -> None:
        persisted: list[dict[str, str | None]] = []

        def responder(method: str, url: str, kwargs: dict) -> _FakeResponse:
            if "/auth/refresh/" in url:
                return _FakeResponse(
                    200, '{"token": "new_tok", "refresh_token": "new_rt"}'
                )
            auth_header = kwargs.get("headers", {}).get("Authorization")
            if auth_header == "Bearer stale_tok":
                return _FakeResponse(401, '{"message": "expired"}')
            if auth_header == "Bearer new_tok":
                return _FakeResponse(200, '[{"id": 1, "name": "Home"}]')
            return _FakeResponse(401, "unexpected")

        async def on_update(tokens: dict[str, str | None]) -> None:
            persisted.append(tokens)

        session = _FakeSession(responder)
        client = self.api.HomeTaskerApiClient(
            session,
            token="stale_tok",
            refresh_token="old_rt",
            on_tokens_updated=on_update,
        )
        houses = asyncio.run(client.async_get_houses())
        self.assertEqual(houses, [{"id": 1, "name": "Home"}])
        self.assertEqual(client.token, "new_tok")
        self.assertEqual(client.refresh_token, "new_rt")
        self.assertEqual(len(persisted), 1)

    def test_complete_tasks_sends_zone_name_header(self) -> None:
        def responder(method: str, url: str, kwargs: dict) -> _FakeResponse:
            return _FakeResponse(200, '{"ok": true}')

        session = _FakeSession(responder)
        client = self.api.HomeTaskerApiClient(session, token="tok")
        asyncio.run(
            client.async_complete_tasks(
                1, [101], 42, zone_name="America/Chicago"
            )
        )
        self.assertEqual(len(session.calls), 1)
        method, url, kwargs = session.calls[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/houses/1/tasks/complete"))
        self.assertEqual(kwargs["headers"]["zone_name"], "America/Chicago")
        self.assertEqual(kwargs["json"]["task_ids"], [101])
        self.assertEqual(kwargs["json"]["completer_id"], 42)


if __name__ == "__main__":
    unittest.main()
