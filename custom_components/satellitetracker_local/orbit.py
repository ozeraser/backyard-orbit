"""Satellite orbit maths for the Satellite Tracker. No network and no third-party packages.

What this file does
-------------------
Given a satellite's published orbital elements (a "TLE", two lines of numbers from CelesTrak)
and a place on the ground, it works out:

* where the satellite is at any moment                      -> Satellite.teme / ecef / subpoint
* which way to look to see it from the ground               -> Observer.look
* when it rises, peaks and sets ("passes")                  -> find_passes
* whether it is lit by the sun while the sky is dark        -> visual_pass

How a TLE becomes a position
----------------------------
A TLE does not describe a simple ellipse. It is fitted to one specific mathematical model,
called SGP4, and only gives correct positions when run back through that same model. SGP4
starts from an ideal ellipse and then corrects for the things that disturb a real orbit:

* the Earth's bulge at the equator (terms named J2, J3, J4), which slowly twists the orbit;
* air drag, which makes low satellites sink and speed up (the "B*" drag number in the TLE);
* for high satellites only, the pull of the Sun and Moon, and "resonance", where a satellite
  that circles exactly once or twice a day keeps meeting the same lumps in Earth's gravity.

Satellites that take less than 225 minutes per orbit use the "near-earth" part of the model.
Slower (higher) ones, such as GPS and geostationary satellites, also use the "deep-space" part,
historically called SDP4.

Where the equations come from
-----------------------------
* Hoots and Roehrich, "Spacetrack Report No. 3" (1980): the original model.
* Vallado, Crawford, Hujsak and Kelso, "Revisiting Spacetrack Report #3" (AIAA 2006-6753): the
  corrected version used today. This file follows that paper's reference code.
* The deep-space section was written against, and checked number-for-number with, the MIT-licensed
  `sgp4` Python library by Brandon Rhodes (https://github.com/brandon-rhodes/python-sgp4), itself
  a direct translation of the 2006 reference code.

A note on the variable names
----------------------------
The SGP4 section keeps the short traditional names from the papers (cc1, t2cof, x7thm1, ...).
They are cryptic, but every published description and every other implementation uses the same
names, so keeping them is what lets a reader check this code against the source. The comments
say what each group of them is for. Common ones:

    no, nm      mean motion: how fast the satellite goes round, in radians per minute
    ecco, em    eccentricity: 0 is a circle, close to 1 is a long thin ellipse
    inclo       inclination: tilt of the orbit against the equator
    nodeo       where the orbit crosses the equator going north ("ascending node")
    argpo       where in the orbit the lowest point (perigee) is
    mo, mm      mean anomaly: how far round the orbit the satellite is
    bstar       drag coefficient from the TLE
    ...o        value at the TLE's epoch (its reference time)
    ...m        the "mean" value after slow changes have been applied
    ...p        the value after periodic wobbles have been applied

Everything here is plain synchronous Python so it can be tested outside Home Assistant and run
in a background thread inside it.
"""
from __future__ import annotations

import math
from types import SimpleNamespace
from typing import NamedTuple

TWOPI = 2.0 * math.pi
DEG = math.pi / 180.0          # multiply degrees by this to get radians

# --- SGP4 is defined with the WGS-72 Earth model; TLEs are fitted using these exact numbers ---
_MU = 398600.8                 # Earth's gravity strength, km^3/s^2
_RE72 = 6378.135               # Earth's equatorial radius, km
_XKE = 60.0 / math.sqrt(_RE72 ** 3 / _MU)   # converts orbit size to speed, in SGP4's own units
_J2 = 0.001082616              # size of the equatorial bulge
_J3 = -0.00000253881           # pear shape (north/south asymmetry)
_J4 = -0.00000165597           # finer detail of the bulge
_J3OJ2 = _J3 / _J2
_X2O3 = 2.0 / 3.0

# --- positions on the ground use the modern WGS-84 Earth model, as GPS and maps do ---
_A84 = 6378.137                # equatorial radius, km
_F84 = 1.0 / 298.257223563     # flattening: the poles are about 21 km closer to the centre
_E2 = _F84 * (2.0 - _F84)      # eccentricity squared of the Earth's cross-section
_AU_KM = 149597870.7           # mean Earth-Sun distance

# --- deep space: the Sun and Moon as SGP4 models them ---
_SUN_MEAN_MOTION = 1.19459e-5      # radians per minute (once a year), "zns"
_SUN_ECCENTRICITY = 0.01675        # "zes"
_SUN_STRENGTH = 2.9864797e-6       # relative pull, "c1ss"
_MOON_MEAN_MOTION = 1.5835218e-4   # radians per minute (once a month), "znl"
_MOON_ECCENTRICITY = 0.05490       # "zel"
_MOON_STRENGTH = 4.7968065e-7      # "c1l"
_EARTH_SPIN = 4.37526908801129966e-3   # radians per minute, "rptim"

DEEP_SPACE_PERIOD = 225.0      # minutes; at or above this the deep-space terms are used

COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


class TLEError(ValueError):
    """The two-line element set could not be read."""


# =============================================================================================
#  Small helpers
# =============================================================================================

def compass(azimuth: float) -> str:
    """16-point compass name for a direction in degrees (0 = north, 90 = east)."""
    return COMPASS[int((azimuth % 360.0) / 22.5 + 0.5) % 16]


def julian_date(unix: float) -> float:
    """Astronomers' day count for a unix time (seconds since 1970)."""
    return unix / 86400.0 + 2440587.5


def gmst(unix: float) -> float:
    """How far the Earth has turned: Greenwich mean sidereal time, in radians (IAU 1982 formula).

    Needed to convert between "fixed to the stars" and "fixed to the Earth" coordinates.
    """
    t = (julian_date(unix) - 2451545.0) / 36525.0      # centuries since the year 2000
    seconds = (-6.2e-6 * t * t * t + 0.093104 * t * t
               + (876600.0 * 3600.0 + 8640184.812866) * t + 67310.54841)
    return (seconds * TWOPI / 86400.0) % TWOPI


def _tle_float(text: str) -> float:
    """Read a TLE number written with an implied decimal point, e.g. ' 12345-3' means 0.12345e-3."""
    text = text.strip()
    if not text or set(text) <= {"0", "+", "-"}:
        return 0.0
    sign = -1.0 if text[0] == "-" else 1.0
    text = text.lstrip("+-")
    for i in range(len(text) - 1, 0, -1):
        if text[i] in "+-":
            return sign * float("0." + text[:i]) * 10.0 ** int(text[i:])
    return sign * float("0." + text)


# =============================================================================================
#  The satellite: SGP4
# =============================================================================================

