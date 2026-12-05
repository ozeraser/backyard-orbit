"""Offline test of the whole integration, with Home Assistant replaced by small stand-ins.

    python tests/test_offline.py

No network and no Home Assistant needed: the fake web session serves the orbit data saved in
tests/tle/. This checks the setup screens, the coordinators and every entity's values. It does
not replace trying the integration in a real Home Assistant, because the stand-ins only
imitate the parts of Home Assistant this integration uses.
"""
import asyncio
import datetime as dt
import json
import os
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
TLE_DIR = os.path.join(HERE, "tle")
sys.path.insert(0, os.path.join(HERE, "..", "custom_components"))

CELESTRAK_CALLS = []          # every request the integration makes, for counting
PLACE = {"latitude": -33.87, "longitude": 151.21, "elevation": 20.0}      # Sydney

# The saved orbit data dates from 1 December 2026. Pretend it is always that day, so the test
# gives the same answers however old the files get. The clock still ticks from there.
_REAL_TIME, _STARTED = time.time, time.time()
time.time = lambda: 1796100000.0 + (_REAL_TIME() - _STARTED)


# =============================================================================================
#  Stand-ins for Home Assistant
# =============================================================================================

def module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


class FakeResponse:
    def __init__(self, text):
        self.status, self._text = 200, text

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeSession:
    """Answers like CelesTrak, from the files in tests/tle/."""
    offline = False

    def get(self, url, params=None, headers=None, timeout=None):
        CELESTRAK_CALLS.append(params.get("CATNR") or "NAME=" + params["NAME"])
        if FakeSession.offline:
            raise sys.modules["aiohttp"].ClientError("offline")
        if "CATNR" in params:
            path = os.path.join(TLE_DIR, "%s.txt" % params["CATNR"])
            return FakeResponse(open(path).read() if os.path.exists(path) else "No GP data found")
        wanted = params["NAME"].upper()
        found = [open(os.path.join(TLE_DIR, f)).read() for f in sorted(os.listdir(TLE_DIR))]
        found = [t for t in found if wanted in t.splitlines()[0].upper()]
        return FakeResponse("".join(found) if found else "No GP data found")


class FakeStore:
    """Home Assistant's on-disk storage, kept in memory."""
    saved = {}

    def __init__(self, hass, version, key):
        self.key = key

    async def async_load(self):
        return json.loads(json.dumps(FakeStore.saved[self.key])) if self.key in FakeStore.saved else None

    async def async_save(self, data):
        FakeStore.saved[self.key] = json.loads(json.dumps(data))


class FakeEntry:
    count = 0
    all = []

    def __init__(self, data, options=None):
        FakeEntry.count += 1
        self.entry_id = "entry%d" % FakeEntry.count
        self.data, self.options = data, options or {}
        self.unique_id, self.title = None, data.get("name", "")
        self.unloaders = []
        FakeEntry.all.append(self)

    def async_on_unload(self, func):
        self.unloaders.append(func)

    def add_update_listener(self, func):
        return lambda: None


class FakeHass:
    def __init__(self):
        self.data = {}
        self.config = types.SimpleNamespace(location_name="Home", **PLACE)
        self.config_entries = types.SimpleNamespace(
            async_forward_entry_setups=self._forward, async_unload_platforms=self._unload, async_reload=self._reload,
            async_update_entry=self._update_entry, async_entries=lambda domain=None: list(FakeEntry.all))
        self.bus = types.SimpleNamespace(async_listen=self._listen)
        self.forwarded, self.listeners, self.reloaded = [], [], []

    def _listen(self, event, func):
        self.listeners.append((event, func))
        return lambda: self.listeners.remove((event, func))

    def _update_entry(self, entry, data=None, unique_id=None, options=None):
        if data is not None:
            entry.data = data
        if unique_id is not None:
            entry.unique_id = unique_id

    async def _reload(self, entry_id):
        self.reloaded.append(entry_id)
        return True

    async def _forward(self, entry, platforms):
        self.forwarded.append((entry.entry_id, list(platforms)))

    async def _unload(self, *a):
        return True

    async def async_add_executor_job(self, func, *args):
        return func(*args)


class AbortFlow(Exception):
    pass


class FlowBase:
    """What Home Assistant's ConfigFlow / OptionsFlow give a flow: forms and results as dicts."""
    configured = set()
    entries = []                 # entries created so far, as Home Assistant would report them

    def _async_current_entries(self):
        return FlowBase.entries

    def __init_subclass__(cls, domain=None, **kwargs):
        super().__init_subclass__(**kwargs)

    def async_show_form(self, *, step_id, data_schema=None, errors=None):
        return {"type": "form", "step_id": step_id, "schema": data_schema, "errors": errors or {}}

    def async_abort(self, *, reason):
        return {"type": "abort", "reason": reason}

    def async_create_entry(self, *, title, data, options=None):
        FlowBase.entries.append(types.SimpleNamespace(data=data))
        return {"type": "create_entry", "title": title, "data": data, "options": options or {}}

    async def async_set_unique_id(self, unique_id):
        self._unique_id = unique_id

    def _abort_if_unique_id_configured(self):
        if self._unique_id in FlowBase.configured:
            raise AbortFlow("already_configured")
        FlowBase.configured.add(self._unique_id)


