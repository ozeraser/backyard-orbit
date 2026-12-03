"""Planet maths for the Satellite Tracker. No network and no third-party packages.

What this file does
-------------------
Given a planet's name and a place on the ground, it works out:

* which way to look to see the planet, and how far away it is     -> observe
* how bright it looks                                              -> magnitude
* when it can next be seen: up in the sky while the sky is dark    -> find_viewings
* when it next rises and sets                                      -> next_rise_and_set

How a planet's position is found
--------------------------------
Planets are far simpler than satellites: nothing drags on them and they are a long way from
anything that could disturb them quickly. Each one moves round the Sun on an ellipse that
changes only very slowly, so six numbers (the size, shape and tilt of the ellipse, and where
the planet is on it) plus how fast each number drifts per century are enough.

    1. work out the six numbers for the moment asked about
    2. find where the planet is on its ellipse (Kepler's equation)
    3. do the same for the Earth, and subtract: that is the planet as seen from the Earth
    4. turn that into a compass direction and a height above the horizon for the observer

Where the numbers and equations come from
-----------------------------------------
* Positions: E. M. Standish, "Keplerian Elements for Approximate Positions of the Major
  Planets", NASA JPL Solar System Dynamics, https://ssd.jpl.nasa.gov/planets/approx_pos.html
  (the table for the years 1800 to 2050, read December 2026). JPL quotes its accuracy as better
  than 0.2 degree for every planet in that period, which changes a rise or set time by under a
  minute. It is not meant for pointing a telescope at high magnification.
* Brightness: the Astronomical Almanac's formulae as printed in Jean Meeus, "Astronomical
  Algorithms" (2nd edition), chapter 41, with Saturn's ring tilt from chapter 45.
* tests/test_planets.py compares the results with NASA JPL's Horizons service.

Words used below
----------------
    AU              astronomical unit: the average Earth-Sun distance, about 150 million km
    ecliptic        the plane of the Earth's orbit; the planets all stay close to it
    elongation      the angle in the sky between the planet and the Sun. Small = lost in the
                    Sun's glare; near 180 = opposite the Sun and up all night
    phase angle     the angle at the planet between the Sun and the Earth. 0 = we see its fully
                    lit face; Venus and Mercury can show a thin crescent (large phase angle)
    magnitude       brightness on the astronomers' scale, where SMALLER means BRIGHTER: Venus is
                    about -4, the faintest star the eye can see about 6
"""
from __future__ import annotations

import math
from typing import NamedTuple

from .orbit import DEG, TWOPI, Observer, _AU_KM, _bisect, _maximise, compass, gmst, julian_date, sun_elevation

# =============================================================================================
#  The orbits
# =============================================================================================
#
# JPL's table, copied as published. For each planet the first row is the value at the start of
# the year 2000 and the second row is how much it changes per century.
#
#   a      size of the ellipse (half its long axis), AU
#   e      eccentricity: 0 is a circle, larger is more stretched
#   I      tilt of the orbit against the ecliptic, degrees
#   L      mean longitude: where the planet would be if it moved at a steady speed, degrees
#   peri   longitude of perihelion: the direction of the orbit's closest point to the Sun, degrees
#   node   longitude of the ascending node: where the orbit crosses the ecliptic going north, degrees
#
# "earth" is really the balance point of the Earth and Moon. The Earth itself is never more than
# 4,700 km from it, which is too small to matter here.

class Orbit(NamedTuple):
    a: float
    e: float
    I: float
    L: float
    peri: float
    node: float


