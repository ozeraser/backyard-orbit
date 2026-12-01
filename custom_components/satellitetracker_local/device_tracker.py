"""Device tracker: the point on the ground directly below a satellite, for showing on a map."""
from __future__ import annotations

from homeassistant.components.device_tracker import TrackerEntity
from homeassistant.components.device_tracker.const import SourceType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import COORDINATOR, DOMAIN
from .entity import device_info


async def async_setup_entry(hass, entry, async_add_entities):
    """Create the map tracker for a satellite entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id][COORDINATOR]
    async_add_entities([SatelliteTracker(coordinator)])


class SatelliteTracker(CoordinatorEntity, TrackerEntity):
    """Where the satellite is over the Earth right now."""

    _attr_icon = "mdi:satellite-variant"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator)
        self._attr_name = coordinator.display_name
        self._attr_unique_id = f"{coordinator.entry_id}_location"
        self._attr_device_info = device_info(coordinator, "Satellite")

    def _position(self) -> dict:
        return self.coordinator.data["positions"]["positions"][0]

    @property
    def latitude(self) -> float:
        return self._position()["satlatitude"]

    @property
    def longitude(self) -> float:
        return self._position()["satlongitude"]

    @property
    def source_type(self):
        return SourceType.GPS

    @property
    def extra_state_attributes(self) -> dict:
        """Height of the satellite, and where to look for it from the entry's location.

        For a geostationary satellite the direction stays the same: it is where to point a dish.
        """
        position = self._position()
        return {
            "altitude_km": position["sataltitude"],
            "azimuth": position["azimuth"],          # degrees clockwise from north
            "elevation": position["elevation"],      # degrees above the horizon (negative = below)
        }
