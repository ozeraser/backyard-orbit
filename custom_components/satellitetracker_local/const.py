"""Constants for the Satellite Tracker Local integration."""

DOMAIN = "satellitetracker_local"
MANUFACTURER = "Satellite Tracker Local"

# keys used in hass.data[DOMAIN][entry_id]
COORDINATOR = "coordinator"

# what a config entry tracks
TYPE_SATELLITE = "satellite"     # one satellite, seen from one place
TYPE_LOCATION = "location"       # which tracked satellites are overhead at one place

# config entry data
CONF_SATELLITE = "satellite"     # NORAD catalogue number

# config entry options
CONF_MIN_VISIBILITY = "min_visibility"   # shortest visible pass worth listing, seconds
CONF_MIN_ELEVATION = "min_elevation"     # lowest peak height for a radio pass, degrees
CONF_MIN_ALERT = "min_alert"             # lowest peak height that triggers the 10-minute warning
CONF_STANDARD_MAGNITUDE = "standard_magnitude"   # how bright the satellite is; see orbit.py

DEFAULT_POLLING_INTERVAL = 60    # seconds; refreshing is cheap because nothing is fetched
DEFAULT_MIN_VISIBILITY = 300
DEFAULT_MIN_ELEVATION = 0
DEFAULT_MIN_ALERT = 45
DEFAULT_RADIUS = 90              # degrees from straight up; 90 = anything above the horizon

WARNING_MINUTES = 10             # how long before a pass the warning sensor turns on
