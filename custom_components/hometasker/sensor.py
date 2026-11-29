"""Sensor platform for HomeTasker."""

from __future__ import annotations

from datetime import date
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import HomeTaskerConfigEntry
from .coordinator import HomeTaskerDataUpdateCoordinator, HouseData
from .entity import (
    HomeTaskerEntity,
    build_house_device_info,
    build_zone_device_info,
)
from .helpers import (
    classify_task_due,
    extract_executor_ids,
    is_task_completed,
    parse_int,
    parse_iso_date,
)

TASK_METRIC_KEYS = ("overdue", "due_today", "total")


def _summarize_task(task: dict[str, Any], house_data: HouseData) -> dict[str, Any]:
    zone_id = parse_int(task.get("zone_id"))
    zone = house_data.zones.get(zone_id) if zone_id is not None else None
    return {
        "id": task.get("id"),
        "name": task.get("name"),
        "zone_id": zone_id,
        "zone_name": zone.get("name") if isinstance(zone, dict) else None,
        "deadline": task.get("deadline"),
        "executors": extract_executor_ids(task),
    }


def _select_tasks_for_metric(
    tasks: list[dict[str, Any]],
    metric: str,
    today: date,
) -> list[dict[str, Any]]:
    active = [task for task in tasks if not is_task_completed(task)]
    if metric == "total":
        return active
    if metric == "overdue":
        return [task for task in active if classify_task_due(task, today)[0]]
    if metric == "due_today":
        return [task for task in active if classify_task_due(task, today)[1]]
    return []


