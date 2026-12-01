"""Beat detection and threshold alert rules.

PulseGuard is a demo, not a medical device: thresholds are simple textbook
values, not clinical criteria.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict

DEFAULT_RULES = {
    "tachy_rest": 120,  # bpm, at rest
    "brady": 50,  # bpm
    "zone_min": 130,  # exercise target zone
    "zone_max": 145,
    "max_hr": 185,  # during exercise: above this is dangerous
    "high_temp_c": 37.5,  # skin temperature
    "irregular_cv": 0.15,  # coefficient of variation of R-R intervals
    "sustain_sec": 8,  # a condition must last this long to raise an alert
    "no_signal_sec": 3,  # no beat for this long = signal lost
}

ALERTS = {
    "noSignal": ("Signal lost: check the electrodes", "warning"),
    "tachyRest": ("Fast heart rate at rest", "high"),
    "brady": ("Slow heart rate", "medium"),
    "irregular": ("Irregular rhythm", "high"),
    "aboveZone": ("Above exercise target zone", "info"),
    "dangerHr": ("Heart rate dangerously high", "high"),
    "highTemp": ("Body temperature too high", "high"),
}

# Alerts that warn the team (a runner may be in danger).
URGENT = {"tachyRest", "irregular", "dangerHr", "highTemp"}


def personal_rules(age: float | None = None, resting_hr: float | None = None) -> dict:
    """Thresholds from age and resting heart rate. Missing or odd values keep the defaults."""
    rules = dict(DEFAULT_RULES)
    has_rest = resting_hr is not None and 30 <= resting_hr <= 120
    if has_rest:
        rules["tachy_rest"] = min(130, max(100, resting_hr + 50))
        rules["brady"] = min(50, max(35, resting_hr - 15))
    if age is not None and 13 <= age <= 100:
        max_hr = 208 - 0.7 * age  # Tanaka estimate
        rest = resting_hr if has_rest else 70
        rules["max_hr"] = round(0.97 * max_hr)
        rules["zone_min"] = round(rest + 0.6 * (max_hr - rest))  # Karvonen 60-70 %
        rules["zone_max"] = round(rest + 0.7 * (max_hr - rest))
    return rules


class BeatDetector:
    """R peaks: a rising edge over a threshold, then the local maximum."""

    def __init__(self, sample_rate: int = 250, threshold: float = 0.5, refractory_sec: float = 0.25):
        self.dt = 1 / sample_rate
        self.threshold = threshold
        self.refractory = refractory_sec
        self.t = 0.0
        self.last_beat = -math.inf
        self.in_peak = False
        self.peak_v = 0.0
        self.peak_t = 0.0

    def push(self, v: float) -> float | None:
        """Feed one sample; returns the R-peak time when a beat just completed."""
        t = self.t
        self.t += self.dt
        if not self.in_peak:
            if v > self.threshold and t - self.last_beat > self.refractory:
                self.in_peak, self.peak_v, self.peak_t = True, v, t
            return None
        if v > self.peak_v:
            self.peak_v, self.peak_t = v, t
            return None
        if v < self.threshold:
            self.in_peak = False
            self.last_beat = self.peak_t
            return self.peak_t
        return None


def r_peaks(samples, sample_rate: int = 250) -> list[float]:
    detector = BeatDetector(sample_rate)
    return [t for v in samples if (t := detector.push(v)) is not None]


@dataclass
class AlertEvent:
    type: str
    label: str
    severity: str
    start: float
    end: float | None = None
    peak_hr: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _mean(values):
    return sum(values) / len(values)


@dataclass
class RhythmMonitor:
    """Heart rate, rhythm regularity and alerts over a session."""

    rules: dict = field(default_factory=lambda: dict(DEFAULT_RULES))
    beats: list = field(default_factory=list)
    beat_count: int = 0
    since: dict = field(default_factory=dict)
    active: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    hr_log: list = field(default_factory=list)
    t: float = 0.0
    activity: str = "rest"

    def add_beat(self, t: float) -> None:
        self.beat_count += 1
        self.beats.append(t)
        self.beats = self.beats[-40:]

    def rr_intervals(self, n: int) -> list[float]:
        b = self.beats[-(n + 1):]
        return [b[i] - b[i - 1] for i in range(1, len(b))]

    def update(self, t: float, activity: str = "rest", temp_c: float | None = None) -> dict:
        """Re-evaluates the rules at signal time `t`; returns a snapshot."""
        self.t, self.activity = t, activity
        r = self.rules
        last_beat = self.beats[-1] if self.beats else 0.0
        no_signal = t - last_beat > r["no_signal_sec"]

        rr8, rr12 = self.rr_intervals(8), self.rr_intervals(12)
        hr = 60 / _mean(rr8) if not no_signal and len(rr8) >= 3 else None
        cv = None
        if not no_signal and len(rr12) >= 8:
            m = _mean(rr12)
            cv = math.sqrt(_mean([(x - m) ** 2 for x in rr12])) / m

        conditions = {
            "noSignal": no_signal and t > r["no_signal_sec"],
            "tachyRest": hr is not None and activity == "rest" and hr > r["tachy_rest"],
            "brady": hr is not None and hr < r["brady"],
            "irregular": cv is not None and cv > r["irregular_cv"],
            "aboveZone": hr is not None and activity == "exercise" and hr > r["zone_max"],
            "dangerHr": hr is not None and activity == "exercise" and hr > r["max_hr"],
            "highTemp": temp_c is not None and temp_c >= r["high_temp_c"],
        }
        for key, on in conditions.items():
            if on:
                self.since.setdefault(key, t)
                needed = 0 if key == "noSignal" else r["sustain_sec"]
                if key not in self.active and t - self.since[key] >= needed:
                    label, severity = ALERTS[key]
                    ev = AlertEvent(key, label, severity, self.since[key], peak_hr=hr)
                    self.active[key] = ev
                    self.events.append(ev)
                ev = self.active.get(key)
                if ev and hr is not None:
                    pick = min if key == "brady" else max
                    ev.peak_hr = pick(ev.peak_hr if ev.peak_hr is not None else hr, hr)
            else:
                self.since.pop(key, None)
                if key in self.active:
                    self.active.pop(key).end = t

        if hr is not None:
            self.hr_log.append((t, hr, activity))
        return {
            "t": t,
            "activity": activity,
            "hr": hr,
            "cv": cv,
            "regular": None if cv is None else cv <= r["irregular_cv"],
            "active_alerts": [e.to_dict() for e in self.active.values()],
            "zone": [r["zone_min"], r["zone_max"]],
        }

    def summary(self) -> dict:
        """Whole-session statistics for the doctor report."""
        def stats(values):
            return {"avg": _mean(values), "min": min(values), "max": max(values)} if values else None

        return {
            "duration_sec": self.t,
            "beats": self.beat_count,
            "overall": stats([h for _, h, _ in self.hr_log]),
            "rest": stats([h for _, h, a in self.hr_log if a == "rest"]),
            "exercise": stats([h for _, h, a in self.hr_log if a == "exercise"]),
            "events": [e.to_dict() for e in self.events],
        }


def summarize_block(block: dict) -> dict:
    """A 10 s block -> the summary that is stored. No raw ECG is ever part of it."""
    beats = block["beats"]
    rr = [b - a for a, b in zip(beats, beats[1:]) if b - a > 0]
    m = _mean(rr) if rr else None
    sd = math.sqrt(_mean([(x - m) ** 2 for x in rr])) if len(rr) > 1 else None

    def avg(values, digits):
        return round(_mean(values), digits) if values else None

    return {
        "seconds": round(block["sample_count"] / block["sample_rate"], 1),
        "label": block["label"],
        "activity": block["activity"],
        "motion": block.get("motion"),
        "beats": len(beats),
        "avg_hr": round(60 / m, 1) if m else None,
        "min_hr": round(60 / max(rr), 1) if rr else None,
        "max_hr": round(60 / min(rr), 1) if rr else None,
        "rr_cv": round(sd / m, 3) if sd is not None else None,
        "avg_temp_c": avg(block.get("temp_c", []), 2),
        "avg_humidity": avg(block.get("humidity", []), 1),
        "alerts": block.get("alerts", [])[:10],
        "distance_m": round(sum(v / 3.6 for v in block.get("speed_kmh", []))),
        "ml_label": block.get("ml_label"),
    }
