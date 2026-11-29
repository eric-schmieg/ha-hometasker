"""Binary sensor platform for HomeTasker."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import HomeTaskerConfigEntry
from .coordinator import HomeTaskerDataUpdateCoordinator
from .entity import HomeTaskerEntity, build_house_device_info
from .helpers import (
    classify_task_due,
    parse_int,
)


class HomeTaskerOverdueBinarySensor(HomeTaskerEntity, BinarySensorEntity):
    """Binary sensor indicating whether a house has overdue tasks."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_name = "Has Overdue Tasks"

    def __init__(
        self,
        coordinator: HomeTaskerDataUpdateCoordinator,
        house_id: int,
        house_name: str,
    ) -> None:
        super().__init__(coordinator, house_id)
        self._attr_unique_id = f"house_has_overdue_{house_id}"
        self._attr_device_info = build_house_device_info(house_id, house_name)

    def _overdue_tasks(self) -> list[dict[str, Any]]:
        house_data = self.house_data
        if house_data is None:
            return []
        today = dt_util.now().date()
        return [
            task
            for task in house_data.tasks.values()
            if classify_task_due(task, today)[0]
        ]

    @property
    def is_on(self) -> bool | None:
        if self.house_data is None:
            return None
        return len(self._overdue_tasks()) > 0

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        house_data = self.house_data
        if house_data is None:
            return None
        overdue = self._overdue_tasks()
        return {
            "house_id": self._house_id,
            "overdue_count": len(overdue),
            "overdue_tasks": [
                {
                    "id": parse_int(task.get("id")),
                    "name": task.get("name"),
                    "deadline": task.get("deadline"),
                    "zone_id": parse_int(task.get("zone_id")),
                }
                for task in overdue
            ],
        }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeTaskerConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HomeTasker binary sensor entities."""
    coordinator = entry.runtime_data.coordinator

    known_houses: set[int] = set()

    @callback
    def _async_discover_entities() -> None:
        if not coordinator.data:
            return
        new_entities: list[BinarySensorEntity] = []
        for house_id, house_data in coordinator.data.houses.items():
            if house_id not in known_houses:
                known_houses.add(house_id)
                house_name = str(house_data.house.get("name") or f"House {house_id}")
                new_entities.append(
                    HomeTaskerOverdueBinarySensor(coordinator, house_id, house_name)
                )

        if new_entities:
            async_add_entities(new_entities)

    _async_discover_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_discover_entities))
