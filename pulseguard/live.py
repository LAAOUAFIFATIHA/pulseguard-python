"""One live monitoring session: simulator -> beat detector -> rules -> 10 s blocks.

The web page asks for the next second of data with `tick()`. Only the
10 s summaries are kept for history, never the raw ECG.
"""
from __future__ import annotations

import time

from .anomaly import URGENT, BeatDetector, RhythmMonitor, summarize_block
from .ml import BLOCK_SEC, Classifier, features
from .simulator import ECG_RATE, SCENARIOS, EcgSimulator, MotionDetector, SensorSimulator

UPDATE_EVERY = 0.5  # seconds of signal between two rule checks


class LiveSession:
    def __init__(self, scenario: str = "rest", rules: dict | None = None, speed: int = 1,
                 classifier: Classifier | None = None, seed: int | None = None):
        self.ecg = EcgSimulator(scenario, seed=seed)
        self.body = SensorSimulator(seed=seed)
        self.detector = BeatDetector(ECG_RATE)
        self.monitor = RhythmMonitor(rules=dict(rules) if rules else RhythmMonitor().rules)
        self.motion = MotionDetector()
        self.classifier = classifier
        self.speed = max(1, min(10, int(speed)))
        self.started_at = time.time()
        self.t = 0.0
        self.last_update = 0.0
        self.snapshot: dict = {"hr": None, "active_alerts": [], "regular": None, "activity": "rest"}
        self.reading = {"temp_c": None, "humidity": None, "speed_kmh": 0.0}
        self.motion_state: str | None = None
        self.blocks: list[dict] = []
        self.ml_label: tuple[str, float] | None = None
        self._new_block()

    # ── controls ───────────────────────────────────────────────────────────
    @property
    def scenario_key(self) -> str:
        return self.ecg.scenario_key

    def set_scenario(self, key: str) -> None:
        if key != self.ecg.scenario_key:
            self._close_block()
            self.ecg.set_scenario(key)

    def set_speed(self, speed: int) -> None:
        self.speed = max(1, min(10, int(speed)))

    # ── signal processing ──────────────────────────────────────────────────
    def _new_block(self) -> None:
        sc = self.ecg.scenario
        self.block = {"label": self.ecg.scenario_key, "activity": sc.activity, "samples": [], "accel": [],
                      "beats": [], "temp_c": [], "humidity": [], "speed_kmh": [], "alerts": set()}

    def _close_block(self) -> None:
        b = self.block
        if len(b["samples"]) >= ECG_RATE * 2:  # ignore scraps shorter than 2 s
            if self.classifier:
                label, confidence = self.classifier.predict(features(b["samples"], b["accel"]))
                self.ml_label = (label, confidence)
                b["ml_label"] = label
            b["sample_count"], b["sample_rate"] = len(b["samples"]), ECG_RATE
            b["alerts"] = sorted(b["alerts"])
            b["motion"] = self.motion_state
            self.blocks.append(summarize_block(b))
        self._new_block()

    def advance(self, seconds: float) -> list[float]:
        """Generates `seconds` of signal and runs the rules. Returns the ECG samples."""
        samples = self.ecg.generate(seconds)
        accel, readings = self.body.generate(seconds, self.ecg.scenario)
        state = self.motion.push(accel)
        if state:
            self.motion_state = state
        if readings:
            self.reading = readings[-1]
        b = self.block
        b["accel"].extend(accel)
        for r in readings:
            b["temp_c"].append(r["temp_c"])
            b["humidity"].append(r["humidity"])
            b["speed_kmh"].append(r["speed_kmh"])

        activity = self.ecg.scenario.activity
        for v in samples:
            beat = self.detector.push(v)
            if beat is not None:
                self.monitor.add_beat(beat)
                self.block["beats"].append(beat)
            self.t += 1 / ECG_RATE
            if self.t - self.last_update >= UPDATE_EVERY:
                self.last_update = self.t
                self.snapshot = self.monitor.update(self.t, activity, self.reading["temp_c"])
                for a in self.snapshot["active_alerts"]:
                    self.block["alerts"].add(a["label"])
            self.block["samples"].append(v)
            if len(self.block["samples"]) >= ECG_RATE * BLOCK_SEC:
                self._close_block()
        return samples

    def tick(self, real_seconds: float = 1.0) -> dict:
        """The next part of the session for the page: ECG to draw (1 s) and the current state."""
        sim_seconds = real_seconds * self.speed
        samples = self.advance(sim_seconds)
        return {"ecg": [round(v, 3) for v in samples[-ECG_RATE:][::2]], "state": self.state()}

    # ── state for the page, the AI and the team ────────────────────────────
    @property
    def urgent(self) -> bool:
        return any(a["type"] in URGENT and a["severity"] == "high" for a in self.snapshot["active_alerts"])

    def state(self) -> dict:
        s = self.snapshot
        return {
            "t": round(self.t, 1),
            "scenario": self.scenario_key,
            "scenario_label": SCENARIOS[self.scenario_key].label,
            "activity": self.ecg.scenario.activity,
            "speed": self.speed,
            "hr": None if s["hr"] is None else round(s["hr"]),
            "regular": s["regular"],
            "zone": s.get("zone"),
            "alerts": s["active_alerts"],
            "urgent": self.urgent,
            "temp_c": self.reading["temp_c"],
            "humidity": self.reading["humidity"],
            "speed_kmh": self.reading["speed_kmh"],
            "motion": self.motion_state,
            "ml": None if not self.ml_label else {"label": self.ml_label[0], "confidence": round(self.ml_label[1], 2)},
            "blocks": len(self.blocks),
        }

    def finish(self) -> dict:
        """Closes the last block; returns what is saved for history."""
        self._close_block()
        summary = self.monitor.summary()
        distance = sum(b["distance_m"] for b in self.blocks)
        temps = [b["avg_temp_c"] for b in self.blocks if b["avg_temp_c"] is not None]
        hums = [b["avg_humidity"] for b in self.blocks if b["avg_humidity"] is not None]
        moving = [b for b in self.blocks if b["motion"] == "moving"]
        return {
            "scenario": self.scenario_key,
            "seconds": round(self.t),
            "distance_m": round(distance),
            "avg_hr": None if not summary["overall"] else round(summary["overall"]["avg"]),
            "max_hr": None if not summary["overall"] else round(summary["overall"]["max"]),
            "avg_temp_c": round(sum(temps) / len(temps), 1) if temps else None,
            "avg_humidity": round(sum(hums) / len(hums)) if hums else None,
            "moving_percent": round(100 * len(moving) / len(self.blocks)) if self.blocks else 0,
            "urgent": any(e["type"] in URGENT and e["severity"] == "high" for e in summary["events"]),
            "summary": summary,
            "blocks": self.blocks,
        }
