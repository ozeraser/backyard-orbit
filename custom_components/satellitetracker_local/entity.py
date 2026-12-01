"""Things the sensor, binary sensor and device tracker files all need."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.util.dt import as_local, utc_from_timestamp

from .const import DOMAIN, MANUFACTURER


def device_info(coordinator, model: str) -> DeviceInfo:
    """Group an entry's entities under one device, named after the satellite or location.

    The device is keyed on the config entry, not the satellite number, so the same satellite
    watched from two places appears as two separate devices.
    """
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.entry_id)},
        name=coordinator.display_name,
        manufacturer=MANUFACTURER,
        model=model,
    )


def local_time_text(unix: float) -> str:
    """A unix time as readable local time, e.g. '01-Dec-2026 09:20 PM'."""
    return as_local(utc_from_timestamp(unix)).strftime("%d-%b-%Y %I:%M %p")
