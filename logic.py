"""
logic.py - the "brain" of the project. Pure Python, no web stuff.
Three jobs:
  1. check_odometer()   -> detect possible odometer rollback
  2. calculate_score()  -> condition score out of 100
  3. forecast_costs()   -> estimated repair/maintenance cost (in INR)
These are simple RULE-BASED formulas (no machine learning).
You can improve the numbers later without touching the rest of the app.
"""
from datetime import date

# Standard inspection checklist the mechanic must fill (rating 1 = terrible, 5 = excellent)
CHECKLIST = [
    "engine", "transmission", "brakes", "suspension", "tyres",
    "electricals", "ac", "body_and_paint", "chassis", "flood_signs",
]
# Failures in these parts hurt the score more
CRITICAL_PARTS = {"engine", "transmission", "chassis", "flood_signs"}


def check_odometer(readings):
    """
    readings = list of (date, odometer_km) from ownership + service records.
    If the odometer value ever goes DOWN as time moves forward -> possible rollback.
    Returns a list of warning strings (empty list = no problem found).
    """
    ordered = sorted(readings, key=lambda r: r[0])
    flags = []
    for prev, cur in zip(ordered, ordered[1:]):
        if cur[1] < prev[1]:
            flags.append(
                f"Odometer dropped from {prev[1]} km ({prev[0]}) to {cur[1]} km ({cur[0]}) "
                f"- possible rollback"
            )
    return flags


def calculate_score(owner_count, claims, odometer_flags, items):
    """
    Start at 100 and subtract points for every problem.
    claims = list of dicts like {"severity": "minor"/"major"/"flood"}
    items  = list of dicts like {"part": "engine", "rating": 2}
    Returns (score, reasons) - reasons explains each deduction in plain English.
    """
    score = 100
    reasons = []

    # 1. Too many owners
    if owner_count > 2:
        penalty = (owner_count - 2) * 4
        score -= penalty
        reasons.append(f"-{penalty}: {owner_count} previous owners")

    # 2. Insurance claims
    claim_penalty = {"minor": 3, "major": 10, "flood": 20}
    for c in claims:
        penalty = claim_penalty.get(c["severity"], 3)
        score -= penalty
        reasons.append(f"-{penalty}: {c['severity']} insurance claim")

    # 3. Odometer rollback
    if odometer_flags:
        score -= 25
        reasons.append("-25: possible odometer rollback detected")

    # 4. Mechanic's checklist
    for it in items:
        critical = it["part"] in CRITICAL_PARTS
        if it["rating"] <= 2:
            penalty = 8 if critical else 4
        elif it["rating"] == 3:
            penalty = 3 if critical else 1
        else:
            penalty = 0
        if penalty:
            score -= penalty
            reasons.append(f"-{penalty}: {it['part']} rated {it['rating']}/5")

    score = max(0, min(100, score))
    return score, reasons


def risk_level(score):
    if score >= 80:
        return "LOW"
    if score >= 60:
        return "MEDIUM"
    return "HIGH"


def forecast_costs(year, odometer_km, score):
    """
    Very simple estimate (INR) of maintenance + repair spend for the next 12 / 24 months.
    Older car + more km + lower score = higher cost. Numbers are illustrative.
    """
    age = max(date.today().year - year, 0)
    base_12 = 8000 + age * 1500 + (odometer_km / 10000) * 600
    condition_factor = 1 + (100 - score) / 50      # score 100 -> x1.0, score 50 -> x2.0
    cost_12 = round(base_12 * condition_factor, -2)
    cost_24 = round(cost_12 * 2.1, -2)
    return int(cost_12), int(cost_24)
