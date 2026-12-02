"""The calculation engine as Home Assistant sees it.

Two classes:

TLEStore
    Holds the orbital elements ("TLE") of every tracked satellite. They come from CelesTrak,
    are saved to disk, and are refreshed at most twice a day per satellite, so CelesTrak is
    asked very rarely. One store is shared by all config entries.

LocalSatelliteAPI
    Answers the questions the entities need: where is this satellite now, and when are its
    next passes over this place? The answers use the same field names as the N2YO.com web
    service ("startUTC", "maxEl", "satlatitude", ...), because the entities were first written
    against that service. Everything is calculated here by orbit.py.
"""
from __future__ import annotations

import asyncio
import logging
import time

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.storage import Store

from . import orbit
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CELESTRAK_URL = "https://celestrak.org/NORAD/elements/gp.php"
USER_AGENT = "satellitetracker_local (Home Assistant custom integration)"
TLE_REFRESH = 12 * 3600        # ask CelesTrak again once the cached elements are this old
TLE_RETRY = 3600               # ...but after a failed attempt wait this long before retrying
TLE_STALE_WARNING = 14 * 86400  # elements older than this give noticeably wrong predictions
PASS_RECALC = 3 * 3600         # recalculate a satellite's pass list at least this often
PASS_DAYS = 10                 # how far ahead passes are calculated
SEARCH_LIMIT = 50              # most matches a name search will offer
STORAGE_VERSION = 1
DATA_TLE_STORE = "tle_store"


class SatelliteNotFound(ValueError):
    """CelesTrak has no elements for this catalogue number or name."""


class TooManyMatches(ValueError):
    """A name search matched more satellites than can sensibly be listed."""


def _parse_tle_text(text: str) -> list[dict]:
    """Split CelesTrak's reply into satellites. Each one is three lines: name, line 1, line 2."""
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    found = []
    for i in range(len(lines) - 2):
        if lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 ") and not lines[i].startswith(("1 ", "2 ")):
            found.append({"name": lines[i].strip(), "line1": lines[i + 1], "line2": lines[i + 2]})
    return found