#                          a            e            I             L             peri          node
ORBITS = {
    "mercury": (Orbit(0.38709927, 0.20563593, 7.00497902, 252.25032350, 77.45779628, 48.33076593),
                Orbit(0.00000037, 0.00001906, -0.00594749, 149472.67411175, 0.16047689, -0.12534081)),
    "venus":   (Orbit(0.72333566, 0.00677672, 3.39467605, 181.97909950, 131.60246718, 76.67984255),
                Orbit(0.00000390, -0.00004107, -0.00078890, 58517.81538729, 0.00268329, -0.27769418)),
    "earth":   (Orbit(1.00000261, 0.01671123, -0.00001531, 100.46457166, 102.93768193, 0.0),
                Orbit(0.00000562, -0.00004392, -0.01294668, 35999.37244981, 0.32327364, 0.0)),
    "mars":    (Orbit(1.52371034, 0.09339410, 1.84969142, -4.55343205, -23.94362959, 49.55953891),
                Orbit(0.00001847, 0.00007882, -0.00813131, 19140.30268499, 0.44441088, -0.29257343)),
    "jupiter": (Orbit(5.20288700, 0.04838624, 1.30439695, 34.39644051, 14.72847983, 100.47390909),
                Orbit(-0.00011607, -0.00013253, -0.00183714, 3034.74612775, 0.21252668, 0.20469106)),
    "saturn":  (Orbit(9.53667594, 0.05386179, 2.48599187, 49.95424423, 92.59887831, 113.66242448),
                Orbit(-0.00125060, -0.00050991, 0.00193609, 1222.49362201, -0.41897216, -0.28867794)),
    "uranus":  (Orbit(19.18916464, 0.04725744, 0.77263783, 313.23810451, 170.95427630, 74.01692503),
                Orbit(-0.00196176, -0.00004397, -0.00242939, 428.48202785, 0.40805281, 0.04240589)),
    "neptune": (Orbit(30.06992276, 0.00859048, 1.77004347, -55.12002969, 44.96476227, 131.78422574),
                Orbit(0.00026291, 0.00005105, 0.00035372, 218.45945325, -0.32241464, -0.00508664)),
    # Pluto is from the earlier edition of the same table (Standish 1992, valid 1800-2050); the
    # current JPL page lists the eight planets only.
    "pluto":   (Orbit(39.48211675, 0.24882730, 17.14001206, 238.92903833, 224.06891629, 110.30393684),
                Orbit(-0.00031596, 0.00005170, 0.00004818, 145.20780515, -0.04062942, -0.01183482)),
}

# The planets that can be watched, in order from the Sun, with the names shown to the user.
PLANET_NAMES = {
    "mercury": "Mercury",
    "venus": "Venus",
    "mars": "Mars",
    "jupiter": "Jupiter",
    "saturn": "Saturn",
    "uranus": "Uranus",
    "neptune": "Neptune",
    "pluto": "Pluto (I want to believe)",   # a dwarf planet since 2006; needs a big telescope
}

NAKED_EYE_LIMIT = 5.0          # magnitude of the faintest thing the eye picks out easily. A perfect
                               # dark sky allows about 6, but Uranus (5.3 to 5.9) is not something
                               # anyone spots without knowing exactly where to look
HORIZON_DIP = -0.57            # degrees: the air bends light, so a planet is seen to rise
                               # when it is really still this far below the horizon
_LIGHT_AU_PER_SECOND = 299792.458 / _AU_KM
_CLOCK_OFFSET = 69.184         # seconds: the planets' smooth time scale is this far ahead of UTC


def _centuries(unix: float) -> float:
    """Centuries since the start of the year 2000, the time unit JPL's table uses."""
    return (julian_date(unix + _CLOCK_OFFSET) - 2451545.0) / 36525.0


def heliocentric(body: str, unix: float) -> tuple[float, float, float]:
    """Where a planet is relative to the Sun, in AU, in the ecliptic frame of the year 2000.

    x points at the place among the stars where the Sun appears at the March equinox, z points
    out of the plane of the Earth's orbit (north), y completes the set.
    """
    start, per_century = ORBITS[body]
    t = _centuries(unix)

    # Step 1: the six numbers at this moment.
    a = start.a + per_century.a * t
    e = start.e + per_century.e * t
    tilt = (start.I + per_century.I * t) * DEG
    mean_longitude = start.L + per_century.L * t
    peri = start.peri + per_century.peri * t
    node = (start.node + per_century.node * t) * DEG

    # Step 2: where the planet is on its ellipse.
    # The "mean anomaly" is the angle from the closest point if the planet moved at a steady
    # speed. It does not: it speeds up near the Sun. Kepler's equation,
    #     eccentric_anomaly - e * sin(eccentric_anomaly) = mean_anomaly,
    # corrects for that. It cannot be solved directly, so start with a guess and improve it.
    mean_anomaly = ((mean_longitude - peri + 180.0) % 360.0 - 180.0) * DEG
    eccentric_anomaly = mean_anomaly + e * math.sin(mean_anomaly)
    for _ in range(12):
        correction = ((mean_anomaly - eccentric_anomaly + e * math.sin(eccentric_anomaly))
                      / (1.0 - e * math.cos(eccentric_anomaly)))
        eccentric_anomaly += correction
        if abs(correction) < 1e-12:
            break

    # The planet's position in the plane of its own orbit: x towards the closest point.
    px = a * (math.cos(eccentric_anomaly) - e)
    py = a * math.sqrt(1.0 - e * e) * math.sin(eccentric_anomaly)

    # Step 2b: turn that plane into place: first by the direction of the closest point, then
    # by the orbit's tilt, then by where the orbit crosses the ecliptic.
    arg_peri = peri * DEG - node
    cw, sw = math.cos(arg_peri), math.sin(arg_peri)
    co, so = math.cos(node), math.sin(node)
    ci, si = math.cos(tilt), math.sin(tilt)
    return (
        (cw * co - sw * so * ci) * px + (-sw * co - cw * so * ci) * py,
        (cw * so + sw * co * ci) * px + (-sw * so + cw * co * ci) * py,
        (sw * si) * px + (cw * si) * py,
    )


