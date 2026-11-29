"""DataUpdateCoordinator for HomeTasker."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HomeTaskerApiClient, HomeTaskerAuthError, HomeTaskerError
from .const import (
    CONF_DEFAULT_COMPLETER,
    CONF_HOUSES,
    CONF_SCAN_INTERVAL,
    CONF_USER_ID,
    CONF_USER_NAME,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
)
from .helpers import parse_int, resolve_default_completer_id

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class HouseData:
    """Normalized HomeTasker data for a single house."""

    house_id: int
    house: dict[str, Any]
    zones: dict[int, dict[str, Any]] = field(default_factory=dict)
    tasks: dict[int, dict[str, Any]] = field(default_factory=dict)
    members: dict[int, dict[str, Any]] = field(default_factory=dict)


@dataclass(slots=True)
class HomeTaskerData:
    """Top-level coordinator payload."""

    houses: dict[int, HouseData] = field(default_factory=dict)
    all_houses: dict[int, dict[str, Any]] = field(default_factory=dict)


def _index_by_int_id(items: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    indexed: dict[int, dict[str, Any]] = {}
    for item in items:
        item_id = parse_int(item.get("id"))
        if item_id is not None:
            indexed[item_id] = item
    return indexed


class HomeTaskerDataUpdateCoordinator(DataUpdateCoordinator[HomeTaskerData]):
    """Coordinator that polls HomeTasker houses, zones, tasks, and members."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        api: HomeTaskerApiClient,
        entry: ConfigEntry,
    ) -> None:
        self.api = api
        interval_minutes = parse_int(entry.options.get(CONF_SCAN_INTERVAL))
        if interval_minutes is None or interval_minutes < 1:
            interval_minutes = DEFAULT_SCAN_INTERVAL_MINUTES

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(minutes=interval_minutes),
        )

    async def _async_fetch_house_data(
        self, house_id: int, house: dict[str, Any]
    ) -> HouseData:
        zones_raw, tasks_raw, members_raw = await asyncio.gather(
            self.api.async_get_zones(house_id),
            self.api.async_get_tasks(house_id),
            self.api.async_get_members(house_id),
        )
        return HouseData(
            house_id=house_id,
            house=house,
            zones=_index_by_int_id(zones_raw),
            tasks=_index_by_int_id(tasks_raw),
            members=_index_by_int_id(members_raw),
        )

    async def _async_update_data(self) -> HomeTaskerData:
        try:
            all_houses_list = await self.api.async_get_houses()
            all_houses = _index_by_int_id(all_houses_list)

            raw_selected = self.config_entry.options.get(CONF_HOUSES)
            if isinstance(raw_selected, list) and raw_selected:
                selected_ids = [
                    hid
                    for raw_id in raw_selected
                    if (hid := parse_int(raw_id)) is not None and hid in all_houses
                ]
            else:
                selected_ids = list(all_houses.keys())

            house_results = await asyncio.gather(
                *(
                    self._async_fetch_house_data(house_id, all_houses[house_id])
                    for house_id in selected_ids
                )
            )
            houses = {hd.house_id: hd for hd in house_results}
            return HomeTaskerData(houses=houses, all_houses=all_houses)
        except HomeTaskerAuthError as err:
            raise ConfigEntryAuthFailed(
                f"HomeTasker authentication failed: {err}"
            ) from err
        except HomeTaskerError as err:
            raise UpdateFailed(f"Error communicating with HomeTasker: {err}") from err

    def get_default_completer_id(self, house_id: int) -> int | None:
        """Resolve the default house_user ID for completing tasks in a house."""
        if not self.data or house_id not in self.data.houses:
            return None
        house_data = self.data.houses[house_id]
        configured = parse_int(self.config_entry.options.get(CONF_DEFAULT_COMPLETER))
        return resolve_default_completer_id(
            house_data.members,
            configured,
            profile_user_id=self.config_entry.data.get(CONF_USER_ID),
            profile_name=self.config_entry.data.get(CONF_USER_NAME),
        )
