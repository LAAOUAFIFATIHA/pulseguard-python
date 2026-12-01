"""PulseGuard web app (Flask).

    python run.py      then open http://127.0.0.1:5000
"""
from __future__ import annotations

import io
import json
import os
import secrets
import string
import threading
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request, send_file, session,
                   url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import ai, badges, db, order, prompts, rating, runplan
from .anomaly import personal_rules
from .live import LiveSession
from .ml import Classifier
from .simulator import SCENARIOS

ROOT = Path(__file__).resolve().parent.parent


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_path=str(ROOT / "instance"))
    app.config.update(
        DATABASE=str(ROOT / "instance" / "pulseguard.db"),
        SECRET_KEY=os.environ.get("SECRET_KEY") or _secret_key(ROOT / "instance" / "secret_key"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)

    con = db.connect(app.config["DATABASE"])
    lock = threading.Lock()  # one SQLite connection shared by the dev server threads
    classifier = Classifier.load()
    live_sessions: dict[int, LiveSession] = {}

    # ── helpers ──────────────────────────────────────────────────────────────
    def query(sql, args=()):
        with lock:
            return con.execute(sql, args).fetchall()

    def execute(sql, args=()):
        with lock:
            cur = con.execute(sql, args)
            con.commit()
            return cur.lastrowid

    def call(fn, *args, **kwargs):
        with lock:
            return fn(con, *args, **kwargs)

    @app.before_request
    def load_user():
        g.user = call(db.user_by_id, session["uid"]) if "uid" in session else None
        session.setdefault("csrf", secrets.token_urlsafe(24))
        if request.method == "POST":
            token = request.form.get("csrf") or request.headers.get("X-CSRF-Token")
            if not token or not secrets.compare_digest(token, session["csrf"]):
                abort(400, "Invalid form token. Reload the page and try again.")

    @app.context_processor
    def globals_for_templates():
        return {"user": g.get("user"), "csrf": session.get("csrf"), "rank_of": rating.rank_of,
                "money": order.money, "scenarios": SCENARIOS}

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                if request.path.startswith("/api/"):
                    return jsonify(error="Sign in first."), 401
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)
        return wrapped

    def profile_for_ai(u):
        return {"age": u["age"], "sex": u["sex"], "level": u["level"]}

    def rules_for(u):
        return personal_rules(u["age"], u["resting_hr"])

    def ai_error(err):
        reason = str(err).rstrip(".")
        return jsonify(error=f"The AI could not answer ({reason}). Start Ollama or set GEMINI_API_KEY (see README)."), 503

    # ── accounts ─────────────────────────────────────────────────────────────
    @app.route("/")
    def index():
        return redirect(url_for("live" if g.user else "login"))

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            f = request.form
            email, username = f.get("email", "").strip(), f.get("username", "").strip()
            name, password = f.get("name", "").strip(), f.get("password", "")
            errors = []
            if "@" not in email or len(email) > 120:
                errors.append("Enter a valid email address.")
            if not (3 <= len(username) <= 20 and username.replace("_", "").isalnum()):
                errors.append("Username: 3 to 20 letters, numbers or _.")
            if not 2 <= len(name) <= 40:
                errors.append("Enter your name.")
            if len(password) < 8:
                errors.append("Password: at least 8 characters.")
            if not errors and (call(db.user_by_login, email) or call(db.user_by_login, username)):
                errors.append("This email or username is already used.")
            if errors:
                for e in errors:
                    flash(e, "error")
                return render_template("register.html", form=f), 400
            uid = call(db.create_user, email, username, generate_password_hash(password), name)
            session.clear()
            session["uid"] = uid
            flash("Welcome to PulseGuard! Fill in your profile so the alerts fit you.", "ok")
            return redirect(url_for("profile"))
        return render_template("register.html", form={})

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            u = call(db.user_by_login, request.form.get("login", ""))
            if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
                session.clear()
                session["uid"] = u["id"]
                nxt = request.args.get("next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("live"))
            flash("Wrong email, username or password.", "error")
            return render_template("login.html"), 401
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        live_sessions.pop(session.get("uid"), None)
        session.clear()
        return redirect(url_for("login"))

    # ── profile, badges, records ─────────────────────────────────────────────
    @app.route("/profile", methods=["GET", "POST"])
    @login_required
    def profile():
        if request.method == "POST":
            f = request.form

            def num(key, lo, hi):
                try:
                    v = int(f.get(key, ""))
                    return v if lo <= v <= hi else None
                except ValueError:
                    return None

            call(db.update_profile, g.user["id"], name=(f.get("name") or g.user["name"]).strip()[:40],
                 age=num("age", 13, 100), sex=f.get("sex") if f.get("sex") in ("female", "male") else None,
                 level=f.get("level") if f.get("level") in runplan.LEVELS else "casual",
                 resting_hr=num("resting_hr", 30, 120), share_status=1 if f.get("share_status") else 0)
            flash("Profile saved.", "ok")
            return redirect(url_for("profile"))
        uid = g.user["id"]
        runs = call(db.runs_of, uid)
        won = query("SELECT COUNT(*) FROM challenges WHERE winner_id = ?", (uid,))[0][0]
        s = badges.stats(runs, challenges_won=won, friends=len(call(db.friend_ids, uid)))
        return render_template("profile.html", runs=runs, badges=badges.evaluate(s),
                               records=badges.records(runs, g.user["rating_peak"]),
                               rules=rules_for(g.user), rank=rating.rank_of(g.user["rating"]))

    @app.get("/profile/export")
    @login_required
    def export_data():
        uid = g.user["id"]
        data = {k: v for k, v in g.user.items() if k != "password_hash"}
        data["runs"] = call(db.runs_of, uid, 10000)
        data["orders"] = db.rows(query("SELECT * FROM orders WHERE user_id = ?", (uid,)))
        data["plans"] = db.rows(query("SELECT * FROM plans WHERE user_id = ?", (uid,)))
        buf = io.BytesIO(json.dumps(data, indent=2, ensure_ascii=False).encode())
        return send_file(buf, mimetype="application/json", as_attachment=True, download_name="pulseguard-data.json")

    @app.post("/profile/delete")
    @login_required
    def delete_account():
        if request.form.get("confirm") != "DELETE":
            flash("Type DELETE to confirm.", "error")
            return redirect(url_for("profile"))
        live_sessions.pop(g.user["id"], None)
        call(db.delete_user, g.user["id"])
        session.clear()
        flash("Your account and all your data were deleted.", "ok")
        return redirect(url_for("login"))

    # ── live monitor ─────────────────────────────────────────────────────────
    @app.get("/live")
    @login_required
    def live():
        return render_template("live.html", running=g.user["id"] in live_sessions)

    @app.post("/api/live/start")
    @login_required
    def live_start():
        body = request.get_json(silent=True) or {}
        scenario = body.get("scenario") if body.get("scenario") in SCENARIOS else "rest"
        live_sessions[g.user["id"]] = LiveSession(scenario, rules_for(g.user), body.get("speed", 1), classifier)
        session["plan_id"] = body.get("plan_id")
        return jsonify(ok=True)

    @app.post("/api/live/tick")
    @login_required
    def live_tick():
        s = live_sessions.get(g.user["id"])
        if not s:
            return jsonify(error="Not running."), 409
        body = request.get_json(silent=True) or {}
        if body.get("scenario") in SCENARIOS:
            s.set_scenario(body["scenario"])
        if body.get("speed"):
            s.set_speed(body["speed"])
        data = s.tick(1.0)
        st = data["state"]
        state = "alert" if st["alerts"] else "ok"
        lat, lon = body.get("lat"), body.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            lat = lon = None
        if g.user["share_status"]:
            execute("INSERT OR REPLACE INTO live_status (user_id, state, urgent, hr, alerts, lat, lon, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (g.user["id"], state, int(st["urgent"]), st["hr"], db.dumps([a["label"] for a in st["alerts"]]),
                     lat, lon, db.now()))
        return jsonify(data)

    @app.post("/api/live/stop")
    @login_required
    def live_stop():
        uid = g.user["id"]
        s = live_sessions.pop(uid, None)
        execute("DELETE FROM live_status WHERE user_id = ?", (uid,))
        if not s:
            return jsonify(error="Not running."), 409
        run = s.finish()
        if run["seconds"] < 10:
            return jsonify(saved=False, message="Too short to save.")
        max_hr = rules_for(g.user)["max_hr"] / 0.97
        run["zones"] = rating.zone_seconds(run["blocks"], max_hr)
        run["drift_bpm"] = round(rating.drift([b["avg_hr"] for b in run["blocks"]]), 1)
        run["endurance"] = rating.endurance_score(run["zones"], run["drift_bpm"], run["seconds"])
        started = datetime.fromtimestamp(s.started_at).astimezone()
        run["started_at"] = started.isoformat(timespec="seconds")
        run["start_hour"] = started.hour
        run["plan_id"] = session.pop("plan_id", None)
        delta, reasons = rating.rate_run(run, g.user["rating"], g.user["runs_rated"])
        run["rating_delta"], run["reasons"] = delta, reasons
        run_id = call(db.save_run, uid, run)
        new = g.user["rating"] + delta
        execute("UPDATE users SET rating = ?, rating_peak = MAX(rating_peak, ?), runs_rated = runs_rated + ? WHERE id = ?",
                (new, new, 1 if delta else 0, uid))
        _settle_challenges(uid)
        return jsonify(saved=True, run_id=run_id, delta=delta, reasons=reasons)

    @app.post("/api/live/check")
    @login_required
    def live_check():
        s = live_sessions.get(g.user["id"])
        if not s:
            return jsonify(error="Not running."), 409
        try:
            ans = ai.safety_check(prompts.check_prompt(s.state(), profile_for_ai(g.user)))
        except ai.AIUnavailable as err:
            return ai_error(err)
        call(db.log_ai, g.user["id"], "safety check", ans)
        verdict = prompts.parse_verdict(ans.text)
        return jsonify(**verdict, title=prompts.VERDICTS[verdict["level"]], source=ans.source.value, ms=ans.ms)

    @app.get("/api/ai/status")
    def ai_status():
        return jsonify(local=ai.local_status(), local_model=ai.LOCAL_MODEL, cloud=ai.cloud_status(),
                       cloud_model=ai.CLOUD_MODEL)

    # ── AI coach ─────────────────────────────────────────────────────────────
    @app.get("/coach")
    @login_required
    def coach():
        uid = g.user["id"]
        log = db.rows(query("SELECT * FROM ai_log WHERE user_id = ? ORDER BY id DESC LIMIT 10", (uid,)))
        return render_template("coach.html", runs=call(db.runs_of, uid, 20), log=log, tags=ai.SYMPTOM_TAGS)

    @app.post("/api/coach/tip")
    @login_required
    def coach_tip():
        s = live_sessions.get(g.user["id"])
        if not s:
            return jsonify(error="Start the live monitor first: the tip uses your current readings."), 409
        try:
            ans = ai.coach(prompts.coach_prompt(s.state(), profile_for_ai(g.user)))
        except ai.AIUnavailable as err:
            return ai_error(err)
        call(db.log_ai, g.user["id"], "coaching tip", ans)
        return jsonify(text=ans.text, source=ans.source.value, model=ans.model, ms=ans.ms)

    @app.post("/api/coach/report")
    @login_required
    def coach_report():
        body = request.get_json(silent=True) or {}
        run = call(db.run_by_id, g.user["id"], body.get("run_id"))
        if not run:
            return jsonify(error="Choose a saved run."), 404
        try:
            ans = ai.report(prompts.report_prompt(run, profile_for_ai(g.user)))
        except ai.AIUnavailable as err:
            return ai_error(err)
        call(db.log_ai, g.user["id"], "doctor report", ans)
        execute("UPDATE runs SET report = ? WHERE id = ?", (ans.text, run["id"]))
        return jsonify(text=ans.text, source=ans.source.value, model=ans.model, ms=ans.ms)

    @app.post("/api/coach/symptoms")
    @login_required
    def coach_symptoms():
        body = request.get_json(silent=True) or {}
        note = str(body.get("note", "")).strip()[:1000]
        if not note:
            return jsonify(error="Write how you feel first."), 400
        try:
            data, ans = ai.symptoms(prompts.symptom_prompt(note, ai.SYMPTOM_TAGS), bool(body.get("allow_cloud")))
        except ai.AIUnavailable:
            if not body.get("allow_cloud"):
                return jsonify(needs_cloud=True, error="The local model can't process this note. Nothing was sent."), 409
            return ai_error("no model available")
        except ValueError:
            return jsonify(error="The AI answer was not valid JSON. Try again."), 502
        call(db.log_ai, g.user["id"], "symptom note", ans)  # the note itself is never stored
        return jsonify(data=data, source=ans.source.value, model=ans.model, ms=ans.ms)

    # ── run planner ──────────────────────────────────────────────────────────
    @app.route("/plan", methods=["GET", "POST"])
    @login_required
    def plan():
        result = None
        if request.method == "POST":
            f = request.form

            def num(key, default, lo, hi):
                try:
                    return min(hi, max(lo, float(f.get(key, default))))
                except ValueError:
                    return default

            inp = {"minutes": int(num("minutes", 30, 20, 150)), "level": f.get("level") or g.user["level"],
                   "age": g.user["age"], "start_hour": int(num("start_hour", 18, 0, 23)),
                   "weather": {"temp_c": num("temp_c", 20, -10, 50), "humidity": num("humidity", 50, 0, 100)},
                   "walk_breaks": bool(f.get("walk_breaks"))}
            errors, source = [], "rules"
            try:
                p, ans = ai.plan(prompts.plan_prompt(inp), runplan.PLAN_SCHEMA)
                call(db.log_ai, g.user["id"], "run plan", ans)
                ok, errors = runplan.validate_plan(p, inp["weather"])
                if ok:
                    p["source"], p["notes"] = f"AI ({ans.source.value})", [runplan.DISCLAIMER]
                    source = p["source"]
            except ai.AIUnavailable as err:
                errors = [f"AI unavailable: {err}"]
                ok = False
            if not ok:
                p = runplan.rules_plan(inp)
                p["notes"].insert(0, "The AI plan was not used: " + "; ".join(errors[:3]))
            plan_id = execute("INSERT INTO plans (user_id, created_at, title, source, plan) VALUES (?, ?, ?, ?, ?)",
                              (g.user["id"], db.now(), p["title"], source, db.dumps(p)))
            result = {**p, "id": plan_id, "minutes": runplan.plan_minutes(p)}
        return render_template("plan.html", plan=result, levels=runplan.LEVELS)

    # ── history ──────────────────────────────────────────────────────────────
    @app.get("/history")
    @login_required
    def history():
        return render_template("history.html", runs=call(db.runs_of, g.user["id"]))

    @app.get("/history/<int:run_id>")
    @login_required
    def run_detail(run_id):
        run = call(db.run_by_id, g.user["id"], run_id)
        if not run:
            abort(404)
        return render_template("run.html", run=run, chart=hr_chart(run["blocks"]))

    @app.post("/history/<int:run_id>/share")
    @login_required
    def share_run(run_id):
        execute("UPDATE runs SET shared = 1 - shared WHERE id = ? AND user_id = ?", (run_id, g.user["id"]))
        return redirect(url_for("run_detail", run_id=run_id))

    # ── team ─────────────────────────────────────────────────────────────────
    def my_team():
        r = query("SELECT t.* FROM teams t JOIN team_members m ON m.team_id = t.id WHERE m.user_id = ?", (g.user["id"],))
        return dict(r[0]) if r else None

    def team_members(team_id):
        out = db.rows(query(
            "SELECT u.id, u.name, u.username, s.state, s.urgent, s.hr, s.alerts, s.lat, s.lon, s.updated_at "
            "FROM team_members m JOIN users u ON u.id = m.user_id LEFT JOIN live_status s ON s.user_id = u.id "
            "WHERE m.team_id = ? ORDER BY u.name", (team_id,)))
        for m in out:  # a status older than 2 minutes is stale
            if m["updated_at"] and datetime.fromisoformat(m["updated_at"]) < datetime.now().astimezone() - timedelta(minutes=2):
                m.update(state=None, urgent=0, hr=None, alerts=None)
        return out

    @app.route("/team", methods=["GET", "POST"])
    @login_required
    def team():
        uid = g.user["id"]
        if request.method == "POST":
            action = request.form.get("action")
            if action == "create" and not my_team():
                name = request.form.get("name", "").strip()[:40] or f"{g.user['name']}'s team"
                code = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
                tid = execute("INSERT INTO teams (name, code, owner_id) VALUES (?, ?, ?)", (name, code, uid))
                execute("INSERT INTO team_members VALUES (?, ?)", (tid, uid))
            elif action == "join" and not my_team():
                r = query("SELECT id FROM teams WHERE code = ?", (request.form.get("code", "").strip().upper(),))
                if r:
                    execute("INSERT OR IGNORE INTO team_members VALUES (?, ?)", (r[0]["id"], uid))
                else:
                    flash("No team with this code.", "error")
            elif action == "leave":
                execute("DELETE FROM team_members WHERE user_id = ?", (uid,))
            return redirect(url_for("team"))
        t = my_team()
        return render_template("team.html", team=t, members=team_members(t["id"]) if t else [])

    @app.get("/api/team/status")
    @login_required
    def team_status():
        t = my_team()
        members = team_members(t["id"]) if t else []
        return jsonify(members=members, urgent=[m for m in members if m["urgent"] and m["id"] != g.user["id"]])

    # ── community: leaderboard, friends, feed, challenges ────────────────────
    def _settle_challenges(uid):
        """Gives the win to the first runner who reached the distance in time."""
        for c in db.rows(query("SELECT * FROM challenges WHERE status = 'accepted' AND (from_id = ? OR to_id = ?)",
                               (uid, uid))):
            if datetime.fromisoformat(c["deadline"]) < datetime.now().astimezone():
                execute("UPDATE challenges SET status = 'ended' WHERE id = ?", (c["id"],))
                continue
            for runner in (c["from_id"], c["to_id"]):
                done = query("SELECT started_at FROM runs WHERE user_id = ? AND distance_m >= ? AND started_at >= ? "
                             "AND urgent = 0 ORDER BY started_at LIMIT 1", (runner, c["km"] * 1000, c["accepted_at"]))
                if done:
                    execute("UPDATE challenges SET status = 'ended', winner_id = ? WHERE id = ?", (runner, c["id"]))
                    execute("UPDATE users SET rating = rating + 15, rating_peak = MAX(rating_peak, rating + 15) "
                            "WHERE id = ?", (runner,))
                    break

    def challenge_progress(c):
        out = {}
        for runner in (c["from_id"], c["to_id"]):
            best = query("SELECT MAX(distance_m) FROM runs WHERE user_id = ? AND started_at >= ?",
                         (runner, c["accepted_at"] or c["created_at"]))[0][0] or 0
            out[runner] = min(1.0, best / (c["km"] * 1000))
        return out

    @app.route("/community", methods=["GET", "POST"])
    @login_required
    def community():
        uid = g.user["id"]
        if request.method == "POST":
            action = request.form.get("action")
            other = request.form.get("user_id", type=int)
            if action == "add":
                u = call(db.user_by_login, request.form.get("username", ""))
                if not u or u["id"] == uid:
                    flash("No runner with this username.", "error")
                else:
                    execute("INSERT OR IGNORE INTO friends (from_id, to_id) VALUES (?, ?)", (uid, u["id"]))
                    flash(f"Friend request sent to {u['name']}.", "ok")
            elif action == "accept":
                execute("UPDATE friends SET status = 'accepted' WHERE from_id = ? AND to_id = ?", (other, uid))
            elif action == "decline":
                execute("DELETE FROM friends WHERE from_id = ? AND to_id = ?", (other, uid))
            elif action == "challenge" and other in call(db.friend_ids, uid):
                km = min(42.2, max(1.0, request.form.get("km", 5, type=float)))
                days = min(14, max(1, request.form.get("days", 7, type=int)))
                execute("INSERT INTO challenges (from_id, to_id, km, days, created_at) VALUES (?, ?, ?, ?, ?)",
                        (uid, other, km, days, db.now()))
                flash("Challenge sent.", "ok")
            elif action in ("accept_challenge", "decline_challenge"):
                cid = request.form.get("challenge_id", type=int)
                c = query("SELECT * FROM challenges WHERE id = ? AND to_id = ? AND status = 'pending'", (cid, uid))
                if c:
                    if action == "accept_challenge":
                        start = datetime.now().astimezone()
                        execute("UPDATE challenges SET status = 'accepted', accepted_at = ?, deadline = ? WHERE id = ?",
                                (start.isoformat(timespec="seconds"),
                                 (start + timedelta(days=c[0]["days"])).isoformat(timespec="seconds"), cid))
                    else:
                        execute("UPDATE challenges SET status = 'declined' WHERE id = ?", (cid,))
            return redirect(url_for("community"))

        friends = call(db.friends_of, uid)
        ids = [uid] + [f["id"] for f in friends]
        marks = ",".join("?" * len(ids))
        feed = db.rows(query(
            f"SELECT r.id, r.started_at, r.distance_m, r.seconds, r.avg_hr, r.endurance, u.name "
            f"FROM runs r JOIN users u ON u.id = r.user_id WHERE r.shared = 1 AND r.user_id IN ({marks}) "
            f"ORDER BY r.started_at DESC LIMIT 20", ids))
        leaders = db.rows(query("SELECT id, name, username, rating FROM users ORDER BY rating DESC LIMIT 20"))
        friend_board = db.rows(query(f"SELECT id, name, username, rating FROM users WHERE id IN ({marks}) "
                                     f"ORDER BY rating DESC", ids))
        challenges = db.rows(query(
            "SELECT c.*, a.name AS from_name, b.name AS to_name FROM challenges c "
            "JOIN users a ON a.id = c.from_id JOIN users b ON b.id = c.to_id "
            "WHERE (c.from_id = ? OR c.to_id = ?) AND c.status != 'declined' ORDER BY c.id DESC LIMIT 20", (uid, uid)))
        for c in challenges:
            c["progress"] = challenge_progress(c)
        return render_template("community.html", friends=friends, requests=call(db.pending_requests, uid), feed=feed,
                               leaders=leaders, friend_board=friend_board, challenges=challenges)

    # ── smart shirt shop ─────────────────────────────────────────────────────
    @app.route("/shop", methods=["GET", "POST"])
    @login_required
    def shop():
        uid = g.user["id"]
        design = order.normalize_design({**order.DEFAULT_DESIGN, **request.form.to_dict()}) \
            if request.method == "POST" else dict(order.DEFAULT_DESIGN)
        q = order.quote(design, request.form.get("quantity", 1))
        errors, delivery = {}, {}
        if request.method == "POST" and request.form.get("action") == "order":
            ok, errors, delivery = order.check_shipping(request.form)
            if ok:
                execute("INSERT INTO orders (user_id, created_at, design, quantity, unit, subtotal, shipping, total, "
                        "delivery) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (uid, db.now(), db.dumps(q["design"]), q["quantity"], q["unit"], q["subtotal"],
                         q["shipping"], q["total"], db.dumps(delivery)))
                flash(f"Order sent: {order.money(q['total'])}. The PulseGuard team will call you to confirm.", "ok")
                return redirect(url_for("shop"))
        orders = db.rows(query("SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC", (uid,)))
        return render_template("shop.html", d=q["design"], q=q, o=order, errors=errors, delivery=delivery,
                               orders=orders, front=order.shirt_svg(q["design"], "front"),
                               back=order.shirt_svg(q["design"], "back"))

    @app.post("/api/shop/preview")
    @login_required
    def shop_preview():
        q = order.quote(request.form.to_dict(), request.form.get("quantity", 1))
        return jsonify(front=order.shirt_svg(q["design"], "front"), back=order.shirt_svg(q["design"], "back"),
                       unit=order.money(q["unit"]), subtotal=order.money(q["subtotal"]),
                       shipping=order.money(q["shipping"]), total=order.money(q["total"]),
                       summary=order.describe(q["design"]))

    @app.post("/shop/cancel/<int:order_id>")
    @login_required
    def cancel_order(order_id):
        execute("UPDATE orders SET status = 'cancelled' WHERE id = ? AND user_id = ? AND status = 'received'",
                (order_id, g.user["id"]))
        return redirect(url_for("shop"))

    app.extensions["pulseguard"] = {"con": con, "live": live_sessions}
    return app


def hr_chart(blocks: list[dict], width: int = 600, height: int = 160) -> dict | None:
    """SVG polyline points for the heart rate of each 10 s block."""
    hrs = [b["avg_hr"] for b in blocks if b.get("avg_hr")]
    if not hrs:
        return None
    lo, hi = round(min(hrs)) - 10, round(max(hrs)) + 10
    step = (width - 10) / max(1, len(hrs) - 1)
    points = " ".join(f"{5 + i * step:.1f},{height - 10 - (hr - lo) / (hi - lo) * (height - 20):.1f}"
                      for i, hr in enumerate(hrs))
    return {"points": points, "lo": lo, "hi": hi}


def _secret_key(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()