class HomeTaskerCountSensor(HomeTaskerEntity, SensorEntity):
    """Count sensor for HomeTasker tasks (house, zone, or member)."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: HomeTaskerDataUpdateCoordinator,
        house_id: int,
        metric: str,
        *,
        unique_id: str,
        name: str,
        device_info: Any,
        zone_id: int | None = None,
        member_id: int | None = None,
    ) -> None:
        super().__init__(coordinator, house_id)
        self._metric = metric
        self._zone_id = zone_id
        self._member_id = member_id
        self._attr_unique_id = unique_id
        self._attr_name = name
        self._attr_device_info = device_info
        self._attr_icon = {
            "overdue": "mdi:calendar-alert",
            "due_today": "mdi:calendar-today",
            "total": "mdi:format-list-checks",
        }.get(metric, "mdi:format-list-checks")

    @property
    def available(self) -> bool:
        house_data = self.house_data
        if not super().available or house_data is None:
            return False
        if self._zone_id is not None and self._zone_id not in house_data.zones:
            return False
        if self._member_id is not None and self._member_id not in house_data.members:
            return False
        return True

    def _scope_tasks(self, house_data: HouseData) -> list[dict[str, Any]]:
        tasks = list(house_data.tasks.values())
        if self._zone_id is not None:
            tasks = [t for t in tasks if parse_int(t.get("zone_id")) == self._zone_id]
        if self._member_id is not None:
            tasks = [
                t for t in tasks if self._member_id in extract_executor_ids(t)
            ]
        return tasks

    @property
    def native_value(self) -> int | None:
        house_data = self.house_data
        if house_data is None:
            return None
        today = dt_util.now().date()
        matched = _select_tasks_for_metric(
            self._scope_tasks(house_data), self._metric, today
        )
        return len(matched)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        house_data = self.house_data
        if house_data is None:
            return None
        today = dt_util.now().date()
        matched = _select_tasks_for_metric(
            self._scope_tasks(house_data), self._metric, today
        )
        attrs: dict[str, Any] = {
            "house_id": self._house_id,
            "tasks": [_summarize_task(t, house_data) for t in matched],
        }
        if self._zone_id is not None:
            attrs["zone_id"] = self._zone_id
        if self._member_id is not None:
            attrs["member_id"] = self._member_id
        if self._metric == "total" and self._zone_id is None and self._member_id is None:
            attrs["zone_count"] = len(house_data.zones)
            attrs["member_count"] = len(house_data.members)
        return attrs


class HomeTaskerNextDueSensor(HomeTaskerEntity, SensorEntity):
    """Sensor reporting the soonest upcoming or overdue task in a house."""

    _attr_icon = "mdi:calendar-clock"
    _attr_name = "Next Due Task"

    def __init__(
        self,
        coordinator: HomeTaskerDataUpdateCoordinator,
        house_id: int,
        house_name: str,
    ) -> None:
        super().__init__(coordinator, house_id)
        self._attr_unique_id = f"house_next_due_{house_id}"
        self._attr_device_info = build_house_device_info(house_id, house_name)

    def _next_task(self, house_data: HouseData) -> dict[str, Any] | None:
        dated: list[tuple[date, int, dict[str, Any]]] = []
        for task in house_data.tasks.values():
            if is_task_completed(task):
                continue
            due = parse_iso_date(task.get("deadline"))
            if due is None:
                continue
            dated.append((due, parse_int(task.get("id")) or 0, task))
        if not dated:
            return None
        dated.sort(key=lambda item: (item[0], item[1]))
        return dated[0][2]

    @property
    def native_value(self) -> str | None:
        house_data = self.house_data
        if house_data is None:
            return None
        task = self._next_task(house_data)
        if task is None:
            return None
        return str(task.get("name") or f"Task {task.get('id')}")[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        house_data = self.house_data
        if house_data is None:
            return None
        task = self._next_task(house_data)
        if task is None:
            return {"house_id": self._house_id}
        today = dt_util.now().date()
        is_overdue, is_due_today = classify_task_due(task, today)
        summary = _summarize_task(task, house_data)
        summary["house_id"] = self._house_id
        summary["task_id"] = summary.pop("id")
        summary["is_overdue"] = is_overdue
        summary["is_due_today"] = is_due_today
        return summary


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeTaskerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HomeTasker sensor entities."""
    coordinator = entry.runtime_data.coordinator

    known_houses: set[int] = set()
    known_zones: set[tuple[int, int]] = set()
    known_members: set[tuple[int, int]] = set()

    @callback
    def _async_discover_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[SensorEntity] = []
        metric_labels = {
            "overdue": "Overdue Tasks",
            "due_today": "Due Today Tasks",
            "total": "Total Tasks",
        }
        member_labels = {
            "overdue": "Overdue Tasks",
            "due_today": "Due Today Tasks",
            "total": "Assigned Tasks",
        }

        for house_id, house_data in coordinator.data.houses.items():
            house_name = str(house_data.house.get("name") or f"House {house_id}")
            house_dev = build_house_device_info(house_id, house_name)

            if house_id not in known_houses:
                known_houses.add(house_id)
                for metric in TASK_METRIC_KEYS:
                    new_entities.append(
                        HomeTaskerCountSensor(
                            coordinator,
                            house_id,
                            metric,
                            unique_id=f"house_{metric}_{house_id}",
                            name=metric_labels[metric],
                            device_info=house_dev,
                        )
                    )
                new_entities.append(
                    HomeTaskerNextDueSensor(coordinator, house_id, house_name)
                )

            for zone_id, zone in house_data.zones.items():
                key = (house_id, zone_id)
                if key not in known_zones:
                    known_zones.add(key)
                    zone_name = str(zone.get("name") or f"Zone {zone_id}")
                    zone_dev = build_zone_device_info(
                        house_id, house_name, zone_id, zone_name
                    )
                    for metric in TASK_METRIC_KEYS:
                        new_entities.append(
                            HomeTaskerCountSensor(
                                coordinator,
                                house_id,
                                metric,
                                unique_id=f"zone_{metric}_{house_id}_{zone_id}",
                                name=metric_labels[metric],
                                device_info=zone_dev,
                                zone_id=zone_id,
                            )
                        )

            for member_id, member in house_data.members.items():
                key = (house_id, member_id)
                if key not in known_members:
                    known_members.add(key)
                    member_name = str(member.get("name") or f"Member {member_id}")
                    for metric in TASK_METRIC_KEYS:
                        new_entities.append(
                            HomeTaskerCountSensor(
                                coordinator,
                                house_id,
                                metric,
                                unique_id=f"member_{metric}_{house_id}_{member_id}",
                                name=f"{member_name} {member_labels[metric]}",
                                device_info=house_dev,
                                member_id=member_id,
                            )
                        )

        if new_entities:
            async_add_entities(new_entities)

    _async_discover_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_discover_entities))
