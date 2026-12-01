"""Prompt builders. Coaching prompts stay short so a small local model can answer
them; the report prompt carries the whole session and prefers the cloud."""
from __future__ import annotations

import re


def fmt_time(sec: float) -> str:
    s = max(0, round(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def bpm(x) -> str:
    return "unknown" if x is None else f"{round(x)} bpm"


def describe_profile(p: dict | None) -> str:
    p = p or {}
    parts = [
        p.get("age") and f"age {p['age']}",
        p.get("sex"),
        p.get("level") and f"running level: {p['level']}",
    ]
    parts = [x for x in parts if x]
    return f"User: {', '.join(parts)}.\n" if parts else ""


def _rhythm(regular) -> str:
    return "not enough data yet" if regular is None else "regular" if regular else "irregular"


def coach_prompt(state: dict, profile: dict | None = None) -> str:
    alerts = "; ".join(a["label"] for a in state["alerts"]) or "none"
    zone = f" Target zone: {state['zone'][0]}-{state['zone'][1]} bpm." if state["activity"] == "exercise" and state.get("zone") else ""
    body = []
    if state.get("motion"):
        body.append(f"Movement: {state['motion']}.")
    if state.get("temp_c") is not None:
        body.append(f"Skin temperature: {state['temp_c']:.1f} C.")
    if state.get("humidity") is not None:
        body.append(f"Humidity under shirt: {round(state['humidity'])} %.")
    return (
        "You are PulseGuard, a friendly heart-rate coach in a wellness app. "
        "You are not a doctor and must not diagnose.\n"
        + describe_profile(profile)
        + (" ".join(body) + "\n" if body else "")
        + f"Activity: {state['activity']}. Heart rate: {bpm(state['hr'])}. Rhythm: {_rhythm(state['regular'])}.{zone} "
        f"Active alerts: {alerts}.\n"
        "Give one short, practical tip in at most two sentences. "
        "If an alert is 'Fast heart rate at rest', 'Slow heart rate' or 'Irregular rhythm', "
        "tell the user to stop, sit down, and contact a doctor or emergency services if they feel unwell."
    )


def check_prompt(state: dict, profile: dict | None = None) -> str:
    """Short automatic safety check; the reply must start with OK, WATCH or DANGER."""
    alerts = "; ".join(a["label"] for a in state["alerts"]) or "none"
    temp = "unknown" if state.get("temp_c") is None else f"{state['temp_c']:.1f} C"
    return (
        "You check live wearable readings in a sports wellness app. You are not a doctor and must not diagnose.\n"
        + describe_profile(profile)
        + f"Activity: {state['activity']}. Movement: {state.get('motion') or 'unknown'}. Heart rate: {bpm(state['hr'])}. "
        f"Rhythm: {_rhythm(state['regular'])}. Skin temperature: {temp}. Active alerts: {alerts}.\n"
        "Start your reply with exactly one word: OK, WATCH or DANGER. Then give one short sentence saying why and what to do."
    )


VERDICTS = {"ok": "No warning signs", "watch": "Take care", "danger": "Stop and check"}


def parse_verdict(text: str) -> dict:
    """'DANGER. Stop now.' -> {'level': 'danger', 'message': 'Stop now.'}"""
    m = re.match(r"\W*(OK|WATCH|DANGER)\b[\s:.,!-]*(.*)", text.strip(), re.I | re.S)
    if not m:
        return {"level": "watch", "message": text.strip()[:200]}
    return {"level": m.group(1).lower(), "message": m.group(2).strip()[:200]}


def report_prompt(run: dict, profile: dict | None = None) -> str:
    s = run["summary"]

    def line(name, x):
        return f"- {name}: average {bpm(x['avg'])}, min {bpm(x['min'])}, max {bpm(x['max'])}" if x else f"- {name}: no data"

    def event(e):
        end = "still ongoing" if e["end"] is None else fmt_time(e["end"])
        extreme = f", extreme {bpm(e['peak_hr'])}" if e.get("peak_hr") else ""
        return f"- {fmt_time(e['start'])} to {end}: {e['label']} (severity {e['severity']}{extreme})"

    events = "\n".join(event(e) for e in s["events"]) or "- none"
    body = ""
    if run.get("avg_temp_c") is not None:
        body = (f"Skin temperature average {run['avg_temp_c']:.1f} C, humidity average {run.get('avg_humidity') or 0} %, "
                f"moving {run.get('moving_percent', 0)} % of the time.\n")
    return (
        "You are writing a summary of a wearable ECG session for the user to show their doctor. "
        "The data comes from a consumer device with simple threshold rules, so do not diagnose; "
        "describe what was measured and what may be worth discussing.\n\n"
        + describe_profile(profile) + body
        + f"Session length: {fmt_time(s['duration_sec'])} (mm:ss), {s['beats']} beats detected.\n"
        "Heart rate:\n"
        + "\n".join([line("Overall", s["overall"]), line("At rest", s["rest"]), line("During exercise", s["exercise"])])
        + "\n\nAlerts (time from session start):\n" + events
        + "\n\nWrite the summary with these sections: Overview, Heart rate trends, Notable events, "
        "Questions to discuss with a doctor. Keep it under 200 words. End with a one-line reminder "
        "that PulseGuard is not a medical device."
    )


def symptom_prompt(note: str, tags: list[str]) -> str:
    return (
        "Classify this symptom note from a person wearing an ECG T-shirt. "
        f"Use only these tags: {', '.join(tags)}. "
        'Reply with JSON only, like {"tags": ["fatigue"], "severity": "low", "summary": "..."}.\n\nNote: ' + note
    )


def plan_prompt(inp: dict) -> str:
    w = inp.get("weather") or {}
    return (
        "You plan a safe training run for a wellness app (general guidance, not medical advice).\n"
        f"Runner level: {inp.get('level', 'casual')}. Age: {inp.get('age') or 'unknown'}. "
        f"Duration: {inp.get('minutes', 30)} minutes. Start hour: {inp.get('start_hour', 18)}. "
        f"Weather: {w.get('temp_c', 20)} C, humidity {w.get('humidity', 50)} %. "
        f"Walk breaks: {'yes' if inp.get('walk_breaks', True) else 'no'}.\n"
        "Return JSON only: {\"title\": str, \"segments\": [{\"type\": one of warmup|run|walk|rest|water|cooldown, "
        "\"startMinute\": number, \"durationSec\": integer, \"targetZone\": integer 1-5, \"paceHint\": str, \"note\": str}]}.\n"
        "Rules: start with a 5-10 minute warmup, end with a cooldown of at least 5 minutes, segments follow each other "
        "without gaps (startMinute = sum of previous durations / 60), a water stop at least every 20 minutes "
        "(every 12 minutes if hot), a rest stop if longer than 60 minutes, no zone 4 or 5 in the heat."
    )
