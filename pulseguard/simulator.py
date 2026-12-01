"""Simulated smart shirt: ECG, accelerometer, skin temperature, humidity, speed.

Each heartbeat is a sum of Gaussian bumps (P, Q, R, S, T waves). The simulator
only produces signals; heart rate and anomalies are measured from them by
anomaly.py, exactly as they would be with a real sensor.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

ECG_RATE = 250  # Hz
ACCEL_RATE = 25  # Hz, magnitude of acceleration in g


@dataclass(frozen=True)
class Scenario:
    label: str
    activity: str  # "rest" or "exercise"
    hr: float
    irregular: bool = False
    heat: bool = False
    no_signal: bool = False
    speed_kmh: float = 0.0


SCENARIOS: dict[str, Scenario] = {
    "rest": Scenario("Resting, normal rhythm", "rest", 68),
    "exercise": Scenario("Jogging", "exercise", 150, speed_kmh=9.5),
    "tachy": Scenario("Fast heart rate at rest", "rest", 135),
    "brady": Scenario("Slow heart rate", "rest", 42),
    "irregular": Scenario("Irregular rhythm", "rest", 95, irregular=True),
    "overheat": Scenario("Running in heat (overheating)", "exercise", 158, heat=True, speed_kmh=8.5),
    "electrodeOff": Scenario("Electrode off (no signal)", "rest", 68, no_signal=True),
}


def _gauss(x: float, mu: float, sigma: float, amp: float) -> float:
    return amp * math.exp(-((x - mu) ** 2) / (2 * sigma * sigma))


def beat_shape(dt: float, rr: float, has_p: bool) -> float:
    """Voltage (mV) of one beat at `dt` seconds from its R peak."""
    qt_shift = 0.24 * math.sqrt(rr)  # T wave comes closer at high heart rate (Bazett)
    v = _gauss(dt, -0.16, 0.025, 0.12) if has_p else 0.0
    v += _gauss(dt, -0.03, 0.01, -0.12)  # Q
    v += _gauss(dt, 0.0, 0.012, 1.0)  # R
    v += _gauss(dt, 0.03, 0.012, -0.25)  # S
    v += _gauss(dt, qt_shift, 0.05, 0.3)  # T
    return v


class EcgSimulator:
    def __init__(self, scenario: str = "rest", sample_rate: int = ECG_RATE, seed: int | None = None):
        self.fs = sample_rate
        self.rand = random.Random(seed)
        self.t = 0.0
        self.carry = 0.0
        self.beats: list[tuple[float, float, bool]] = []  # (r time, rr, has_p)
        self.set_scenario(scenario)
        self.hr = self.scenario.hr
        self.next_r = 0.4

    def set_scenario(self, key: str) -> None:
        if key not in SCENARIOS:
            raise ValueError(f"Unknown scenario: {key}")
        self.scenario_key = key
        self.scenario = SCENARIOS[key]

    def _next_rr(self) -> float:
        target = self.scenario.hr
        self.hr += (target - self.hr) * min(1.0, (60 / self.hr) / 4)  # eases toward the target
        rr = 60 / self.hr
        if self.scenario.irregular:
            return rr * (0.6 + 0.8 * self.rand.random())
        return rr * (1 + (self.rand.random() - 0.5) * 0.06)

    def generate(self, seconds: float) -> list[float]:
        exact = seconds * self.fs + self.carry
        n = int(exact)
        self.carry = exact - n
        out = []
        dt = 1 / self.fs
        for _ in range(n):
            t = self.t
            while self.next_r - t < 0.7:
                rr = self._next_rr()
                self.beats.append((self.next_r, rr, not self.scenario.irregular))
                self.next_r += rr
            while self.beats and self.beats[0][0] < t - 0.7:
                self.beats.pop(0)
            v = 0.0
            if not self.scenario.no_signal:
                for r, rr, has_p in self.beats:
                    d = t - r
                    if -0.7 < d < 0.7:
                        v += beat_shape(d, rr, has_p)
                v += 0.05 * math.sin(2 * math.pi * 0.25 * t)  # breathing baseline wander
            v += (self.rand.random() - 0.5) * 0.04  # sensor noise
            out.append(v)
            self.t += dt
        return out


class SensorSimulator:
    """Accelerometer (25 Hz) plus one reading per second of temperature, humidity and speed."""

    def __init__(self, seed: int | None = None):
        self.rand = random.Random(seed)
        self.temp_c = 33.2
        self.humidity = 45.0
        self.t = 0.0
        self.carry = 0.0
        self.second_carry = 0.0

    def generate(self, seconds: float, scenario: Scenario) -> tuple[list[float], list[dict]]:
        running = scenario.activity == "exercise"
        accel = []
        exact = seconds * ACCEL_RATE + self.carry
        self.carry = exact - int(exact)
        for _ in range(int(exact)):
            step = 0.6 * math.sin(2 * math.pi * 2.7 * self.t) if running else 0.0  # ~160 steps/min
            noise = (self.rand.random() - 0.5) * (0.25 if running else 0.03)
            accel.append(1 + step + noise)
            self.t += 1 / ACCEL_RATE

        readings = []
        self.second_carry += seconds
        while self.second_carry >= 1:
            self.second_carry -= 1
            target = 38.8 if scenario.heat else 36.0 if running else 33.2
            self.temp_c += (target - self.temp_c) / (12 if scenario.heat else 120) + (self.rand.random() - 0.5) * 0.05
            self.humidity += ((80 if running else 45) - self.humidity) / 90 + (self.rand.random() - 0.5) * 0.6
            speed = max(0.0, scenario.speed_kmh * (1 + (self.rand.random() - 0.5) * 0.12)) if running else 0.0
            readings.append({
                "temp_c": round(self.temp_c, 2),
                "humidity": round(self.humidity, 1),
                "speed_kmh": round(speed, 1),
            })
        return accel, readings


class MotionDetector:
    """'moving' or 'still', from the spread of the last 2 s of acceleration."""

    def __init__(self, threshold: float = 0.12):
        self.threshold = threshold
        self.window: list[float] = []

    def push(self, samples: list[float]) -> str | None:
        self.window.extend(samples)
        self.window = self.window[-2 * ACCEL_RATE:]
        if len(self.window) < ACCEL_RATE:
            return None
        mean = sum(self.window) / len(self.window)
        std = math.sqrt(sum((x - mean) ** 2 for x in self.window) / len(self.window))
        return "moving" if std > self.threshold else "still"
