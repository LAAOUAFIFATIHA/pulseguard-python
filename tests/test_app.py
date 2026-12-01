import re

import pytest

from pulseguard import ai
from pulseguard.app import create_app


@pytest.fixture
def app(tmp_path, monkeypatch):
    # no real AI in tests: a fake local model answers everything
    def fake_generate(prompt, mode, schema=None):
        if mode is ai.Mode.ONLY_CLOUD:
            raise ai.AIUnavailable("no cloud in tests")
        text = '{"tags": ["dizziness"], "severity": "medium", "summary": "Dizzy."}' if schema else "WATCH. Slow down."
        return ai.Answer(text, ai.Source.LOCAL, "fake", 5)

    monkeypatch.setattr(ai, "generate", fake_generate)
    return create_app({"DATABASE": str(tmp_path / "test.db"), "SECRET_KEY": "test", "TESTING": True})


def csrf_of(client):
    html = client.get("/login").get_data(as_text=True)
    return re.search(r'name="csrf" content="([^"]+)"', html).group(1)


def register(client, name="Amina", username="amina", email="amina@example.com"):
    token = csrf_of(client)
    client.post("/register", data={"csrf": token, "name": name, "username": username, "email": email,
                                   "password": "secret123"})
    return csrf_of(client)  # signing in starts a new session, with a new token


@pytest.fixture
def client(app):
    c = app.test_client()
    c.token = register(c)
    return c


def api(client, url, body=None):
    return client.post(url, json=body or {}, headers={"X-CSRF-Token": client.token})


def test_pages_need_sign_in(app):
    assert app.test_client().get("/live").status_code == 302


def test_post_without_token_is_refused(client):
    assert client.post("/api/live/start", json={}).status_code == 400


def test_every_page_renders(client):
    for page in ["/live", "/coach", "/plan", "/history", "/team", "/community", "/profile", "/shop"]:
        assert client.get(page).status_code == 200, page


def test_live_session_is_saved_with_rating(client):
    api(client, "/api/live/start", {"scenario": "exercise", "speed": 10})
    for _ in range(3):
        data = api(client, "/api/live/tick").get_json()
    assert len(data["ecg"]) == 125 and data["state"]["hr"] > 100
    check = api(client, "/api/live/check").get_json()
    assert check["level"] == "watch" and check["source"] == "local"
    saved = api(client, "/api/live/stop").get_json()
    assert saved["saved"]
    page = client.get(f"/history/{saved['run_id']}").get_data(as_text=True)
    assert "Heart rate, every 10 seconds" in page


def test_symptom_note_stays_local(client):
    data = api(client, "/api/coach/symptoms", {"note": "I felt dizzy"}).get_json()
    assert data["data"]["tags"] == ["dizziness"] and data["source"] == "local"


def test_plan_falls_back_to_rules_when_ai_json_is_bad(client):
    html = client.post("/plan", data={"csrf": client.token, "minutes": 40, "temp_c": 20, "humidity": 50}).get_data(as_text=True)
    assert "Rules-based plan" in html and "warmup" in html


def test_shop_order_uses_server_price(client):
    client.post("/shop", data={"csrf": client.token, "action": "order", "pack": "essential", "quantity": 1,
                               "full_name": "Amina B", "phone": "+212 612345678", "address": "1 rue de Fes",
                               "city": "Rabat", "total": 1})
    html = client.get("/shop").get_data(as_text=True)
    assert "620 MAD" in html  # 590 + 30 shipping, whatever the page sent


def test_team_and_friends(app, client):
    client.post("/team", data={"csrf": client.token, "action": "create", "name": "Rabat runners"})
    code = re.search(r"letter-spacing:.1em\">(\w{6})<", client.get("/team").get_data(as_text=True)).group(1)
    other = app.test_client()
    other.token = register(other, "Youssef", "youssef", "y@example.com")
    other.post("/team", data={"csrf": other.token, "action": "join", "code": code})
    assert "Youssef" in client.get("/team").get_data(as_text=True)
    # Youssef runs with an irregular rhythm: Amina sees an urgent alert
    api(other, "/api/live/start", {"scenario": "irregular", "speed": 10})
    for _ in range(3):
        api(other, "/api/live/tick")
    urgent = client.get("/api/team/status").get_json()["urgent"]
    assert urgent and urgent[0]["name"] == "Youssef"
    # friends
    client.post("/community", data={"csrf": client.token, "action": "add", "username": "youssef"})
    me = client.get("/api/team/status").get_json()["members"][0]["id"]
    other.post("/community", data={"csrf": other.token, "action": "accept", "user_id": me})
    assert "Amina" in other.get("/community").get_data(as_text=True)


def test_export_and_delete_account(client):
    assert client.get("/profile/export").get_json()["username"] == "amina"
    client.post("/profile/delete", data={"csrf": client.token, "confirm": "DELETE"})
    assert client.get("/live").status_code == 302