# =============================================================================================
#  The view from the ground
# =============================================================================================

class Sky(NamedTuple):
    """A planet as seen by one observer at one moment."""
    azimuth: float             # compass direction, degrees clockwise from north
    elevation: float           # height above the horizon, degrees (negative = below it)
    distance_au: float         # distance from the Earth
    sun_distance_au: float     # distance of the planet from the Sun
    elongation: float          # angle between the planet and the Sun in the sky, degrees
    evening: bool              # True: east of the Sun, so it sets after the Sun (evening sky)
    phase_angle: float         # angle at the planet between the Sun and the Earth, degrees
    illuminated: float         # share of the disc that is lit, 0 to 1
    magnitude: float           # brightness; smaller = brighter


def _geocentric(body: str, unix: float):
    """The planet relative to the Earth, and the Earth and planet relative to the Sun (AU).

    Light from the planet takes minutes to hours to arrive, so we see it where it WAS when
    the light left. Two rounds are enough to settle how long ago that was.
    """
    earth = heliocentric("earth", unix)
    light_time = 0.0
    for _ in range(2):
        planet = heliocentric(body, unix - light_time)
        offset = (planet[0] - earth[0], planet[1] - earth[1], planet[2] - earth[2])
        distance = math.sqrt(offset[0] ** 2 + offset[1] ** 2 + offset[2] ** 2)
        light_time = distance / _LIGHT_AU_PER_SECOND
    return offset, distance, earth, planet


def _to_earth_fixed(ecliptic_2000: tuple[float, float, float], unix: float) -> tuple[float, float, float]:
    """Turn a direction in the year-2000 ecliptic frame into the frame that spins with the Earth.

    Three turns:
      a. the Earth's axis slowly wobbles like a top (once round in 26,000 years), which slides
         the starting line of the frame along the ecliptic by about 1.4 degrees a century;
      b. the Earth's axis is tilted about 23.4 degrees from the ecliptic;
      c. the Earth has turned on its axis by the sidereal time.
    """
    t = _centuries(unix)
    x, y, z = ecliptic_2000

    wobble = (5028.796195 * t + 1.1054348 * t * t) / 3600.0 * DEG
    c, s = math.cos(wobble), math.sin(wobble)
    x, y = c * x - s * y, s * x + c * y

    tilt = (23.439291 - 0.0130042 * t) * DEG
    c, s = math.cos(tilt), math.sin(tilt)
    y, z = c * y - s * z, s * y + c * z

    turned = gmst(unix)
    c, s = math.cos(turned), math.sin(turned)
    return (c * x + s * y, -s * x + c * y, z)


def _angle(opposite: float, side_1: float, side_2: float) -> float:
    """The angle, in degrees, facing the side `opposite` in a triangle (the cosine rule)."""
    cosine = (side_1 * side_1 + side_2 * side_2 - opposite * opposite) / (2.0 * side_1 * side_2)
    return math.acos(max(-1.0, min(1.0, cosine))) / DEG


def elevation(body: str, observer: Observer, unix: float) -> float:
    """How high the planet is above the horizon, in degrees (negative = below)."""
    offset, _, _, _ = _geocentric(body, unix)
    earth_fixed = _to_earth_fixed(offset, unix)
    return observer.look(tuple(part * _AU_KM for part in earth_fixed))[1]


