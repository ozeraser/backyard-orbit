"""Setup screens for Satellite Tracker Local.

Adding an entry:
    1. choose what to add: a satellite, a planet, or a "what is overhead" sensor for a place
    2. satellite: type part of its name, or its catalogue number, and where you are watching from
       planet: choose it from the list, and where you are watching from
    3. if a satellite name matches several satellites, pick one from the list

Options (the cog on an entry): refresh interval and thresholds.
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

from .const import (
    CONF_MIN_ALERT,
    CONF_MIN_ELEVATION,
    CONF_MIN_HEIGHT,
    CONF_MIN_VISIBILITY,
    CONF_PLANET,
    CONF_SATELLITE,
    CONF_STANDARD_MAGNITUDE,
    CONF_SUN_DEPTH,
    DEFAULT_MIN_ALERT,
    DEFAULT_MIN_ELEVATION,
    DEFAULT_MIN_HEIGHT,
    DEFAULT_MIN_VISIBILITY,
    DEFAULT_POLLING_INTERVAL,
    DEFAULT_RADIUS,
    DEFAULT_SUN_DEPTH,
    DOMAIN,
    TYPE_LOCATION,
    TYPE_PLANET,
    TYPE_SATELLITE,
)
from .local_api import SatelliteNotFound, TooManyMatches, async_get_tle_store
from .planets import PLANET_NAMES

_LOGGER = logging.getLogger(__name__)

CONF_QUERY = "query"             # what the user typed: part of a name, or a catalogue number


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Add a satellite or a location."""

    VERSION = 1

    def __init__(self) -> None:
        self._place: dict = {}                       # latitude, longitude, elevation being set up
        self._name = ""                              # name typed by the user, if any
        self._matches: list[tuple[int, str]] = []    # search results waiting for a choice

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Get the options flow for this handler."""
        return OptionsFlowHandler(config_entry)

    def _place_fields(self) -> dict:
        """The observer's position, pre-filled with Home Assistant's own home location."""
        return {
            vol.Required(CONF_LATITUDE, default=self.hass.config.latitude): vol.All(
                vol.Coerce(float), vol.Range(min=-90, max=90)),
            vol.Required(CONF_LONGITUDE, default=self.hass.config.longitude): vol.All(
                vol.Coerce(float), vol.Range(min=-180, max=180)),
            vol.Required(CONF_ELEVATION, default=self.hass.config.elevation): vol.Coerce(float),
        }

    # ------------------------------------------------------------------ step 1: what to add
    async def async_step_user(self, user_input=None):
        """First screen: a satellite, a planet, or an overhead sensor."""
        if user_input is not None:
            if user_input[CONF_TYPE] == TYPE_LOCATION:
                return await self.async_step_location()
            if user_input[CONF_TYPE] == TYPE_PLANET:
                return await self.async_step_planet()
            return await self.async_step_satellite()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_TYPE, default=TYPE_SATELLITE): vol.In({
                    TYPE_SATELLITE: "A satellite",
                    TYPE_PLANET: "A planet",
                    TYPE_LOCATION: "Tracked satellites overhead",
                }),
            }),
        )

    # ------------------------------------------------------------------ step 2: which planet
    async def async_step_planet(self, user_input=None):
        """Choose the planet, and say where it is being watched from."""
        if user_input is not None:
            planet = user_input[CONF_PLANET]
            place = {key: user_input[key] for key in (CONF_LATITUDE, CONF_LONGITUDE, CONF_ELEVATION)}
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
            await self.async_set_unique_id(
                f"planet_{planet}_{place[CONF_LATITUDE]}_{place[CONF_LONGITUDE]}_{place[CONF_ELEVATION]}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=name,
                data={CONF_TYPE: TYPE_PLANET, CONF_NAME: name, CONF_PLANET: planet, **place},
            )

        return self.async_show_form(
            step_id="planet",
            data_schema=vol.Schema({
                vol.Required(CONF_PLANET): vol.In(PLANET_NAMES),
                vol.Optional(CONF_NAME, default=""): str,
                **self._place_fields(),
            }),
        )

    # ------------------------------------------------------------------ step 2: which satellite
    async def async_step_satellite(self, user_input=None):
        """Find the satellite by name or number, and say where it is being watched from."""
        errors = {}

        if user_input is not None:
            query = user_input[CONF_QUERY].strip()
            self._name = (user_input.get(CONF_NAME) or "").strip()
            self._place = {key: user_input[key] for key in (CONF_LATITUDE, CONF_LONGITUDE, CONF_ELEVATION)}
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
                **self._place_fields(),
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
        await self.async_set_unique_id(
            f"{satellite}_{self._place[CONF_LATITUDE]}_{self._place[CONF_LONGITUDE]}_{self._place[CONF_ELEVATION]}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=name,
            data={CONF_TYPE: TYPE_SATELLITE, CONF_NAME: name, CONF_SATELLITE: satellite, **self._place},
        )

    # ------------------------------------------------------------------ the other kind of entry
    async def async_step_location(self, user_input=None):
        """A place, for the "which tracked satellites are overhead" sensor."""
        if user_input is not None:
            await self.async_set_unique_id(
                f"location_{user_input[CONF_LATITUDE]}_{user_input[CONF_LONGITUDE]}_{user_input[CONF_ELEVATION]}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={
                    CONF_TYPE: TYPE_LOCATION,
                    CONF_NAME: user_input[CONF_NAME],
                    CONF_LATITUDE: user_input[CONF_LATITUDE],
                    CONF_LONGITUDE: user_input[CONF_LONGITUDE],
                    CONF_ELEVATION: user_input[CONF_ELEVATION],
                },
            )

        return self.async_show_form(
            step_id="location",
            data_schema=vol.Schema({
                vol.Required(CONF_NAME, default=self.hass.config.location_name): str,
                **self._place_fields(),
            }),
        )


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Refresh interval and thresholds for one entry."""

    def __init__(self, config_entry):
        """Initialize options flow."""
        self._config_entry = config_entry

    async def async_step_init(self, user_input=None):
        """Show the options, or save them."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        options = self._config_entry.options
        schema = {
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

        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))
