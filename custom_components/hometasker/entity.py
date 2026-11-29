"""Base entity helpers and device info for HomeTasker."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import HomeTaskerDataUpdateCoordinator, HouseData


def build_house_device_info(house_id: int, house_name: str) -> DeviceInfo:
    """Return DeviceInfo for a HomeTasker house."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"house_{house_id}")},
        name=house_name,
        manufacturer="HomeTasker",
        model="House",
    )


def build_zone_device_info(
    house_id: int, house_name: str, zone_id: int, zone_name: str
) -> DeviceInfo:
    """Return DeviceInfo for a HomeTasker zone linked to its house."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"zone_{house_id}_{zone_id}")},
        name=f"{house_name} - {zone_name}",
        via_device=(DOMAIN, f"house_{house_id}"),
        manufacturer="HomeTasker",
        model="Zone",
    )


class HomeTaskerEntity(CoordinatorEntity[HomeTaskerDataUpdateCoordinator]):
    """Shared base entity for HomeTasker entities."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: HomeTaskerDataUpdateCoordinator,
        house_id: int,
    ) -> None:
        super().__init__(coordinator)
        self._house_id = house_id

    @property
    def house_data(self) -> HouseData | None:
        """Return HouseData for this entity's house, if loaded."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.houses.get(self._house_id)

    @property
    def available(self) -> bool:
        """Return True if coordinator succeeded and house data is present."""
        return super().available and self.house_data is not None