def observe(body: str, observer: Observer, unix: float) -> Sky:
    """Everything about how the planet looks to the observer at this moment."""
    offset, distance, earth, planet = _geocentric(body, unix)
    earth_fixed = _to_earth_fixed(offset, unix)
    azimuth, height, _ = observer.look(tuple(part * _AU_KM for part in earth_fixed))

    earth_sun = math.sqrt(earth[0] ** 2 + earth[1] ** 2 + earth[2] ** 2)
    planet_sun = math.sqrt(planet[0] ** 2 + planet[1] ** 2 + planet[2] ** 2)
    elongation = _angle(planet_sun, earth_sun, distance)
    phase = _angle(earth_sun, planet_sun, distance)

    # East or west of the Sun? Compare the planet's direction with the Sun's (the Sun is in
    # the opposite direction to where the Earth is from the Sun) round the ecliptic.
    planet_longitude = math.atan2(offset[1], offset[0])
    sun_longitude = math.atan2(-earth[1], -earth[0])
    evening = (planet_longitude - sun_longitude) % TWOPI < math.pi

    ring_tilt = _saturn_ring_tilt(offset, unix) if body == "saturn" else 0.0
    return Sky(
        azimuth=azimuth,
        elevation=height,
        distance_au=distance,
        sun_distance_au=planet_sun,
        elongation=elongation,
        evening=evening,
        phase_angle=phase,
        illuminated=(1.0 + math.cos(phase * DEG)) / 2.0,
        magnitude=magnitude(body, planet_sun, distance, phase, ring_tilt),
    )


# =============================================================================================
#  Brightness
# =============================================================================================

def _saturn_ring_tilt(offset: tuple[float, float, float], unix: float) -> float:
    """How far Saturn's rings are tipped towards the Earth, in degrees (0 = edge-on).

    Open rings reflect a lot of light: Saturn is about a magnitude brighter with the rings
    wide open than with them edge-on. The ring plane's own tilt and direction are from Meeus
    chapter 45; they are measured in the ecliptic frame of the present day.
    """
    t = _centuries(unix)
    wobble = (5028.796195 * t + 1.1054348 * t * t) / 3600.0 * DEG       # see _to_earth_fixed
    longitude = math.atan2(offset[1], offset[0]) + wobble
    latitude = math.atan2(offset[2], math.hypot(offset[0], offset[1]))
    ring_tilt = (28.075216 - 0.012998 * t + 0.000004 * t * t) * DEG
    ring_node = (169.508470 + 1.394681 * t + 0.000412 * t * t) * DEG
    sine = (math.sin(ring_tilt) * math.cos(latitude) * math.sin(longitude - ring_node)
            - math.cos(ring_tilt) * math.sin(latitude))
    return math.asin(max(-1.0, min(1.0, sine))) / DEG


def magnitude(body: str, sun_distance_au: float, distance_au: float, phase_angle: float,
              ring_tilt: float = 0.0) -> float:
    """How bright the planet looks (smaller = brighter).

    Every planet gets fainter with distance from the Sun (less light reaches it) and from the
    Earth (less of it reaches us): five magnitudes for every ten times. On top of that each
    planet has its own base brightness and its own way of dimming as we see less of its lit
    side. The figures are the Astronomical Almanac's, from Meeus chapter 41.
    """
    distance_term = 5.0 * math.log10(sun_distance_au * distance_au)
    p = phase_angle
    if body == "mercury":
        return -0.42 + distance_term + 0.0380 * p - 0.000273 * p * p + 0.000002 * p ** 3
    if body == "venus":
        return -4.40 + distance_term + 0.0009 * p + 0.000239 * p * p - 0.00000065 * p ** 3
    if body == "mars":
        return -1.52 + distance_term + 0.016 * p
    if body == "jupiter":
        return -9.40 + distance_term + 0.005 * p
    if body == "saturn":
        # The Almanac's formula uses a slightly different angle from the phase angle for the
        # 0.044 term (the difference in longitude of the Sun and Earth as seen from Saturn).
        # The two never differ by more than a fraction of a degree, so the phase angle is used.
        tip = math.sin(abs(ring_tilt) * DEG)
        return -8.88 + distance_term + 0.044 * p - 2.60 * tip + 1.25 * tip * tip
    if body == "uranus":
        return -7.19 + distance_term
    if body == "neptune":
        return -6.87 + distance_term
    if body == "pluto":
        return -1.00 + distance_term
    raise KeyError(body)


# =============================================================================================
#  Viewings: when is the planet up while the sky is dark?
# =============================================================================================

class Viewing(NamedTuple):
    """One stretch of time when the planet can be seen. Times are unix seconds."""
    start: float
    best: float                # when it is highest during the stretch
    end: float
    max_elevation: float


VIEWING_STEP = 300.0           # seconds between looks when searching; shorter viewings can be missed
VIEWING_SEARCH_DAYS = 200      # give up looking this far ahead. Mercury never strays far from the
                               # Sun and can go three months without one good viewing


