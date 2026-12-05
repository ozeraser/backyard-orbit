"""The capture plan: which upcoming passes a receiver should record.

Nothing here talks to a receiver: build_plan() takes
pass lists that the satellite coordinators have already worked out and marks each pass "record" or
"skip", with the reason. A receiver (for example a Raspberry Pi with a radio) is meant to read the
result from the plan sensor and keep its own copy, so it carries on if the network drops.

No Home Assistant imports, so this file can be tested, and reused, by itself.
"""
from __future__ import annotations

SKIP_TOO_LOW = "too_low"         # the pass peaks below the lowest height worth recording
SKIP_CLASH = "clash"             # it overlaps a pass that was chosen instead


def build_plan(satellites: list[dict], now: float, hours: float = 48.0, min_peak: float = 25.0,
               gap: float = 60.0, prefer: int | None = None) -> list[dict]:
    """Decide which passes to record. Returns one dict per pass, soonest first.

    satellites  one dict per tracked satellite: {"norad": 25544, "name": "ISS (ZARYA)",
                "passes": [{"startUTC": ..., "endUTC": ..., "maxEl": ...}, ...]}
    now         unix time; passes that have already ended are left out
    hours       how far ahead to plan
    min_peak    lowest peak height worth recording, degrees
    gap         seconds a receiver needs between the end of one recording and the next start
    prefer      catalogue number of the satellite that wins a clash; None: the higher pass wins

    A receiver records one thing at a time. Where passes overlap, the preferred satellite wins,
    then the higher pass, then the earlier one.

    Each returned dict: norad, name, start_unix, end_unix, max_elevation, record (bool), and for
    a skipped pass reason ("too_low" or "clash") and, for a clash, clash_with (the winner's name).
    """
    limit = now + hours * 3600.0
    plan = []
    for satellite in satellites:
        for one in satellite.get("passes") or []:
            if one["endUTC"] <= now or one["startUTC"] >= limit:
                continue
            plan.append({
                "norad": satellite["norad"],
                "name": satellite["name"],
                "start_unix": int(round(one["startUTC"])),
                "end_unix": int(round(one["endUTC"])),
                "max_elevation": round(float(one["maxEl"]), 1),
                "record": False,
            })

    candidates = []
    for item in plan:
        if item["max_elevation"] < min_peak:
            item["reason"] = SKIP_TOO_LOW
        else:
            candidates.append(item)

    # Best first: the preferred satellite, then the higher pass, then the earlier one.
    candidates.sort(key=lambda item: (item["norad"] != prefer, -item["max_elevation"], item["start_unix"]))
    chosen: list[dict] = []
    for item in candidates:
        winner = next((other for other in chosen
                       if item["start_unix"] < other["end_unix"] + gap
                       and other["start_unix"] < item["end_unix"] + gap), None)
        if winner is None:
            item["record"] = True
            chosen.append(item)
        else:
            item["reason"] = SKIP_CLASH
            item["clash_with"] = winner["name"]

    plan.sort(key=lambda item: (item["start_unix"], item["norad"]))
    return plan
