"""Setup screens for Backyard Orbit.

Adding an entry:
    1. choose what to add: a satellite, a planet, or a "what is overhead" sensor for a place
    2. satellite: type part of its name, or its catalogue number
       planet: choose it from the list
       Both have a tick box, "Use Home Assistant's home location", ticked to begin with.
    3. only if that box was unticked: the position to watch from instead
    4. if a satellite name matches several satellites, pick one from the list

Options (the cog on an entry): refresh interval, thresholds, and where it is watched from.

An entry that uses the home location has CONF_USE_HOME set and follows the home location when it
changes (see __init__.py). The position at the time is still saved in the entry, as a record only.
"""
from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import (
    CONF_ELEVATION,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_NAME,
    CONF_RADIUS,
    CONF_SCAN_INTERVAL,
    CONF_TYPE,
)
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from .const import (
    COMPOSITES,
    CONF_COMPOSITES,
    CONF_GAP,
    CONF_MIN_ALERT,
    CONF_MIN_ELEVATION,
    CONF_MIN_HEIGHT,
    CONF_MIN_PEAK,
    CONF_MIN_VISIBILITY,
    CONF_PLAN_HOURS,
    CONF_PLANET,
    CONF_PREFER,
    CONF_PROJECTION_SCALE,
    CONF_RENDER,
    CONF_SATELLITE,
    CONF_SATELLITES,
    CONF_SPREAD_IMAGE,
    CONF_STANDARD_MAGNITUDE,
    CONF_SUN_DEPTH,
    CONF_USE_HOME,
    DEFAULT_GAP,
    DEFAULT_MIN_ALERT,
    DEFAULT_MIN_ELEVATION,
    DEFAULT_MIN_HEIGHT,
    DEFAULT_MIN_PEAK,
    DEFAULT_MIN_VISIBILITY,
    DEFAULT_PLAN_HOURS,
    DEFAULT_POLLING_INTERVAL,
    DEFAULT_PROJECTION_SCALE,
    DEFAULT_RADIUS,
    DEFAULT_RENDER,
    DEFAULT_SUN_DEPTH,
    DOMAIN,
    RENDER_COARSE,
    RENDER_EXACT,
    TYPE_LOCATION,
    TYPE_PLANET,
    TYPE_SATELLITE,
    TYPE_STATION,
)
from .local_api import SatelliteNotFound, TooManyMatches, async_get_tle_store
from .planets import PLANET_NAMES

_LOGGER = logging.getLogger(__name__)

CONF_QUERY = "query"             # what the user typed: part of a name, or a catalogue number
PLACE_KEYS = (CONF_LATITUDE, CONF_LONGITUDE, CONF_ELEVATION)


def _home(hass) -> dict:
    """Home Assistant's home location, as the three position fields."""
    return {CONF_LATITUDE: hass.config.latitude, CONF_LONGITUDE: hass.config.longitude,
            CONF_ELEVATION: hass.config.elevation}


def _place_schema(place: dict) -> dict:
    """The three position fields, pre-filled."""
    return {
        vol.Required(CONF_LATITUDE, default=place[CONF_LATITUDE]): vol.All(
            vol.Coerce(float), vol.Range(min=-90, max=90)),
        vol.Required(CONF_LONGITUDE, default=place[CONF_LONGITUDE]): vol.All(
            vol.Coerce(float), vol.Range(min=-180, max=180)),
        vol.Required(CONF_ELEVATION, default=place[CONF_ELEVATION]): vol.Coerce(float),
    }


def _place_id(place: dict, use_home: bool) -> str:
    """The part of an entry's unique id that says where it is watched from."""
    if use_home:
        return "home"
    return f"{place[CONF_LATITUDE]}_{place[CONF_LONGITUDE]}_{place[CONF_ELEVATION]}"


