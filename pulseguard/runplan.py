"""Run planner: a plan from simple rules, and a validator for AI plans.

General guidance for a demo, not medical advice.
"""
from __future__ import annotations

SEGMENT_TYPES = ["warmup", "run", "walk", "rest", "water", "cooldown"]
DISCLAIMER = "General guidance, not medical advice."

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": SEGMENT_TYPES},
                    "startMinute": {"type": "number"},
                    "durationSec": {"type": "integer"},
                    "targetZone": {"type": "integer"},
                    "paceHint": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["type", "startMinute", "durationSec", "targetZone", "paceHint", "note"],
            },
        },
    },
    "required": ["title", "segments"],
}

LEVELS = {
    "starting": {"zone": 2, "run_min": 3, "walk_min": 2, "pace": "easy, you can talk"},
    "casual": {"zone": 2, "run_min": 8, "walk_min": 1.5, "pace": "easy to steady"},
    "regular": {"zone": 3, "run_min": 15, "walk_min": 1, "pace": "steady"},
    "competitive": {"zone": 3, "run_min": 20, "walk_min": 1, "pace": "steady, strong finish"},
}


def is_hot(weather: dict | None) -> bool:
    w = weather or {}
    return (w.get("temp_c") or 0) > 28 or (w.get("humidity") or 0) > 70


def water_every(weather: dict | None) -> int:
    """Longest gap allowed between two water stops, in minutes."""
    return 12 if is_hot(weather) else 20


def zone_bounds(max_hr: float, zone: int) -> tuple[int, int]:
    pct = [0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    return round(max_hr * pct[zone - 1]), round(max_hr * pct[zone])


def rules_plan(inp: dict) -> dict:
    """inp: minutes, level, weather {temp_c, humidity}, start_hour, walk_breaks."""
    lv = LEVELS.get(inp.get("level"), LEVELS["casual"])
    hot = is_hot(inp.get("weather"))
    total = max(20, min(150, round(inp.get("minutes") or 30)))
    if hot:
        total = round(total * 0.8)  # heat shortens the plan
    warm, cool = (10 if total >= 45 else 5), 5
    segs: list[dict] = []
    t = 0

    def push(kind, sec, zone, pace, note):
        nonlocal t
        segs.append({"type": kind, "startMinute": round(t / 60, 1), "durationSec": round(sec),
                     "targetZone": zone, "paceHint": pace, "note": note})
        t += round(sec)

    push("warmup", warm * 60, 1, "brisk walk then very easy jog", "Loosen up, breathe through the nose.")
    main_end = (total - cool) * 60
    gap = water_every(inp.get("weather")) * 60
    last_water, rest_done = 0, False
    zone = max(1, lv["zone"] - 1) if hot else lv["zone"]
    while t < main_end - 30:
        if t - last_water >= gap - 60:
            push("water", 60, 1, "stop or walk", "Drink a few sips. Look for shade." if hot else "Drink a few sips.")
            last_water = t
            continue
        if not rest_done and total > 60 and t >= total / 2 * 60:
            push("rest", 120, 1, "stand or walk", "Rest stop: check how you feel.")
            rest_done = True
            continue
        until = min(main_end, last_water + gap - 60)
        run_sec = min(lv["run_min"] * 60, until - t)
        if run_sec >= 30:
            push("run", run_sec, zone, lv["pace"], f"Zone {zone}.")
        if t >= main_end - 30:
            break
        if inp.get("walk_breaks", True) and t - last_water < gap - 120 and t < main_end - 90:
            push("walk", lv["walk_min"] * 60, 1, "walk", "Walk break.")
        elif run_sec < 30:
            push("run", max(30, min(until, main_end) - t), zone, lv["pace"], f"Zone {zone}.")
    push("cooldown", cool * 60, 1, "easy jog then walk", "Bring your heart rate down slowly.")

    notes = [DISCLAIMER]
    if hot:
        notes.append("Hot or humid: shorter plan, lower zone and more water.")
        if 11 <= (inp.get("start_hour") or 12) <= 16:
            notes.append("Midday heat: an early morning run is safer.")
    level = inp.get("level") or "casual"
    return {"title": f"{total} min {'hot-weather ' if hot else ''}{level} run", "segments": segs,
            "source": "rules", "notes": notes}


def validate_plan(plan: dict, weather: dict | None) -> tuple[bool, list[str]]:
    """Checks a plan from the AI (or the rules). Returns (ok, errors)."""
    errors: list[str] = []
    s = (plan or {}).get("segments")
    if not isinstance(s, list) or len(s) < 3:
        return False, ["Not enough segments."]
    t = 0
    for i, x in enumerate(s, 1):
        if x.get("type") not in SEGMENT_TYPES:
            errors.append(f"Segment {i}: unknown type.")
        d = x.get("durationSec")
        if not isinstance(d, int) or not 15 <= d <= 3600:
            errors.append(f"Segment {i}: bad duration.")
        z = x.get("targetZone")
        if not isinstance(z, int) or not 1 <= z <= 5:
            errors.append(f"Segment {i}: zone must be 1 to 5.")
        start = x.get("startMinute")
        if not isinstance(start, (int, float)) or abs(start * 60 - t) > 60:
            errors.append(f"Segment {i}: start does not follow the previous one.")
        t += d if isinstance(d, int) else 0
    first, last = s[0], s[-1]
    if first.get("type") != "warmup" or not 300 <= (first.get("durationSec") or 0) <= 600:
        errors.append("Start with a 5 to 10 minute warm-up.")
    if last.get("type") != "cooldown" or (last.get("durationSec") or 0) < 300:
        errors.append("End with a cool-down of at least 5 minutes.")
    since = 0
    for x in s:
        since = 0 if x.get("type") in ("water", "rest") else since + (x.get("durationSec") or 0)
        if since > water_every(weather) * 60 + 60 and x is not last:
            errors.append(f"Water at least every {water_every(weather)} minutes.")
            break
    if t > 3600 and not any(x.get("type") == "rest" for x in s):
        errors.append("A run longer than 60 minutes needs a rest stop.")
    if is_hot(weather) and any((x.get("targetZone") or 0) >= 4 for x in s):
        errors.append("No zone 4 or 5 in the heat.")
    return not errors, errors


def plan_minutes(plan: dict) -> int:
    return round(sum(x["durationSec"] for x in plan["segments"]) / 60)
