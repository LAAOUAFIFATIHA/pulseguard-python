"""Runner rating (Elo-like) with ranks, heart-rate zones and an endurance score.

Motivational only: not a medical or fitness assessment.
"""
from __future__ import annotations

START = 500
MAX_DELTA = 60
RANKS = ["Rookie", "Pacer", "Racer", "Master", "Grand Master", "Legend"]
ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]
GOALS = [(21097, "Half marathon done", 18), (10000, "10K done", 10), (5000, "5K done", 6)]


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return min(hi, max(lo, x))


def rank_of(rating: float) -> dict:
    """Every 1000 points a rank, every 100 points a division (X lowest, I highest)."""
    r = max(0, int(rating))
    idx = min(5, r // 1000)
    name = RANKS[idx]
    if r >= 6000:
        return {"idx": idx, "name": name, "division": None, "label": name, "to_next_rank": None, "next_rank": None,
                "progress": 1.0}
    division = 10 - (r % 1000) // 100
    return {
        "idx": idx, "name": name, "division": division, "label": f"{name} {ROMAN[division - 1]}",
        "to_next_rank": (idx + 1) * 1000 - r if idx < 5 else None,
        "next_rank": RANKS[idx + 1] if idx < 5 else None,
        "progress": (r % 1000) / 1000,
    }


def ineligible(run: dict) -> str | None:
    if run["seconds"] < 300:
        return "Shorter than 5 minutes"
    if (run.get("max_speed_kmh") or 0) > 25:
        return "Impossible running speed"
    return None


def zone_seconds(blocks: list[dict], max_hr: float) -> list[int]:
    """Seconds in heart-rate zones 1-5."""
    z = [0.0] * 5
    for b in blocks:
        hr = b.get("avg_hr")
        if hr is None:
            continue
        p = hr / max_hr
        i = 0 if p < 0.6 else 1 if p < 0.7 else 2 if p < 0.8 else 3 if p < 0.9 else 4
        z[i] += b["seconds"]
    return [round(x) for x in z]


def drift(hrs: list[float | None]) -> float:
    """Average of the last third minus average of the first third."""
    v = [x for x in hrs if x is not None]
    if len(v) < 6:
        return 0.0
    third = len(v) // 3
    return sum(v[-third:]) / third - sum(v[:third]) / third


def endurance_score(zones: list[int], drift_bpm: float, seconds: float) -> int:
    """0-100: 50 % time in zones 2-3, 30 % low drift, 20 % duration (60 min = full)."""
    total = sum(zones) or 1
    in_zone = (zones[1] + zones[2]) / total
    return round(100 * (0.5 * in_zone + 0.3 * (1 - _clamp(drift_bpm / 20)) + 0.2 * _clamp(seconds / 3600)))


def performance(run: dict) -> float:
    km = run["distance_m"] / 1000
    speed = run["distance_m"] / run["seconds"] * 3.6 if run["seconds"] else 0
    zones = run.get("zones") or [0] * 5
    in_zone = (zones[1] + zones[2]) / (sum(zones) or 1)
    return (0.35 * _clamp(km / 10) + 0.25 * _clamp((speed - 6) / 10) + 0.25 * in_zone
            + 0.15 * (1 - _clamp((run.get("drift_bpm") or 0) / 20)))


def expected(rating: float) -> float:
    return 0.3 + 0.55 * _clamp(rating / 6000)


def k_factor(runs_rated: int) -> int:
    return 40 if runs_rated < 20 else 20 if runs_rated < 60 else 12


def difficulty(run: dict) -> float:
    f = 1.0
    if (run.get("avg_temp_c") or 0) >= 37:
        f += 0.15
    if (run.get("avg_humidity") or 0) > 70:
        f += 0.1
    hour = run.get("start_hour")
    if hour is not None and (hour < 6 or hour >= 21):
        f += 0.1
    return min(1.5, f)


def rate_run(run: dict, rating: float, runs_rated: int, simulated: bool = True) -> tuple[int, list[str]]:
    """Rating change for a finished run. Never negative. Returns (delta, reasons)."""
    why = ineligible(run)
    if why:
        return 0, [f"Not rated: {why}"]
    if run.get("urgent"):
        return 0, ["No gain after an urgent alert: rest is part of training"]
    reasons = []
    gain = max(0.0, k_factor(runs_rated) * (performance(run) - expected(rating)))
    if gain > 0:
        reasons.append(f"+{gain:.1f} performance")
    goal = next((g for g in GOALS if run["distance_m"] >= g[0]), None)
    if goal:
        bonus = goal[2] * max(0.5, 1.5 - rating / 4000)
        gain += bonus
        reasons.append(f"+{bonus:.1f} {goal[1]}")
    bonus = 3.0  # finishing a run always counts a little
    gain += bonus
    reasons.append(f"+{bonus:.1f} run finished")
    diff = difficulty(run)
    gain *= diff
    if diff > 1:
        reasons.append(f"x{diff:.2f} tough conditions")
    if simulated:
        gain *= 0.5
        reasons.append("x0.5 simulated data")
    return min(MAX_DELTA, round(gain)), reasons