class Satellite:
    """One satellite, set up from a TLE. Call teme(), ecef() or subpoint() for its position."""

    def __init__(self, line1: str, line2: str, name: str = ""):
        self._read_tle(line1, line2, name)
        self._init_near_earth()
        self.is_deep_space = self.period_minutes >= DEEP_SPACE_PERIOD
        if self.is_deep_space:
            self._init_deep_space()

    # ------------------------------------------------------------------ reading the TLE
    def _read_tle(self, line1: str, line2: str, name: str) -> None:
        """Pick the orbital elements out of their fixed columns and convert to radians/minutes."""
        line1, line2 = line1.rstrip(), line2.rstrip()
        if len(line1) < 62 or len(line2) < 63 or line1[0] != "1" or line2[0] != "2":
            raise TLEError("not a two-line element set")
        try:
            self.name = name.strip()
            self.satnum = line1[2:7].strip()
            self.intl_designator = line1[9:17].strip()
            year = int(line1[18:20])
            year += 2000 if year < 57 else 1900            # two-digit year: 57-99 are 1957-1999
            day_of_year = float(line1[20:32])              # 1.0 = midnight at the start of 1 Jan
            self.bstar = _tle_float(line1[53:61])
            self.inclo = float(line2[8:16]) * DEG
            self.nodeo = float(line2[17:25]) * DEG
            self.ecco = float("0." + line2[26:33].strip())
            self.argpo = float(line2[34:42]) * DEG
            self.mo = float(line2[43:51]) * DEG
            self.no_kozai = float(line2[52:63]) * TWOPI / 1440.0   # revolutions/day -> radians/minute
        except ValueError as err:
            raise TLEError(str(err)) from err
        days_to_year = (year - 1970) * 365 + (year - 1969) // 4    # valid for 1970-2099
        self.epoch = (days_to_year + day_of_year - 1.0) * 86400.0  # the TLE's reference time, unix

    @property
    def period_minutes(self) -> float:
        """Time for one trip round the Earth."""
        return TWOPI / self.no_unkozai

    @property
    def is_geostationary(self) -> bool:
        """True when it circles once per turn of the Earth, so it barely moves in the sky."""
        return abs(1440.0 / self.period_minutes - 1.0027) < 0.01

    # ------------------------------------------------------------------ setup: near-earth terms
    def _init_near_earth(self) -> None:
        """Work out everything that does not change with time, once.

        These are the coefficients of the gravity and drag corrections. They are needed for
        every satellite; high satellites then add the deep-space terms on top.
        """
        ecco, inclo, argpo, mo, bstar = self.ecco, self.inclo, self.argpo, self.mo, self.bstar

        # The TLE's mean motion is in an older convention ("Kozai"). Recover the orbit's true
        # average size (ao) and speed (no_unkozai) by undoing the J2 correction built into it.
        eccsq = ecco * ecco
        omeosq = 1.0 - eccsq
        rteosq = math.sqrt(omeosq)
        cosio = math.cos(inclo)
        cosio2 = cosio * cosio
        ak = (_XKE / self.no_kozai) ** _X2O3
        d1 = 0.75 * _J2 * (3.0 * cosio2 - 1.0) / (rteosq * omeosq)
        del_ = d1 / (ak * ak)
        adel = ak * (1.0 - del_ * del_ - del_ * (1.0 / 3.0 + 134.0 * del_ * del_ / 81.0))
        del_ = d1 / (adel * adel)
        no = self.no_unkozai = self.no_kozai / (1.0 + del_)
        ao = (_XKE / no) ** _X2O3                     # semi-major axis, in Earth radii
        sinio = math.sin(inclo)
        po = ao * omeosq
        con42 = 1.0 - 5.0 * cosio2
        self.con41 = con41 = -con42 - cosio2 - cosio2  # = 3 cos^2(i) - 1
        posq = po * po
        rp = ao * (1.0 - ecco)                        # perigee distance, in Earth radii

        # Drag model. The air density profile it assumes depends on how low the perigee is:
        # below 156 km the reference heights (s, q0) are lowered.
        self.isimp = 1 if rp < 220.0 / _RE72 + 1.0 else 0   # very low: use the simplified drag terms
        sfour = 78.0 / _RE72 + 1.0
        qzms24 = ((120.0 - 78.0) / _RE72) ** 4
        perige = (rp - 1.0) * _RE72                   # perigee height above the surface, km
        if perige < 156.0:
            sfour = perige - 78.0
            if perige < 98.0:
                sfour = 20.0
            qzms24 = ((120.0 - sfour) / _RE72) ** 4
            sfour = sfour / _RE72 + 1.0
        pinvsq = 1.0 / posq
        tsi = 1.0 / (ao - sfour)
        self.eta = eta = ao * ecco * tsi
        etasq = eta * eta
        eeta = ecco * eta
        psisq = abs(1.0 - etasq)
        coef = qzms24 * tsi ** 4
        coef1 = coef / psisq ** 3.5

        # cc1..cc5: how strongly drag changes the orbit's size, shape and timing.
        cc2 = coef1 * no * (ao * (1.0 + 1.5 * etasq + eeta * (4.0 + etasq))
                            + 0.375 * _J2 * tsi / psisq * con41 * (8.0 + 3.0 * etasq * (8.0 + etasq)))
        self.cc1 = cc1 = bstar * cc2
        cc3 = 0.0
        if ecco > 1.0e-4:
            cc3 = -2.0 * coef * tsi * _J3OJ2 * no * sinio / ecco
        self.x1mth2 = x1mth2 = 1.0 - cosio2           # = sin^2(i)
        self.cc4 = 2.0 * no * coef1 * ao * omeosq * (
            eta * (2.0 + 0.5 * etasq) + ecco * (0.5 + 2.0 * etasq)
            - _J2 * tsi / (ao * psisq) * (
                -3.0 * con41 * (1.0 - 2.0 * eeta + etasq * (1.5 - 0.5 * eeta))
                + 0.75 * x1mth2 * (2.0 * etasq - eeta * (1.0 + etasq)) * math.cos(2.0 * argpo)))
        self.cc5 = 2.0 * coef1 * ao * omeosq * (1.0 + 2.75 * (etasq + eeta) + eeta * etasq)

        # mdot, argpdot, nodedot: the steady rates at which the equatorial bulge moves the
        # satellite along its orbit, turns the orbit's low point, and swings its plane.
        cosio4 = cosio2 * cosio2
        temp1 = 1.5 * _J2 * pinvsq * no
        temp2 = 0.5 * temp1 * _J2 * pinvsq
        temp3 = -0.46875 * _J4 * pinvsq * pinvsq * no
        self.mdot = (no + 0.5 * temp1 * rteosq * con41
                     + 0.0625 * temp2 * rteosq * (13.0 - 78.0 * cosio2 + 137.0 * cosio4))
        self.argpdot = (-0.5 * temp1 * con42
                        + 0.0625 * temp2 * (7.0 - 114.0 * cosio2 + 395.0 * cosio4)
                        + temp3 * (3.0 - 36.0 * cosio2 + 49.0 * cosio4))
        xhdot1 = -temp1 * cosio
        self.nodedot = xhdot1 + (0.5 * temp2 * (4.0 - 19.0 * cosio2)
                                 + 2.0 * temp3 * (3.0 - 7.0 * cosio2)) * cosio

        # Coupling between drag and the gravity terms, and the time-squared drag terms.
        self.omgcof = bstar * cc3 * math.cos(argpo)
        self.xmcof = 0.0
        if ecco > 1.0e-4:
            self.xmcof = -_X2O3 * coef * bstar / eeta
        self.nodecf = 3.5 * omeosq * xhdot1 * cc1
        self.t2cof = 1.5 * cc1

        # Coefficients of the slow wobbles caused by the Earth's pear shape (J3).
        if abs(cosio + 1.0) > 1.5e-12:
            self.xlcof = -0.25 * _J3OJ2 * sinio * (3.0 + 5.0 * cosio) / (1.0 + cosio)
        else:                                         # orbit tilted almost exactly 180 degrees
            self.xlcof = -0.25 * _J3OJ2 * sinio * (3.0 + 5.0 * cosio) / 1.5e-12
        self.aycof = -0.5 * _J3OJ2 * sinio
        self.delmo = (1.0 + eta * math.cos(mo)) ** 3
        self.sinmao = math.sin(mo)
        self.x7thm1 = 7.0 * cosio2 - 1.0

        # Higher-order drag terms (time cubed and beyond). Skipped for very low orbits.
        self.d2 = self.d3 = self.d4 = self.t3cof = self.t4cof = self.t5cof = 0.0
        if self.isimp != 1:
            cc1sq = cc1 * cc1
            d2 = self.d2 = 4.0 * ao * tsi * cc1sq
            temp = d2 * tsi * cc1 / 3.0
            d3 = self.d3 = (17.0 * ao + sfour) * temp
            d4 = self.d4 = 0.5 * temp * ao * tsi * (221.0 * ao + 31.0 * sfour) * cc1
            self.t3cof = d2 + 2.0 * cc1sq
            self.t4cof = 0.25 * (3.0 * d3 + cc1 * (12.0 * d2 + 10.0 * cc1sq))
            self.t5cof = 0.2 * (3.0 * d4 + 12.0 * cc1 * d3 + 6.0 * d2 * d2
                                + 15.0 * cc1sq * (2.0 * d2 + cc1sq))

    # ------------------------------------------------------------------ setup: deep-space terms
    def _init_deep_space(self) -> None:
        """Extra setup for satellites with periods of 225 minutes or more.

        Three things are prepared and kept in self.deep:
          1. for the Sun and for the Moon, how strongly each pulls on this particular orbit
             (depends on how the orbit is tilted and turned relative to that body);
          2. the steady drift those pulls cause in each orbital element;
          3. if the satellite is in step with the Earth's rotation, the resonance terms.
        """
        self.isimp = 1                                # high orbits use the simplified drag terms
        deep = self.deep = SimpleNamespace()

        sinim, cosim = math.sin(self.inclo), math.cos(self.inclo)
        emsq = self.ecco * self.ecco
        nm = self.no_unkozai

        # Days since noon on 31 Dec 1899, the time scale the lunar and solar formulas use.
        day = julian_date(self.epoch) - 2415020.0

        # --- where the Moon's orbit is at the TLE's epoch (its plane swings round every 18.6 years)
        xnodce = (4.5236020 - 9.2422029e-4 * day) % TWOPI
        stem, ctem = math.sin(xnodce), math.cos(xnodce)
        zcosil = 0.91375164 - 0.03568096 * ctem
        zsinil = math.sqrt(1.0 - zcosil * zcosil)
        zsinhl = 0.089683511 * stem / zsinil
        zcoshl = math.sqrt(1.0 - zsinhl * zsinhl)
        gam = 5.8351514 + 0.0019443680 * day
        zx = math.atan2(0.39785416 * stem / zsinil, zcoshl * ctem + 0.91744867 * zsinhl * stem)
        zx = gam + zx - xnodce
        zcosgl, zsingl = math.cos(zx), math.sin(zx)

        snodm, cnodm = math.sin(self.nodeo), math.cos(self.nodeo)

        # --- 1. each body's pull on this orbit
        # The Sun's orbit (the ecliptic) is fixed, so its orientation numbers are constants.
        sun = self._third_body(
            zcosg=0.1945905, zsing=-0.98088458, zcosi=0.91744867, zsini=0.39785416,
            zcosh=cnodm, zsinh=snodm, strength=_SUN_STRENGTH)
        moon = self._third_body(
            zcosg=zcosgl, zsing=zsingl, zcosi=zcosil, zsini=zsinil,
            zcosh=zcoshl * cnodm + zsinhl * snodm, zsinh=snodm * zcoshl - cnodm * zsinhl,
            strength=_MOON_STRENGTH)
        sun.mean_motion, sun.eccentricity = _SUN_MEAN_MOTION, _SUN_ECCENTRICITY
        moon.mean_motion, moon.eccentricity = _MOON_MEAN_MOTION, _MOON_ECCENTRICITY
        # where each body is in its own orbit at the epoch ("zmos", "zmol")
        sun.mean_anomaly = (6.2565837 + 0.017201977 * day) % TWOPI
        moon.mean_anomaly = (4.7199672 + 0.22997150 * day - gam) % TWOPI
        deep.bodies = (sun, moon)

        # The orbit is nearly in the equator's plane: the node (where it crosses the equator)
        # is then poorly defined, so that part of the pull is left out.
        near_equatorial = self.inclo < 5.2359877e-2 or self.inclo > math.pi - 5.2359877e-2

        deep.dedt = deep.didt = deep.dmdt = deep.domdt = deep.dnodt = 0.0
        for body in deep.bodies:
            n, e = body.mean_motion, body.eccentricity

            # Coefficients of the wobbles this body causes over its own month or year. Used by
            # _deep_periodics. Names: e = eccentricity, i = inclination, l = position along the
            # orbit, gh = low point of the orbit, h = node.
            body.e2 = 2.0 * body.s1 * body.s6
            body.e3 = 2.0 * body.s1 * body.s7
            body.i2 = 2.0 * body.s2 * body.z12
            body.i3 = 2.0 * body.s2 * (body.z13 - body.z11)
            body.l2 = -2.0 * body.s3 * body.z2
            body.l3 = -2.0 * body.s3 * (body.z3 - body.z1)
            body.l4 = -2.0 * body.s3 * (-21.0 - 9.0 * emsq) * e
            body.gh2 = 2.0 * body.s4 * body.z32
            body.gh3 = 2.0 * body.s4 * (body.z33 - body.z31)
            body.gh4 = -18.0 * body.s4 * e
            body.h2 = -2.0 * body.s2 * body.z22
            body.h3 = -2.0 * body.s2 * (body.z23 - body.z21)

            # --- 2. steady drift of each element caused by this body
            node_pull = 0.0 if near_equatorial else -n * body.s2 * (body.z21 + body.z23)
            perigee_pull = body.s4 * n * (body.z31 + body.z33 - 6.0)
            deep.dedt += body.s1 * n * body.s5
            deep.didt += body.s2 * n * (body.z11 + body.z13)
            deep.dmdt += -n * body.s3 * (body.z1 + body.z3 - 14.0 - 6.0 * emsq)
            if sinim != 0.0:
                deep.domdt += perigee_pull - cosim * node_pull / sinim
                deep.dnodt += node_pull / sinim
            else:
                deep.domdt += perigee_pull

        # --- 3. resonance
        deep.gsto = gmst(self.epoch)                  # which way Greenwich faced at the epoch
        deep.resonance = 0
        if 0.0034906585 < nm < 0.0052359877:
            deep.resonance = 1                        # about one orbit a day: geosynchronous
        elif 8.26e-3 <= nm <= 9.24e-3 and self.ecco >= 0.5:
            deep.resonance = 2                        # two orbits a day on a long ellipse: Molniya
        if deep.resonance:
            self._init_resonance(sinim, cosim, emsq)

    def _third_body(self, zcosg, zsing, zcosi, zsini, zcosh, zsinh, strength) -> SimpleNamespace:
        """How one outside body (Sun or Moon) pulls on this orbit.

        The arguments are sines and cosines describing how that body's own orbit is oriented.
        The result is a set of numbers (s1-s7 and z1-z33) that combine that orientation with
        this satellite's tilt, the turn of its low point, and its eccentricity. Everything
        else the deep-space model needs is built from them.
        """
        sinim, cosim = math.sin(self.inclo), math.cos(self.inclo)
        sinomm, cosomm = math.sin(self.argpo), math.cos(self.argpo)
        em = self.ecco
        emsq = em * em
        betasq = 1.0 - emsq
        rtemsq = math.sqrt(betasq)

        # Direction cosines: the body's orbit expressed in this satellite's orbital frame.
        a1 = zcosg * zcosh + zsing * zcosi * zsinh
        a3 = -zsing * zcosh + zcosg * zcosi * zsinh
        a7 = -zcosg * zsinh + zsing * zcosi * zcosh
        a8 = zsing * zsini
        a9 = zsing * zsinh + zcosg * zcosi * zcosh
        a10 = zcosg * zsini
        a2 = cosim * a7 + sinim * a8
        a4 = cosim * a9 + sinim * a10
        a5 = -sinim * a7 + cosim * a8
        a6 = -sinim * a9 + cosim * a10

        # The same, turned to line up with the satellite's low point (perigee).
        x1 = a1 * cosomm + a2 * sinomm
        x2 = a3 * cosomm + a4 * sinomm
        x3 = -a1 * sinomm + a2 * cosomm
        x4 = -a3 * sinomm + a4 * cosomm
        x5 = a5 * sinomm
        x6 = a6 * sinomm
        x7 = a5 * cosomm
        x8 = a6 * cosomm

        b = SimpleNamespace()
        b.z31 = 12.0 * x1 * x1 - 3.0 * x3 * x3
        b.z32 = 24.0 * x1 * x2 - 6.0 * x3 * x4
        b.z33 = 12.0 * x2 * x2 - 3.0 * x4 * x4
        b.z1 = 3.0 * (a1 * a1 + a2 * a2) + b.z31 * emsq
        b.z2 = 6.0 * (a1 * a3 + a2 * a4) + b.z32 * emsq
        b.z3 = 3.0 * (a3 * a3 + a4 * a4) + b.z33 * emsq
        b.z11 = -6.0 * a1 * a5 + emsq * (-24.0 * x1 * x7 - 6.0 * x3 * x5)
        b.z12 = -6.0 * (a1 * a6 + a3 * a5) + emsq * (
            -24.0 * (x2 * x7 + x1 * x8) - 6.0 * (x3 * x6 + x4 * x5))
        b.z13 = -6.0 * a3 * a6 + emsq * (-24.0 * x2 * x8 - 6.0 * x4 * x6)
        b.z21 = 6.0 * a2 * a5 + emsq * (24.0 * x1 * x5 - 6.0 * x3 * x7)
        b.z22 = 6.0 * (a4 * a5 + a2 * a6) + emsq * (
            24.0 * (x2 * x5 + x1 * x6) - 6.0 * (x4 * x7 + x3 * x8))
        b.z23 = 6.0 * a4 * a6 + emsq * (24.0 * x2 * x6 - 6.0 * x4 * x8)
        b.z1 = b.z1 + b.z1 + betasq * b.z31
        b.z2 = b.z2 + b.z2 + betasq * b.z32
        b.z3 = b.z3 + b.z3 + betasq * b.z33

        # Overall strength, scaled by how slowly the satellite orbits (slower = more affected).
        b.s3 = strength / self.no_unkozai
        b.s2 = -0.5 * b.s3 / rtemsq
        b.s4 = b.s3 * rtemsq
        b.s1 = -15.0 * em * b.s4
        b.s5 = x1 * x3 + x2 * x4
        b.s6 = x2 * x3 + x1 * x4
        b.s7 = x2 * x4 - x1 * x3
        return b

    def _init_resonance(self, sinim: float, cosim: float, emsq: float) -> None:
        """Set up the resonance terms for once-a-day and twice-a-day orbits.

        The Earth's gravity is slightly lumpy around the equator. A satellite that returns to
        the same longitude every day keeps getting the same small push, so the effect builds up
        instead of averaging out. The d.... and del. numbers are the sizes of those pushes.
        """
        deep = self.deep
        nm, no, em = self.no_unkozai, self.no_unkozai, self.ecco
        aonv = (nm / _XKE) ** _X2O3                   # 1 / (orbit size)
        theta = deep.gsto
        # steady drift of the satellite's position, including the Sun's and Moon's part
        xpidot = self.argpdot + self.nodedot

        if deep.resonance == 2:                       # twice a day, eccentric (Molniya type)
            cosisq = cosim * cosim
            eoc = em * emsq
            # g... : how the push depends on eccentricity (polynomial fits from the report)
            g201 = -0.306 - (em - 0.64) * 0.440
            if em <= 0.65:
                g211 = 3.616 - 13.2470 * em + 16.2900 * emsq
                g310 = -19.302 + 117.3900 * em - 228.4190 * emsq + 156.5910 * eoc
                g322 = -18.9068 + 109.7927 * em - 214.6334 * emsq + 146.5816 * eoc
                g410 = -41.122 + 242.6940 * em - 471.0940 * emsq + 313.9530 * eoc
                g422 = -146.407 + 841.8800 * em - 1629.014 * emsq + 1083.4350 * eoc
                g520 = -532.114 + 3017.977 * em - 5740.032 * emsq + 3708.2760 * eoc
            else:
                g211 = -72.099 + 331.819 * em - 508.738 * emsq + 266.724 * eoc
                g310 = -346.844 + 1582.851 * em - 2415.925 * emsq + 1246.113 * eoc
                g322 = -342.585 + 1554.908 * em - 2366.899 * emsq + 1215.972 * eoc
                g410 = -1052.797 + 4758.686 * em - 7193.992 * emsq + 3651.957 * eoc
                g422 = -3581.690 + 16178.110 * em - 24462.770 * emsq + 12422.520 * eoc
                if em > 0.715:
                    g520 = -5149.66 + 29936.92 * em - 54087.36 * emsq + 31324.56 * eoc
                else:
                    g520 = 1464.74 - 4664.75 * em + 3763.64 * emsq
            if em < 0.7:
                g533 = -919.22770 + 4988.6100 * em - 9064.7700 * emsq + 5542.21 * eoc
                g521 = -822.71072 + 4568.6173 * em - 8491.4146 * emsq + 5337.524 * eoc
                g532 = -853.66600 + 4690.2500 * em - 8624.7700 * emsq + 5341.4 * eoc
            else:
                g533 = -37995.780 + 161616.52 * em - 229838.20 * emsq + 109377.94 * eoc
                g521 = -51752.104 + 218913.95 * em - 309468.16 * emsq + 146349.42 * eoc
                g532 = -40023.880 + 170470.89 * em - 242699.48 * emsq + 115605.82 * eoc

            # f... : how the push depends on the orbit's tilt
            sini2 = sinim * sinim
            f220 = 0.75 * (1.0 + 2.0 * cosim + cosisq)
            f221 = 1.5 * sini2
            f321 = 1.875 * sinim * (1.0 - 2.0 * cosim - 3.0 * cosisq)
            f322 = -1.875 * sinim * (1.0 + 2.0 * cosim - 3.0 * cosisq)
            f441 = 35.0 * sini2 * f220
            f442 = 39.3750 * sini2 * sini2
            f522 = 9.84375 * sinim * (sini2 * (1.0 - 2.0 * cosim - 5.0 * cosisq)
                                      + 0.33333333 * (-2.0 + 4.0 * cosim + 6.0 * cosisq))
            f523 = sinim * (4.92187512 * sini2 * (-2.0 - 4.0 * cosim + 10.0 * cosisq)
                            + 6.56250012 * (1.0 + 2.0 * cosim - 3.0 * cosisq))
            f542 = 29.53125 * sinim * (2.0 - 8.0 * cosim + cosisq * (-12.0 + 8.0 * cosim + 10.0 * cosisq))
            f543 = 29.53125 * sinim * (-2.0 - 8.0 * cosim + cosisq * (12.0 + 8.0 * cosim - 10.0 * cosisq))

            # Sizes of the lumps in Earth's gravity that matter here (named by degree and order).
            root22, root32, root44, root52, root54 = 1.7891679e-6, 3.7393792e-7, 7.3636953e-9, 1.1428639e-7, 2.1765803e-9
            temp1 = 3.0 * nm * nm * aonv * aonv
            temp = temp1 * root22
            deep.d2201 = temp * f220 * g201
            deep.d2211 = temp * f221 * g211
            temp1 = temp1 * aonv
            temp = temp1 * root32
            deep.d3210 = temp * f321 * g310
            deep.d3222 = temp * f322 * g322
            temp1 = temp1 * aonv
            temp = 2.0 * temp1 * root44
            deep.d4410 = temp * f441 * g410
            deep.d4422 = temp * f442 * g422
            temp1 = temp1 * aonv
            temp = temp1 * root52
            deep.d5220 = temp * f522 * g520
            deep.d5232 = temp * f523 * g532
            temp = 2.0 * temp1 * root54
            deep.d5421 = temp * f542 * g521
            deep.d5433 = temp * f543 * g533
            # xlamo: the satellite's starting position measured against the turning Earth;
            # xfact: how fast that position drifts when nothing is pushing it.
            deep.xlamo = (self.mo + self.nodeo + self.nodeo - theta - theta) % TWOPI
            deep.xfact = self.mdot + deep.dmdt + 2.0 * (self.nodedot + deep.dnodt - _EARTH_SPIN) - no

        else:                                         # once a day (geosynchronous)
            q22, q31, q33 = 1.7891679e-6, 2.1460748e-6, 2.2123015e-7
            g200 = 1.0 + emsq * (-2.5 + 0.8125 * emsq)
            g310 = 1.0 + 2.0 * emsq
            g300 = 1.0 + emsq * (-6.0 + 6.60937 * emsq)
            f220 = 0.75 * (1.0 + cosim) * (1.0 + cosim)
            f311 = 0.9375 * sinim * sinim * (1.0 + 3.0 * cosim) - 0.75 * (1.0 + cosim)
            f330 = 1.0 + cosim
            f330 = 1.875 * f330 * f330 * f330
            del1 = 3.0 * nm * nm * aonv * aonv
            deep.del2 = 2.0 * del1 * f220 * g200 * q22
            deep.del3 = 3.0 * del1 * f330 * g300 * q33 * aonv
            deep.del1 = del1 * f311 * g310 * q31 * aonv
            deep.xlamo = (self.mo + self.nodeo + self.argpo - theta) % TWOPI
            deep.xfact = self.mdot + xpidot - _EARTH_SPIN + deep.dmdt + deep.domdt + deep.dnodt - no

    # ------------------------------------------------------------------ deep space at a given time
    def _deep_secular(self, t, em, argpm, inclm, mm, nodem):
        """Apply the Sun's and Moon's steady drift, and resonance, for time t (minutes from epoch).

        Returns the updated eccentricity, perigee angle, inclination, mean anomaly, node and
        mean motion.
        """
        deep = self.deep
        no = self.no_unkozai
        em += deep.dedt * t
        inclm += deep.didt * t
        argpm += deep.domdt * t
        nodem += deep.dnodt * t
        mm += deep.dmdt * t
        nm = no
        if not deep.resonance:
            return em, argpm, inclm, mm, nodem, nm

        # Resonance has no neat formula, so it is integrated numerically: start at the epoch
        # and walk forward (or back) in 12-hour steps, tracking the satellite's position against
        # the turning Earth (xli) and its speed (xni), until within one step of time t.
        # Starting from the epoch every call keeps this function free of hidden state.
        step = 720.0 if t > 0.0 else -720.0
        half_step_squared = 259200.0                  # 720^2 / 2
        atime, xni, xli = 0.0, no, deep.xlamo
        while True:
            if deep.resonance == 1:
                # pushes from the three biggest lumps, and how those pushes change
                xndt = (deep.del1 * math.sin(xli - 0.13130908)
                        + deep.del2 * math.sin(2.0 * (xli - 2.8843198))
                        + deep.del3 * math.sin(3.0 * (xli - 0.37448087)))
                xnddt = (deep.del1 * math.cos(xli - 0.13130908)
                         + 2.0 * deep.del2 * math.cos(2.0 * (xli - 2.8843198))
                         + 3.0 * deep.del3 * math.cos(3.0 * (xli - 0.37448087)))
            else:
                g22, g32, g44, g52, g54 = 5.7686396, 0.95240898, 1.8014998, 1.0508330, 4.4108898
                xomi = self.argpo + self.argpdot * atime
                x2omi = xomi + xomi
                x2li = xli + xli
                xndt = (deep.d2201 * math.sin(x2omi + xli - g22) + deep.d2211 * math.sin(xli - g22)
                        + deep.d3210 * math.sin(xomi + xli - g32) + deep.d3222 * math.sin(-xomi + xli - g32)
                        + deep.d4410 * math.sin(x2omi + x2li - g44) + deep.d4422 * math.sin(x2li - g44)
                        + deep.d5220 * math.sin(xomi + xli - g52) + deep.d5232 * math.sin(-xomi + xli - g52)
                        + deep.d5421 * math.sin(xomi + x2li - g54) + deep.d5433 * math.sin(-xomi + x2li - g54))
                xnddt = (deep.d2201 * math.cos(x2omi + xli - g22) + deep.d2211 * math.cos(xli - g22)
                         + deep.d3210 * math.cos(xomi + xli - g32) + deep.d3222 * math.cos(-xomi + xli - g32)
                         + deep.d5220 * math.cos(xomi + xli - g52) + deep.d5232 * math.cos(-xomi + xli - g52)
                         + 2.0 * (deep.d4410 * math.cos(x2omi + x2li - g44) + deep.d4422 * math.cos(x2li - g44)
                                  + deep.d5421 * math.cos(xomi + x2li - g54) + deep.d5433 * math.cos(-xomi + x2li - g54)))
            xldot = xni + deep.xfact
            xnddt *= xldot
            if abs(t - atime) < 720.0:
                break
            xli += xldot * step + xndt * half_step_squared
            xni += xndt * step + xnddt * half_step_squared
            atime += step

        # finish with the part-step from the last whole step to time t
        ft = t - atime
        nm = xni + xndt * ft + xnddt * ft * ft * 0.5
        xl = xli + xldot * ft + xndt * ft * ft * 0.5
        theta = (deep.gsto + t * _EARTH_SPIN) % TWOPI   # which way Greenwich faces now
        if deep.resonance == 1:
            mm = xl - nodem - argpm + theta
        else:
            mm = xl - 2.0 * nodem + 2.0 * theta
        return em, argpm, inclm, mm, nodem, nm

    def _deep_periodics(self, t, ep, inclp, nodep, argpp, mp):
        """Add the monthly (Moon) and yearly (Sun) wobbles for time t (minutes from epoch)."""
        pe = pinc = pl = pgh = ph = 0.0
        for body in self.deep.bodies:
            # where the body is in its own orbit now, allowing for that orbit's eccentricity
            zm = body.mean_anomaly + body.mean_motion * t
            zf = zm + 2.0 * body.eccentricity * math.sin(zm)
            sinzf = math.sin(zf)
            f2 = 0.5 * sinzf * sinzf - 0.25
            f3 = -0.5 * sinzf * math.cos(zf)
            pe += body.e2 * f2 + body.e3 * f3
            pinc += body.i2 * f2 + body.i3 * f3
            pl += body.l2 * f2 + body.l3 * f3 + body.l4 * sinzf
            pgh += body.gh2 * f2 + body.gh3 * f3 + body.gh4 * sinzf
            ph += body.h2 * f2 + body.h3 * f3

        inclp += pinc
        ep += pe
        sinip, cosip = math.sin(inclp), math.cos(inclp)

        if inclp >= 0.2:
            # ordinary case: apply the wobbles to each angle directly
            ph /= sinip
            pgh -= cosip * ph
            argpp += pgh
            nodep += ph
            mp += pl
        else:
            # Orbit nearly in the equator's plane (most geostationary satellites): the node is
            # close to undefined there, so work with the tilt as a small vector instead
            # (the "Lyddane" form) and convert back afterwards.
            sinop, cosop = math.sin(nodep), math.cos(nodep)
            alfdp = sinip * sinop + ph * cosop + pinc * cosip * sinop
            betdp = sinip * cosop - ph * sinop + pinc * cosip * cosop
            nodep = math.fmod(nodep, TWOPI)
            xls = mp + argpp + pl + pgh + (cosip - pinc * sinip) * nodep
            xnoh = nodep
            nodep = math.atan2(alfdp, betdp)
            if abs(xnoh - nodep) > math.pi:           # keep the node on the same turn as before
                nodep += TWOPI if nodep < xnoh else -TWOPI
            mp += pl
            argpp = xls - mp - cosip * nodep
        return ep, inclp, nodep, argpp, mp

    # ------------------------------------------------------------------ position at a given time
    def teme(self, unix: float) -> tuple[float, float, float]:
        """Position in km at a unix time, in SGP4's own star-fixed frame ("TEME").

        Raises ValueError if the model breaks down, which means the satellite has decayed or
        the elements are far too old.
        """
        t = (unix - self.epoch) / 60.0                # minutes since the TLE's reference time

        # --- Step 1: steady changes from Earth's bulge, and drag's effect on the angles
        xmdf = self.mo + self.mdot * t
        argpdf = self.argpo + self.argpdot * t
        nodedf = self.nodeo + self.nodedot * t
        argpm, mm = argpdf, xmdf
        t2 = t * t
        nodem = nodedf + self.nodecf * t2
        tempa = 1.0 - self.cc1 * t                    # drag shrinking the orbit
        tempe = self.bstar * self.cc4 * t             # drag making it rounder
        templ = self.t2cof * t2                       # drag making it run ahead of schedule
        if self.isimp != 1:                           # higher-order drag terms
            delomg = self.omgcof * t
            delm = self.xmcof * ((1.0 + self.eta * math.cos(xmdf)) ** 3 - self.delmo)
            temp = delomg + delm
            mm = xmdf + temp
            argpm = argpdf - temp
            t3 = t2 * t
            t4 = t3 * t
            tempa = tempa - self.d2 * t2 - self.d3 * t3 - self.d4 * t4
            tempe = tempe + self.bstar * self.cc5 * (math.sin(mm) - self.sinmao)
            templ = templ + self.t3cof * t3 + t4 * (self.t4cof + t * self.t5cof)
        nm, em, inclm = self.no_unkozai, self.ecco, self.inclo

        # --- Step 2 (high orbits only): steady pull of Sun and Moon, and resonance
        if self.is_deep_space:
            em, argpm, inclm, mm, nodem, nm = self._deep_secular(t, em, argpm, inclm, mm, nodem)
            if nm <= 0.0:
                raise ValueError("orbit model broke down (mean motion not positive)")

        # --- Step 3: apply drag to the orbit's size and shape
        am = (_XKE / nm) ** _X2O3 * tempa * tempa     # semi-major axis now, Earth radii
        nm = _XKE / am ** 1.5
        em -= tempe
        if em >= 1.0 or em < -0.001:
            raise ValueError("orbit model broke down (eccentricity out of range)")
        if em < 1.0e-6:
            em = 1.0e-6
        mm += self.no_unkozai * templ
        xlm = mm + argpm + nodem
        nodem = math.fmod(nodem, TWOPI)
        argpm %= TWOPI
        xlm %= TWOPI
        mm = (xlm - argpm - nodem) % TWOPI

        # --- Step 4 (high orbits only): monthly and yearly wobbles from Moon and Sun
        ep, xincp, argpp, nodep, mp = em, inclm, argpm, nodem, mm
        sinip, cosip = math.sin(inclm), math.cos(inclm)
        aycof, xlcof = self.aycof, self.xlcof
        con41, x1mth2, x7thm1 = self.con41, self.x1mth2, self.x7thm1
        if self.is_deep_space:
            ep, xincp, nodep, argpp, mp = self._deep_periodics(t, ep, xincp, nodep, argpp, mp)
            if xincp < 0.0:                           # a negative tilt is the same orbit seen "flipped"
                xincp = -xincp
                nodep += math.pi
                argpp -= math.pi
            if ep < 0.0 or ep > 1.0:
                raise ValueError("orbit model broke down (eccentricity out of range)")
            # the tilt has changed, so the terms that depend on it must be recalculated
            sinip, cosip = math.sin(xincp), math.cos(xincp)
            aycof = -0.5 * _J3OJ2 * sinip
            if abs(cosip + 1.0) > 1.5e-12:
                xlcof = -0.25 * _J3OJ2 * sinip * (3.0 + 5.0 * cosip) / (1.0 + cosip)
            else:
                xlcof = -0.25 * _J3OJ2 * sinip * (3.0 + 5.0 * cosip) / 1.5e-12
            cosisq = cosip * cosip
            con41 = 3.0 * cosisq - 1.0
            x1mth2 = 1.0 - cosisq
            x7thm1 = 7.0 * cosisq - 1.0

        # --- Step 5: slow wobble from Earth's pear shape, then solve Kepler's equation.
        # Kepler's equation links "how much time has passed" to "where on the ellipse", and can
        # only be solved by repeated refinement (Newton's method, at most 10 rounds).
        axnl = ep * math.cos(argpp)
        temp = 1.0 / (am * (1.0 - ep * ep))
        aynl = ep * math.sin(argpp) + temp * aycof
        xl = mp + argpp + nodep + temp * xlcof * axnl
        u = (xl - nodep) % TWOPI
        eo1, correction, rounds = u, 9999.9, 1
        sineo1 = coseo1 = 0.0
        while abs(correction) >= 1.0e-12 and rounds <= 10:
            sineo1, coseo1 = math.sin(eo1), math.cos(eo1)
            correction = 1.0 - coseo1 * axnl - sineo1 * aynl
            correction = (u - aynl * coseo1 + axnl * sineo1 - eo1) / correction
            if abs(correction) >= 0.95:               # never jump too far in one round
                correction = 0.95 if correction > 0.0 else -0.95
            eo1 += correction
            rounds += 1

        # --- Step 6: fast wobbles (twice per orbit) from Earth's bulge, then the position
        ecose = axnl * coseo1 + aynl * sineo1
        esine = axnl * sineo1 - aynl * coseo1
        el2 = axnl * axnl + aynl * aynl
        pl = am * (1.0 - el2)
        if pl < 0.0:
            raise ValueError("orbit model broke down (orbit has decayed)")
        rl = am * (1.0 - ecose)                       # distance from Earth's centre, Earth radii
        betal = math.sqrt(1.0 - el2)
        temp = esine / (1.0 + betal)
        sinu = am / rl * (sineo1 - aynl - axnl * temp)
        cosu = am / rl * (coseo1 - axnl + aynl * temp)
        su = math.atan2(sinu, cosu)                   # angle round the orbit from the equator crossing
        sin2u = (cosu + cosu) * sinu
        cos2u = 1.0 - 2.0 * sinu * sinu
        temp = 1.0 / pl
        temp1 = 0.5 * _J2 * temp
        temp2 = temp1 * temp
        mrt = rl * (1.0 - 1.5 * temp2 * betal * con41) + 0.5 * temp1 * x1mth2 * cos2u
        if mrt < 1.0:                                 # closer to the centre than the surface is
            raise ValueError("orbit model broke down (satellite has decayed)")
        su -= 0.25 * temp2 * x7thm1 * sin2u
        xnode = nodep + 1.5 * temp2 * cosip * sin2u
        xinc = xincp + 1.5 * temp2 * cosip * sinip * cos2u

        # Turn "angle round a tilted, rotated orbit" into x, y, z.
        sinsu, cossu = math.sin(su), math.cos(su)
        snod, cnod = math.sin(xnode), math.cos(xnode)
        sini, cosi = math.sin(xinc), math.cos(xinc)
        xmx, xmy = -snod * cosi, cnod * cosi
        r = mrt * _RE72                               # distance in km
        return (r * (xmx * sinsu + cnod * cossu), r * (xmy * sinsu + snod * cossu), r * sini * sinsu)

    def ecef(self, unix: float) -> tuple[float, float, float]:
        """Position in km in coordinates fixed to the turning Earth (x through 0 deg longitude)."""
        x, y, z = self.teme(unix)
        g = gmst(unix)
        c, s = math.cos(g), math.sin(g)
        return (c * x + s * y, -s * x + c * y, z)

    def subpoint(self, unix: float) -> tuple[float, float, float]:
        """The point on the ground directly below: latitude, longitude (degrees), height (km)."""
        x, y, z = self.ecef(unix)
        lon = math.atan2(y, x)
        p = math.hypot(x, y)
        # The Earth is slightly flattened, so latitude has to be found by a few refinements.
        lat = math.atan2(z, p * (1.0 - _E2))
        n = _A84
        for _ in range(6):
            sl = math.sin(lat)
            n = _A84 / math.sqrt(1.0 - _E2 * sl * sl)
            lat = math.atan2(z + _E2 * n * sl, p)
        alt = p / math.cos(lat) - n if abs(lat) < 1.4 else z / math.sin(lat) - n * (1.0 - _E2)
        return (lat / DEG, lon / DEG, alt)