def find_viewings(body: str, observer: Observer, start: float, count: int = 3,
                  min_elevation: float = 10.0, sun_depth: float = 6.0,
                  search_days: float = VIEWING_SEARCH_DAYS) -> list[Viewing]:
    """The next `count` viewings from `start`, soonest first. One in progress is included.

    A viewing is a stretch of time when both of these hold:
        the planet is at least `min_elevation` degrees above the horizon, and
        the Sun is at least `sun_depth` degrees below it (6 = the end of civil twilight,
        when the brightest stars and planets are out; 12 or 18 for a properly dark sky).

    Near the poles in summer the sky may never get that dark: the list is then short or empty.
    """
    def margin(t: float) -> float:
        """Positive while the planet can be seen. The smaller of 'how much darker than needed'
        and 'how much higher than needed'; the Sun is checked first because it is cheaper."""
        dark_by = -sun_depth - sun_elevation(observer, t)
        if dark_by <= 0.0:
            return dark_by
        return min(dark_by, elevation(body, observer, t) - min_elevation)

    def finish(begin: float, end: float) -> Viewing:
        best = _maximise(lambda t: elevation(body, observer, t), begin, end, tolerance=5.0)
        # the highest point may be right at one end, e.g. a planet already sinking at dusk
        best = max((begin, best, end), key=lambda t: elevation(body, observer, t))
        return Viewing(begin, best, end, elevation(body, observer, best))

    viewings: list[Viewing] = []
    t, last = start, start + search_days * 86400.0
    showing = margin(t) > 0.0
    began = start if showing else None                 # already under way: it "starts" now
    while t < last and len(viewings) < count:
        t_next = t + VIEWING_STEP
        showing_next = margin(t_next) > 0.0
        if showing_next != showing:
            edge = _bisect(margin, t, t_next, tolerance=1.0)
            if showing_next:
                began = edge
            else:
                viewings.append(finish(began, edge))
                began = None
        t, showing = t_next, showing_next
    return viewings


def viewing_details(body: str, observer: Observer, viewing: Viewing) -> dict:
    """A viewing with the directions to look and the brightness, ready for a sensor."""
    at_start = observe(body, observer, viewing.start)
    at_best = observe(body, observer, viewing.best)
    at_end = observe(body, observer, viewing.end)
    if at_best.elongation > 150.0:
        sky = "all night"                              # near opposite the Sun
    else:
        sky = "evening" if at_best.evening else "morning"
    start, best, end = (int(round(moment)) for moment in viewing[:3])     # whole seconds
    return {
        "startUTC": start,
        "bestUTC": best,
        "endUTC": end,
        "duration": end - start,
        "maxEl": round(viewing.max_elevation, 1),
        "startAz": round(at_start.azimuth, 1),
        "startAzCompass": compass(at_start.azimuth),
        "startEl": round(at_start.elevation, 1),
        "bestAz": round(at_best.azimuth, 1),
        "bestAzCompass": compass(at_best.azimuth),
        "endAz": round(at_end.azimuth, 1),
        "endAzCompass": compass(at_end.azimuth),
        "endEl": round(at_end.elevation, 1),
        "mag": round(at_best.magnitude, 1),
        "nakedEye": at_best.magnitude <= NAKED_EYE_LIMIT,
        "elongation": round(at_best.elongation, 1),
        "sky": sky,
    }


def next_rise_and_set(body: str, observer: Observer, start: float,
                      search_days: float = 2.0) -> tuple[float | None, float | None]:
    """The next time the planet rises and the next time it sets, as unix seconds.

    Either can be None: near the poles a planet can stay up, or stay down, for days.
    """
    def above(t: float) -> float:
        return elevation(body, observer, t) - HORIZON_DIP

    rise = sett = None
    step = 600.0
    t, last = start, start + search_days * 86400.0
    up = above(t) > 0.0
    while t < last and (rise is None or sett is None):
        up_next = above(t + step) > 0.0
        if up_next != up:
            edge = _bisect(above, t, t + step, tolerance=1.0)
            if up_next and rise is None:
                rise = edge
            elif not up_next and sett is None:
                sett = edge
        t, up = t + step, up_next
    return rise, sett


def position(body: str, observer: Observer, unix: float) -> dict:
    """Where the planet is right now for the observer, ready for a sensor."""
    sky = observe(body, observer, unix)
    return {
        "azimuth": round(sky.azimuth, 1),
        "compass": compass(sky.azimuth),
        "elevation": round(sky.elevation, 1),
        "distance_au": round(sky.distance_au, 4),
        "distance_km": int(round(sky.distance_au * _AU_KM, -3)),
        "magnitude": round(sky.magnitude, 1),
        "naked_eye": sky.magnitude <= NAKED_EYE_LIMIT,
        "elongation": round(sky.elongation, 1),
        "sky": "evening" if sky.evening else "morning",
        "illuminated": int(round(sky.illuminated * 100.0)),
    }
