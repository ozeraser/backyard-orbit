![Backyard Orbit: satellites and planets from your own backyard](docs/banner.png)

# Backyard Orbit

*Formerly "Satellite Tracker Local". The name changed in version 1.4.0; nothing else did. The folder is
still `custom_components/satellitetracker_local` and your entities keep their IDs, so updating needs no
changes on your side.*

A Home Assistant integration that tells you when satellites pass over you and where they are
right now. Everything is calculated on your own Home Assistant: there is no account, no API key
and no request limit.

- **Pass predictions** for any satellite: rise time, peak height, set time and compass directions.
- **Visible passes**: the ones you could actually see, when the satellite is sunlit and your sky is dark.
- **A 10-minute warning** before a good pass, for automations.
- **A map tracker** showing the point on the ground below the satellite.
- **Low and high orbits**: the ISS and weather satellites, and also GPS and geostationary satellites.
- **Planets**: when each planet can next be seen from your place, which way to look and how bright it is.

## How it works

Satellite operators and trackers publish each satellite's orbit as a short block of numbers
called a TLE. This integration downloads those from [CelesTrak](https://celestrak.org), saves
them, and refreshes each one at most twice a day. All the rest is maths done locally, using the
standard SGP4 orbit model.

The only thing sent to the internet is the catalogue number or name of a satellite you add.
Your location never leaves your Home Assistant.

## Installing

### From the Home Assistant Marketplace

1. Open **Marketplace** in the Home Assistant sidebar.
2. Press **Add from link** (top right).
3. Paste `https://github.com/ozeraser/backyard-orbit` and press **Add**.
4. Search the Marketplace for **Backyard Orbit** and open it.
5. Press **Install**, then confirm. It is ready straight away; no restart is needed.
6. Press **Set up** to add your first satellite.

To add more satellites later, go to **Settings -> Devices & services -> Backyard Orbit**
and press **Add entry**.

### With HACS

Add this repository as a custom repository of type *Integration*, install
**Backyard Orbit**, and restart Home Assistant. Then go to
**Settings -> Devices & services -> Add integration** and choose **Backyard Orbit**.

### By hand

Copy the `custom_components/satellitetracker_local` folder into the `custom_components` folder
of your Home Assistant configuration, restart Home Assistant, and add the integration as above.

### If you also have the original Satellite Tracker (N2YO) installed

The two can run side by side. Entities for a satellite that both track get `_2` added to their
IDs here, because the names collide. Remove the satellite from the original to avoid that.

## Adding a satellite

Type part of its name (`ISS`, `Meteor`, `Himawari`) or its NORAD catalogue number
(`25544` is the ISS). If several satellites match, you pick one from a list.

**Where you watch from.** The box "Use Home Assistant's home location" is ticked to begin with.
Leave it ticked and passes are worked out for your home location (Settings > System > General),
and are worked out again by themselves if you ever change it. Untick it to type a different
latitude, longitude and height, for example a holiday house; that entry then keeps that position.
You can add the same satellite again for a second location, and you can change an entry's
location later under its options. Planets and the overhead sensor work the same way.

Entries made before version 1.5.0 saved a copy of the position. On upgrade, an entry whose copy
is the same as your home location starts following it; any other entry keeps its position.

Each satellite gets:

| Entity | What it shows |
|---|---|
| `Radio Pass 0` to `4` | The next five passes above the horizon. Value: seconds above the horizon. Attributes: start, peak and end times, peak height, directions, and how high the Sun is at the peak. |
| `Visual Pass 0` to `4` | The next five passes visible by eye. Value: seconds visible. Attributes include an estimated brightness when the satellite's brightness figure is known. |
| `10 Minute Radio Pass Warning`, `10 Minute Visual Pass Warning` | On for the ten minutes before a pass that peaks above your alert height. |
| Device tracker | The point on the ground below the satellite, plus its height and the direction to look. |

Pass 0 is always the soonest.

### Geostationary satellites

A geostationary satellite never rises or sets. It appears as one continuous pass, and the
device tracker's `azimuth` and `elevation` attributes give the fixed direction to point a dish.
It has no visible passes.

### Day or night: `sun_elevation`

Each radio pass has a `sun_elevation` attribute: how high the Sun is, in degrees, at the peak of
the pass. The radio signal is the same by day and by night, so this does not change the pass
times. It matters for weather satellites, whose visible-light pictures come out black when the
ground below is dark. Below 0 is night.

### How bright: `magnitude`

A visual pass can have a `magnitude` attribute: the brightest the satellite gets during the
pass. Magnitudes run backwards: smaller is brighter. The brightest stars are about 0, the
faintest you can see from a dark place about 6, and a good ISS pass is about -3.

The estimate uses the distance and how much of the satellite's sunlit side faces you. It also
needs to know how big and shiny the satellite is, its *standard magnitude* (brightness at
1000 km, half lit), which is not part of the orbit data. Figures for the ISS, the Chinese space
station and Hubble are built in. For any other satellite, enter one under Options; many are
listed as "intrinsic brightness" on [Heavens-Above](https://www.heavens-above.com). Without a
figure there is no `magnitude` attribute.

Lists of these figures come in two flavours. Heavens-Above gives the brightness of a *half lit*
satellite, which is what this integration expects. Mike McCants' Quicksat file, and Stellarium
which uses it, give the brightness of a *fully lit* one: add 0.75 to those before entering them.

Treat it as a guide, good to about one magnitude: satellites are not matt balls, and their
panels can glint or hide.

## Adding a planet

Choose "A planet" when adding an entry, pick one of Mercury, Venus, Mars, Jupiter, Saturn, Uranus,
Neptune or Pluto, and say where you are watching from. Nothing is downloaded: the planets' orbits are
built in. Each planet gets five entities:

| Entity | What it tells you |
|---|---|
| `sensor.<planet>_viewing_0`, `_1`, `_2` | The next three **viewings**. The value is how long the viewing lasts, in seconds. |
| `sensor.<planet>_elevation` | How high the planet is right now, in degrees (negative = below the horizon). |
| `binary_sensor.<planet>_visible` | On while a viewing is under way. |

A **viewing** is a stretch of time when the planet is high enough to see *and* the sky is dark
enough: by default at least 10 degrees above the horizon with the Sun at least 6 degrees below
it. Both figures can be changed in the options. Most planets give one viewing a night. Viewing 0
is the one under way, or else the next one.

Each viewing sensor's attributes say when and where to look:

- `start`, `best`, `end`: local times (`best` is when the planet is highest), with `..._unix` twins for automations
- `max_elevation`, and the compass direction and azimuth at the start, best time and end
- `magnitude`: brightness, smaller = brighter (Venus about -4, Jupiter about -2, Saturn about 1)
- `naked_eye`: false for Uranus and Neptune, which need binoculars or a telescope, and for Pluto, which
  at magnitude 14 or so needs a large telescope and a dark sky
- `sky`: `evening`, `morning` or `all night`
- `elongation`: the angle between the planet and the Sun in the sky

The elevation sensor also has the direction (`azimuth`, `compass`), `magnitude`, `distance_au`,
`distance_km`, `illuminated` (percent of the disc that is lit) and the next rise and set times.

Things to know:

- It cannot know about cloud, hills or buildings.
- Mercury never gets far from the Sun. Months can go by without a viewing that meets the default
  limits, so its sensors may show a date well ahead. Lowering the height limit finds more.
- If no viewing is found in the next 200 days (possible near the poles) the sensors are empty.

## A capture plan for a receiver

For a device that records satellites as they pass, such as a Raspberry Pi with a radio. Add the
satellites first, then add **A capture plan for a receiver**, give the receiver a name and tick
the satellites it records. You get one sensor, `sensor.<name>_capture_plan`.

- Its value is how many passes are to be recorded in the planning window.
- The `plan` attribute lists every upcoming pass of those satellites, soonest first: `norad`,
  `name`, `start_unix`, `end_unix`, `max_elevation`, `record` (true or false) and, for a skipped
  pass, `reason` (`too_low` or `clash`) and `clash_with`.
- A receiver records one thing at a time. Where passes overlap, the preferred satellite wins, then
  the higher pass, then the earlier one.
- The `receiver` attribute tells the receiver where it is (Home Assistant's home location) and how
  to make its pictures: `render` (`coarse` or `exact`), `projection_scale`, `composites` and
  `spread_image`. These are written for MeteorDemod; other receivers can ignore them.

Nothing is sent to the receiver: it reads the sensor through Home Assistant's API (with a
long-lived access token) and keeps its own copy, so it carries on if the network drops.

Options, in two pages: the refresh interval, the lowest peak worth recording, the time the
receiver needs between recordings, how far ahead to plan and which satellite wins a clash; then
map rendering (coarse or exact), picture size, which extra composites to make and whether to make
the rectified picture.

## Options

Press the cog on an entry to change:

- **Use Home Assistant's home location.** Ticked: the entry follows your home location. Unticked:
  the next screen asks for the position to watch from instead.
- **Refresh interval** (default 60 seconds). Refreshing is cheap because nothing is downloaded.
- **Shortest visible pass to list** (default 300 seconds).
- **Lowest peak height for a radio pass** (default 0 degrees).
- **Lowest peak height that triggers the 10-minute warning** (default 45 degrees).
- **Brightness figure** (empty by default): the satellite's standard magnitude, for the brightness estimate.

For a planet:

- **Lowest height worth looking at** (default 10 degrees).
- **How dark the sky must be** (default 6: the Sun 6 degrees below the horizon, when the bright
  planets are out; 12 or 18 for a properly dark sky, which suits Uranus and Neptune).

## Example dashboard

`examples/dashboard` has a ready-made dashboard view with sky charts for each pass. See the
README in that folder.

## Overhead sensor

Choosing "Tracked satellites overhead" when adding an entry creates a sensor that counts how many
of the satellites *you have added* are above a place right now. It does not know about
satellites you have not added.

## Accuracy

Checked against three independent sources:

- the reference `sgp4` library, on the standard set of 33 awkward test orbits: positions agree
  to better than a millimetre;
- N2YO.com and the PREDICT program, on nine satellites over three days: pass start times agree
  within a few seconds and peak heights within a hundredth of a degree of N2YO.

Predictions are only as good as the orbit data, which drifts as it ages. That is why it is
refreshed twice a day. If CelesTrak cannot be reached, the saved data keeps being used.

Planets are checked against NASA JPL's Horizons service: the seven planets and Pluto at eleven moments between
2026 and 2046. Directions agree within 0.1 degree, which moves a rise or set time by less than a
minute, and brightness within a quarter of a magnitude. The built-in orbits are JPL's approximate
ones, meant for the years 1800 to 2050: good for finding a planet in the sky, not for aiming a
telescope at high magnification.

## Credits

Based on [Satellite Tracker (N2YO)](https://github.com/djtimca/hasatellitetracker) by
@djtimca, whose entities and attribute names this integration keeps. The orbit maths follows
the reference SGP4 model as translated in [python-sgp4](https://github.com/brandon-rhodes/python-sgp4)
by Brandon Rhodes. See `NOTICE` and `THIRD_PARTY_NOTICES.md`.

Planet positions use E. M. Standish's "Keplerian Elements for Approximate Positions of the Major
Planets" from [NASA JPL Solar System Dynamics](https://ssd.jpl.nasa.gov/planets/approx_pos.html).
Planet brightness uses the Astronomical Almanac's formulae as given in Jean Meeus,
"Astronomical Algorithms".

Licensed under the Apache License 2.0.