class TLEStore:
    """Orbital elements for every tracked satellite, shared by all config entries."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_tle")
        self._data: dict[str, dict] | None = None      # catalogue number -> saved elements
        self._sats: dict[str, orbit.Satellite] = {}    # the same, ready for calculation
        self._found: dict[str, dict] = {}              # search results not (yet) added
        self._lock = asyncio.Lock()

    async def _load(self) -> None:
        if self._data is None:
            self._data = await self._store.async_load() or {}

    async def _ask_celestrak(self, **query: str) -> list[dict]:
        """One request to CelesTrak. Raises ConnectionError if it cannot be reached."""
        session = aiohttp_client.async_get_clientsession(self._hass)
        try:
            async with session.get(
                CELESTRAK_URL,
                params={**query, "FORMAT": "TLE"},
                headers={"User-Agent": USER_AGENT},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                text = await resp.text()
                status = resp.status
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ConnectionError(f"CelesTrak: {err}") from err
        if status != 200:
            raise ConnectionError(f"CelesTrak answered HTTP {status}")
        return _parse_tle_text(text)

    async def async_search(self, name: str) -> list[tuple[int, str]]:
        """Satellites whose name contains `name`, as (catalogue number, name), sorted by name.

        The elements that come back are remembered until Home Assistant restarts, so adding one
        of the matches straight afterwards does not need another request.
        """
        matches = await self._ask_celestrak(NAME=name)
        # Catalogue numbers above 99999 are written with a letter in a TLE; those are skipped.
        matches = [m for m in matches if m["line1"][2:7].strip().isdigit()]
        if not matches:
            raise SatelliteNotFound(f"no satellite is named like '{name}'")
        if len(matches) > SEARCH_LIMIT:
            raise TooManyMatches(f"{len(matches)} satellites match '{name}'")
        now = time.time()
        for match in matches:
            self._found[str(int(match["line1"][2:7]))] = {**match, "fetched": now}
        return sorted(((int(m["line1"][2:7]), m["name"]) for m in matches), key=lambda item: item[1])

    async def async_get(self, satid: int) -> orbit.Satellite:
        """The satellite, from the cache where possible.

        Raises SatelliteNotFound if CelesTrak does not know the number, ConnectionError if
        CelesTrak cannot be reached and nothing is cached, ValueError if the elements are bad.
        """
        key = str(int(satid))
        async with self._lock:
            await self._load()
            entry = self._data.get(key)
            now = time.time()
            if entry is None and key in self._found:   # just found by a search: keep it for good
                self._data[key] = entry = self._found.pop(key)
                await self._store.async_save(self._data)
            due = entry is None or (
                now - entry["fetched"] > TLE_REFRESH and now - entry.get("tried", 0) > TLE_RETRY
            )
            if due:
                try:
                    fresh = await self._ask_celestrak(CATNR=key)
                    if not fresh:
                        raise SatelliteNotFound(f"CelesTrak has no orbital elements for {satid}")
                except ConnectionError as err:
                    if entry is None:
                        raise
                    # Keep working from the saved elements and try again in an hour.
                    entry["tried"] = now
                    age = now - entry["fetched"]
                    log = _LOGGER.warning if age > TLE_STALE_WARNING else _LOGGER.debug
                    log("Could not refresh orbit data for %s (%s); using data %.1f days old", satid, err, age / 86400)
                else:
                    self._data[key] = entry = {**fresh[0], "fetched": now}
                    self._sats.pop(key, None)
                    await self._store.async_save(self._data)
            if key not in self._sats:
                self._sats[key] = orbit.Satellite(entry["line1"], entry["line2"], entry["name"])
            return self._sats[key]

    def known(self) -> list[orbit.Satellite]:
        """Satellites loaded this session (used for the "overhead" sensor)."""
        return list(self._sats.values())

    def info(self, satid: int) -> dict | None:
        """The saved elements for a satellite, if any."""
        return (self._data or {}).get(str(int(satid)))


def async_get_tle_store(hass: HomeAssistant) -> TLEStore:
    """The one shared store, created on first use."""
    data = hass.data.setdefault(DOMAIN, {})
    if DATA_TLE_STORE not in data:
        data[DATA_TLE_STORE] = TLEStore(hass)
    return data[DATA_TLE_STORE]


def _compute_passes(sat: orbit.Satellite, observer: orbit.Observer, start: float, days: float,
                    standard_magnitude: float | None) -> dict:
    """All passes for the coming days. Runs in a background thread; takes about 0.2 seconds."""
    passes = orbit.find_passes(sat, observer, start, days)
    radio = [orbit.radio_pass(sat, observer, p) for p in passes]
    visual = [v for v in (orbit.visual_pass(sat, observer, p, standard_magnitude=standard_magnitude)
                          for p in passes) if v is not None]
    return {"radio": radio, "visual": visual}


class LocalSatelliteAPI:
    """Positions and passes for one observer's location.

    `standard_magnitude` is the user's own brightness figure for the satellite this entry
    tracks. Without one, the small built-in table in orbit.py is used; a satellite that is in
    neither gets no brightness estimate.
    """

    def __init__(self, hass: HomeAssistant, latitude: float, longitude: float, altitude: float,
                 standard_magnitude: float | None = None) -> None:
        self._hass = hass
        self._standard_magnitude = standard_magnitude
        self._tle = async_get_tle_store(hass)
        self._observer = orbit.Observer(latitude, longitude, altitude or 0.0)
        self._passes: dict[int, dict] = {}             # catalogue number -> cached pass lists

    def _info(self, satid: int, sat: orbit.Satellite) -> dict:
        return {"satid": int(satid), "satname": sat.name, "transactionscount": 0}

    async def get_TLE(self, id: int) -> dict:  # noqa: N802 - name kept from the N2YO client
        """The satellite's name and raw orbital elements."""
        sat = await self._tle.async_get(id)
        raw = self._tle.info(id)
        return {"info": self._info(id, sat), "tle": f"{raw['line1']}\r\n{raw['line2']}"}

    async def get_positions(self, id: int, seconds: int, **_) -> dict:
        """Where the satellite is now, and for each of the following `seconds` seconds."""
        sat = await self._tle.async_get(id)
        now = int(time.time())
        count = max(1, min(int(seconds), 300))
        return {
            "info": self._info(id, sat),
            "positions": [orbit.position(sat, self._observer, now + i) for i in range(count)],
        }

    async def _pass_lists(self, id: int) -> dict:
        """The cached pass lists, recalculated when the elements change or every few hours."""
        sat = await self._tle.async_get(id)
        now = time.time()
        cached = self._passes.get(id)
        if cached is None or cached["epoch"] != sat.epoch or now - cached["computed"] > PASS_RECALC:
            brightness = self._standard_magnitude
            if brightness is None:
                brightness = orbit.STANDARD_MAGNITUDES.get(int(id))
            lists = await self._hass.async_add_executor_job(
                _compute_passes, sat, self._observer, now, PASS_DAYS, brightness)
            cached = self._passes[id] = {"epoch": sat.epoch, "computed": now, **lists}
        return cached

    async def get_visualpasses(self, id: int, days: int, min_visibility: int, **_) -> list[dict]:
        """Upcoming passes visible by eye for at least `min_visibility` seconds."""
        cached = await self._pass_lists(id)
        now = time.time()
        limit = now + min(days, PASS_DAYS) * 86400
        return [dict(p) for p in cached["visual"]
                if p["endUTC"] > now and p["startUTC"] < limit and p["duration"] >= min_visibility]

    async def get_radiopasses(self, id: int, days: int, min_elevation: int, **_) -> list[dict]:
        """Upcoming passes that peak at `min_elevation` degrees or higher."""
        cached = await self._pass_lists(id)
        now = time.time()
        limit = now + min(days, PASS_DAYS) * 86400
        return [dict(p) for p in cached["radio"]
                if p["endUTC"] > now and p["startUTC"] < limit and p["maxEl"] >= min_elevation]

    async def get_above(self, search_radius: int = 90, **_) -> list[dict]:
        """Tracked satellites within `search_radius` degrees of straight up, right now."""
        now = time.time()
        above = []
        for sat in self._tle.known():
            try:
                elevation = self._observer.elevation(sat, now)
                if elevation < 90.0 - float(search_radius):
                    continue
                lat, lon, alt = sat.subpoint(now)
            except ValueError:                         # this satellite's orbit model has broken down
                continue
            above.append({
                "satid": int(sat.satnum) if sat.satnum.isdigit() else sat.satnum,
                "satname": sat.name,
                "intDesignator": sat.intl_designator,
                "satlat": round(lat, 4), "satlng": round(lon, 4), "satalt": round(alt, 2),
            })
        return above
