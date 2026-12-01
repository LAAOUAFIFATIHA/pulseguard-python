"""Badges and personal records, computed from saved runs."""
from __future__ import annotations

from datetime import date, datetime, timedelta

RARITY = {
    "common": ("Common", "#D77A7D"),
    "uncommon": ("Uncommon", "#B23A48"),
    "rare": ("Rare", "#8C2F39"),
    "epic": ("Epic", "#69212D"),
    "legendary": ("Legendary", "#461220"),
}


def _day(run: dict) -> date:
    return datetime.fromisoformat(run["started_at"]).date()


def _hour(run: dict) -> int:
    return datetime.fromisoformat(run["started_at"]).hour


def longest_streak(runs: list[dict]) -> int:
    days = sorted({_day(r) for r in runs})
    best = cur = 0
    prev = None
    for d in days:
        cur = cur + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        best, prev = max(best, cur), d
    return best


def most_runs_in_a_week(runs: list[dict]) -> int:
    weeks: dict[date, int] = {}
    for r in runs:
        d = _day(r)
        monday = d - timedelta(days=d.weekday())
        weeks[monday] = weeks.get(monday, 0) + 1
    return max(weeks.values(), default=0)


def fastest(runs: list[dict], km: float) -> int | None:
    """Fastest time (s) for a distance, from the average pace of runs at least that long."""
    times = [round(r["seconds"] * km * 1000 / r["distance_m"]) for r in runs
             if (r.get("distance_m") or 0) >= km * 1000 and r.get("seconds")]
    return min(times, default=None)


def records(runs: list[dict], rating_peak: int | None = None) -> dict:
    temps = [r["avg_temp_c"] for r in runs if r.get("avg_temp_c") is not None]
    return {
        "longest_m": max((r.get("distance_m") or 0 for r in runs), default=0),
        "fastest_1k": fastest(runs, 1),
        "fastest_5k": fastest(runs, 5),
        "best_endurance": max((r.get("endurance") or 0 for r in runs), default=0),
        "longest_streak": longest_streak(runs),
        "most_runs_week": most_runs_in_a_week(runs),
        "hottest_c": max(temps, default=None),
        "rating_peak": rating_peak,
    }


def stats(runs: list[dict], challenges_won: int = 0, friends: int = 0) -> dict:
    safe = [r for r in runs if not r.get("urgent")]

    def zone2_share(r):
        z = r.get("zones") or []
        return z[1] / sum(z) if z and sum(z) else 0

    return {
        "runs": len(runs),
        "km": sum(r.get("distance_m") or 0 for r in runs) / 1000,
        "streak": longest_streak(runs),
        "early": any(_hour(r) < 7 for r in runs),
        "night": any(_hour(r) >= 21 for r in runs),
        "heat": any((r.get("avg_temp_c") or 0) >= 37 for r in safe),
        "zone_master": any(r["seconds"] >= 1200 and zone2_share(r) >= 0.6 for r in safe),
        "iron_heart": any((r.get("endurance") or 0) >= 80 for r in safe),
        "planned": any(r.get("plan_id") for r in runs),
        "challenges_won": challenges_won,
        "friends": friends,
    }


def _at_least(v, n):
    return min(1.0, (v or 0) / n)


BADGES = [
    ("first_run", "First run", "👟", "common", "Finish your first run.", lambda s: _at_least(s["runs"], 1)),
    ("streak7", "7-day streak", "🔥", "rare", "Run 7 days in a row.", lambda s: _at_least(s["streak"], 7)),
    ("streak30", "30-day streak", "☄️", "legendary", "Run 30 days in a row.", lambda s: _at_least(s["streak"], 30)),
    ("runs10", "10 runs", "🔟", "common", "Finish 10 runs.", lambda s: _at_least(s["runs"], 10)),
    ("runs50", "50 runs", "🏅", "rare", "Finish 50 runs.", lambda s: _at_least(s["runs"], 50)),
    ("km100", "100 km", "💯", "epic", "Run 100 km in total.", lambda s: _at_least(s["km"], 100)),
    ("early_bird", "Early bird", "🌅", "uncommon", "Start a run before 7:00.", lambda s: float(s["early"])),
    ("night_owl", "Night owl", "🦉", "uncommon", "Start a run after 21:00.", lambda s: float(s["night"])),
    ("heat_warrior", "Heat warrior", "🌡️", "rare", "Finish a hot run with no urgent alert.", lambda s: float(s["heat"])),
    ("zone_master", "Zone master", "🎯", "rare", "Spend 60 % of a 20-minute run in zone 2.", lambda s: float(s["zone_master"])),
    ("iron_heart", "Iron heart", "❤️‍🔥", "epic", "Reach an endurance score of 80.", lambda s: float(s["iron_heart"])),
    ("challenger", "Challenger", "⚔️", "uncommon", "Win a friend challenge.", lambda s: _at_least(s["challenges_won"], 1)),
    ("social_runner", "Social runner", "🤝", "uncommon", "Have 3 friends.", lambda s: _at_least(s["friends"], 3)),
    ("coach_student", "Coach student", "📋", "uncommon", "Finish a run from a plan.", lambda s: float(s["planned"])),
]


def evaluate(s: dict) -> list[dict]:
    """Every badge with its progress (0..1), earned ones first."""
    out = []
    for bid, name, icon, rarity, desc, progress in BADGES:
        p = progress(s)
        out.append({"id": bid, "name": name, "icon": icon, "rarity": rarity, "rarity_label": RARITY[rarity][0],
                    "color": RARITY[rarity][1], "desc": desc, "progress": p, "earned": p >= 1})
    return sorted(out, key=lambda b: (not b["earned"], -b["progress"]))
