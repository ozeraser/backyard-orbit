"""Sensors: upcoming passes of a satellite, and the count of tracked satellites overhead.

For each tracked satellite there are ten sensors:
    "<name> Visual Pass 0" ... "Visual Pass 4"   the next five passes you could see by eye
    "<name> Radio Pass 0"  ... "Radio Pass 4"    the next five passes above the horizon
Pass 0 is the soonest. Each sensor's value is a length of time in seconds; the attributes hold
the start and end times, the peak height and the compass directions. Two extras:
    radio passes have "sun_elevation": how high the Sun is at the peak of the pass (below 0 is
        night, when a weather satellite's visible-light pictures come out black);
    visual passes have "magnitude": the brightest the satellite gets (smaller = brighter), for
        satellites whose brightness figure is known.

For each planet there are four sensors:
    "<name> Viewing 0" ... "Viewing 2"   the next three times it can be seen: up in the sky
                                         while the sky is dark. Value: how long, in seconds.
    "<name> Elevation"                   how high it is right now, in degrees, with the
                                         direction, brightness and next rise and set times.
"""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import CONF_TYPE, UnitOfTime
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    COMPOSITES,
    CONF_COMPOSITES,
    CONF_PROJECTION_SCALE,
    CONF_RENDER,
    CONF_SPREAD_IMAGE,
    COORDINATOR,
    DEFAULT_PROJECTION_SCALE,
    DEFAULT_RENDER,
    DOMAIN,
    TYPE_LOCATION,
    TYPE_PLANET,
    TYPE_STATION,
)
from .entity import device_info, local_time_text

PASSES_SHOWN = 5
VIEWINGS_SHOWN = 3


async def async_setup_entry(hass, entry, async_add_entities):
    """Create the sensors for one config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id][COORDINATOR]

    if entry.data[CONF_TYPE] == TYPE_LOCATION:
        async_add_entities([OverheadSensor(coordinator)])
        return

    if entry.data[CONF_TYPE] == TYPE_STATION:
        async_add_entities([CapturePlanSensor(coordinator)])
        return

    if entry.data[CONF_TYPE] == TYPE_PLANET:
        async_add_entities(
            [PlanetViewingSensor(coordinator, index) for index in range(VIEWINGS_SHOWN)]
            + [PlanetElevationSensor(coordinator)]
        )
        return

    async_add_entities(
        [PassSensor(coordinator, index, "Visual") for index in range(PASSES_SHOWN)]
        + [PassSensor(coordinator, index, "Radio") for index in range(PASSES_SHOWN)]
    )


class PassSensor(CoordinatorEntity, SensorEntity):
    """One upcoming pass of a satellite."""

    _attr_icon = "mdi:satellite-variant"
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, coordinator, index: int, kind: str) -> None:
        """`kind` is "Visual" or "Radio"; `index` 0 is the next pass, 1 the one after, and so on."""
        super().__init__(coordinator)
        self._index = index
        self._kind = kind
        self._attr_name = f"{coordinator.display_name} {kind} Pass {index}"
        self._attr_unique_id = f"{coordinator.entry_id}_{kind.lower()}_pass_{index}"
        self._attr_device_info = device_info(coordinator, "Satellite")

    def _pass(self) -> dict | None:
        """This sensor's pass, or None if fewer passes than that are coming up."""
        key = "visual_passes" if self._kind == "Visual" else "radio_passes"
        passes = (self.coordinator.data or {}).get(key, [])
        return passes[self._index] if len(passes) > self._index else None

    @property
    def native_value(self):
        """Visual: seconds the satellite is actually visible. Radio: seconds above the horizon."""
        this_pass = self._pass()
        if this_pass is None:
            return None
        if self._kind == "Visual":
            return this_pass["duration"]
        return this_pass["endUTC"] - this_pass["startUTC"]

    @property
    def extra_state_attributes(self) -> dict:
        """Times, peak height and directions. Names match the original N2YO integration."""
        this_pass = self._pass()
        if this_pass is None:
            return {}

        if self._kind == "Visual":
            peak = this_pass["maxEl"]
            attributes = {
                "quality": "High" if peak > 65 else "Moderate" if peak > 45 else "Low",
                "max_elevation": peak,
                "pass_start": local_time_text(this_pass["startUTC"]),
                "pass_start_unix": this_pass["startUTC"],
                "pass_peak": local_time_text(this_pass["maxUTC"]),
                "pass_peak_unix": this_pass["maxUTC"],
                "pass_end": local_time_text(this_pass["endUTC"]),
                "pass_end_unix": this_pass["endUTC"],
                "start_compass": this_pass["startAzCompass"],
                "end_compass": this_pass["endAzCompass"],
            }
            if this_pass.get("mag") is not None:       # only when the brightness figure is known
                attributes["magnitude"] = this_pass["mag"]
            return attributes

        return {
            "start_compass": this_pass["startAzCompass"],
            "max_compass": this_pass["maxAzCompass"],
            "end_compass": this_pass["endAzCompass"],
            "max_elevation": this_pass["maxEl"],
            "start_azimuth": this_pass["startAz"],
            "max_azimuth": this_pass["maxAz"],
            "end_azimuth": this_pass["endAz"],
            "duration": this_pass["endUTC"] - this_pass["startUTC"],
            "start": local_time_text(this_pass["startUTC"]),
            "peak": local_time_text(this_pass["maxUTC"]),
            "end": local_time_text(this_pass["endUTC"]),
            "start_unix": this_pass["startUTC"],
            "peak_unix": this_pass["maxUTC"],
            "end_unix": this_pass["endUTC"],
            "sun_elevation": this_pass["sunEl"],
        }


