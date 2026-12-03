"""Binary sensors.

For a satellite: "a good pass starts within 10 minutes". Two per satellite, one for visual
passes and one for radio passes. Each turns on ten minutes before the next pass that peaks above
the entry's "minimum alert" height, and off when it starts.

For a planet: "visible now", on while the planet is up and the sky is dark.
"""
from __future__ import annotations

from datetime import timedelta
import time

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from homeassistant.const import CONF_TYPE

from .const import CONF_MIN_ALERT, COORDINATOR, DEFAULT_MIN_ALERT, DOMAIN, TYPE_PLANET, WARNING_MINUTES
from .entity import device_info

CLOCK_CHECK = timedelta(seconds=30)


async def async_setup_entry(hass, entry, async_add_entities):
    """Create the two warning sensors for a satellite entry, or "visible now" for a planet."""
    coordinator = hass.data[DOMAIN][entry.entry_id][COORDINATOR]
    if entry.data[CONF_TYPE] == TYPE_PLANET:
        async_add_entities([PlanetVisibleSensor(coordinator)])
        return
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


class PlanetVisibleSensor(CoordinatorEntity, BinarySensorEntity):
    """On while a planet can be seen: high enough, with the sky dark enough.

    "Can be seen" means the same as for the Viewing sensors, and cannot know about cloud.
    """

    _attr_icon = "mdi:telescope"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator)
        self._attr_name = f"{coordinator.display_name} Visible"
        self._attr_unique_id = f"{coordinator.entry_id}_visible"
        self._attr_device_info = device_info(coordinator, "Planet")

    async def async_added_to_hass(self) -> None:
        """Re-check the clock every 30 seconds, so the sensor changes on time."""
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._async_tick, CLOCK_CHECK))

    @callback
    def _async_tick(self, _now) -> None:
        self.async_write_ha_state()

    def _viewings(self) -> list[dict]:
        return (self.coordinator.data or {}).get("viewings", [])

    def _current(self) -> dict | None:
        """The viewing that is under way, if any."""
        now = time.time()
        return next((v for v in self._viewings() if v["startUTC"] <= now < v["endUTC"]), None)

    @property
    def is_on(self) -> bool:
        return self._current() is not None

    @property
    def extra_state_attributes(self) -> dict:
        """While on: until when. While off: when the next viewing starts."""
        current = self._current()
        if current is not None:
            return {"until_unix": current["endUTC"]}
        now = time.time()
        coming = next((v for v in self._viewings() if v["startUTC"] > now), None)
        return {} if coming is None else {"next_viewing_start_unix": coming["startUTC"]}