# =============================================================================================
#  The observer: a fixed point on the ground
# =============================================================================================

class Observer:
    """Where you are standing. look() gives the direction and distance to a point in space."""

    def __init__(self, latitude: float, longitude: float, altitude_m: float = 0.0):
        self.latitude, self.longitude, self.altitude_m = latitude, longitude, altitude_m
        lat, lon, h = latitude * DEG, longitude * DEG, (altitude_m or 0.0) / 1000.0
        sl, cl = math.sin(lat), math.cos(lat)
        so, co = math.sin(lon), math.cos(lon)
        n = _A84 / math.sqrt(1.0 - _E2 * sl * sl)
        # the observer's own position in Earth-fixed km
        self.pos = ((n + h) * cl * co, (n + h) * cl * so, (n * (1.0 - _E2) + h) * sl)
        # three directions at the observer: due east, due north, straight up
        self._east = (-so, co, 0.0)
        self._north = (-sl * co, -sl * so, cl)
        self._up = (cl * co, cl * so, sl)

    def look(self, ecef: tuple[float, float, float]) -> tuple[float, float, float]:
        """Azimuth (degrees from north), elevation (degrees above the horizon) and range (km)."""
        dx, dy, dz = ecef[0] - self.pos[0], ecef[1] - self.pos[1], ecef[2] - self.pos[2]
        east = self._east[0] * dx + self._east[1] * dy
        north = self._north[0] * dx + self._north[1] * dy + self._north[2] * dz
        up = self._up[0] * dx + self._up[1] * dy + self._up[2] * dz
        rng = math.sqrt(dx * dx + dy * dy + dz * dz)
        return (math.atan2(east, north) / DEG % 360.0, math.asin(up / rng) / DEG, rng)

    def elevation(self, sat: Satellite, unix: float) -> float:
        """How high the satellite is above the horizon, in degrees (negative = below)."""
        return self.look(sat.ecef(unix))[1]


