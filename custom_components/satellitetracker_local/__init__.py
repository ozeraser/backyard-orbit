"""Backyard Orbit: satellite passes and positions, calculated on this machine.

Based on the "Satellite Tracker (N2YO)" integration by @djtimca
(https://github.com/djtimca/hasatellitetracker, Apache-2.0). That integration asks the N2YO.com
web service for every number. This one works everything out itself from orbital elements
published by CelesTrak, so it needs no account and has no request limits.

How the pieces fit together:

    orbit.py        the maths: where a satellite is, and when it passes over a place
    planets.py      the maths for planets: where to look, how bright, and when they can be seen
    local_api.py    fetches and caches orbital elements, and answers "passes?" / "position?"
    __init__.py     (this file) one coordinator per config entry that refreshes the answers
    sensor.py, binary_sensor.py, device_tracker.py
                    the entities, which only read what the coordinator holds
"""
from __future__ import annotations

from datetime import timedelta
import logging
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_ELEVATION,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_NAME,
    CONF_RADIUS,
    CONF_SCAN_INTERVAL,
    CONF_TYPE,
    EVENT_CORE_CONFIG_UPDATE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import orbit, planets
from .plan import build_plan
from .const import (
    CONF_GAP,
    CONF_MIN_PEAK,
    CONF_PLAN_HOURS,
    CONF_PREFER,
    CONF_SATELLITES,
    CONF_MIN_ELEVATION,
    CONF_MIN_HEIGHT,
    CONF_MIN_VISIBILITY,
    CONF_PLANET,
    CONF_SATELLITE,
    CONF_STANDARD_MAGNITUDE,
    CONF_SUN_DEPTH,
    CONF_USE_HOME,
    COORDINATOR,
    DEFAULT_MIN_ELEVATION,
    DEFAULT_MIN_HEIGHT,
    DEFAULT_GAP,
    DEFAULT_MIN_PEAK,
    DEFAULT_MIN_VISIBILITY,
    DEFAULT_PLAN_HOURS,
    DEFAULT_POLLING_INTERVAL,
    DEFAULT_RADIUS,
    DEFAULT_SUN_DEPTH,
    DOMAIN,
    TYPE_LOCATION,
    TYPE_PLANET,
    TYPE_STATION,
)
from .local_api import LocalSatelliteAPI

_LOGGER = logging.getLogger(__name__)

LOCATION_PLATFORMS = ["sensor"]
SATELLITE_PLATFORMS = ["sensor", "device_tracker", "binary_sensor"]
PLANET_PLATFORMS = ["sensor", "binary_sensor"]
PASS_DAYS = 10                   # how far ahead passes are listed
VIEWINGS_SHOWN = 3               # how many upcoming viewings of a planet are listed
VIEWING_RECALC = 6 * 3600        # work a planet's viewings out again at least this often, seconds
VIEWING_LOOK_BACK = 18 * 3600    # start the search this far back, to find the true start of a
                                 # viewing that is already under way


def _platforms(entry: ConfigEntry) -> list[str]:
    return {
        TYPE_LOCATION: LOCATION_PLATFORMS,
        TYPE_PLANET: PLANET_PLATFORMS,
        TYPE_STATION: LOCATION_PLATFORMS,
    }.get(entry.data[CONF_TYPE], SATELLITE_PLATFORMS)


def home_place(hass: HomeAssistant) -> tuple[float, float, float]:
    """Home Assistant's own home location: latitude, longitude, height above sea level in metres."""
    return hass.config.latitude, hass.config.longitude, hass.config.elevation


def place_of(hass: HomeAssistant, entry: ConfigEntry) -> tuple[float, float, float]:
    """Where this entry is watched from: latitude, longitude, height above sea level in metres."""
    conf = entry.data
    if conf.get(CONF_USE_HOME):
        return home_place(hass)
    return conf[CONF_LATITUDE], conf[CONF_LONGITUDE], conf[CONF_ELEVATION]