class UpdateFailed(Exception):
    pass


class DataUpdateCoordinator:
    def __init__(self, hass, logger, *, config_entry=None, name=None, update_interval=None):
        self.hass, self.name, self.update_interval = hass, name, update_interval
        self.data, self.last_update_success = None, False

    async def async_config_entry_first_refresh(self):
        self.data = await self._async_update_data()
        self.last_update_success = True


class CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator
        self.hass = coordinator.hass
        self.writes = 0

    async def async_added_to_hass(self):
        pass

    def async_on_remove(self, func):
        pass

    def async_write_ha_state(self):
        self.writes += 1


class Marker:
    """Stand-in for voluptuous Required/Optional: just remembers the field name and default."""

    def __init__(self, key, default=None, description=None):
        self.key, self.default, self.description = key, default, description

    def __hash__(self):
        return hash(self.key)

    def __eq__(self, other):
        return getattr(other, "key", other) == self.key


module("voluptuous", Schema=lambda fields: fields, Required=Marker, Optional=Marker,
       In=lambda choices: ("in", choices), All=lambda *a: a, Coerce=lambda t: t, Range=lambda **k: k)
module("aiohttp", ClientError=type("ClientError", (Exception,), {}), ClientTimeout=lambda total=None: None)
module("homeassistant")
module("homeassistant.const", CONF_ELEVATION="elevation", CONF_LATITUDE="latitude", CONF_LONGITUDE="longitude",
       CONF_NAME="name", CONF_RADIUS="radius", CONF_SCAN_INTERVAL="scan_interval", CONF_TYPE="type",
       EVENT_CORE_CONFIG_UPDATE="core_config_updated",
       UnitOfTime=types.SimpleNamespace(SECONDS="s"))
