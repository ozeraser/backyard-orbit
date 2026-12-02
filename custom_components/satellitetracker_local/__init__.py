"""Satellite Tracker Local: satellite passes and positions, calculated on this machine.

Based on the "Satellite Tracker (N2YO)" integration by @djtimca
(https://github.com/djtimca/hasatellitetracker, Apache-2.0). That integration asks the N2YO.com
web service for every number. This one works everything out itself from orbital elements
published by CelesTrak, so it needs no account and has no request limits.

How the pieces fit together:

    orbit.py        the maths: where a satellite is, and when it passes over a place
    local_api.py    fetches and caches orbital elements, and answers "passes?" / "position?"
    __init__.py     (this file) one coordinator per config entry that refreshes the answers
    sensor.py, binary_sensor.py, device_tracker.py
                    the entities, which only read what the coordinator holds
"""
from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_ELEVATION,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_NAME,
    CONF_RADIUS,
    CONF_SCAN_INTERVAL,
    CONF_TYPE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_MIN_ELEVATION,
    CONF_MIN_VISIBILITY,
    CONF_SATELLITE,
    CONF_STANDARD_MAGNITUDE,
    COORDINATOR,
    DEFAULT_MIN_ELEVATION,
    DEFAULT_MIN_VISIBILITY,
    DEFAULT_POLLING_INTERVAL,
    DEFAULT_RADIUS,
    DOMAIN,
    TYPE_LOCATION,
)
from .local_api import LocalSatelliteAPI

_LOGGER = logging.getLogger(__name__)

LOCATION_PLATFORMS = ["sensor"]
SATELLITE_PLATFORMS = ["sensor", "device_tracker", "binary_sensor"]
PASS_DAYS = 10                   # how far ahead passes are listed


def _platforms(entry: ConfigEntry) -> list[str]:
    return LOCATION_PLATFORMS if entry.data[CONF_TYPE] == TYPE_LOCATION else SATELLITE_PLATFORMS


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one tracked satellite, or one "what is overhead" location."""
    conf, options = entry.data, entry.options
    api = LocalSatelliteAPI(
        hass,
        latitude=conf[CONF_LATITUDE],
        longitude=conf[CONF_LONGITUDE],
        altitude=conf[CONF_ELEVATION],
        standard_magnitude=options.get(CONF_STANDARD_MAGNITUDE),
    )
    interval = options.get(CONF_SCAN_INTERVAL, DEFAULT_POLLING_INTERVAL)

    if conf[CONF_TYPE] == TYPE_LOCATION:
        coordinator = LocationCoordinator(
            hass, entry, api, interval,
            radius=options.get(CONF_RADIUS, DEFAULT_RADIUS),
        )
    else:
        coordinator = SatelliteCoordinator(
            hass, entry, api, interval,
            satellite=conf[CONF_SATELLITE],
            min_visibility=options.get(CONF_MIN_VISIBILITY, DEFAULT_MIN_VISIBILITY),
            min_elevation=options.get(CONF_MIN_ELEVATION, DEFAULT_MIN_ELEVATION),
        )

    # First calculation. If it fails (for example CelesTrak cannot be reached and nothing is
    # cached yet) Home Assistant will retry the whole setup later by itself.
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {COORDINATOR: coordinator}
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry so changed options take effect."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, _platforms(entry))
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unloaded


class _BaseCoordinator(DataUpdateCoordinator):
    """Shared setup: a name, a refresh interval and the calculation engine."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: LocalSatelliteAPI, interval: int) -> None:
        self.api = api
        self.entry_id = entry.entry_id
        self.display_name = entry.data[CONF_NAME]
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=self.display_name,
            update_interval=timedelta(seconds=interval),
        )


class SatelliteCoordinator(_BaseCoordinator):
    """Keeps one satellite's current position and upcoming passes up to date.

    self.data is a dict:
        "positions"      where the satellite is now (N2YO's "positions" layout)
        "visual_passes"  upcoming passes that can be seen by eye, soonest first
        "radio_passes"   every upcoming pass above the horizon, soonest first
    """

    def __init__(self, hass, entry, api, interval, satellite: int, min_visibility: int, min_elevation: int) -> None:
        self.satellite = satellite
        self.min_visibility = min_visibility
        self.min_elevation = min_elevation
        super().__init__(hass, entry, api, interval)

    async def _async_update_data(self) -> dict:
        try:
            return {
                "positions": await self.api.get_positions(id=self.satellite, seconds=1),
                "visual_passes": await self.api.get_visualpasses(
                    id=self.satellite, days=PASS_DAYS, min_visibility=self.min_visibility),
                "radio_passes": await self.api.get_radiopasses(
                    id=self.satellite, days=PASS_DAYS, min_elevation=self.min_elevation),
            }
        except (ConnectionError, ValueError) as error:
            # ConnectionError: no orbit data could be fetched and none is cached.
            # ValueError: the orbit model broke down, e.g. the satellite has come down.
            raise UpdateFailed(str(error)) from error


class LocationCoordinator(_BaseCoordinator):
    """Keeps a list of the tracked satellites that are currently above one place.

    Only satellites that have been added to this integration are known; there is no catalogue
    of everything in orbit. self.data is a list of dicts, one per satellite overhead.
    """

    def __init__(self, hass, entry, api, interval, radius: int) -> None:
        self.radius = radius
        super().__init__(hass, entry, api, interval)

    async def _async_update_data(self) -> list[dict]:
        try:
            return await self.api.get_above(search_radius=self.radius)
        except (ConnectionError, ValueError) as error:
            raise UpdateFailed(str(error)) from error
