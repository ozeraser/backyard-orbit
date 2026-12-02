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
"""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import CONF_TYPE, UnitOfTime
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import COORDINATOR, DOMAIN, TYPE_LOCATION
from .entity import device_info, local_time_text

PASSES_SHOWN = 5


async def async_setup_entry(hass, entry, async_add_entities):
    """Create the sensors for one config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id][COORDINATOR]

    if entry.data[CONF_TYPE] == TYPE_LOCATION:
        async_add_entities([OverheadSensor(coordinator)])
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