def _unique_id(data: dict) -> str:
    """One satellite, planet or overhead sensor may be set up once for each place."""
    if data[CONF_TYPE] == TYPE_STATION:
        return "station_" + data[CONF_NAME].strip().lower()
    where = _place_id(data, bool(data.get(CONF_USE_HOME)))
    if data[CONF_TYPE] == TYPE_PLANET:
        return f"planet_{data[CONF_PLANET]}_{where}"
    if data[CONF_TYPE] == TYPE_LOCATION:
        return f"location_{where}"
    return f"{data[CONF_SATELLITE]}_{where}"


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Add a satellite or a location."""

    VERSION = 1

    def __init__(self) -> None:
        self._place: dict = {}                       # latitude, longitude, elevation being set up
        self._use_home = True                        # watch from Home Assistant's home location
        self._place_typed = False                    # the user has filled in the position screen
        self._resume = None                          # (step, its form) to go back to after that screen
        self._name = ""                              # name typed by the user, if any
        self._matches: list[tuple[int, str]] = []    # search results waiting for a choice

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Get the options flow for this handler."""
        return OptionsFlowHandler(config_entry)

    def _place_known(self, user_input: dict) -> bool:
        """Note where to watch from. False means the position screen has to be shown first."""
        self._use_home = bool(user_input.get(CONF_USE_HOME, True))
        if self._use_home:
            self._place = _home(self.hass)
            return True
        return self._place_typed

    async def async_step_place(self, user_input=None):
        """Only when "use the home location" was unticked: the position to watch from instead."""
        if user_input is not None:
            self._place = {key: user_input[key] for key in PLACE_KEYS}
            self._place_typed = True
            step, form = self._resume
            return await step(form)
        return self.async_show_form(
            step_id="place", data_schema=vol.Schema(_place_schema(self._place or _home(self.hass))))

    # ------------------------------------------------------------------ step 1: what to add
    async def async_step_user(self, user_input=None):
        """First screen: a satellite, a planet, or an overhead sensor."""
        if user_input is not None:
            if user_input[CONF_TYPE] == TYPE_LOCATION:
                return await self.async_step_location()
            if user_input[CONF_TYPE] == TYPE_PLANET:
                return await self.async_step_planet()
            if user_input[CONF_TYPE] == TYPE_STATION:
                return await self.async_step_station()
            return await self.async_step_satellite()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_TYPE, default=TYPE_SATELLITE): vol.In({
                    TYPE_SATELLITE: "A satellite",
                    TYPE_PLANET: "A planet",
                    TYPE_LOCATION: "Tracked satellites overhead",
                    TYPE_STATION: "A capture plan for a receiver",
                }),
            }),
        )

    # ------------------------------------------------------------------ a receiver's capture plan
    def _tracked_satellites(self) -> dict:
        """Catalogue number (as text) -> name, for every satellite that has been added."""
        return {str(entry.data[CONF_SATELLITE]): entry.data[CONF_NAME]
                for entry in self._async_current_entries() if entry.data.get(CONF_TYPE) == TYPE_SATELLITE}

    async def async_step_station(self, user_input=None):
        """A receiver, and which of the tracked satellites it records."""
        tracked = self._tracked_satellites()
        if not tracked:
            return self.async_abort(reason="no_satellites")
        errors = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            chosen = [int(number) for number in user_input.get(CONF_SATELLITES) or []]
            if not name or not chosen:
                errors["base"] = "nothing_chosen"
            else:
                data = {CONF_TYPE: TYPE_STATION, CONF_NAME: name, CONF_SATELLITES: chosen}
                await self.async_set_unique_id(_unique_id(data))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=name, data=data)
        return self.async_show_form(
            step_id="station",
            data_schema=vol.Schema({
                vol.Required(CONF_NAME, default="Receiver"): str,
                vol.Required(CONF_SATELLITES, default=list(tracked)): cv.multi_select(tracked),
            }),
            errors=errors,
        )

    # ------------------------------------------------------------------ step 2: which planet
    async def async_step_planet(self, user_input=None):
        """Choose the planet, and say where it is being watched from."""
        if user_input is not None:
            if not self._place_known(user_input):
                self._resume = (self.async_step_planet, user_input)
                return await self.async_step_place()
            planet = user_input[CONF_PLANET]
            place = self._place
            name = (user_input.get(CONF_NAME) or "").strip()

            # Watching a planet that is already set up for another place: unless the user gave
            # their own name, add the coordinates so the two sets of entities can be told apart.
            already_watched = any(
                entry.data.get(CONF_PLANET) == planet for entry in self._async_current_entries())
            if not name:
                name = PLANET_NAMES[planet]
                if already_watched:
                    name = f"{name} ({place[CONF_LATITUDE]:.2f}, {place[CONF_LONGITUDE]:.2f})"

            # The same planet may be added again for a different place, but not twice for one.
            data = {CONF_TYPE: TYPE_PLANET, CONF_NAME: name, CONF_PLANET: planet,
                    CONF_USE_HOME: self._use_home, **place}
            await self.async_set_unique_id(_unique_id(data))
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=name, data=data)

        return self.async_show_form(
            step_id="planet",
            data_schema=vol.Schema({
                vol.Required(CONF_PLANET): vol.In(PLANET_NAMES),
                vol.Optional(CONF_NAME, default=""): str,
                vol.Required(CONF_USE_HOME, default=True): bool,
            }),
        )

    # ------------------------------------------------------------------ step 2: which satellite
    async def async_step_satellite(self, user_input=None):
        """Find the satellite by name or number, and say where it is being watched from."""
        errors = {}

        if user_input is not None:
            query = user_input[CONF_QUERY].strip()
            self._name = (user_input.get(CONF_NAME) or "").strip()
            if not self._place_known(user_input):
                self._resume = (self.async_step_satellite, user_input)
                return await self.async_step_place()
            try:
                if query.isdigit():
                    return await self._create_satellite_entry(int(query))
                self._matches = await async_get_tle_store(self.hass).async_search(query)
                if len(self._matches) == 1:
                    return await self._create_satellite_entry(self._matches[0][0])
                return await self.async_step_pick()
            except SatelliteNotFound:
                errors["base"] = "satellite_not_found"
            except TooManyMatches:
                errors["base"] = "too_many_matches"
            except ConnectionError:
                errors["base"] = "cannot_connect"
            except ValueError:
                _LOGGER.exception("Could not read orbit data for '%s'", query)
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="satellite",
            data_schema=vol.Schema({
                vol.Required(CONF_QUERY): str,
                vol.Optional(CONF_NAME, default=""): str,
                vol.Required(CONF_USE_HOME, default=True): bool,
            }),
            errors=errors,
        )

    # ------------------------------------------------------------------ step 3: several matches
    async def async_step_pick(self, user_input=None):
        """The name matched more than one satellite: choose which."""
        errors = {}
        if user_input is not None:
            try:
                return await self._create_satellite_entry(int(user_input[CONF_SATELLITE]))
            except ConnectionError:
                errors["base"] = "cannot_connect"
            except ValueError:
                errors["base"] = "unknown"

        choices = {number: f"{name}  ({number})" for number, name in self._matches}
        return self.async_show_form(
            step_id="pick",
            data_schema=vol.Schema({vol.Required(CONF_SATELLITE): vol.In(choices)}),
            errors=errors,
        )

    async def _create_satellite_entry(self, satellite: int):
        """Make the entry. Raises SatelliteNotFound, ConnectionError or ValueError on failure."""
        # Loading the satellite confirms the number is real and gives its official name.
        # The orbit data is cached, so setting the entry up does not fetch it again.
        sat = await async_get_tle_store(self.hass).async_get(satellite)
        name = self._name or sat.name or f"Satellite {satellite}"

        # Watching a satellite that is already set up for another place: unless the user gave
        # their own name, add the coordinates so the two sets of entities can be told apart.
        already_tracked = any(
            entry.data.get(CONF_SATELLITE) == satellite for entry in self._async_current_entries())
        if already_tracked and not self._name:
            name = f"{name} ({self._place[CONF_LATITUDE]:.2f}, {self._place[CONF_LONGITUDE]:.2f})"

        # The same satellite may be added again for a different place, but not twice for one.
        data = {CONF_TYPE: TYPE_SATELLITE, CONF_NAME: name, CONF_SATELLITE: satellite,
                CONF_USE_HOME: self._use_home, **self._place}
        await self.async_set_unique_id(_unique_id(data))
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=name, data=data)

    # ------------------------------------------------------------------ the other kind of entry
    async def async_step_location(self, user_input=None):
        """A place, for the "which tracked satellites are overhead" sensor."""
        if user_input is not None:
            if not self._place_known(user_input):
                self._resume = (self.async_step_location, user_input)
                return await self.async_step_place()
            data = {CONF_TYPE: TYPE_LOCATION, CONF_NAME: user_input[CONF_NAME],
                    CONF_USE_HOME: self._use_home, **self._place}
            await self.async_set_unique_id(_unique_id(data))
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=user_input[CONF_NAME], data=data)

        return self.async_show_form(
            step_id="location",
            data_schema=vol.Schema({
                vol.Required(CONF_NAME, default=self.hass.config.location_name): str,
                vol.Required(CONF_USE_HOME, default=True): bool,
            }),
        )


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Refresh interval, thresholds and the place it is watched from, for one entry."""

    def __init__(self, config_entry):
        """Initialize options flow."""
        self._config_entry = config_entry
        self._options: dict = {}                     # the first screen's answers, kept for the second

    def _save(self, options: dict, use_home: bool, place: dict):
        """Save the place into the entry and the rest as its options. Returns None if the same
        satellite, planet or overhead sensor is already set up for that place."""
        entry = self._config_entry
        data = {**entry.data, CONF_USE_HOME: use_home, **place}
        unique_id = _unique_id(data)
        if any(other.unique_id == unique_id and other.entry_id != entry.entry_id
               for other in self.hass.config_entries.async_entries(DOMAIN)):
            return None
        if data != dict(entry.data):
            # Changing the entry makes Home Assistant reload it, so the new place takes effect.
            self.hass.config_entries.async_update_entry(entry, data=data, unique_id=unique_id)
        return self.async_create_entry(title="", data=options)

    async def async_step_place(self, user_input=None):
        """Only when "use the home location" is unticked: the position to watch from instead."""
        errors = {}
        saved = {key: self._config_entry.data[key] for key in PLACE_KEYS}
        if user_input is not None:
            saved = {key: user_input[key] for key in PLACE_KEYS}
            result = self._save(self._options, False, saved)
            if result is not None:
                return result
            errors["base"] = "already_configured"
        return self.async_show_form(step_id="place", data_schema=vol.Schema(_place_schema(saved)), errors=errors)

    async def async_step_station(self, user_input=None):
        """A receiver's rules: what is worth recording, and what wins when two passes overlap."""
        if user_input is not None:
            self._options = dict(user_input)
            return await self.async_step_pictures()
        options = self._config_entry.options
        names = {str(entry.data[CONF_SATELLITE]): entry.data[CONF_NAME]
                 for entry in self.hass.config_entries.async_entries(DOMAIN)
                 if entry.data.get(CONF_TYPE) == TYPE_SATELLITE
                 and entry.data[CONF_SATELLITE] in self._config_entry.data[CONF_SATELLITES]}
        return self.async_show_form(step_id="station", data_schema=vol.Schema({
            vol.Optional(CONF_SCAN_INTERVAL,
                         default=options.get(CONF_SCAN_INTERVAL, DEFAULT_POLLING_INTERVAL)): vol.All(int, vol.Range(min=10)),
            vol.Optional(CONF_MIN_PEAK,
                         default=options.get(CONF_MIN_PEAK, DEFAULT_MIN_PEAK)): vol.All(int, vol.Range(min=0, max=89)),
            vol.Optional(CONF_GAP, default=options.get(CONF_GAP, DEFAULT_GAP)): vol.All(int, vol.Range(min=0, max=3600)),
            vol.Optional(CONF_PLAN_HOURS,
                         default=options.get(CONF_PLAN_HOURS, DEFAULT_PLAN_HOURS)): vol.All(int, vol.Range(min=1, max=240)),
            vol.Optional(CONF_PREFER, default=str(options.get(CONF_PREFER, "0"))): vol.In(
                {"0": "The higher pass", **names}),
        }))

    async def async_step_pictures(self, user_input=None):
        """How the receiver makes its pictures. The receiver reads these from the plan sensor."""
        if user_input is not None:
            return self.async_create_entry(title="", data={**self._options, **user_input})
        options = self._config_entry.options
        return self.async_show_form(step_id="pictures", data_schema=vol.Schema({
            vol.Optional(CONF_RENDER, default=options.get(CONF_RENDER, DEFAULT_RENDER)): vol.In({
                RENDER_COARSE: "Coarse: fast, needs little memory",
                RENDER_EXACT: "Exact: pixel-exact, slower",
            }),
            vol.Optional(CONF_PROJECTION_SCALE, default=options.get(CONF_PROJECTION_SCALE, DEFAULT_PROJECTION_SCALE)):
                vol.All(vol.Coerce(float), vol.Range(min=0.1, max=2.0)),
            vol.Optional(CONF_COMPOSITES, default=list(options.get(CONF_COMPOSITES, []))): cv.multi_select(COMPOSITES),
            vol.Optional(CONF_SPREAD_IMAGE, default=bool(options.get(CONF_SPREAD_IMAGE, False))): bool,
        }))

    async def async_step_init(self, user_input=None):
        """Show the options, or save them."""
        errors = {}
        if self._config_entry.data[CONF_TYPE] == TYPE_STATION:
            return await self.async_step_station(user_input)
        if user_input is not None:
            self._options = {key: value for key, value in user_input.items() if key != CONF_USE_HOME}
            if not user_input.get(CONF_USE_HOME, False):
                return await self.async_step_place()
            result = self._save(self._options, True, _home(self.hass))
            if result is not None:
                return result
            errors["base"] = "already_configured"

        options = self._config_entry.options
        schema = {
            vol.Required(
                CONF_USE_HOME, default=bool(self._config_entry.data.get(CONF_USE_HOME, False))): bool,
            vol.Optional(
                CONF_SCAN_INTERVAL,
                default=options.get(CONF_SCAN_INTERVAL, DEFAULT_POLLING_INTERVAL)): vol.All(int, vol.Range(min=10)),
        }
        if self._config_entry.data[CONF_TYPE] == TYPE_LOCATION:
            schema[vol.Optional(
                CONF_RADIUS,
                default=options.get(CONF_RADIUS, DEFAULT_RADIUS))] = vol.All(int, vol.Range(min=1, max=90))
        elif self._config_entry.data[CONF_TYPE] == TYPE_PLANET:
            schema[vol.Optional(
                CONF_MIN_HEIGHT,
                default=options.get(CONF_MIN_HEIGHT, DEFAULT_MIN_HEIGHT))] = vol.All(int, vol.Range(min=0, max=89))
            schema[vol.Optional(
                CONF_SUN_DEPTH,
                default=options.get(CONF_SUN_DEPTH, DEFAULT_SUN_DEPTH))] = vol.All(int, vol.Range(min=0, max=18))
        else:
            schema[vol.Optional(
                CONF_MIN_VISIBILITY,
                default=options.get(CONF_MIN_VISIBILITY, DEFAULT_MIN_VISIBILITY))] = int
            schema[vol.Optional(
                CONF_MIN_ELEVATION,
                default=options.get(CONF_MIN_ELEVATION, DEFAULT_MIN_ELEVATION))] = int
            schema[vol.Optional(
                CONF_MIN_ALERT,
                default=options.get(CONF_MIN_ALERT, DEFAULT_MIN_ALERT))] = int
            # Optional, with no default: left empty, the key is simply absent from the options.
            schema[vol.Optional(
                CONF_STANDARD_MAGNITUDE,
                description={"suggested_value": options.get(CONF_STANDARD_MAGNITUDE)})] = vol.Coerce(float)

        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema), errors=errors)