def _same_place(one: tuple, other: tuple) -> bool:
    return (abs(one[0] - other[0]) < 1e-6 and abs(one[1] - other[1]) < 1e-6
            and abs((one[2] or 0) - (other[2] or 0)) < 0.5)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one tracked satellite, one planet, or one "what is overhead" location."""
    if entry.data[CONF_TYPE] == TYPE_STATION:
        # A capture plan has no place of its own: it reads the passes the satellite entries hold.
        options = entry.options
        coordinator = StationCoordinator(
            hass, entry, options.get(CONF_SCAN_INTERVAL, DEFAULT_POLLING_INTERVAL),
            satellites=[int(number) for number in entry.data[CONF_SATELLITES]],
            min_peak=options.get(CONF_MIN_PEAK, DEFAULT_MIN_PEAK),
            gap=options.get(CONF_GAP, DEFAULT_GAP),
            hours=options.get(CONF_PLAN_HOURS, DEFAULT_PLAN_HOURS),
            prefer=int(options.get(CONF_PREFER) or 0) or None,
        )
        await coordinator.async_config_entry_first_refresh()
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {COORDINATOR: coordinator}
        await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
        entry.async_on_unload(entry.add_update_listener(_async_options_updated))
        return True

    if CONF_USE_HOME not in entry.data:
        # An entry made before version 1.5.0, which always saved a copy of the position. If that
        # copy is the home location it was almost certainly just the pre-filled default, so from
        # now on the entry follows the home location. Anything else stays a fixed position.
        from .config_flow import _unique_id        # here, so the setup screens load only when needed

        saved = (entry.data[CONF_LATITUDE], entry.data[CONF_LONGITUDE], entry.data[CONF_ELEVATION])
        data = {**entry.data, CONF_USE_HOME: _same_place(saved, home_place(hass))}
        unique_id = _unique_id(data)
        taken = any(other.unique_id == unique_id and other.entry_id != entry.entry_id
                    for other in hass.config_entries.async_entries(DOMAIN))
        if taken:
            hass.config_entries.async_update_entry(entry, data=data)
        else:
            hass.config_entries.async_update_entry(entry, data=data, unique_id=unique_id)

    conf, options = entry.data, entry.options
    interval = options.get(CONF_SCAN_INTERVAL, DEFAULT_POLLING_INTERVAL)
    place = place_of(hass, entry)

    if conf[CONF_TYPE] == TYPE_PLANET:
        # Planets need no orbit data from the internet: their orbits are built in.
        coordinator = PlanetCoordinator(
            hass, entry, interval,
            planet=conf[CONF_PLANET],
            place=place,
            min_height=options.get(CONF_MIN_HEIGHT, DEFAULT_MIN_HEIGHT),
            sun_depth=options.get(CONF_SUN_DEPTH, DEFAULT_SUN_DEPTH),
        )
    else:
        api = LocalSatelliteAPI(
            hass,
            latitude=place[0],
            longitude=place[1],
            altitude=place[2],
            standard_magnitude=options.get(CONF_STANDARD_MAGNITUDE),
        )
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

    if conf.get(CONF_USE_HOME):
        async def _home_moved(event) -> None:
            """Home Assistant's settings changed: start again if the home location is different."""
            if not _same_place(place, home_place(hass)):
                _LOGGER.info("%s: the home location changed, recalculating", entry.title)
                await hass.config_entries.async_reload(entry.entry_id)

        entry.async_on_unload(hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, _home_moved))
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

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: LocalSatelliteAPI | None, interval: int) -> None:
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


