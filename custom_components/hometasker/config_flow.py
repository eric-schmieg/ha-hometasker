"""Config flow, reauth flow, and options flow for HomeTasker."""

from __future__ import annotations

import logging
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    HomeTaskerApiClient,
    HomeTaskerAuthError,
    HomeTaskerConnectionError,
    HomeTaskerError,
    async_google_oauth_url,
)
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_DEFAULT_COMPLETER,
    CONF_ENABLE_HOUSE_TODOS,
    CONF_ENABLE_MEMBER_TODOS,
    CONF_ENABLE_ZONE_TODOS,
    CONF_FIREBASE_REFRESH_TOKEN,
    CONF_HOUSES,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    CONF_USER_EMAIL,
    CONF_USER_ID,
    CONF_USER_NAME,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)
from .helpers import parse_int

_LOGGER = logging.getLogger(__name__)

CONF_REDIRECT_URL = "redirect_url"


class HomeTaskerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for HomeTasker."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize config flow state."""
        self._auth_data: dict[str, Any] = {}
        self._houses: list[dict[str, Any]] = []
        self._title: str = "HomeTasker"
        self._google_auth_url: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return HomeTaskerOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show authentication method choices."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["google", "refresh_token"],
        )

    async def async_step_google(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Authenticate using Google Sign-In redirect URL."""
        errors: dict[str, str] = {}
        session = async_get_clientsession(self.hass)

        if self._google_auth_url is None:
            try:
                self._google_auth_url = await async_google_oauth_url(
                    session, secrets.token_urlsafe(16)
                )
            except HomeTaskerError:
                errors["base"] = "cannot_connect"

        if user_input is not None:
            redirect_url = str(user_input.get(CONF_REDIRECT_URL, "")).strip()
            if not redirect_url:
                errors[CONF_REDIRECT_URL] = "invalid_auth"
            else:
                api = HomeTaskerApiClient(session)
                try:
                    await api.async_login_with_google_id_token(redirect_url)
                    return await self._async_post_auth(api)
                except HomeTaskerAuthError:
                    errors["base"] = "invalid_auth"
                except (HomeTaskerConnectionError, HomeTaskerError):
                    errors["base"] = "cannot_connect"
                except AbortFlow:
                    raise
                except Exception:
                    _LOGGER.exception("Unexpected error during HomeTasker Google login")
                    errors["base"] = "unknown"

        return self.async_show_form(
            step_id="google",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_REDIRECT_URL): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.TEXT)
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "auth_url": self._google_auth_url or "https://accounts.google.com"
            },
        )

    async def async_step_refresh_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Authenticate using an existing HomeTasker refresh token."""
        errors: dict[str, str] = {}
        session = async_get_clientsession(self.hass)

        if user_input is not None:
            refresh_token = str(user_input.get(CONF_REFRESH_TOKEN, "")).strip()
            api = HomeTaskerApiClient(session)
            try:
                await api.async_login_with_refresh_token(refresh_token)
                return await self._async_post_auth(api)
            except HomeTaskerAuthError:
                errors["base"] = "invalid_auth"
            except (HomeTaskerConnectionError, HomeTaskerError):
                errors["base"] = "cannot_connect"
            except AbortFlow:
                raise
            except Exception:
                _LOGGER.exception("Unexpected error during HomeTasker token login")
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="refresh_token",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_REFRESH_TOKEN): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
        )

    async def _async_post_auth(self, api: HomeTaskerApiClient) -> ConfigFlowResult:
        """Fetch user profile and houses after authentication."""
        profile = await api.async_get_profile()
        houses = await api.async_get_houses()

        raw_uid = (
            profile.get("id")
            or profile.get("uid")
            or profile.get("email")
            or "hometasker"
        )
        user_name = profile.get("name")
        user_email = profile.get("email")

        auth_data: dict[str, Any] = {
            CONF_ACCESS_TOKEN: api.token,
            CONF_REFRESH_TOKEN: api.refresh_token,
            CONF_FIREBASE_REFRESH_TOKEN: api.firebase_refresh_token,
            CONF_USER_ID: raw_uid,
            CONF_USER_NAME: user_name,
            CONF_USER_EMAIL: user_email,
        }

        if self.source == SOURCE_REAUTH:
            reauth_entry = self._get_reauth_entry()
            return self.async_update_reload_and_abort(
                reauth_entry,
                data_updates=auth_data,
            )

        await self.async_set_unique_id(str(raw_uid))
        self._abort_if_unique_id_configured()

        if not houses:
            return self.async_abort(reason="no_houses")

        self._auth_data = auth_data
        self._houses = houses
        self._title = str(user_name or user_email or "HomeTasker")
        return await self.async_step_configure()

    async def async_step_configure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select houses, polling interval, and todo list scopes."""
        house_options: list[SelectOptionDict] = []
        all_house_ids: list[str] = []
        for house in self._houses:
            hid = parse_int(house.get("id"))
            if hid is None:
                continue
            sid = str(hid)
            all_house_ids.append(sid)
            house_options.append(
                SelectOptionDict(
                    value=sid,
                    label=str(house.get("name") or f"House {hid}"),
                )
            )

        if user_input is not None:
            selected_houses = user_input.get(CONF_HOUSES) or all_house_ids
            options = {
                CONF_HOUSES: [str(h) for h in selected_houses],
                CONF_SCAN_INTERVAL: int(
                    user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES)
                ),
                CONF_DEFAULT_COMPLETER: "",
                CONF_ENABLE_ZONE_TODOS: bool(
                    user_input.get(CONF_ENABLE_ZONE_TODOS, False)
                ),
                CONF_ENABLE_HOUSE_TODOS: bool(
                    user_input.get(CONF_ENABLE_HOUSE_TODOS, False)
                ),
                CONF_ENABLE_MEMBER_TODOS: bool(
                    user_input.get(CONF_ENABLE_MEMBER_TODOS, True)
                ),
            }
            return self.async_create_entry(
                title=self._title,
                data=self._auth_data,
                options=options,
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_HOUSES, default=all_house_ids): SelectSelector(
                    SelectSelectorConfig(
                        options=house_options,
                        multiple=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL_MINUTES
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL_MINUTES,
                        max=MAX_SCAN_INTERVAL_MINUTES,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(CONF_ENABLE_ZONE_TODOS, default=False): BooleanSelector(),
                vol.Required(CONF_ENABLE_HOUSE_TODOS, default=False): BooleanSelector(),
                vol.Required(CONF_ENABLE_MEMBER_TODOS, default=True): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="configure", data_schema=schema)

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauthentication trigger."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Present authentication method choices for reauth."""
        return self.async_show_menu(
            step_id="reauth_confirm",
            menu_options=["google", "refresh_token"],
        )


