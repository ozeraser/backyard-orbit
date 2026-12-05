"""Tests for the capture plan (plan.py).   python tests/test_plan.py"""
import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "plan", os.path.join(HERE, "..", "custom_components", "satellitetracker_local", "plan.py"))
plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan)

NOW = 1_000_000.0
MIN = 60.0


def a_pass(start_min, length_min, peak):
    return {"startUTC": NOW + start_min * MIN, "endUTC": NOW + (start_min + length_min) * MIN, "maxEl": peak}


ISS = {"norad": 25544, "name": "ISS", "passes": [
    a_pass(-20, 10, 80),        # already over: left out
    a_pass(-2, 10, 40),         # under way: still listed
    a_pass(100, 10, 27),        # clashes with the Meteor pass below, which is higher
    a_pass(300, 10, 12),        # too low
    a_pass(60 * 60, 10, 70),    # beyond 48 hours: left out
]}
METEOR = {"norad": 57166, "name": "Meteor M2-3", "passes": [
    a_pass(95, 14, 49),
    a_pass(200, 14, 25),        # exactly at the limit: recorded
    a_pass(215, 14, 60),        # starts 1 minute after the one above ends... with a 2 minute gap that is a clash
]}


def summary(result):
    return [(p["name"], round((p["start_unix"] - NOW) / MIN), p["record"], p.get("reason"), p.get("clash_with")) for p in result]


result = plan.build_plan([ISS, METEOR], NOW, hours=48, min_peak=25, gap=120)
assert summary(result) == [
    ("ISS", -2, True, None, None),
    ("Meteor M2-3", 95, True, None, None),
    ("ISS", 100, False, "clash", "Meteor M2-3"),
    ("Meteor M2-3", 200, False, "clash", "Meteor M2-3"),
    ("Meteor M2-3", 215, True, None, None),
    ("ISS", 300, False, "too_low", None),
], summary(result)

# with no gap needed, the two back-to-back Meteor passes can both be recorded
no_gap = plan.build_plan([ISS, METEOR], NOW, min_peak=25, gap=0)
assert [p["record"] for p in no_gap if p["name"] == "Meteor M2-3"] == [True, True, True]

# preferring the ISS turns the clash around, even though its pass is lower
iss_first = plan.build_plan([ISS, METEOR], NOW, min_peak=25, gap=120, prefer=25544)
assert summary(iss_first)[1:3] == [("Meteor M2-3", 95, False, "clash", "ISS"), ("ISS", 100, True, None, None)], summary(iss_first)

# a preferred satellite still has to clear the lowest height
assert [p for p in iss_first if p["name"] == "ISS"][-1]["reason"] == "too_low"

# nothing recorded ever overlaps something else recorded
for case in (result, no_gap, iss_first):
    kept = [p for p in case if p["record"]]
    assert all(a["end_unix"] <= b["start_unix"] for a, b in zip(kept, kept[1:])), kept

assert plan.build_plan([], NOW) == [] and plan.build_plan([{"norad": 1, "name": "x", "passes": None}], NOW) == []
print("capture plan: all checks passed")
