"""Binary sensors: "a good pass starts within 10 minutes".

Two per satellite, one for visual passes and one for radio passes. Each turns on ten minutes
before the next pass that peaks above the entry's "minimum alert" height, and off when it starts.
"""
from __future__ import annotations

from datetime import timedelta
import time

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_MIN_ALERT, COORDINATOR, DEFAULT_MIN_ALERT, DOMAIN, WARNING_MINUTES
from .entity import device_info

CLOCK_CHECK = timedelta(seconds=30)


async def async_setup_entry(hass, entry, async_add_entities):
    """Create the two warning sensors for a satellite entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id][COORDINATOR]
    min_alert = entry.options.get(CONF_MIN_ALERT, DEFAULT_MIN_ALERT)
    async_add_entities([
        PassWarningSensor(coordinator, "Visual", min_alert),
        PassWarningSensor(coordinator, "Radio", min_alert),
    ])


class PassWarningSensor(CoordinatorEntity, BinarySensorEntity):
    """On while a worthwhile pass is less than ten minutes away."""

    _attr_icon = "mdi:satellite-variant"

    def __init__(self, coordinator, kind: str, min_alert: int) -> None:
        super().__init__(coordinator)
        self._kind = kind
        self._min_alert = min_alert
        self._attr_name = f"{coordinator.display_name} {WARNING_MINUTES} Minute {kind} Pass Warning"
        self._attr_unique_id = f"{coordinator.entry_id}_{kind.lower()}_pass_warning"
        self._attr_device_info = device_info(coordinator, "Satellite")

    async def async_added_to_hass(self) -> None:
        """Re-check the clock every 30 seconds.

        The answer depends on the current time, not only on fresh pass data, so it must not
        wait for the coordinator's next refresh.
        """
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._async_tick, CLOCK_CHECK))

    @callback
    def _async_tick(self, _now) -> None:
        self.async_write_ha_state()

    def _next_pass(self) -> dict | None:
        """The first pass that has not started yet (the list may begin with one in progress)."""
        key = "visual_passes" if self._kind == "Visual" else "radio_passes"
        now = time.time()
        return next((p for p in (self.coordinator.data or {}).get(key, []) if p["startUTC"] > now), None)

    @property
    def is_on(self) -> bool:
        next_pass = self._next_pass()
        if next_pass is None:
            return False
        starts_soon = next_pass["startUTC"] < time.time() + WARNING_MINUTES * 60
        return starts_soon and next_pass["maxEl"] > self._min_alert

    @property
    def extra_state_attributes(self) -> dict:
        """Which pass the sensor is watching for."""
        next_pass = self._next_pass()
        if next_pass is None:
            return {}
        return {
            "next_pass_start_unix": next_pass["startUTC"],
            "next_pass_max_elevation": next_pass["maxEl"],
            "minimum_alert_elevation": self._min_alert,
        }