class HomeTaskerOptionsFlow(OptionsFlow):
    """Handle HomeTasker integration options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage HomeTasker options."""
        runtime_data = getattr(self.config_entry, "runtime_data", None)
        coordinator = getattr(runtime_data, "coordinator", None)
        data = getattr(coordinator, "data", None)

        all_houses: dict[int, dict[str, Any]] = (
            data.all_houses if data is not None else {}
        )
        active_houses = data.houses if data is not None else {}

        house_options: list[SelectOptionDict] = [
            SelectOptionDict(
                value=str(hid),
                label=str(house.get("name") or f"House {hid}"),
            )
            for hid, house in all_houses.items()
        ]
        if not house_options:
            for raw_id in self.config_entry.options.get(CONF_HOUSES, []):
                house_options.append(
                    SelectOptionDict(value=str(raw_id), label=f"House {raw_id}")
                )

        completer_options: list[SelectOptionDict] = [
            SelectOptionDict(value="", label="Auto-detect from signed-in account")
        ]
        seen_members: set[str] = set()
        for house_data in active_houses.values():
            house_name = str(
                house_data.house.get("name") or f"House {house_data.house_id}"
            )
            for member_id, member in house_data.members.items():
                smid = str(member_id)
                if smid in seen_members:
                    continue
                seen_members.add(smid)
                member_name = str(member.get("name") or f"Member {member_id}")
                label = (
                    f"{member_name} ({house_name})"
                    if len(active_houses) > 1
                    else member_name
                )
                completer_options.append(SelectOptionDict(value=smid, label=label))

        if user_input is not None:
            selected = user_input.get(CONF_HOUSES)
            if not selected and house_options:
                selected = [opt["value"] for opt in house_options]
            return self.async_create_entry(
                title="",
                data={
                    CONF_HOUSES: [str(h) for h in (selected or [])],
                    CONF_SCAN_INTERVAL: int(
                        user_input.get(
                            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES
                        )
                    ),
                    CONF_DEFAULT_COMPLETER: str(
                        user_input.get(CONF_DEFAULT_COMPLETER, "")
                    ),
                    CONF_ENABLE_ZONE_TODOS: bool(
                        user_input.get(CONF_ENABLE_ZONE_TODOS, False)
                    ),
                    CONF_ENABLE_HOUSE_TODOS: bool(
                        user_input.get(CONF_ENABLE_HOUSE_TODOS, False)
                    ),
                    CONF_ENABLE_MEMBER_TODOS: bool(
                        user_input.get(CONF_ENABLE_MEMBER_TODOS, True)
                    ),
                },
            )

        current_houses = [
            str(h)
            for h in self.config_entry.options.get(
                CONF_HOUSES, [opt["value"] for opt in house_options]
            )
        ]
        current_interval = parse_int(
            self.config_entry.options.get(CONF_SCAN_INTERVAL)
        )
        if current_interval is None:
            current_interval = DEFAULT_SCAN_INTERVAL_MINUTES
        current_completer = str(
            self.config_entry.options.get(CONF_DEFAULT_COMPLETER, "")
        )
        if current_completer and current_completer not in {
            opt["value"] for opt in completer_options
        }:
            completer_options.append(
                SelectOptionDict(
                    value=current_completer, label=f"Member {current_completer}"
                )
            )

        schema_dict: dict[Any, Any] = {}
        if house_options:
            schema_dict[vol.Required(CONF_HOUSES, default=current_houses)] = (
                SelectSelector(
                    SelectSelectorConfig(
                        options=house_options,
                        multiple=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                )
            )
        schema_dict.update(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL, default=current_interval
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL_MINUTES,
                        max=MAX_SCAN_INTERVAL_MINUTES,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CONF_DEFAULT_COMPLETER, default=current_completer
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=completer_options,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_ENABLE_ZONE_TODOS,
                    default=bool(
                        self.config_entry.options.get(CONF_ENABLE_ZONE_TODOS, False)
                    ),
                ): BooleanSelector(),
                vol.Required(
                    CONF_ENABLE_HOUSE_TODOS,
                    default=bool(
                        self.config_entry.options.get(CONF_ENABLE_HOUSE_TODOS, False)
                    ),
                ): BooleanSelector(),
                vol.Required(
                    CONF_ENABLE_MEMBER_TODOS,
                    default=bool(
                        self.config_entry.options.get(CONF_ENABLE_MEMBER_TODOS, True)
                    ),
                ): BooleanSelector(),
            }
        )

        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema_dict))