# =============================================================================================
#  The Sun: is the sky dark, and is the satellite lit?
# =============================================================================================

def sun_eci(unix: float) -> tuple[float, float, float]:
    """Sun's position in km relative to the Earth (almanac formula, good to about 0.01 degree)."""
    n = julian_date(unix) - 2451545.0                 # days since noon on 1 Jan 2000
    mean_longitude = (280.460 + 0.9856474 * n) % 360.0
    g = ((357.528 + 0.9856003 * n) % 360.0) * DEG     # where the Earth is in its yearly orbit
    lam = (mean_longitude + 1.915 * math.sin(g) + 0.020 * math.sin(2.0 * g)) * DEG
    tilt = (23.439 - 0.0000004 * n) * DEG             # tilt of the Earth's axis
    r = (1.00014 - 0.01671 * math.cos(g) - 0.00014 * math.cos(2.0 * g)) * _AU_KM
    return (r * math.cos(lam), r * math.cos(tilt) * math.sin(lam), r * math.sin(tilt) * math.sin(lam))


def sun_ecef(unix: float) -> tuple[float, float, float]:
    """Sun's position in km in the frame that turns with the Earth (the one Observer uses)."""
    x, y, z = sun_eci(unix)
    g = gmst(unix)
    c, s = math.cos(g), math.sin(g)
    return (c * x + s * y, -s * x + c * y, z)