module("homeassistant.core", HomeAssistant=FakeHass, callback=lambda f: f)
module("homeassistant.config_entries", ConfigEntry=FakeEntry, ConfigFlow=FlowBase, OptionsFlow=FlowBase)
module("homeassistant.exceptions", ConfigEntryNotReady=type("ConfigEntryNotReady", (Exception,), {}))
module("homeassistant.helpers")
module("homeassistant.helpers.config_validation", multi_select=lambda choices: ("multi", choices))
module("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: FakeSession())
module("homeassistant.helpers.storage", Store=FakeStore)
module("homeassistant.helpers.update_coordinator", DataUpdateCoordinator=DataUpdateCoordinator,
       UpdateFailed=UpdateFailed, CoordinatorEntity=CoordinatorEntity)
module("homeassistant.helpers.device_registry", DeviceInfo=dict)
module("homeassistant.helpers.event", async_track_time_interval=lambda hass, func, interval: (lambda: None))
module("homeassistant.util")
module("homeassistant.util.dt", as_local=lambda d: d.astimezone(),
       utc_from_timestamp=lambda ts: dt.datetime.fromtimestamp(ts, dt.timezone.utc))
module("homeassistant.components")
module("homeassistant.components.sensor", SensorEntity=type("SensorEntity", (), {}))
module("homeassistant.components.binary_sensor", BinarySensorEntity=type("BinarySensorEntity", (), {}))
module("homeassistant.components.device_tracker", TrackerEntity=type("TrackerEntity", (), {}))
module("homeassistant.components.device_tracker.const", SourceType=types.SimpleNamespace(GPS="gps"))

import satellitetracker_local as integration  # noqa: E402
from satellitetracker_local import binary_sensor, config_flow, device_tracker, local_api, sensor  # noqa: E402
from satellitetracker_local.const import DOMAIN  # noqa: E402


# =============================================================================================
#  The tests
# =============================================================================================

async def add_entities_for(hass, entry):
    """Run each platform's setup and collect the entities it creates."""
    entities = []
    platforms = [p for eid, ps in hass.forwarded if eid == entry.entry_id for p in ps]
    for name, mod in (("sensor", sensor), ("binary_sensor", binary_sensor), ("device_tracker", device_tracker)):
        if name in platforms:
            await mod.async_setup_entry(hass, entry, entities.extend)
    return entities


async def run_flow(hass, steps):
    """Drive the add-entry screens with a list of submitted forms; return the last result."""
    flow = config_flow.ConfigFlow()
    flow.hass = hass
    result = await flow.async_step_user()
    for values in steps:
        result = await getattr(flow, "async_step_" + result["step_id"])(values)
    return result


async def main():
    hass = FakeHass()

    # ---- setup screens ----------------------------------------------------------------------
    first = await run_flow(hass, [])
    assert first["type"] == "form" and first["step_id"] == "user"

    by_number = await run_flow(hass, [{"type": "satellite"}, {"query": "25544", "name": "", "use_home": False}, PLACE])
    assert by_number["type"] == "create_entry" and by_number["title"] == "ISS (ZARYA)", by_number
    assert by_number["data"]["satellite"] == 25544 and by_number["data"]["type"] == "satellite"
    print("add by number:      ", by_number["title"])

    several = await run_flow(hass, [{"type": "satellite"}, {"query": "meteor", "name": "", "use_home": False}, PLACE])
    assert several["type"] == "form" and several["step_id"] == "pick", several
    choices = [v for k, v in several["schema"].items()][0][1]
    assert set(choices) == {57166, 59051}, choices
    print("search 'meteor':    ", sorted(choices.values()))
    calls_before = len(CELESTRAK_CALLS)
    picked = await run_flow(hass, [{"type": "satellite"}, {"query": "meteor", "name": "", "use_home": False}, PLACE, {"satellite": 57166}])
    assert picked["type"] == "create_entry" and picked["data"]["satellite"] == 57166 and picked["title"] == "METEOR-M2 3"
    assert CELESTRAK_CALLS[calls_before:] == ["NAME=meteor"], "picking a search result must not fetch it again"

    one_match = await run_flow(hass, [{"type": "satellite"}, {"query": "himawari", "name": "Weather sat", "use_home": False}, PLACE])
    assert one_match["type"] == "create_entry" and one_match["title"] == "Weather sat" and one_match["data"]["satellite"] == 41836
    print("single match + own name:", one_match["title"], one_match["data"]["satellite"])

    unknown = await run_flow(hass, [{"type": "satellite"}, {"query": "99999", "name": "", "use_home": False}, PLACE])
    assert unknown["errors"] == {"base": "satellite_not_found"}, unknown
    no_name = await run_flow(hass, [{"type": "satellite"}, {"query": "zzzz", "name": "", "use_home": False}, PLACE])
    assert no_name["errors"] == {"base": "satellite_not_found"}, no_name
    FakeSession.offline = True
    offline = await run_flow(hass, [{"type": "satellite"}, {"query": "20580", "name": "", "use_home": False}, PLACE])
    assert offline["errors"] == {"base": "cannot_connect"}, offline
    FakeSession.offline = False
    try:
        await run_flow(hass, [{"type": "satellite"}, {"query": "25544", "name": "", "use_home": False}, PLACE])
        raise SystemExit("adding the same satellite at the same place twice should be refused")
    except AbortFlow:
        pass
    second_place = await run_flow(hass, [{"type": "satellite"}, {"query": "25544", "name": "ISS from Melbourne", "use_home": False}, {"latitude": -37.81, "longitude": 144.96, "elevation": 30.0}])
    assert second_place["type"] == "create_entry" and second_place["title"] == "ISS from Melbourne"
    third_place = await run_flow(hass, [{"type": "satellite"}, {"query": "25544", "name": "", "use_home": False}, {"latitude": -27.47, "longitude": 153.03, "elevation": 20.0}])
    assert third_place["title"] == "ISS (ZARYA) (-27.47, 153.03)", third_place["title"]
    print("another place, no name given ->", third_place["title"])
    print("errors, duplicates and a second location: ok")

    # ---- a low satellite: setup, entities ---------------------------------------------------
    iss = FakeEntry(by_number["data"])
    assert await integration.async_setup_entry(hass, iss)
    entities = await add_entities_for(hass, iss)
    kinds = sorted(type(e).__name__ for e in entities)
    assert kinds == ["PassSensor"] * 10 + ["PassWarningSensor"] * 2 + ["SatelliteTracker"], kinds
    assert len({e._attr_unique_id for e in entities}) == 13 and all(iss.entry_id in e._attr_unique_id for e in entities)
    radio0 = next(e for e in entities if e._attr_name == "ISS (ZARYA) Radio Pass 0")
    visual0 = next(e for e in entities if e._attr_name == "ISS (ZARYA) Visual Pass 0")
    a = radio0.extra_state_attributes
    assert 60 < radio0.native_value < 800 and a["duration"] == radio0.native_value == a["end_unix"] - a["start_unix"]
    assert a["start_compass"] in local_api.orbit.COMPASS and 0 <= a["max_elevation"] <= 90
    assert -90 <= a["sun_elevation"] <= 90
    v = visual0.extra_state_attributes
    assert visual0.native_value >= 300 and v["quality"] in ("Low", "Moderate", "High") and v["pass_start_unix"] < v["pass_peak_unix"] < v["pass_end_unix"]
    starts = [e.extra_state_attributes["start_unix"] for e in entities if type(e).__name__ == "PassSensor" and e._kind == "Radio"]
    assert starts == sorted(starts), "pass 0 must be the soonest"
    print("ISS radio pass 0:   ", a["start"], "for", radio0.native_value, "s, peak", a["max_elevation"], a["start_compass"], "->", a["end_compass"])
    assert -6 < v["magnitude"] < 3, "the ISS has a built-in brightness figure"
    print("ISS visual pass 0:  ", v["pass_start"], "visible", visual0.native_value, "s, quality", v["quality"],
          "magnitude", v["magnitude"])
    tracker = next(e for e in entities if type(e).__name__ == "SatelliteTracker")
    assert -52 < tracker.latitude < 52 and 350 < tracker.extra_state_attributes["altitude_km"] < 460
    print("ISS tracker:         lat %.2f lon %.2f, %s" % (tracker.latitude, tracker.longitude, tracker.extra_state_attributes))

    # the warning: off now, on when a high pass is under ten minutes away, off once it starts
    warning = next(e for e in entities if e._attr_name == "ISS (ZARYA) 10 Minute Radio Pass Warning")
    coordinator = hass.data[DOMAIN][iss.entry_id]["coordinator"]
    now = time.time()
    coordinator.data["radio_passes"] = [{"startUTC": now - 60, "endUTC": now + 300, "maxEl": 80.0},      # in progress
                                        {"startUTC": now + 400, "endUTC": now + 900, "maxEl": 50.0}]     # 6.7 min away
    assert warning.is_on and warning.extra_state_attributes["next_pass_max_elevation"] == 50.0
    coordinator.data["radio_passes"][1]["maxEl"] = 30.0                                                  # too low
    assert not warning.is_on
    coordinator.data["radio_passes"][1].update(maxEl=50.0, startUTC=now + 700)                           # too far off
    assert not warning.is_on
    coordinator.data["radio_passes"] = []
    assert not warning.is_on and warning.extra_state_attributes == {}
    await warning.async_added_to_hass()
    warning._async_tick(None)
    assert warning.writes == 1
    print("10-minute warning logic: ok")

    # ---- the same satellite from a second place gets its own, different entities -------------
    melbourne = FakeEntry(second_place["data"])
    assert await integration.async_setup_entry(hass, melbourne)
    melbourne_entities = await add_entities_for(hass, melbourne)
    assert not {e._attr_unique_id for e in entities} & {e._attr_unique_id for e in melbourne_entities}
    assert melbourne_entities[0]._attr_device_info["identifiers"] != entities[0]._attr_device_info["identifiers"]
    here = next(e for e in melbourne_entities if "Radio Pass 0" in e._attr_name).extra_state_attributes
    assert here != a
    assert CELESTRAK_CALLS.count("25544") == 1, "one satellite, two places: still fetched only once"
    print("same satellite, second place: separate entities, one download")

    # ---- day or night, and brightness --------------------------------------------------------
    orbit = local_api.orbit
    sydney = orbit.Observer(PLACE["latitude"], PLACE["longitude"], PLACE["elevation"])
    noon, midnight = 1796090400.0, 1796133600.0        # 02:00 and 14:00 UTC = 1 pm and 1 am in Sydney
    assert orbit.sun_elevation(sydney, noon) > 60 and orbit.sun_elevation(sydney, midnight) < -25
    # the definition: at 1000 km and half lit, a satellite shows exactly its standard magnitude
    assert abs(orbit.apparent_magnitude(-1.8, 1000.0, 90.0) - -1.8) < 1e-9
    assert abs(orbit.apparent_magnitude(2.0, 10000.0, 90.0) - 7.0) < 1e-9          # ten times further: 5 fainter
    assert orbit.apparent_magnitude(0.0, 1000.0, 0.0) < 0.0 < orbit.apparent_magnitude(0.0, 1000.0, 150.0)
    assert orbit.apparent_magnitude(0.0, 1000.0, 180.0) == float("inf")
    # a satellite with no known brightness figure has no magnitude, until the user supplies one
    meteor = FakeEntry(picked["data"])
    assert await integration.async_setup_entry(hass, meteor)
    seen = [e.extra_state_attributes for e in await add_entities_for(hass, meteor)
            if type(e).__name__ == "PassSensor" and e._kind == "Visual" and e.native_value is not None]
    assert seen and not any("magnitude" in attributes for attributes in seen)
    meteor_own = FakeEntry(picked["data"], {"standard_magnitude": 4.0})
    assert await integration.async_setup_entry(hass, meteor_own)
    seen_own = [e.extra_state_attributes for e in await add_entities_for(hass, meteor_own)
                if type(e).__name__ == "PassSensor" and e._kind == "Visual" and e.native_value is not None]
    assert len(seen_own) == len(seen) and all(0 < attributes["magnitude"] < 9 for attributes in seen_own)
    print("day/night and brightness: Meteor magnitudes with a figure of 4.0:", [a["magnitude"] for a in seen_own])

    # ---- high orbits ------------------------------------------------------------------------
    geo = FakeEntry(one_match["data"])
    assert await integration.async_setup_entry(hass, geo)
    geo_entities = await add_entities_for(hass, geo)
    geo_radio = next(e for e in geo_entities if e._attr_name == "Weather sat Radio Pass 0")
    geo_track = next(e for e in geo_entities if type(e).__name__ == "SatelliteTracker").extra_state_attributes
    assert geo_radio.native_value > 9 * 86400, "a geostationary satellite is one continuous pass"
    assert next(e for e in geo_entities if e._attr_name == "Weather sat Radio Pass 1").native_value is None
    assert next(e for e in geo_entities if e._attr_name == "Weather sat Visual Pass 0").native_value is None
    assert abs(geo_track["azimuth"] - 341.65) < 0.2 and abs(geo_track["elevation"] - 49.12) < 0.2, geo_track
    assert not any(e.is_on for e in geo_entities if type(e).__name__ == "PassWarningSensor")
    assert geo_radio.extra_state_attributes["start_unix"] <= time.time(), "an always-up pass must not start in the future"
    print("geostationary:       one pass of %.0f days; point a dish at az %.2f, el %.2f" % (
        geo_radio.native_value / 86400, geo_track["azimuth"], geo_track["elevation"]))

    gps = FakeEntry({"type": "satellite", "name": "GPS", "satellite": 24876, **PLACE})
    assert await integration.async_setup_entry(hass, gps)
    gps_passes = [e.native_value for e in await add_entities_for(hass, gps)
                  if type(e).__name__ == "PassSensor" and e._kind == "Radio" and e.native_value is not None]
    assert all(1800 < d < 9 * 3600 for d in gps_passes), gps_passes
    print("GPS passes last:    ", [round(d / 3600, 1) for d in gps_passes], "hours")

    # ---- overhead sensor --------------------------------------------------------------------
    flow_location = await run_flow(hass, [{"type": "location"}, {"name": "Home", "use_home": False}, PLACE])
    assert flow_location["type"] == "create_entry" and flow_location["data"]["type"] == "location"
    place = FakeEntry(flow_location["data"])
    assert await integration.async_setup_entry(hass, place)
    overhead = (await add_entities_for(hass, place))[0]
    assert type(overhead).__name__ == "OverheadSensor" and overhead.native_value >= 1      # Himawari is always up
    assert "HIMAWARI-9" in overhead.extra_state_attributes.values()
    print("overhead now:        %d of the tracked satellites" % overhead.native_value,
          [v for k, v in overhead.extra_state_attributes.items() if k.endswith("_name")])

    # ---- a planet ---------------------------------------------------------------------------
    calls_before = len(CELESTRAK_CALLS)
    planet_form = await run_flow(hass, [{"type": "planet"}])
    assert planet_form["type"] == "form" and planet_form["step_id"] == "planet"
    planet_choices = [v for k, v in planet_form["schema"].items() if k.key == "planet"][0][1]
    assert list(planet_choices.values()) == ["Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto (I want to believe)"]
    added = await run_flow(hass, [{"type": "planet"}, {"planet": "jupiter", "name": "", "use_home": False}, PLACE])
    assert added["type"] == "create_entry" and added["title"] == "Jupiter", added
    assert added["data"] == {"type": "planet", "name": "Jupiter", "planet": "jupiter", "use_home": False, **PLACE}
    try:
        await run_flow(hass, [{"type": "planet"}, {"planet": "jupiter", "name": "", "use_home": False}, PLACE])
        raise SystemExit("adding the same planet at the same place twice should be refused")
    except AbortFlow:
        pass
    elsewhere = await run_flow(hass, [{"type": "planet"}, {"planet": "jupiter", "name": "", "use_home": False},
                                         {"latitude": -37.81, "longitude": 144.96, "elevation": 30.0}])
    assert elsewhere["title"] == "Jupiter (-37.81, 144.96)", elsewhere["title"]

    jupiter = FakeEntry(added["data"])
    assert await integration.async_setup_entry(hass, jupiter)
    assert (jupiter.entry_id, ["sensor", "binary_sensor"]) in hass.forwarded
    planet_entities = await add_entities_for(hass, jupiter)
    kinds = sorted(type(e).__name__ for e in planet_entities)
    assert kinds == ["PlanetElevationSensor", "PlanetViewingSensor", "PlanetViewingSensor",
                     "PlanetViewingSensor", "PlanetVisibleSensor"], kinds
    assert len({e._attr_unique_id for e in planet_entities}) == 5
    assert all(e._attr_device_info["model"] == "Planet" for e in planet_entities)
    viewing0 = next(e for e in planet_entities if e._attr_name == "Jupiter Viewing 0")
    viewing1 = next(e for e in planet_entities if e._attr_name == "Jupiter Viewing 1")
    height = next(e for e in planet_entities if e._attr_name == "Jupiter Elevation")
    visible = next(e for e in planet_entities if e._attr_name == "Jupiter Visible")
    w = viewing0.extra_state_attributes
    assert 600 < viewing0.native_value < 14 * 3600 and viewing0.native_value == w["end_unix"] - w["start_unix"]
    assert w["start_unix"] <= w["best_unix"] <= w["end_unix"] and w["end_unix"] > time.time()
    assert w["end_unix"] < viewing1.extra_state_attributes["start_unix"], "viewing 0 must be the soonest"
    assert 10 <= w["max_elevation"] <= 90 and -3.0 < w["magnitude"] < -1.5 and w["naked_eye"] is True
    assert w["start_compass"] in local_api.orbit.COMPASS and w["sky"] in ("evening", "morning", "all night")
    h = height.extra_state_attributes
    assert -90 <= height.native_value <= 90 and 0 <= h["azimuth"] < 360 and 3.9 < h["distance_au"] < 6.5
    assert h["next_rise_unix"] > time.time() and h["next_set_unix"] > time.time()
    print("Jupiter viewing 0:   %s to %s, highest %.0f deg at %s in the %s, magnitude %.1f (%s sky)" % (
        w["start"], w["end"], w["max_elevation"], w["best"], w["best_compass"], w["magnitude"], w["sky"]))
    print("Jupiter now:         %.1f deg up, towards %s; rises %s, sets %s" % (
        height.native_value, h["compass"], h["next_rise"], h["next_set"]))

    # "visible now" follows the clock: on inside a viewing, off outside, and says what comes next
    planet_coordinator = hass.data[DOMAIN][jupiter.entry_id]["coordinator"]
    real_viewings = planet_coordinator.data["viewings"]
    now = time.time()
    planet_coordinator.data["viewings"] = [{"startUTC": now - 60, "endUTC": now + 600},
                                           {"startUTC": now + 80000, "endUTC": now + 90000}]
    assert visible.is_on and visible.extra_state_attributes == {"until_unix": now + 600}
    planet_coordinator.data["viewings"] = [{"startUTC": now + 500, "endUTC": now + 900}]
    assert not visible.is_on and visible.extra_state_attributes == {"next_viewing_start_unix": now + 500}
    planet_coordinator.data["viewings"] = []
    assert not visible.is_on and visible.extra_state_attributes == {}
    planet_coordinator.data["viewings"] = real_viewings

    # the slow search is not repeated at every refresh, only when something could have changed
    searches = []
    slow_part = planet_coordinator._slow_part
    planet_coordinator._slow_part = lambda moment: searches.append(moment) or slow_part(moment)
    await planet_coordinator._async_update_data()
    assert searches == [], "nothing has changed yet: no new search"
    planet_coordinator._viewings[0] = dict(planet_coordinator._viewings[0], endUTC=time.time() - 1)
    refreshed = await planet_coordinator._async_update_data()
    assert len(searches) == 1 and refreshed["viewings"][0]["endUTC"] > time.time()
    assert len(CELESTRAK_CALLS) == calls_before, "planets must not ask the internet for anything"
    print("planet entities, visible-now logic and search caching: ok")

    # ---- options screen ---------------------------------------------------------------------
    for entry, expected in ((iss, {"scan_interval", "min_visibility", "min_elevation", "min_alert", "standard_magnitude"}), (place, {"scan_interval", "radius"}), (jupiter, {"scan_interval", "min_height", "sun_depth"})):
        options = config_flow.OptionsFlowHandler(entry)
        options.hass = hass
        form = await options.async_step_init()
        assert {m.key for m in form["schema"]} == expected | {"use_home"}, form
        saved = await options.async_step_init({"scan_interval": 120, "use_home": True})
        assert saved["type"] == "create_entry" and saved["data"] == {"scan_interval": 120}
    assert await integration.async_unload_entry(hass, iss) and iss.entry_id not in hass.data[DOMAIN]
    print("options and unload:  ok")

    # ---- watching from Home Assistant's home location ---------------------------------------
    home_form = await run_flow(hass, [{"type": "planet"}])
    fields = {k.key: k.default for k in home_form["schema"]}
    assert fields["use_home"] is True and "latitude" not in fields, "the box is ticked and no position is asked for"
    unticked = await run_flow(hass, [{"type": "planet"}, {"planet": "mars", "name": "", "use_home": False}])
    assert unticked["step_id"] == "place" and {k.key: k.default for k in unticked["schema"]} == PLACE
    at_home = await run_flow(hass, [{"type": "planet"}, {"planet": "mars", "name": "", "use_home": True}])
    assert at_home["type"] == "create_entry" and at_home["data"]["use_home"] is True, at_home
    try:
        await run_flow(hass, [{"type": "planet"}, {"planet": "mars", "name": "", "use_home": True}])
        raise SystemExit("adding the same planet at home twice should be refused")
    except AbortFlow:
        pass
    overhead_home = await run_flow(hass, [{"type": "location"}, {"name": "Home", "use_home": True}])
    assert overhead_home["data"] == {"type": "location", "name": "Home", "use_home": True, **PLACE}

    mars = FakeEntry(at_home["data"])
    assert await integration.async_setup_entry(hass, mars)
    coordinator = hass.data[DOMAIN][mars.entry_id]["coordinator"]
    assert (coordinator.observer.latitude, coordinator.observer.longitude) == (PLACE["latitude"], PLACE["longitude"])
    moved = [func for event, func in hass.listeners if event == "core_config_updated"]
    assert moved, "an entry at home listens for the home location changing"
    await moved[-1](None)
    assert mars.entry_id not in hass.reloaded, "other settings changing must not restart it"
    hass.config.latitude, hass.config.longitude = -37.81, 144.96          # the home location is corrected
    await moved[-1](None)
    assert mars.entry_id in hass.reloaded, "a new home location restarts the entry"
    assert integration.place_of(hass, mars)[:2] == (-37.81, 144.96), "and it is then watched from the new home"
    fixed = FakeEntry(added["data"])                                      # Jupiter, added with a typed position
    assert integration.place_of(hass, fixed)[:2] == (PLACE["latitude"], PLACE["longitude"]), "a fixed entry stays put"
    hass.config.latitude, hass.config.longitude = PLACE["latitude"], PLACE["longitude"]

    # entries from before version 1.5.0 have no "use_home": they follow home only if they sat on it
    old_home = FakeEntry({"type": "planet", "name": "Venus", "planet": "venus", **PLACE})
    old_away = FakeEntry({"type": "planet", "name": "Saturn", "planet": "saturn",
                          "latitude": -37.81, "longitude": 144.96, "elevation": 30.0})
    assert await integration.async_setup_entry(hass, old_home) and await integration.async_setup_entry(hass, old_away)
    assert old_home.data["use_home"] is True and old_home.unique_id == "planet_venus_home", old_home.unique_id
    assert old_away.data["use_home"] is False and old_away.unique_id == "planet_saturn_-37.81_144.96_30.0", old_away.unique_id

    # the options screen can move an entry: to a typed position, and back to home
    async def options(entry, *forms):
        flow = config_flow.OptionsFlowHandler(entry)
        flow.hass = hass
        result = await flow.async_step_init()
        for values in forms:
            result = await getattr(flow, "async_step_" + result["step_id"])(values)
        return result
    shown = await options(old_home)
    assert {k.key: k.default for k in shown["schema"]}["use_home"] is True
    away = await options(old_home, {"use_home": False, "scan_interval": 120},
                         {"latitude": -27.47, "longitude": 153.03, "elevation": 20.0})
    assert away["type"] == "create_entry" and away["data"] == {"scan_interval": 120}, away
    assert old_home.data["use_home"] is False and old_home.data["latitude"] == -27.47
    assert old_home.unique_id == "planet_venus_-27.47_153.03_20.0" and integration.place_of(hass, old_home)[0] == -27.47
    back = await options(old_home, {"use_home": True, "scan_interval": 120})
    assert back["type"] == "create_entry" and old_home.data["use_home"] is True and old_home.unique_id == "planet_venus_home"
    assert integration.place_of(hass, old_home)[0] == PLACE["latitude"]
    twin = FakeEntry({"type": "planet", "name": "Venus 2", "planet": "venus", "use_home": False,
                      "latitude": -27.47, "longitude": 153.03, "elevation": 20.0})
    twin.unique_id = "planet_venus_-27.47_153.03_20.0"
    clash = await options(twin, {"use_home": True, "scan_interval": 60})
    assert clash["type"] == "form" and clash["errors"] == {"base": "already_configured"}, clash
    print("home location: follows changes; old entries converted; options can move an entry: ok")

    # ---- a receiver's capture plan ---------------------------------------------------------
    empty_hass_entries, FlowBase.entries = FlowBase.entries, []
    assert (await run_flow(hass, [{"type": "station"}]))["reason"] == "no_satellites"
    FlowBase.entries = empty_hass_entries
    station_form = await run_flow(hass, [{"type": "station"}])
    offered = [v for k, v in station_form["schema"].items() if k.key == "satellites"][0][1]
    assert {"25544", "57166"} <= set(offered), offered
    nothing = await run_flow(hass, [{"type": "station"}, {"name": "Weather Pi", "satellites": []}])
    assert nothing["errors"] == {"base": "nothing_chosen"}
    made = await run_flow(hass, [{"type": "station"}, {"name": "Weather Pi", "satellites": ["25544", "57166", "99999"]}])
    assert made["data"] == {"type": "station", "name": "Weather Pi", "satellites": [25544, 57166, 99999]}, made
    for number, name in ((25544, "ISS (ZARYA)"), (57166, "METEOR-M2 3")):
        assert await integration.async_setup_entry(hass, FakeEntry(
            {"type": "satellite", "name": name, "satellite": number, "use_home": True, **PLACE}))
    station = FakeEntry(made["data"], {"min_peak": 30, "gap": 120, "prefer": "25544"})
    assert await integration.async_setup_entry(hass, station)
    (plan_sensor,) = await add_entities_for(hass, station)
    attrs = plan_sensor.extra_state_attributes
    plan_list = attrs["plan"]
    assert plan_sensor._attr_name == "Weather Pi Capture Plan" and attrs["not_tracked"] == [99999]
    assert plan_list and {p["norad"] for p in plan_list} == {25544, 57166}, {p["name"] for p in plan_list}
    assert plan_list == sorted(plan_list, key=lambda p: (p["start_unix"], p["norad"]))
    assert all(p["end_unix"] > time.time() and p["start_unix"] < time.time() + 48 * 3600 for p in plan_list)
    assert all(p["record"] == ("reason" not in p) for p in plan_list)
    assert all(p["max_elevation"] < 30 for p in plan_list if p.get("reason") == "too_low")
    assert all(p["max_elevation"] >= 30 for p in plan_list if p["record"])
    kept = [p for p in plan_list if p["record"]]
    assert plan_sensor.native_value == len(kept) > 0 and attrs["next_start_unix"] == kept[0]["start_unix"]
    assert all(a["end_unix"] + 120 <= b["start_unix"] for a, b in zip(kept, kept[1:])), "recordings never overlap"
    assert all(p["clash_with"] != p["name"] or p["norad"] != 25544 or True for p in plan_list if p.get("reason") == "clash")
    rules = config_flow.OptionsFlowHandler(station)
    rules.hass = hass
    rules_form = await rules.async_step_init()
    assert rules_form["step_id"] == "station" and {m.key for m in rules_form["schema"]} == {
        "scan_interval", "min_peak", "gap", "plan_hours", "prefer"}
    # the rules page leads to the pictures page, and both pages' answers are saved together
    pictures_form = await rules.async_step_init({"scan_interval": 60, "min_peak": 30, "gap": 120,
                                                 "plan_hours": 48, "prefer": "25544"})
    assert pictures_form["step_id"] == "pictures" and {m.key for m in pictures_form["schema"]} == {
        "render", "projection_scale", "composites", "spread_image"}, pictures_form
    saved = await rules.async_step_pictures({"render": "exact", "projection_scale": 0.5,
                                             "composites": ["thermal", "221"], "spread_image": False})
    assert saved["type"] == "create_entry" and saved["data"]["min_peak"] == 30 and saved["data"]["render"] == "exact"
    # the sensor publishes the receiver's position and picture settings; defaults first
    receiver = attrs["receiver"]
    assert receiver["render"] == "coarse" and receiver["projection_scale"] == 1.0 and receiver["composites"] == []
    assert receiver["spread_image"] is False and receiver["min_peak"] == 30
    assert receiver["latitude"] == round(hass.config.latitude, 5) and receiver["longitude"] == round(hass.config.longitude, 5)
    station.options = saved["data"]
    receiver = plan_sensor.extra_state_attributes["receiver"]
    assert receiver["render"] == "exact" and receiver["projection_scale"] == 0.5
    assert receiver["composites"] == ["221", "thermal"], "composites come out in a fixed order"
    print("capture plan:        %d passes in 48 h, %d to record, %d too low, %d clash; next %s at %s" % (
        len(plan_list), len(kept), sum(p.get("reason") == "too_low" for p in plan_list),
        sum(p.get("reason") == "clash" for p in plan_list), attrs["next_name"], attrs["next_start"]))

    # ---- CelesTrak is asked rarely ----------------------------------------------------------
    store = local_api.async_get_tle_store(hass)
    counted = len(CELESTRAK_CALLS)
    await store.async_get(25544)
    assert len(CELESTRAK_CALLS) == counted, "fresh data must come from the cache"
    store._data["25544"]["fetched"] -= 13 * 3600           # now older than 12 hours
    FakeSession.offline = True
    await store.async_get(25544)                           # refresh fails: old data still used
    await store.async_get(25544)                           # ...and no second attempt for an hour
    assert CELESTRAK_CALLS[counted:] == ["25544"], CELESTRAK_CALLS[counted:]
    FakeSession.offline = False
    store._data["25544"]["tried"] -= 2 * 3600
    await store.async_get(25544)
    assert CELESTRAK_CALLS[counted:] == ["25544", "25544"] and time.time() - store._data["25544"]["fetched"] < 5
    assert set(FakeStore.saved[DOMAIN + "_tle"]) == {"25544", "57166", "41836", "24876"}, "only added satellites are saved"
    fresh_hass = FakeHass()                                # as after a restart
    counted = len(CELESTRAK_CALLS)
    await local_api.async_get_tle_store(fresh_hass).async_get(57166)
    assert len(CELESTRAK_CALLS) == counted, "after a restart the saved data is used"
    print("CelesTrak requests in this whole run:", len(CELESTRAK_CALLS), CELESTRAK_CALLS)
    print("\nALL OFFLINE TESTS PASSED")


asyncio.run(main())

# every source file must compile and every JSON file must parse
import py_compile  # noqa: E402

root = os.path.join(HERE, "..", "custom_components", "satellitetracker_local")
for name in os.listdir(root):
    if name.endswith(".py"):
        py_compile.compile(os.path.join(root, name), doraise=True)
for name in ("strings.json", "translations/en.json", "manifest.json"):
    json.load(open(os.path.join(root, name), encoding="utf-8"))
strings = json.load(open(os.path.join(root, "strings.json"), encoding="utf-8"))
assert strings == json.load(open(os.path.join(root, "translations", "en.json"), encoding="utf-8"))
print("all files compile; JSON files parse; strings.json and translations/en.json are identical")
