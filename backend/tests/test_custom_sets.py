import sqlite3
import sys

from sqlalchemy import create_engine

import prune_stale_sets
from conftest import TestSession
from database import Base
from models import CustomSet, CustomSetCard, SetCompletion, UserSet

KEYS = ["wai|water", "ʻai|food", "hale|house"]


def make(client, auth, name="My set", keys=None):
    response = client.post("/custom-sets", json={"name": name, "word_keys": keys or []}, headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


def favorite(client, auth, key, haw="", eng="Name", size=1):
    return client.post("/favorites", json={"set_key": key, "set_name_haw": haw, "set_name_eng": eng, "set_size": size},
                       headers=auth)


def save_place(client, auth, key):
    return client.post("/continue-sets", json={"set_key": key, "set_name_haw": "", "set_name_eng": "Name",
                                               "last_studied": 1, "set_size": 3}, headers=auth)


def favorites(client, auth):
    return client.get("/favorites", headers=auth).json()["favorites"]


def continues(client, auth):
    return client.get("/continue-sets", headers=auth).json()["continue_sets"]


def count(model):
    with TestSession() as db:
        return db.query(model).count()


def test_set_limit(client, auth):
    for i in range(50):
        make(client, auth, f"set {i}")
    assert client.post("/custom-sets", json={"name": "51st"}, headers=auth).status_code == 409


def test_card_limit_name_rules_dedupe_and_order(client, auth):
    many = [f"w{i}|e" for i in range(201)]
    set_id = make(client, auth, "a" * 60)["id"]
    url = f"/custom-sets/{set_id}/cards"
    assert client.put(url, json={"word_keys": many[:200]}, headers=auth).status_code == 200
    assert client.put(url, json={"word_keys": many}, headers=auth).status_code == 422
    assert client.post("/custom-sets", json={"name": "x", "word_keys": many}, headers=auth).status_code == 422
    for bad in ("a" * 61, "   ", "a\nb"):
        assert client.post("/custom-sets", json={"name": bad}, headers=auth).status_code == 422
        assert client.patch(f"/custom-sets/{set_id}", json={"name": bad}, headers=auth).status_code == 422
    expected = [KEYS[2], KEYS[0], KEYS[1]]
    response = client.put(url, json={"word_keys": [KEYS[2], KEYS[0], KEYS[2], KEYS[1]]}, headers=auth)
    assert response.json()["word_keys"] == expected
    assert client.get("/custom-sets", headers=auth).json()["sets"][0]["word_keys"] == expected


def test_other_users_get_404(client, auth):
    set_id = make(client, auth, keys=KEYS)["id"]
    client.post("/register", json={"username": "other", "email": "o@example.com", "password": "password1"})
    token = client.post("/login", json={"username": "other", "password": "password1"}).json()["access_token"]
    other = {"Authorization": f"Bearer {token}"}
    assert client.patch(f"/custom-sets/{set_id}", json={"name": "x"}, headers=other).status_code == 404
    assert client.put(f"/custom-sets/{set_id}/cards", json={"word_keys": []}, headers=other).status_code == 404
    assert client.delete(f"/custom-sets/{set_id}", headers=other).status_code == 404
    assert favorite(client, other, f"custom:{set_id}").status_code == 404
    assert save_place(client, other, f"custom:{set_id}").status_code == 404
    assert client.get("/custom-sets", headers=other).json() == {"sets": []}


def test_custom_sets_earn_no_set_achievements(client, auth):
    set_id = make(client, auth)["id"]
    unlocked = []
    for key in (f"custom:{set_id}", "type:custom"):
        for body in ({"type": "set_completed"}, {"type": "word_correct", "streak": 30, "set_size": 30}):
            response = client.post("/activity", json={**body, "local_date": "2026-01-02", "set_key": key,
                                                      "full_set": True}, headers=auth)
            unlocked += [a["id"] for a in response.json()["new_achievements"]]
    assert not [i for i in unlocked if i.startswith(("setstreak", "sets-"))]
    assert client.get("/progress?today=2026-01-02", headers=auth).json()["stats"]["sets_completed"] == 0
    assert count(SetCompletion) == 0
    assert client.get(f"/set-progress?set_key=custom:{set_id}", headers=auth).json()["best_writing_streak"] == 30


def test_live_names_card_changes_and_delete(client, auth):
    set_id = make(client, auth, "Old", KEYS)["id"]
    make(client, auth, "Second", KEYS[:1])
    key = f"custom:{set_id}"
    favorite(client, auth, key)
    favorite(client, auth, "type:custom", eng="All my sets")
    save_place(client, auth, key)
    save_place(client, auth, "type:custom")
    client.patch(f"/custom-sets/{set_id}", json={"name": "New"}, headers=auth)
    rows = {r["set_key"]: r for r in favorites(client, auth)}
    assert (rows[key]["set_name_eng"], rows[key]["set_name_haw"], rows[key]["set_size"]) == ("New", "New", 3)
    assert (rows["type:custom"]["set_name_haw"], rows["type:custom"]["set_size"]) == ("All my sets", 3)

    # an unchanged list keeps the saved places, a changed one drops them
    client.put(f"/custom-sets/{set_id}/cards", json={"word_keys": KEYS}, headers=auth)
    assert len(continues(client, auth)) == 2
    client.put(f"/custom-sets/{set_id}/cards", json={"word_keys": []}, headers=auth)
    assert continues(client, auth) == []

    # an emptied set can still be unfavorited
    assert favorite(client, auth, key).json() == {"favorited": "unfavorited"}
    favorite(client, auth, key)
    save_place(client, auth, key)
    save_place(client, auth, "type:custom")
    client.post("/activity", json={"type": "word_correct", "local_date": "2026-01-02", "set_key": key, "streak": 2},
                headers=auth)
    assert client.delete(f"/custom-sets/{set_id}", headers=auth).status_code == 200
    assert [r["set_key"] for r in favorites(client, auth)] == ["type:custom"]
    # only the merged deck's favorite is left; its saved place was cleared and the deleted set's row is gone
    with TestSession() as db:
        [row] = db.query(UserSet).all()
    assert (row.set_key, row.is_favorite, row.last_studied, row.best_writing_streak) == ("type:custom", True, None, 0)


def test_type_custom_rows_hidden_without_sets(client, auth):
    set_id = make(client, auth)["id"]
    favorite(client, auth, "type:custom")
    client.delete(f"/custom-sets/{set_id}", headers=auth)
    save_place(client, auth, "type:custom")
    assert favorites(client, auth) == [] and continues(client, auth) == []
    assert make(client, auth)["id"] > set_id


def test_delete_account_removes_sets_and_cards(client, auth):
    make(client, auth, keys=KEYS)
    response = client.post("/delete-account", json={"password": "password1"}, headers=auth)
    assert response.status_code == 200
    assert (count(CustomSet), count(CustomSetCard)) == (0, 0)


def test_pruner_keeps_existing_custom_sets(tmp_path, monkeypatch):
    path = tmp_path / "prune.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    con = sqlite3.connect(path)
    con.execute("INSERT INTO custom_sets (id, user_id, name, created_at, updated_at) VALUES (1, 1, 'a', 0, 0)")
    con.execute("INSERT INTO custom_set_cards (set_id, word_key, position) VALUES (1, 'gone|gone', 0)")
    for key in ("custom:1", "custom:2", "type:custom"):
        con.execute("INSERT INTO user_sets (user_id, set_key, is_favorite) VALUES (1, ?, 1)", (key,))
    con.commit()
    monkeypatch.setattr(sys, "argv", ["prune", "--apply", "--db", str(path)])
    prune_stale_sets.main()
    assert {k for (k,) in con.execute("SELECT set_key FROM user_sets").fetchall()} == {"custom:1", "type:custom"}
    assert con.execute("SELECT COUNT(*) FROM custom_set_cards").fetchall() == [(1,)]

    # a database from before custom sets must not crash it
    con.execute("DROP TABLE custom_sets")
    con.execute("DROP TABLE custom_set_cards")
    con.commit()
    monkeypatch.setattr(sys, "argv", ["prune", "--apply", "--words", "--db", str(path)])
    prune_stale_sets.main()
    con.close()