class StationCoordinator(_BaseCoordinator):
    """Keeps one receiver's capture plan up to date.

    It works nothing out about orbits itself: it takes the pass lists the satellite entries
    already hold and decides which passes are worth recording (see plan.build_plan).

    self.data is a dict:
        "plan"       every upcoming pass of the chosen satellites, soonest first, each marked
                     record or skip
        "missing"    catalogue numbers that were chosen but are not being tracked (any more)
        "generated"  when the plan was made, unix seconds
    """

    def __init__(self, hass, entry, interval, satellites: list[int], min_peak: float, gap: float,
                 hours: float, prefer: int | None) -> None:
        self.satellites = satellites
        self.station_entry = entry      # its options also hold the receiver's picture settings
        self.min_peak, self.gap, self.hours, self.prefer = min_peak, gap, hours, prefer
        super().__init__(hass, entry, None, interval)

    async def _async_update_data(self) -> dict:
        tracked = {}
        for holder in self.hass.data.get(DOMAIN, {}).values():
            # hass.data[DOMAIN] also holds the shared orbit-data store, which is not a dict.
            other = holder.get(COORDINATOR) if isinstance(holder, dict) else None
            # The same satellite may be watched from two places; the first entry found is used.
            if isinstance(other, SatelliteCoordinator) and other.data and other.satellite not in tracked:
                tracked[other.satellite] = other
        now = time.time()
        wanted = [{"norad": number, "name": tracked[number].display_name,
                   "passes": tracked[number].data.get("radio_passes")}
                  for number in self.satellites if number in tracked]
        return {
            "plan": build_plan(wanted, now, hours=self.hours, min_peak=self.min_peak, gap=self.gap,
                               prefer=self.prefer),
            # Just after a restart the satellite entries may not be ready yet; they are on the next refresh.
            "missing": [number for number in self.satellites if number not in tracked],
            "generated": int(now),
        }


class PlanetCoordinator(_BaseCoordinator):
    """Keeps one planet's direction, brightness and upcoming viewings up to date.

    self.data is a dict:
        "position"      where the planet is now and how bright it is (see planets.position)
        "viewings"      the next stretches of time it can be seen, soonest first; one that is
                        under way comes first (see planets.viewing_details)
        "rise", "set"   the next time it rises and sets, unix seconds, or None

    The position is cheap and is worked out at every refresh. The viewings mean searching weeks
    ahead, so they are worked out in a background thread and only when they could have changed:
    when the first one has finished, when a rise or set time has passed, or every few hours.
    """

    def __init__(self, hass, entry, interval, planet: str, place: tuple[float, float, float],
                 min_height: float, sun_depth: float) -> None:
        self.planet = planet
        self.min_height = min_height
        self.sun_depth = sun_depth
        self.observer = orbit.Observer(*place)
        self._viewings: list[dict] = []
        self._rise: float | None = None
        self._set: float | None = None
        self._calculated = 0.0                         # when the slow part was last done
        super().__init__(hass, entry, None, interval)

    def _slow_part(self, now: float) -> tuple[list[dict], float | None, float | None]:
        """The viewings and the rise and set times. Runs in a background thread."""
        found = planets.find_viewings(
            self.planet, self.observer, now - VIEWING_LOOK_BACK, count=VIEWINGS_SHOWN + 2,
            min_elevation=self.min_height, sun_depth=self.sun_depth)
        upcoming = [v for v in found if v.end > now][:VIEWINGS_SHOWN]
        details = [planets.viewing_details(self.planet, self.observer, v) for v in upcoming]
        rise, sett = planets.next_rise_and_set(self.planet, self.observer, now)
        return details, rise, sett

    def _slow_part_is_due(self, now: float) -> bool:
        if now - self._calculated > VIEWING_RECALC:
            return True
        if self._viewings and self._viewings[0]["endUTC"] <= now:
            return True
        return any(moment is not None and moment <= now for moment in (self._rise, self._set))

    async def _async_update_data(self) -> dict:
        now = time.time()
        if self._slow_part_is_due(now):
            self._viewings, self._rise, self._set = await self.hass.async_add_executor_job(self._slow_part, now)
            self._calculated = now
        return {
            "position": planets.position(self.planet, self.observer, now),
            "viewings": self._viewings,
            "rise": self._rise,
            "set": self._set,
        }