class PlanetViewingSensor(CoordinatorEntity, SensorEntity):
    """One upcoming stretch of time when a planet can be seen."""

    _attr_icon = "mdi:telescope"
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, coordinator, index: int) -> None:
        """`index` 0 is the next viewing (or the one under way), 1 the one after, and so on."""
        super().__init__(coordinator)
        self._index = index
        self._attr_name = f"{coordinator.display_name} Viewing {index}"
        self._attr_unique_id = f"{coordinator.entry_id}_viewing_{index}"
        self._attr_device_info = device_info(coordinator, "Planet")

    def _viewing(self) -> dict | None:
        """This sensor's viewing, or None if fewer than that were found in the weeks ahead."""
        viewings = (self.coordinator.data or {}).get("viewings", [])
        return viewings[self._index] if len(viewings) > self._index else None

    @property
    def native_value(self):
        """How long the planet can be seen for, in seconds."""
        viewing = self._viewing()
        return None if viewing is None else viewing["duration"]

    @property
    def extra_state_attributes(self) -> dict:
        """When and where to look, and how bright the planet will be."""
        viewing = self._viewing()
        if viewing is None:
            return {}
        return {
            "start": local_time_text(viewing["startUTC"]),
            "best": local_time_text(viewing["bestUTC"]),       # when it is highest
            "end": local_time_text(viewing["endUTC"]),
            "start_unix": viewing["startUTC"],
            "best_unix": viewing["bestUTC"],
            "end_unix": viewing["endUTC"],
            "max_elevation": viewing["maxEl"],
            "start_compass": viewing["startAzCompass"],
            "best_compass": viewing["bestAzCompass"],
            "end_compass": viewing["endAzCompass"],
            "start_azimuth": viewing["startAz"],
            "best_azimuth": viewing["bestAz"],
            "end_azimuth": viewing["endAz"],
            "start_elevation": viewing["startEl"],
            "end_elevation": viewing["endEl"],
            "magnitude": viewing["mag"],                       # smaller = brighter
            "naked_eye": viewing["nakedEye"],                  # False: binoculars or a telescope
            "elongation": viewing["elongation"],               # angle from the Sun in the sky
            "sky": viewing["sky"],                             # "evening", "morning" or "all night"
        }


class PlanetElevationSensor(CoordinatorEntity, SensorEntity):
    """How high a planet is above the horizon right now (negative = below it)."""

    _attr_icon = "mdi:orbit"
    _attr_native_unit_of_measurement = "°"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator)
        self._attr_name = f"{coordinator.display_name} Elevation"
        self._attr_unique_id = f"{coordinator.entry_id}_elevation"
        self._attr_device_info = device_info(coordinator, "Planet")

    @property
    def native_value(self):
        position = (self.coordinator.data or {}).get("position")
        return None if position is None else position["elevation"]

    @property
    def extra_state_attributes(self) -> dict:
        """Which way to look, brightness, distance, and the next rise and set."""
        data = self.coordinator.data or {}
        position = data.get("position")
        if position is None:
            return {}
        attributes = {key: value for key, value in position.items() if key != "elevation"}
        for name in ("rise", "set"):
            moment = data.get(name)
            if moment is not None:                     # near the poles there may be none for days
                attributes[f"next_{name}"] = local_time_text(moment)
                attributes[f"next_{name}_unix"] = int(round(moment))
        return attributes


