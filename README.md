# PulseGuard (Python version)

PulseGuard is a smart running shirt and web app that keeps runners safe. A simulated shirt streams ECG, heart rate,
skin temperature, humidity and movement; threshold rules detect problems; a **hybrid AI coach** explains them, using
a **local model on this computer when it can and Gemini in the cloud when it can't**; teammates are warned when
someone is in trouble.

This is the Python rewrite of [PulseGuard](https://github.com/LAAOUAFIFATIHA/pulseguard) (the JavaScript + Firebase
version made for the #BuildHybridAI 2026 hackathon). All the logic is in Python: the signal simulator, beat detection,
alert rules, the NumPy neural network, the AI routing, the run planner, rating, badges, the shop and the Excel export.
HTML templates and a little JavaScript are only used to show the pages and draw the live ECG.

> **PulseGuard is a training aid, not a medical device.** It cannot diagnose. In an emergency, call emergency services.

## Features

| Page | What it does |
|---|---|
| **Live monitor** | Simulated shirt (7 scenarios, real time or ×5 / ×10). Beat detection and rules raise alerts: fast or slow heart rate, irregular rhythm, above the zone, dangerous heart rate, overheating, electrode off. The NumPy model classifies every 10 s block. The **AI safety check** answers OK / WATCH / DANGER and shows where it ran. |
| **AI coach** | Coaching tip (local first), doctor report (cloud first), private symptom note (local only; cloud only if you agree; never saved), and a request log with the source and time of every answer. |
| **Plan a run** | The AI returns the plan as strict JSON; a Python validator checks warm-up, cool-down, water stops and heat rules. If it fails, a rules-based plan is used and labelled. |
| **History** | Every run as 10 s summaries (never raw ECG), heart-rate chart, rating details, share with friends. |
| **Team** | Create or join a team with a code; live status of teammates; urgent alert banner with location (if shared). |
| **Compete** | Elo-style rating with ranks, leaderboards, friends, feed of shared runs, distance challenges. |
| **Profile & badges** | 14 badges from common to legendary with progress bars, personal records, personal alert thresholds, data export and account deletion. |
| **Smart shirt** | Design the shirt (colours, neck, sleeves, fit, sensor pack, name and number, On-shirt AI option); the drawing (SVG) and the price are computed in Python; orders are saved and exported to Excel. |

## Quick start

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pulseguard.ml        # trains the NumPy model (about 1 minute)
python run.py                  # then open http://127.0.0.1:5000
```

Create an account on the page, open **Live monitor**, choose *Irregular rhythm*, set *Demo ×10* and press **Start**.

### Turn on the AI (hybrid)

The app works without AI (rules, model, plans, everything else), but the coach needs at least one of these:

- **Local model (private, free, offline):** install [Ollama](https://ollama.com), then
  ```powershell
  ollama pull gemma3:1b
  ```
  Ollama runs in the background on `http://127.0.0.1:11434`. Another model: set `LOCAL_MODEL`.
- **Cloud model:** get a key at [Google AI Studio](https://aistudio.google.com/apikey), then before `python run.py`:
  ```powershell
  $env:GEMINI_API_KEY = "your-key"
  ```
  Another model: set `GEMINI_MODEL` (default `gemini-3.5-flash-lite`).

The sidebar shows which side is ready (`local ✓ · cloud ✓`).

## How the hybrid AI works (`pulseguard/ai.py`)

Each job has its own routing mode, like Firebase AI Logic's `InferenceMode` in the browser version:

| Job | Mode | Why |
|---|---|---|
| Coaching tip, safety check | `PREFER_LOCAL` | Short and frequent: fast, free and private on the local model; cloud if it is missing |
| Doctor report, run plan | `PREFER_CLOUD` | Long context and output: bigger cloud model; local if the cloud fails |
| Private symptom note | `ONLY_LOCAL`, then `ONLY_CLOUD` only if the user agrees | Health notes never leave the computer by default |

Every answer records its `Source` (`local` or `cloud`), the model and the time taken. Structured output uses the same
JSON schema on both sides (Ollama `format`, Gemini `response_json_schema`).

## The neural network (`pulseguard/ml.py`)

A 4 → 12 → 6 multilayer perceptron written with NumPy only. Inputs (per 10 s block): heart rate, R-R irregularity,
ECG spread and movement. Classes: `rest`, `exercise`, `tachy`, `brady`, `irregular`, `electrodeOff`. Trained with Adam
on 180 simulated sessions, split by session (70 % train, 30 % test). On simulated data the test accuracy is 100 %;
real ECG would score lower. `python -m pulseguard.ml` also exports the weights to `ml/pulseguard_model.h` (552 bytes)
for the shirt's microcontroller.

## Orders to Excel

```powershell
python -m pulseguard.export_orders
```

Writes `orders/pulseguard-orders.xlsx` with an *Orders* sheet (customer, delivery, shirt, price, status) and a *Summary* sheet.

## Tests

```powershell
python -m pytest
```

32 tests: signal and alerts for every scenario, personal thresholds, plan validator, prices, rating, badges, and the
web app (sign-in, CSRF protection, live session, AI routing with a fake model, shop, teams and urgent alerts, friends,
data export and deletion).

## Project layout

```
pulseguard/
  simulator.py   ECG + body sensors (Gaussian P-QRS-T beats)
  anomaly.py     beat detector, alert rules, 10 s summaries
  live.py        one live session: simulator -> rules -> model -> blocks
  ml.py          NumPy neural network, training, C export
  ai.py          hybrid AI routing (Ollama local / Gemini cloud)
  prompts.py     prompts and verdict parsing
  runplan.py     rules-based plans and the JSON plan validator
  rating.py      Elo-style rating, ranks, zones, endurance score
  badges.py      badges and personal records
  order.py       shirt options, prices, SVG drawing
  db.py          SQLite storage
  export_orders.py  Excel export
  app.py         Flask routes
  templates/     Jinja pages      static/  CSS + small JS (ECG drawing)
tests/           pytest
run.py           starts the server
```

## Security and privacy

- Passwords are hashed (Werkzeug). Every form and API call needs a CSRF token.
- Only 10 s summaries are stored, never raw ECG. Symptom notes are never stored.
- The server recomputes every order price; the page can't change it.
- Users can download all their data or delete their account.

## License

Apache-2.0, see [LICENSE](LICENSE).
