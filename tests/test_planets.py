"""Test of the planet maths (planets.py) on its own. No network, no Home Assistant.

    python tests/test_planets.py

Two parts:
  1. Directions, distances and brightness are compared with figures saved from NASA JPL's
     Horizons service (tests/planets_horizons.json: seven planets, eleven moments from 2026 to
     2046, seen from Sydney).
  2. Viewings and rise/set times are checked against their own definitions.
"""
import json
import math
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE = os.path.join(HERE, "..", "custom_components", "satellitetracker_local")

# Load the two maths files without the Home Assistant parts of the package.
package = types.ModuleType("satellitetracker_local")
package.__path__ = [PACKAGE]
sys.modules["satellitetracker_local"] = package
from satellitetracker_local import orbit, planets  # noqa: E402

# How far from Horizons the answers may be. JPL quotes the orbit table as good to 0.2 degree;
# the brightness formulae are older than the ones Horizons uses and differ by up to 0.25.
DIRECTION_LIMIT = 0.25         # degrees
MAGNITUDE_LIMIT = 0.35
DISTANCE_LIMIT = 0.02          # AU


def compare_with_horizons() -> None:
    with open(os.path.join(HERE, "planets_horizons.json")) as f:
        saved = json.load(f)
    observer = orbit.Observer(*saved["place"])
    assert set(saved["planets"]) == set(planets.PLANET_NAMES)

    print("planet     worst direction   worst brightness   worst distance")
    for name, rows in saved["planets"].items():
        worst_direction = worst_magnitude = worst_distance = 0.0
        for row in rows:
            sky = planets.observe(name, observer, row["unix"])
            d_azimuth = (sky.azimuth - row["az"] + 180.0) % 360.0 - 180.0
            d_height = sky.elevation - row["el"]
            # a step in azimuth covers less sky the higher up it is
            apart = math.hypot(d_azimuth * math.cos(math.radians(row["el"])), d_height)
            worst_direction = max(worst_direction, apart)
            worst_magnitude = max(worst_magnitude, abs(sky.magnitude - row["mag"]))
            worst_distance = max(worst_distance, abs(sky.distance_au - row["delta"]))
            assert abs(sky.elongation - row["sot"]) < DIRECTION_LIMIT, (name, row["unix"], sky.elongation, row["sot"])
            assert abs(sky.phase_angle - row["sto"]) < DIRECTION_LIMIT, (name, row["unix"], sky.phase_angle, row["sto"])
            # Horizons marks a planet that trails the Sun (evening sky) with "/T"
            assert sky.evening == (row["lead"] == "/T"), (name, row["unix"])
            assert abs(planets.elevation(name, observer, row["unix"]) - sky.elevation) < 1e-9
        print("%-9s  %6.3f deg        %5.2f mag          %.5f AU" % (
            name, worst_direction, worst_magnitude, worst_distance))
        assert worst_direction < DIRECTION_LIMIT, (name, worst_direction)
        assert worst_magnitude < MAGNITUDE_LIMIT, (name, worst_magnitude)
        assert worst_distance < DISTANCE_LIMIT, (name, worst_distance)


def check_viewings() -> None:
    sydney = orbit.Observer(-33.87, 151.21, 20.0)
    start = 1796100000.0                               # 1 December 2026
    min_elevation, sun_depth = 10.0, 6.0

    for name in planets.PLANET_NAMES:
        viewings = planets.find_viewings(name, sydney, start, count=3,
                                         min_elevation=min_elevation, sun_depth=sun_depth)
        assert len(viewings) == 3, (name, viewings)
        previous_end = start
        for viewing in viewings:
            assert previous_end <= viewing.start <= viewing.best <= viewing.end
            assert viewing.end - viewing.start < 86400, "a viewing cannot outlast the night"
            previous_end = viewing.end

            # the definition holds all the way through...
            for step in range(1, 20):
                t = viewing.start + (viewing.end - viewing.start) * step / 20.0
                assert planets.elevation(name, sydney, t) > min_elevation - 0.01, (name, t)
                assert orbit.sun_elevation(sydney, t) < -sun_depth + 0.01, (name, t)
                assert planets.elevation(name, sydney, t) <= viewing.max_elevation + 0.01
            # ...and stops holding just outside each end (unless the search began mid-viewing)
            for outside in ([viewing.start - 30.0] if viewing.start > start else []) + [viewing.end + 30.0]:
                too_low = planets.elevation(name, sydney, outside) < min_elevation
                too_light = orbit.sun_elevation(sydney, outside) > -sun_depth
                assert too_low or too_light, (name, outside)

        details = planets.viewing_details(name, sydney, viewings[0])
        assert details["duration"] == details["endUTC"] - details["startUTC"]
        assert details["startAzCompass"] in orbit.COMPASS and details["sky"] in ("evening", "morning", "all night")
        assert details["nakedEye"] == (name not in ("uranus", "neptune", "pluto"))
        print("%-8s next viewing lasts %5.1f h, highest %4.1f deg in the %s, magnitude %4.1f, %s sky" % (
            name, details["duration"] / 3600.0, details["maxEl"], details["bestAzCompass"],
            details["mag"], details["sky"]))

        # asking again from the middle of a viewing gives that same viewing, starting "now"
        middle = 0.5 * (viewings[0].start + viewings[0].end)
        again = planets.find_viewings(name, sydney, middle, count=1,
                                      min_elevation=min_elevation, sun_depth=sun_depth)[0]
        assert again.start == middle and abs(again.end - viewings[0].end) < 2.0

    # A stricter sky can only shorten a viewing; a lower limit can only lengthen it.
    usual = planets.find_viewings("jupiter", sydney, start, count=1)[0]
    darker = planets.find_viewings("jupiter", sydney, start, count=1, sun_depth=18.0)[0]
    lower = planets.find_viewings("jupiter", sydney, start, count=1, min_elevation=0.0)[0]
    assert darker.end - darker.start < usual.end - usual.start < lower.end - lower.start


def check_rise_and_set() -> None:
    sydney = orbit.Observer(-33.87, 151.21, 20.0)
    start = 1796100000.0
    for name in planets.PLANET_NAMES:
        rise, sett = planets.next_rise_and_set(name, sydney, start)
        assert rise is not None and sett is not None and rise != sett
        assert start < rise < start + 90000 and start < sett < start + 90000, "about once a day each"
        for moment in (rise, sett):
            assert abs(planets.elevation(name, sydney, moment) - planets.HORIZON_DIP) < 0.01
        assert planets.elevation(name, sydney, rise + 600) > planets.elevation(name, sydney, rise - 600)
        assert planets.elevation(name, sydney, sett + 600) < planets.elevation(name, sydney, sett - 600)

    # At 80 degrees north in December the Sun never rises, and a planet can stay down for days.
    far_north = orbit.Observer(80.0, 15.0, 0.0)
    assert orbit.sun_elevation(far_north, start) < 0
    for name in planets.PLANET_NAMES:
        planets.next_rise_and_set(name, far_north, start)          # must not fail; None is allowed
        planets.find_viewings(name, far_north, start, count=2, search_days=5)

    position = planets.position("venus", sydney, start)
    assert set(position) == {"azimuth", "compass", "elevation", "distance_au", "distance_km", "magnitude",
                             "naked_eye", "elongation", "sky", "illuminated"}
    assert -5.0 < position["magnitude"] < -3.5 and 0 <= position["illuminated"] <= 100
    assert position["elongation"] < 48.0, "Venus never strays further than that from the Sun"


if __name__ == "__main__":
    compare_with_horizons()
    check_viewings()
    check_rise_and_set()
    print("planets: all checks passed")