def sun_elevation(observer: Observer, unix: float) -> float:
    """How high the Sun is for the observer, in degrees (negative = below the horizon)."""
    return observer.look(sun_ecef(unix))[1]


def is_sunlit(sat: Satellite, unix: float) -> bool:
    """True when the satellite is outside the Earth's shadow.

    The shadow is treated as a cylinder behind the Earth, with the Earth's flattening allowed
    for by stretching the polar axis until the Earth is a sphere. Of the shadow models tried,
    this one matched N2YO's visible-pass durations best (within about 20 s over 15 passes).
    """
    rx, ry, rz = sat.teme(unix)
    sx, sy, sz = sun_eci(unix)
    rz /= 1.0 - _F84
    sz /= 1.0 - _F84
    sun_distance = math.sqrt(sx * sx + sy * sy + sz * sz)
    ux, uy, uz = sx / sun_distance, sy / sun_distance, sz / sun_distance
    toward_sun = rx * ux + ry * uy + rz * uz
    if toward_sun >= 0.0:
        return True                                   # on the day side of the Earth
    # on the night side: lit only if far enough off the Earth-Sun line to clear the shadow
    px, py, pz = rx - toward_sun * ux, ry - toward_sun * uy, rz - toward_sun * uz
    return math.sqrt(px * px + py * py + pz * pz) > _A84


