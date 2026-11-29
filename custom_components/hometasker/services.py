"""Service (action) handlers for HomeTasker."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .api import HomeTaskerError
from .const import (
    ATTR_COMPLETER_ID,
    ATTR_COMPLETION_TYPE,
    ATTR_HOUSE_ID,
    ATTR_LOG_ID,
    ATTR_NEXT_DEADLINE,
    ATTR_TASK_ID,
    ATTR_TASK_IDS,
    DOMAIN,
    SERVICE_COMPLETE_TASK,
    SERVICE_REFRESH,
    SERVICE_SKIP_TASK,
    SERVICE_UNCOMPLETE_TASK,
)

if TYPE_CHECKING:
    from .coordinator import HomeTaskerDataUpdateCoordinator

COMPLETE_TASK_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_HOUSE_ID): cv.positive_int,
        vol.Optional(ATTR_TASK_ID): cv.positive_int,
        vol.Optional(ATTR_TASK_IDS): vol.All(cv.ensure_list, [cv.positive_int]),
        vol.Optional(ATTR_COMPLETER_ID): cv.positive_int,
        vol.Optional(ATTR_NEXT_DEADLINE): cv.string,
        vol.Optional(ATTR_COMPLETION_TYPE): cv.string,
    }
)

SKIP_TASK_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_HOUSE_ID): cv.positive_int,
        vol.Required(ATTR_TASK_ID): cv.positive_int,
    }
)

UNCOMPLETE_TASK_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_HOUSE_ID): cv.positive_int,
        vol.Required(ATTR_TASK_ID): cv.positive_int,
        vol.Required(ATTR_LOG_ID): vol.Any(cv.positive_int, cv.string),
    }
)

REFRESH_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_HOUSE_ID): cv.positive_int,
    }
)


def _loaded_coordinators(hass: HomeAssistant) -> list[HomeTaskerDataUpdateCoordinator]:
    coordinators: list[HomeTaskerDataUpdateCoordinator] = []
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        runtime_data = getattr(entry, "runtime_data", None)
        coordinator = getattr(runtime_data, "coordinator", None)
        if coordinator is not None:
            coordinators.append(coordinator)
    return coordinators


def _resolve_house_coordinator(
    hass: HomeAssistant,
    house_id: int | None,
    *,
    task_ids: list[int] | None = None,
) -> tuple[HomeTaskerDataUpdateCoordinator, int]:
    coordinators = _loaded_coordinators(hass)
    if not coordinators:
        raise HomeAssistantError("No HomeTasker integration entries are loaded.")

    if house_id is not None:
        for coordinator in coordinators:
            if coordinator.data and house_id in coordinator.data.houses:
                return coordinator, house_id
        raise HomeAssistantError(f"HomeTasker house {house_id} is not configured or loaded.")

    candidates: list[tuple[HomeTaskerDataUpdateCoordinator, int]] = []
    for coordinator in coordinators:
        if not coordinator.data:
            continue
        for hid in coordinator.data.houses:
            candidates.append((coordinator, hid))

    if len(candidates) == 1:
        return candidates[0]

    if task_ids:
        task_matches = [
            (coord, hid)
            for coord, hid in candidates
            if coord.data and all(tid in coord.data.houses[hid].tasks for tid in task_ids)
        ]
        if len(task_matches) == 1:
            return task_matches[0]

    raise HomeAssistantError(
        "Multiple HomeTasker houses are configured; please specify house_id."
    )


async def async_register_services(hass: HomeAssistant) -> None:
    """Register HomeTasker services if not already registered."""
    if hass.services.has_service(DOMAIN, SERVICE_COMPLETE_TASK):
        return

    async def _handle_complete_task(call: ServiceCall) -> None:
        raw_ids: list[int] = list(call.data.get(ATTR_TASK_IDS) or [])
        single_id = call.data.get(ATTR_TASK_ID)
        if single_id is not None and single_id not in raw_ids:
            raw_ids.append(single_id)
        if not raw_ids:
            raise HomeAssistantError("Provide task_ids or task_id.")

        coordinator, house_id = _resolve_house_coordinator(
            hass, call.data.get(ATTR_HOUSE_ID), task_ids=raw_ids
        )
        completer_id = call.data.get(ATTR_COMPLETER_ID)
        if completer_id is None:
            completer_id = coordinator.get_default_completer_id(house_id)
        if completer_id is None:
            raise HomeAssistantError(
                f"No completer_id provided and no members found for house {house_id}."
            )

        try:
            await coordinator.api.async_complete_tasks(
                house_id,
                raw_ids,
                completer_id,
                zone_name=hass.config.time_zone or "UTC",
                completion_type=call.data.get(ATTR_COMPLETION_TYPE),
                next_deadline=call.data.get(ATTR_NEXT_DEADLINE),
            )
        except HomeTaskerError as err:
            raise HomeAssistantError(f"Failed to complete task(s): {err}") from err
        await coordinator.async_request_refresh()

    async def _handle_skip_task(call: ServiceCall) -> None:
        task_id: int = call.data[ATTR_TASK_ID]
        coordinator, house_id = _resolve_house_coordinator(
            hass, call.data.get(ATTR_HOUSE_ID), task_ids=[task_id]
        )
        try:
            await coordinator.api.async_skip_task(house_id, task_id)
        except HomeTaskerError as err:
            raise HomeAssistantError(f"Failed to skip task: {err}") from err
        await coordinator.async_request_refresh()

    async def _handle_uncomplete_task(call: ServiceCall) -> None:
        task_id: int = call.data[ATTR_TASK_ID]
        log_id = call.data[ATTR_LOG_ID]
        coordinator, house_id = _resolve_house_coordinator(
            hass, call.data.get(ATTR_HOUSE_ID), task_ids=[task_id]
        )
        try:
            await coordinator.api.async_uncomplete_task(house_id, task_id, log_id)
        except HomeTaskerError as err:
            raise HomeAssistantError(f"Failed to uncomplete task: {err}") from err
        await coordinator.async_request_refresh()

    async def _handle_refresh(call: ServiceCall) -> None:
        house_id = call.data.get(ATTR_HOUSE_ID)
        if house_id is not None:
            coordinator, _ = _resolve_house_coordinator(hass, house_id)
            await coordinator.async_request_refresh()
            return
        coordinators = _loaded_coordinators(hass)
        if not coordinators:
            raise HomeAssistantError("No HomeTasker integration entries are loaded.")
        await asyncio.gather(*(coord.async_request_refresh() for coord in coordinators))

    hass.services.async_register(
        DOMAIN, SERVICE_COMPLETE_TASK, _handle_complete_task, schema=COMPLETE_TASK_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SKIP_TASK, _handle_skip_task, schema=SKIP_TASK_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UNCOMPLETE_TASK,
        _handle_uncomplete_task,
        schema=UNCOMPLETE_TASK_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REFRESH, _handle_refresh, schema=REFRESH_SCHEMA
    )


def async_unregister_services(hass: HomeAssistant) -> None:
    """Unregister all HomeTasker services."""
    for service_name in (
        SERVICE_COMPLETE_TASK,
        SERVICE_SKIP_TASK,
        SERVICE_UNCOMPLETE_TASK,
        SERVICE_REFRESH,
    ):
        if hass.services.has_service(DOMAIN, service_name):
            hass.services.async_remove(DOMAIN, service_name)
