import pytest

from pulseguard import badges, order, prompts, rating, runplan
from pulseguard.anomaly import BeatDetector, RhythmMonitor, personal_rules, r_peaks
from pulseguard.live import LiveSession
from pulseguard.simulator import EcgSimulator


def run_scenario(key, seconds=30):
    s = LiveSession(key, seed=3)
    s.advance(seconds)
    return s


def test_heart_rate_is_measured_from_the_signal():
    ecg = EcgSimulator("rest", seed=1).generate(20)
    peaks = r_peaks(ecg)
    hr = 60 / ((peaks[-1] - peaks[0]) / (len(peaks) - 1))
    assert 60 < hr < 76


@pytest.mark.parametrize("scenario, alert", [
    ("tachy", "tachyRest"), ("brady", "brady"), ("irregular", "irregular"), ("electrodeOff", "noSignal"),
])
def test_each_scenario_raises_its_alert(scenario, alert):
    s = run_scenario(scenario)
    assert alert in {a["type"] for a in s.state()["alerts"]}


def test_normal_rest_has_no_alert():
    assert run_scenario("rest").state()["alerts"] == []


def test_irregular_rhythm_is_urgent():
    assert run_scenario("irregular").state()["urgent"] is True


def test_blocks_are_summaries_without_raw_ecg():
    s = run_scenario("rest", 25)
    run = s.finish()
    assert len(run["blocks"]) == 3  # 10 s + 10 s + the last 5 s
    assert "samples" not in run["blocks"][0]
    assert 55 < run["blocks"][0]["avg_hr"] < 80


def test_personal_rules_use_age_and_resting_hr():
    r = personal_rules(age=30, resting_hr=60)
    assert r["tachy_rest"] == 110 and r["brady"] == 45
    assert r["zone_min"] < r["zone_max"] < r["max_hr"]
    assert personal_rules(age=5)["max_hr"] == RhythmMonitor().rules["max_hr"]


def test_beat_detector_ignores_a_flat_signal():
    d = BeatDetector()
    assert all(d.push(0.0) is None for _ in range(1000))


@pytest.mark.parametrize("minutes, temp", [(20, 20), (45, 20), (90, 20), (60, 34), (150, 25)])
def test_rules_plan_always_passes_the_validator(minutes, temp):
    weather = {"temp_c": temp, "humidity": 50}
    plan = runplan.rules_plan({"minutes": minutes, "level": "regular", "weather": weather})
    ok, errors = runplan.validate_plan(plan, weather)
    assert ok, errors


def test_validator_rejects_a_plan_without_warmup_or_water():
    plan = {"title": "x", "segments": [
        {"type": "run", "startMinute": 0, "durationSec": 1800, "targetZone": 3, "paceHint": "", "note": ""},
        {"type": "run", "startMinute": 30, "durationSec": 1800, "targetZone": 5, "paceHint": "", "note": ""},
        {"type": "cooldown", "startMinute": 60, "durationSec": 300, "targetZone": 1, "paceHint": "", "note": ""},
    ]}
    ok, errors = runplan.validate_plan(plan, {"temp_c": 32})
    assert not ok
    assert any("warm-up" in e for e in errors) and any("heat" in e for e in errors)


def test_order_price_is_recomputed():
    q = order.quote({"pack": "pro", "sleeves": "long", "name": "fatiha", "number": "7", "edge_ai": "true"}, 2)
    assert q["unit"] == 590 + 390 + 40 + 30 + 20 + 450
    assert q["shipping"] == 0 and q["total"] == 2 * q["unit"]
    assert q["design"]["name"] == "FATIHA"


def test_order_cleans_bad_values():
    d = order.normalize_design({"color": "red", "size": "XXXL", "name": "<script>", "number": 150})
    assert d["color"] == "#1f2430" and d["size"] == "M" and d["number"] is None
    assert "<" not in d["name"]
    assert "<script>" not in order.shirt_svg(d, "back")


def test_shipping_form_errors():
    ok, errors, _ = order.check_shipping({"full_name": "A", "phone": "12", "address": "x", "city": ""})
    assert not ok and set(errors) == {"full_name", "phone", "address", "city"}


def test_ranks_and_divisions():
    assert rating.rank_of(500)["label"] == "Rookie V"
    assert rating.rank_of(1999)["label"] == "Pacer I"
    assert rating.rank_of(7000)["label"] == "Legend"


def test_rating_never_drops_and_skips_urgent_runs():
    run = {"seconds": 1800, "distance_m": 5200, "zones": [0, 900, 900, 0, 0], "drift_bpm": 3}
    delta, reasons = rating.rate_run(run, 500, 0)
    assert delta > 0 and any("5K" in r for r in reasons)
    assert rating.rate_run({**run, "urgent": True}, 500, 0)[0] == 0
    assert rating.rate_run({**run, "seconds": 60}, 500, 0)[0] == 0


def test_badges_progress():
    runs = [{"started_at": f"2026-11-{d:02d}T06:30:00+01:00", "seconds": 1800, "distance_m": 5000} for d in range(1, 8)]
    earned = {b["id"] for b in badges.evaluate(badges.stats(runs)) if b["earned"]}
    assert {"first_run", "streak7", "early_bird"} <= earned
    assert "runs10" not in earned


def test_verdict_parsing():
    assert prompts.parse_verdict("DANGER: stop now.") == {"level": "danger", "message": "stop now."}
    assert prompts.parse_verdict("ok - all good")["level"] == "ok"
    assert prompts.parse_verdict("I am not sure")["level"] == "watch"