# =============================================================================================
#  Brightness: how bright does a sunlit satellite look?
# =============================================================================================
#
# Brightness is given as a magnitude, the astronomers' scale where SMALLER means BRIGHTER:
# the brightest stars are about 0, the faintest the eye can see about 6, Venus about -4.
#
# How bright a satellite looks depends on three things:
#   1. how far away it is                     (calculated here)
#   2. how much of its sunlit side faces you  (calculated here, from the "phase angle")
#   3. how big and shiny it is                (NOT in the orbit data: it has to be looked up)
#
# Number 3 is the satellite's "standard magnitude": how bright it looks from 1000 km away when
# half of it is lit. The table below holds the few that are built in; the figures are the
# "intrinsic brightness" listed by Heavens-Above (heavens-above.com, read December 2026).
# For any other satellite the user can type a figure in on the options screen.
STANDARD_MAGNITUDES = {
    25544: -1.8,    # International Space Station
    48274: 0.0,     # Chinese space station (Tianhe)
    20580: 2.2,     # Hubble Space Telescope
}


def phase_angle(sat: Satellite, observer: Observer, unix: float) -> float:
    """The angle at the satellite between the Sun and the observer, in degrees.

    0 means the Sun is right behind you, so you see the satellite's fully lit face (like a full
    moon). 90 means you see it half lit. Near 180 it is between you and the Sun and you see
    almost only its dark side.
    """
    sat_pos = sat.ecef(unix)
    sun_pos = sun_ecef(unix)
    to_sun = [sun_pos[i] - sat_pos[i] for i in range(3)]
    to_observer = [observer.pos[i] - sat_pos[i] for i in range(3)]
    dot = sum(a * b for a, b in zip(to_sun, to_observer))
    lengths = math.sqrt(sum(a * a for a in to_sun)) * math.sqrt(sum(b * b for b in to_observer))
    return math.acos(max(-1.0, min(1.0, dot / lengths))) / DEG


