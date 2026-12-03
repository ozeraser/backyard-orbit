"""Constants for the Backyard Orbit integration."""

DOMAIN = "satellitetracker_local"
MANUFACTURER = "Backyard Orbit"

# keys used in hass.data[DOMAIN][entry_id]
COORDINATOR = "coordinator"

# what a config entry tracks
TYPE_SATELLITE = "satellite"     # one satellite, seen from one place
TYPE_LOCATION = "location"       # which tracked satellites are overhead at one place
TYPE_PLANET = "planet"           # one planet, seen from one place

# config entry data
CONF_SATELLITE = "satellite"     # NORAD catalogue number
CONF_PLANET = "planet"           # which planet: "mercury" ... "pluto" (see planets.py)
CONF_USE_HOME = "use_home"       # True: watch from Home Assistant's home location, and follow it
                                 # when it changes. False: watch from the position saved in the entry.

# config entry options
CONF_MIN_VISIBILITY = "min_visibility"   # shortest visible pass worth listing, seconds
CONF_MIN_ELEVATION = "min_elevation"     # lowest peak height for a radio pass, degrees
CONF_MIN_ALERT = "min_alert"             # lowest peak height that triggers the 10-minute warning
CONF_STANDARD_MAGNITUDE = "standard_magnitude"   # how bright the satellite is; see orbit.py
CONF_MIN_HEIGHT = "min_height"           # planets: lowest height worth looking at, degrees
CONF_SUN_DEPTH = "sun_depth"             # planets: how far below the horizon the Sun must be, degrees

DEFAULT_POLLING_INTERVAL = 60    # seconds; refreshing is cheap because nothing is fetched
DEFAULT_MIN_VISIBILITY = 300
DEFAULT_MIN_ELEVATION = 0
DEFAULT_MIN_ALERT = 45
DEFAULT_RADIUS = 90              # degrees from straight up; 90 = anything above the horizon
DEFAULT_MIN_HEIGHT = 10          # below this a planet is usually behind trees, roofs and haze
DEFAULT_SUN_DEPTH = 6            # the end of civil twilight: the bright planets are out by then

WARNING_MINUTES = 10             # how long before a pass the warning sensor turns on
