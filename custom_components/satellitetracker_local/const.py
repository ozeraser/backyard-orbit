"""Constants for the Backyard Orbit integration."""

DOMAIN = "satellitetracker_local"
MANUFACTURER = "Backyard Orbit"

# keys used in hass.data[DOMAIN][entry_id]
COORDINATOR = "coordinator"

# what a config entry tracks
TYPE_SATELLITE = "satellite"     # one satellite, seen from one place
TYPE_LOCATION = "location"       # which tracked satellites are overhead at one place
TYPE_PLANET = "planet"           # one planet, seen from one place
TYPE_STATION = "station"         # a capture plan for one receiver (see plan.py)

# config entry data
CONF_SATELLITE = "satellite"     # NORAD catalogue number
CONF_PLANET = "planet"           # which planet: "mercury" ... "pluto" (see planets.py)
CONF_SATELLITES = "satellites"   # station: catalogue numbers of the satellites the receiver records
CONF_USE_HOME = "use_home"       # True: watch from Home Assistant's home location, and follow it
                                 # when it changes. False: watch from the position saved in the entry.

# config entry options
CONF_MIN_VISIBILITY = "min_visibility"   # shortest visible pass worth listing, seconds
CONF_MIN_ELEVATION = "min_elevation"     # lowest peak height for a radio pass, degrees
CONF_MIN_ALERT = "min_alert"             # lowest peak height that triggers the 10-minute warning
CONF_STANDARD_MAGNITUDE = "standard_magnitude"   # how bright the satellite is; see orbit.py
CONF_MIN_HEIGHT = "min_height"           # planets: lowest height worth looking at, degrees
CONF_SUN_DEPTH = "sun_depth"             # planets: how far below the horizon the Sun must be, degrees

CONF_MIN_PEAK = "min_peak"               # station: lowest peak height worth recording, degrees
CONF_GAP = "gap"                         # station: seconds the receiver needs between recordings
CONF_PLAN_HOURS = "plan_hours"           # station: how far ahead the plan looks
CONF_PREFER = "prefer"                   # station: catalogue number that wins a clash; 0 = the higher pass

# station: how the receiver makes its pictures. Published on the capture plan sensor for the
# receiver to apply (written for MeteorDemod's settings; other receivers can ignore them).
CONF_RENDER = "render"                   # "coarse": fast, low-memory map projection; "exact": pixel-exact
CONF_PROJECTION_SCALE = "projection_scale"   # size of the projected pictures; 1 = full size
CONF_COMPOSITES = "composites"           # which extra composite pictures to make (keys of COMPOSITES)
CONF_SPREAD_IMAGE = "spread_image"       # also make the rectified ("spread") picture

RENDER_COARSE = "coarse"
RENDER_EXACT = "exact"
COMPOSITES = {
    "321": "321 (natural colour)",
    "125": "125",
    "221": "221 (false colour)",
    "224": "224",
    "68": "68 (infrared)",
    "thermal": "Thermal",
    "68rain": "68 with rain overlay",
}

DEFAULT_MIN_PEAK = 25
DEFAULT_GAP = 60
DEFAULT_PLAN_HOURS = 48
DEFAULT_RENDER = RENDER_COARSE
DEFAULT_PROJECTION_SCALE = 1.0
DEFAULT_POLLING_INTERVAL = 60    # seconds; refreshing is cheap because nothing is fetched
DEFAULT_MIN_VISIBILITY = 300
DEFAULT_MIN_ELEVATION = 0
DEFAULT_MIN_ALERT = 45
DEFAULT_RADIUS = 90              # degrees from straight up; 90 = anything above the horizon
DEFAULT_MIN_HEIGHT = 10          # below this a planet is usually behind trees, roofs and haze
DEFAULT_SUN_DEPTH = 6            # the end of civil twilight: the bright planets are out by then

WARNING_MINUTES = 10             # how long before a pass the warning sensor turns on
