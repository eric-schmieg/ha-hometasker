"""Todo list platform for HomeTasker."""

from __future__ import annotations

from typing import Any

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HomeTaskerConfigEntry
from .api import HomeTaskerError
from .const import (
    CONF_ENABLE_HOUSE_TODOS,
    CONF_ENABLE_MEMBER_TODOS,
    CONF_ENABLE_ZONE_TODOS,
)
from .coordinator import HomeTaskerDataUpdateCoordinator, HouseData
from .entity import (
    HomeTaskerEntity,
    build_house_device_info,
    build_zone_device_info,
)
from .helpers import (
    extract_executor_ids,
    format_task_summary,
    is_task_completed,
    parse_int,
    parse_iso_date,
)

SUPPORTED_TODO_FEATURES = TodoListEntityFeature.UPDATE_TODO_ITEM


def _task_to_todo_item(
    task: dict[str, Any],
    *,
    zone_name: str | None = None,
    include_zone: bool = False,
) -> TodoItem:
    return TodoItem(
        uid=str(task["id"]),
        summary=format_task_summary(
            task, zone_name=zone_name, include_zone=include_zone
        ),
        status=(
            TodoItemStatus.COMPLETED
            if is_task_completed(task)
            else TodoItemStatus.NEEDS_ACTION
        ),
        due=parse_iso_date(task.get("deadline")),
        description=str(task["description"]) if task.get("description") else None,
    )