def apparent_magnitude(standard_magnitude: float, range_km: float, phase_degrees: float) -> float:
    """How bright the satellite looks, as a magnitude (smaller = brighter).

    The satellite is treated as a matt white ball. That is the usual simple model; real
    satellites have flat panels that can glint or hide, so expect to be out by a magnitude
    either way.

        distance:  five magnitudes fainter for every ten times further away
        phase:     a matt ball reflects  sin(p) + (pi - p) * cos(p)  towards you, which is
                   1 when half lit (p = 90 degrees) and pi when fully lit (p = 0)

    Both terms are zero at 1000 km and half lit, where the answer is the standard magnitude.
    """
    p = phase_degrees * DEG
    lit_share = math.sin(p) + (math.pi - p) * math.cos(p)
    if lit_share < 1e-9:
        return float("inf")                           # only the dark side faces the observer
    return standard_magnitude + 5.0 * math.log10(range_km / 1000.0) - 2.5 * math.log10(lit_share)


# =============================================================================================
#  Passes
# =============================================================================================

class Pass(NamedTuple):
    """One stretch of time with the satellite above the horizon. Times are unix seconds."""
    start: float
    peak: float
    end: float
    max_elevation: float


def _bisect(func, lo: float, hi: float, tolerance: float = 0.25) -> float:
    """The time between lo and hi where func crosses zero, to within `tolerance` seconds."""
    f_lo = func(lo)
    while hi - lo > tolerance:
        mid = 0.5 * (lo + hi)
        f_mid = func(mid)
        if (f_mid > 0.0) == (f_lo > 0.0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _maximise(func, lo: float, hi: float, tolerance: float = 0.5) -> float:
    """The time between lo and hi where func is highest (golden-section search)."""
    ratio = 0.6180339887498949
    a, b = lo, hi
    c, d = b - ratio * (b - a), a + ratio * (b - a)
    fc, fd = func(c), func(d)
    while b - a > tolerance:
        if fc > fd:
            b, d, fd = d, c, fc
            c = b - ratio * (b - a)
            fc = func(c)
        else:
            a, c, fc = c, d, fd
            d = a + ratio * (b - a)
            fd = func(d)
    return 0.5 * (a + b)


def find_passes(sat: Satellite, observer: Observer, start: float, days: float,
                step: float | None = None) -> list[Pass]:
    """Every pass between `start` and `start + days`.

    Method: check the satellite's height above the horizon at regular steps; wherever it changes
    from below to above (or back), narrow down the exact crossing time.

    Edge cases, handled the way N2YO handles them:
      * a pass already under way at `start` is included, with its true rise time;
      * a satellite that never sets (geostationary) gives one "pass" covering the whole period;
      * a pass still under way at the end is followed until it sets, or cut at the end if it
        does not set within one more orbit.
    """
    if step is None:
        # low satellites cross the sky in minutes; high ones take hours
        step = 120.0 if sat.is_deep_space else 30.0
    one_orbit = min(sat.period_minutes * 60.0, 86400.0)

    def height(t: float) -> float:
        return observer.elevation(sat, t)

    def finish(rise: float, sett: float) -> Pass:
        peak = _maximise(height, rise, sett)
        return Pass(rise, peak, sett, height(peak))

    end = start + days * 86400.0
    passes: list[Pass] = []
    rise = None
    t, previous = start, height(start)

    if previous > 0.0:
        # Already up. Step backwards to find when it rose, looking back one orbit at most.
        back = start
        while back > start - one_orbit and height(back) > 0.0:
            back -= step
        rise = _bisect(height, back, back + step) if height(back) <= 0.0 else start

    while t < end:
        following = min(t + step, end)
        current = height(following)
        if previous <= 0.0 < current:
            rise = _bisect(height, t, following)
        elif previous > 0.0 >= current and rise is not None:
            passes.append(finish(rise, _bisect(height, t, following)))
            rise = None
        t, previous = following, current

    if rise is not None:
        # Still up at the end of the period: follow it until it sets.
        t = end
        while t < end + one_orbit and height(t) > 0.0:
            t += step
        sett = _bisect(height, t - step, t) if height(t) <= 0.0 else end
        passes.append(finish(rise, sett))
    return passes


def radio_pass(sat: Satellite, observer: Observer, p: Pass) -> dict:
    """One pass in the field layout N2YO uses for its "radio passes", plus one extra: "sunEl".

    "sunEl" is how high the Sun is for the observer at the peak of the pass, in degrees. The
    radio signal is the same by day and by night, so it plays no part in the timing. It is there
    for satellites that take pictures in visible light (weather satellites): when the Sun is
    below the horizon the ground under the satellite is dark and those pictures come out black.
    """
    start_az = observer.look(sat.ecef(p.start))[0]
    peak_az = observer.look(sat.ecef(p.peak))[0]
    end_az = observer.look(sat.ecef(p.end))[0]
    return {
        "sunEl": round(sun_elevation(observer, p.peak), 1),
        # The start is rounded down, never up: a satellite that is already above the horizon must
        # not be reported as starting a fraction of a second in the future.
        "startAz": round(start_az, 2), "startAzCompass": compass(start_az), "startUTC": int(math.floor(p.start)),
        "maxAz": round(peak_az, 2), "maxAzCompass": compass(peak_az), "maxEl": round(p.max_elevation, 2),
        "maxUTC": int(round(p.peak)),
        "endAz": round(end_az, 2), "endAzCompass": compass(end_az), "endUTC": int(round(p.end)),
    }


# N2YO lists a pass as "visual" when the satellite is sunlit while the Sun is below the
# observer's horizon (no twilight margin), and only if the pass peaks at 10 degrees or more.
# Both values were found by comparing against N2YO's own results.
VISUAL_SUN_LIMIT = 0.0
VISUAL_MIN_PEAK = 10.0


def visual_pass(sat: Satellite, observer: Observer, p: Pass, sun_limit: float = VISUAL_SUN_LIMIT,
                min_peak: float = VISUAL_MIN_PEAK, step: float = 5.0,
                standard_magnitude: float | None = None) -> dict | None:
    """The pass in N2YO's "visual passes" layout, or None if it does not count as visible.

    Visible means: satellite above the horizon and in sunlight, while the Sun is below
    `sun_limit` degrees for the observer. `duration` is the visible time in seconds.

    "mag" is the brightest the satellite gets while visible (a magnitude, smaller = brighter).
    It needs the satellite's `standard_magnitude`; without one "mag" is None.

    High satellites (GPS, geostationary) are too far away to see with the naked eye, and N2YO
    lists no visual passes for them either, so they always return None.
    """
    if sat.is_deep_space or p.max_elevation < min_peak:
        return None
    first_visible = None
    visible_samples = 0      # counted, not first-to-last: a satellite skimming the shadow's
    brightest = None         # edge can dip in and out of sunlight during one pass
    t = p.start
    while t <= p.end:
        if sun_elevation(observer, t) < sun_limit and is_sunlit(sat, t):
            if first_visible is None:
                first_visible = t
            visible_samples += 1
            if standard_magnitude is not None:
                distance = observer.look(sat.ecef(t))[2]
                now = apparent_magnitude(standard_magnitude, distance, phase_angle(sat, observer, t))
                if brightest is None or now < brightest:
                    brightest = now
        t += step
    if first_visible is None:
        return None
    data = radio_pass(sat, observer, p)
    data["startEl"] = round(max(observer.elevation(sat, p.start), 0.0), 2)
    data["endEl"] = round(max(observer.elevation(sat, p.end), 0.0), 2)
    data["mag"] = None if brightest is None or math.isinf(brightest) else round(brightest, 1)
    data["duration"] = int(round(visible_samples * step))
    data["startVisibility"] = int(round(first_visible))
    return data


def position(sat: Satellite, observer: Observer, unix: float) -> dict:
    """Where the satellite is right now, in the field layout N2YO uses for "positions"."""
    lat, lon, alt = sat.subpoint(unix)
    az, el, _ = observer.look(sat.ecef(unix))
    x, y, z = sat.teme(unix)
    return {
        "satlatitude": round(lat, 8), "satlongitude": round(lon, 8), "sataltitude": round(alt, 2),
        "azimuth": round(az, 2), "elevation": round(el, 2),
        "ra": round(math.atan2(y, x) / DEG % 360.0, 8),          # position against the stars
        "dec": round(math.atan2(z, math.hypot(x, y)) / DEG, 8),
        "timestamp": int(unix),
    }