class OverheadSensor(CoordinatorEntity, SensorEntity):
    """How many of the tracked satellites are above a place right now."""

    _attr_icon = "mdi:satellite-uplink"
    _attr_native_unit_of_measurement = "satellites"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator)
        self._attr_name = f"{coordinator.display_name} Overhead Satellites"
        self._attr_unique_id = f"{coordinator.entry_id}_overhead"
        self._attr_device_info = device_info(coordinator, "Location")

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data or [])

    @property
    def extra_state_attributes(self) -> dict:
        """One numbered group of attributes per satellite overhead."""
        attributes = {}
        for number, satellite in enumerate(self.coordinator.data or [], start=1):
            attributes[f"sat_{number}_id"] = satellite["satid"]
            attributes[f"sat_{number}_name"] = satellite["satname"]
            attributes[f"sat_{number}_latitude"] = satellite["satlat"]
            attributes[f"sat_{number}_longitude"] = satellite["satlng"]
            attributes[f"sat_{number}_elevation"] = satellite["satalt"]
        return attributes


class CapturePlanSensor(CoordinatorEntity, SensorEntity):
    """A receiver's capture plan: which upcoming passes to record.

    Value: how many passes are to be recorded. The "plan" attribute lists every upcoming pass of
    the chosen satellites, soonest first: norad, name, start_unix, end_unix, max_elevation,
    record (true or false) and, when skipped, reason ("too_low" or "clash") and clash_with.
    A receiver reads this sensor and keeps its own copy of the list.
    """

    _attr_icon = "mdi:radio-tower"
    _attr_native_unit_of_measurement = "passes"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator)
        self._attr_name = f"{coordinator.display_name} Capture Plan"
        self._attr_unique_id = f"{coordinator.entry_id}_capture_plan"
        self._attr_device_info = device_info(coordinator, "Receiver")

    def _plan(self) -> list[dict]:
        return (self.coordinator.data or {}).get("plan") or []

    @property
    def native_value(self) -> int:
        return sum(1 for item in self._plan() if item["record"])

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data or {}
        plan = [dict(item, start=local_time_text(item["start_unix"])) for item in self._plan()]
        attributes = {
            "plan": plan,
            "generated_unix": data.get("generated"),
            "min_peak": self.coordinator.min_peak,
            "not_tracked": data.get("missing") or [],
        }
        upcoming = next((item for item in plan if item["record"]), None)
        if upcoming is not None:
            attributes["next_name"] = upcoming["name"]
            attributes["next_norad"] = upcoming["norad"]
            attributes["next_start"] = upcoming["start"]
            attributes["next_start_unix"] = upcoming["start_unix"]
            attributes["next_end_unix"] = upcoming["end_unix"]
            attributes["next_max_elevation"] = upcoming["max_elevation"]
        attributes["receiver"] = self._receiver()
        return attributes

    def _receiver(self) -> dict:
        """Where the receiver is and how it should make its pictures, for the receiver to apply.

        The position is Home Assistant's home location (the receiver uses it for its own pass
        predictions and to place the map on its pictures).
        """
        options = self.coordinator.station_entry.options
        config = self.coordinator.hass.config
        composites = [key for key in COMPOSITES if key in (options.get(CONF_COMPOSITES) or [])]
        return {
            "latitude": round(float(config.latitude), 5),
            "longitude": round(float(config.longitude), 5),
            "altitude_m": int(round(float(config.elevation or 0))),
            "render": options.get(CONF_RENDER, DEFAULT_RENDER),
            "projection_scale": float(options.get(CONF_PROJECTION_SCALE, DEFAULT_PROJECTION_SCALE)),
            "composites": composites,
            "spread_image": bool(options.get(CONF_SPREAD_IMAGE, False)),
            "min_peak": self.coordinator.min_peak,
        }