class HomeTaskerBaseTodoListEntity(HomeTaskerEntity, TodoListEntity):
    """Base TodoListEntity backed by HomeTasker tasks."""

    _attr_supported_features = SUPPORTED_TODO_FEATURES
    _include_zone_in_summary: bool = False

    def _filtered_tasks(self, house_data: HouseData) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _resolve_completer_id(self, house_data: HouseData) -> int:
        completer_id = self.coordinator.get_default_completer_id(self._house_id)
        if completer_id is None:
            raise HomeAssistantError(
                f"No house members found in house {self._house_id} to attribute completion."
            )
        return completer_id

    @property
    def todo_items(self) -> list[TodoItem] | None:
        """Return tasks formatted as Home Assistant TodoItems."""
        house_data = self.house_data
        if house_data is None:
            return None
        tasks = self._filtered_tasks(house_data)
        tasks.sort(
            key=lambda t: (
                is_task_completed(t),
                parse_iso_date(t.get("deadline")) is None,
                str(t.get("deadline") or ""),
                parse_int(t.get("id")) or 0,
            )
        )
        items: list[TodoItem] = []
        for task in tasks:
            zone_name: str | None = None
            if self._include_zone_in_summary:
                zone_id = parse_int(task.get("zone_id"))
                zone = house_data.zones.get(zone_id) if zone_id is not None else None
                if isinstance(zone, dict):
                    raw_zone = zone.get("name")
                    if raw_zone is not None:
                        zone_name = str(raw_zone)
            items.append(
                _task_to_todo_item(
                    task,
                    zone_name=zone_name,
                    include_zone=self._include_zone_in_summary,
                )
            )
        return items

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Mark a HomeTasker task complete and refresh immediately."""
        house_data = self.house_data
        if house_data is None:
            raise HomeAssistantError(f"House {self._house_id} is unavailable.")
        if not item.uid:
            raise HomeAssistantError("Task UID is required.")
        task_id = parse_int(item.uid)
        if task_id is None:
            raise HomeAssistantError(f"Invalid task ID: {item.uid}")

        if item.status != TodoItemStatus.COMPLETED:
            raise HomeAssistantError(
                "Only marking tasks complete is supported from Home Assistant; edit tasks in the HomeTasker app."
            )

        existing = house_data.tasks.get(task_id)
        if existing is not None and is_task_completed(existing):
            return

        completer_id = self._resolve_completer_id(house_data)
        zone_name = self.hass.config.time_zone or "UTC"
        try:
            await self.coordinator.api.async_complete_tasks(
                self._house_id,
                [task_id],
                completer_id,
                zone_name=zone_name,
            )
        except HomeTaskerError as err:
            raise HomeAssistantError(f"Failed to complete task: {err}") from err

        await self.coordinator.async_request_refresh()


class HomeTaskerZoneTodoListEntity(HomeTaskerBaseTodoListEntity):
    """Todo list scoped to a single HomeTasker zone."""

    _attr_name = None

    def __init__(
        self,
        coordinator: HomeTaskerDataUpdateCoordinator,
        house_id: int,
        house_name: str,
        zone_id: int,
        zone_name: str,
    ) -> None:
        super().__init__(coordinator, house_id)
        self._zone_id = zone_id
        self._attr_unique_id = f"zone_todo_{house_id}_{zone_id}"
        self._attr_device_info = build_zone_device_info(
            house_id, house_name, zone_id, zone_name
        )

    @property
    def available(self) -> bool:
        house_data = self.house_data
        return (
            super().available
            and house_data is not None
            and self._zone_id in house_data.zones
        )

    def _filtered_tasks(self, house_data: HouseData) -> list[dict[str, Any]]:
        return [
            task
            for task in house_data.tasks.values()
            if parse_int(task.get("zone_id")) == self._zone_id
        ]


class HomeTaskerHouseTodoListEntity(HomeTaskerBaseTodoListEntity):
    """Todo list containing all tasks across a HomeTasker house."""

    _attr_name = "All Tasks"
    _include_zone_in_summary = True

    def __init__(
        self,
        coordinator: HomeTaskerDataUpdateCoordinator,
        house_id: int,
        house_name: str,
    ) -> None:
        super().__init__(coordinator, house_id)
        self._attr_unique_id = f"house_todo_{house_id}"
        self._attr_device_info = build_house_device_info(house_id, house_name)

    def _filtered_tasks(self, house_data: HouseData) -> list[dict[str, Any]]:
        return list(house_data.tasks.values())


class HomeTaskerMemberTodoListEntity(HomeTaskerBaseTodoListEntity):
    """Todo list scoped to tasks assigned to a specific house member."""

    _include_zone_in_summary = True

    def __init__(
        self,
        coordinator: HomeTaskerDataUpdateCoordinator,
        house_id: int,
        house_name: str,
        member_id: int,
        member_name: str,
    ) -> None:
        super().__init__(coordinator, house_id)
        self._member_id = member_id
        self._attr_name = f"{member_name} Tasks"
        self._attr_unique_id = f"member_todo_{house_id}_{member_id}"
        self._attr_device_info = build_house_device_info(house_id, house_name)

    @property
    def available(self) -> bool:
        house_data = self.house_data
        return (
            super().available
            and house_data is not None
            and self._member_id in house_data.members
        )

    def _filtered_tasks(self, house_data: HouseData) -> list[dict[str, Any]]:
        return [
            task
            for task in house_data.tasks.values()
            if self._member_id in extract_executor_ids(task)
        ]

    def _resolve_completer_id(self, house_data: HouseData) -> int:
        return self._member_id


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeTaskerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HomeTasker todo list entities."""
    coordinator = entry.runtime_data.coordinator
    enable_zones = bool(entry.options.get(CONF_ENABLE_ZONE_TODOS, False))
    enable_houses = bool(entry.options.get(CONF_ENABLE_HOUSE_TODOS, False))
    enable_members = bool(entry.options.get(CONF_ENABLE_MEMBER_TODOS, True))

    known_houses: set[int] = set()
    known_zones: set[tuple[int, int]] = set()
    known_members: set[tuple[int, int]] = set()

    @callback
    def _async_discover_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[TodoListEntity] = []
        for house_id, house_data in coordinator.data.houses.items():
            house_name = str(house_data.house.get("name") or f"House {house_id}")

            if enable_houses and house_id not in known_houses:
                known_houses.add(house_id)
                new_entities.append(
                    HomeTaskerHouseTodoListEntity(coordinator, house_id, house_name)
                )

            if enable_zones:
                for zone_id, zone in house_data.zones.items():
                    key = (house_id, zone_id)
                    if key not in known_zones:
                        known_zones.add(key)
                        zone_name = str(zone.get("name") or f"Zone {zone_id}")
                        new_entities.append(
                            HomeTaskerZoneTodoListEntity(
                                coordinator, house_id, house_name, zone_id, zone_name
                            )
                        )

            if enable_members:
                for member_id, member in house_data.members.items():
                    key = (house_id, member_id)
                    if key not in known_members:
                        known_members.add(key)
                        member_name = str(member.get("name") or f"Member {member_id}")
                        new_entities.append(
                            HomeTaskerMemberTodoListEntity(
                                coordinator,
                                house_id,
                                house_name,
                                member_id,
                                member_name,
                            )
                        )

        if new_entities:
            async_add_entities(new_entities)

    _async_discover_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_discover_entities))
