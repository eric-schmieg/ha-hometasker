"""The HomeTasker integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HomeTaskerApiClient
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_FIREBASE_REFRESH_TOKEN,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import HomeTaskerDataUpdateCoordinator
from .services import async_register_services, async_unregister_services


@dataclass(slots=True)
class HomeTaskerRuntimeData:
    """Runtime objects stored on the HomeTasker config entry."""

    api: HomeTaskerApiClient
    coordinator: HomeTaskerDataUpdateCoordinator
    options: dict[str, Any]


HomeTaskerConfigEntry = ConfigEntry[HomeTaskerRuntimeData]


async def async_setup_entry(
    hass: HomeAssistant, entry: HomeTaskerConfigEntry
) -> bool:
    """Set up HomeTasker from a config entry."""

    async def _on_tokens_updated(tokens: dict[str, str | None]) -> None:
        updated = dict(entry.data)
        changed = False
        for key, new_val in (
            (CONF_ACCESS_TOKEN, tokens.get("token")),
            (CONF_REFRESH_TOKEN, tokens.get("refresh_token")),
            (CONF_FIREBASE_REFRESH_TOKEN, tokens.get("firebase_refresh_token")),
        ):
            if new_val and updated.get(key) != new_val:
                updated[key] = new_val
                changed = True
        if changed:
            hass.config_entries.async_update_entry(entry, data=updated)

    session = async_get_clientsession(hass)
    api = HomeTaskerApiClient(
        session,
        token=entry.data.get(CONF_ACCESS_TOKEN),
        refresh_token=entry.data.get(CONF_REFRESH_TOKEN),
        firebase_refresh_token=entry.data.get(CONF_FIREBASE_REFRESH_TOKEN),
        on_tokens_updated=_on_tokens_updated,
    )
    coordinator = HomeTaskerDataUpdateCoordinator(hass, api, entry)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = HomeTaskerRuntimeData(
        api=api,
        coordinator=coordinator,
        options=dict(entry.options),
    )
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_register_services(hass)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: HomeTaskerConfigEntry
) -> bool:
    """Unload a HomeTasker config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        other_loaded = [
            loaded
            for loaded in hass.config_entries.async_loaded_entries(DOMAIN)
            if loaded.entry_id != entry.entry_id
        ]
        if not other_loaded:
            async_unregister_services(hass)
    return unload_ok


async def async_reload_entry(
    hass: HomeAssistant, entry: HomeTaskerConfigEntry
) -> None:
    """Reload config entry only when options change."""
    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is not None and dict(entry.options) == runtime_data.options:
        return
    await hass.config_entries.async_reload(entry.entry_id)
