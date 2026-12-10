import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from conftest import TestSession
from database import Base
from models import User, UserSet, UserAchievement, SetEvent, QuizResult


def post(client, auth, type_, date="2026-01-01", **extra):
    return client.post("/activity", json={"type": type_, "local_date": date, **extra}, headers=auth)


def progress(client, auth, today="2026-01-01"):
    return client.get("/progress", params={"today": today}, headers=auth).json()


def achievement(client, auth, achievement_id):
    return next(a for a in progress(client, auth)["achievements"] if a["id"] == achievement_id)


def today_str(offset=0):
    return (datetime.utcnow().date() + timedelta(days=offset)).isoformat()


def test_streak_progression(client, auth):
    post(client, auth, "card_graded", "2026-01-01")
    assert progress(client, auth)["stats"]["current_streak"] == 1
    post(client, auth, "card_graded", "2026-01-02")
    assert progress(client, auth)["stats"]["current_streak"] == 2
    post(client, auth, "card_graded", "2026-01-04")
    s = progress(client, auth)["stats"]
    assert s["current_streak"] == 1 and s["best_streak"] == 2
    post(client, auth, "card_graded", "2026-01-04")
    assert progress(client, auth)["stats"]["current_streak"] == 1


def test_late_event_keeps_streak(client, auth):
    post(client, auth, "card_graded", "2026-01-03")
    post(client, auth, "card_graded", "2026-01-02")
    s = progress(client, auth)["stats"]
    assert s["current_streak"] == 1
    assert s["last_active_date"] == "2026-01-03"
    assert s["cards_studied"] == 2


def test_validation(client, auth, monkeypatch):
    assert post(client, auth, "card_graded", today_str(5)).status_code == 422
    assert post(client, auth, "card_graded", today_str(-5)).status_code == 422
    assert post(client, auth, "card_graded", today_str(1)).status_code == 200
    assert post(client, auth, "word_wrong").status_code == 422
    assert post(client, auth, "card_graded", "2026-13-45").status_code == 422
    assert client.post("/activity", json={"type": "card_graded", "local_date": "2026-01-01"}).status_code == 401


def test_display_streak(client, auth):
    post(client, auth, "card_graded", "2026-01-01")
    assert progress(client, auth, "2026-01-01")["display_streak"] == 1
    assert progress(client, auth, "2026-01-02")["display_streak"] == 1
    assert progress(client, auth, "2026-01-03")["display_streak"] == 0


def test_cards_achievement(client, auth):
    responses = [post(client, auth, "card_graded").json() for _ in range(11)]
    assert responses[9]["new_achievements"] == [
        {"id": "cards-10", "title": "10 Cards Studied", "icon": "cards", "ladder": "cards", "tier": 1}]
    assert responses[10]["new_achievements"] == []
    assert progress(client, auth)["stats"]["cards_studied"] == 11
    item = achievement(client, auth, "cards-10")
    assert item["unlocked"] and item["unlocked_at"] is not None


def test_concurrency(client, auth):
    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(lambda _: post(client, auth, "card_graded"), range(20)))
    assert all(r.status_code == 200 for r in results)
    assert progress(client, auth)["stats"]["cards_studied"] == 20
    ids = [a["id"] for r in results for a in r.json()["new_achievements"]]
    assert ids.count("cards-10") == 1
    with TestSession() as db:
        assert db.query(UserAchievement).filter_by(achievement_id="cards-10").count() == 1


def test_words_written(client, auth):
    for _ in range(3):
        post(client, auth, "word_correct", set_key="a", streak=1)
    assert progress(client, auth)["stats"]["words_written"] == 3


def test_sets_completed(client, auth):
    post(client, auth, "set_completed", set_key="a", full_set=True)
    post(client, auth, "set_completed", set_key="a", full_set=True)
    assert progress(client, auth)["stats"]["sets_completed"] == 1
    post(client, auth, "set_completed", set_key="b", full_set=False)
    assert progress(client, auth)["stats"]["sets_completed"] == 1
    assert achievement(client, auth, "sets-1")["unlocked"]


def test_sets_completed_per_frequency_level(client, auth):
    post(client, auth, "set_completed", set_key="a", full_set=True, min_frequency=5)
    post(client, auth, "set_completed", set_key="a", full_set=True, min_frequency=5)   # repeat: no change
    assert progress(client, auth)["stats"]["sets_completed"] == 1
    post(client, auth, "set_completed", set_key="a", full_set=True, min_frequency=4)
    post(client, auth, "set_completed", set_key="a", full_set=True)                    # All (level 1)
    assert progress(client, auth)["stats"]["sets_completed"] == 3
    post(client, auth, "set_completed", set_key="a", full_set=False, min_frequency=3)  # review deck: no
    assert progress(client, auth)["stats"]["sets_completed"] == 3
    assert post(client, auth, "set_completed", set_key="a", full_set=True, min_frequency=6).status_code == 422


def test_set_best_streak(client, auth):
    post(client, auth, "word_correct", set_key="A", streak=7)
    post(client, auth, "word_correct", set_key="A", streak=4)
    post(client, auth, "word_correct", set_key="B", streak=2)
    assert client.get("/set-progress", params={"set_key": "A"}, headers=auth).json() == {"set_key": "A", "best_writing_streak": 7}
    assert client.get("/set-progress", params={"set_key": "B"}, headers=auth).json()["best_writing_streak"] == 2
    assert client.get("/set-progress", params={"set_key": "C"}, headers=auth).json()["best_writing_streak"] == 0
    assert achievement(client, auth, "setstreak-5")["unlocked"]


def test_perfect_run(client, auth):
    post(client, auth, "word_correct", set_key="A", streak=3, set_size=3, full_set=False)
    assert not achievement(client, auth, "setstreak-perfect")["unlocked"]
    r = post(client, auth, "word_correct", set_key="A", streak=3, set_size=3, full_set=True)
    assert "setstreak-perfect" in [a["id"] for a in r.json()["new_achievements"]]
    assert achievement(client, auth, "setstreak-perfect")["unlocked"]


def test_partial_spaced_deck_raises_streak_but_not_perfect_run(client, auth):
    # a spaced writing deck of 5 from a 12-word set: full_set is false, so no perfect_run
    r = post(client, auth, "word_correct", set_key="A", streak=5, set_size=12, full_set=False)
    assert r.status_code == 200
    assert client.get("/set-progress", params={"set_key": "A"}, headers=auth).json()["best_writing_streak"] == 5
    assert not achievement(client, auth, "setstreak-perfect")["unlocked"]
    # even a full_set claim cannot count unless the streak covers the whole set
    post(client, auth, "word_correct", set_key="A", streak=5, set_size=12, full_set=True)
    assert not achievement(client, auth, "setstreak-perfect")["unlocked"]
    post(client, auth, "word_correct", set_key="A", streak=12, set_size=12, full_set=True)
    assert achievement(client, auth, "setstreak-perfect")["unlocked"]


def test_progress_catalog(client, auth):
    data = progress(client, auth)
    ladders = [a["ladder"] for a in data["achievements"]]
    assert len(ladders) == 60
    assert ladders == ["cards"] * 10 + ["words"] * 10 + ["sets"] * 10 + ["streak"] * 10 + ["setstreak"] * 10 + ["quizzes"] * 6 + ["quizperfect"] * 4
    assert not any(a["unlocked"] for a in data["achievements"])
    assert data["display_streak"] == 0


def test_favorite_toggle_round_trip(client, auth):
    body = {"set_key": "a", "set_name_haw": "A", "set_name_eng": "A", "set_size": 3}
    assert client.post("/favorites", json=body, headers=auth).json() == {"favorited": "favorited"}
    assert len(client.get("/favorites", headers=auth).json()["favorites"]) == 1
    assert client.post("/favorites", json=body, headers=auth).json() == {"favorited": "unfavorited"}
    assert client.get("/favorites", headers=auth).json()["favorites"] == []


def test_one_row_per_user_and_set(client):
    values = dict(user_id=1, set_key="a", set_name_haw="A", set_name_eng="A", is_favorite=True, set_size=3)
    with TestSession() as db:
        db.add_all([User(user_id=1, username="u1"), User(user_id=2, username="u2")])
        db.commit()
        db.add(UserSet(**values))
        db.commit()
        db.add(UserSet(**values))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        db.add(UserSet(**{**values, "user_id": 2}))  # same set for another user is fine
        db.commit()


def test_user_sets_need_a_real_user(client):
    # PRAGMA foreign_keys=ON: a row for a user id that does not exist is refused
    with TestSession() as db:
        db.add(UserSet(user_id=99, set_key="a"))
        with pytest.raises(IntegrityError):
            db.commit()


def fav(client, auth, key="a", size=3):
    return client.post("/favorites", json={"set_key": key, "set_name_haw": "A", "set_name_eng": "A", "set_size": size},
                       headers=auth).json()["favorited"]


def save_place(client, auth, key="a", last=1, size=3, level=1):
    return client.post("/continue-sets", json={"set_key": key, "set_name_haw": "A", "set_name_eng": "A",
                                               "last_studied": last, "set_size": size, "min_frequency": level},
                       headers=auth).json()["action"]


def lists(client, auth):
    favorites = client.get("/favorites", headers=auth).json()["favorites"]
    continues = client.get("/continue-sets", headers=auth).json()["continue_sets"]
    return [r["set_key"] for r in favorites], [r["set_key"] for r in continues]


def user_set_rows():
    with TestSession() as db:
        return {row.set_key: row for row in db.query(UserSet).all()}


def test_favorite_and_continue_share_a_row_without_losing_each_other(client, auth):
    fav(client, auth, size=10)
    save_place(client, auth, last=2, size=4, level=3)
    post(client, auth, "word_correct", set_key="a", streak=5)
    assert list(user_set_rows()) == ["a"]

    # the two lists keep their own sizes and shapes, as when they were separate tables
    [favorite] = client.get("/favorites", headers=auth).json()["favorites"]
    assert set(favorite) == {"set_id", "user_id", "set_key", "set_name_haw", "set_name_eng", "set_size"}
    assert favorite["set_size"] == 10
    [place] = client.get("/continue-sets", headers=auth).json()["continue_sets"]
    assert set(place) == set(favorite) | {"min_frequency", "last_studied", "time_studied"}
    assert (place["set_size"], place["last_studied"], place["min_frequency"]) == (4, 2, 3)

    # unfavoriting keeps the saved place and the streak
    assert fav(client, auth) == "unfavorited"
    assert lists(client, auth) == ([], ["a"])
    assert user_set_rows()["a"].best_writing_streak == 5

    # finishing the set clears the place but not the favorite
    fav(client, auth)
    assert save_place(client, auth, last=4, size=4) == "completed"
    assert lists(client, auth) == (["a"], [])
    assert client.get("/set-progress?set_key=a", headers=auth).json()["best_writing_streak"] == 5


def test_empty_rows_are_deleted(client, auth):
    fav(client, auth)
    fav(client, auth)
    save_place(client, auth, key="b")
    save_place(client, auth, key="b", last=3, size=3)
    assert user_set_rows() == {}
    # a row that still holds writing progress stays
    post(client, auth, "word_correct", set_key="c", streak=1)
    fav(client, auth, key="c")
    fav(client, auth, key="c")
    assert list(user_set_rows()) == ["c"] and lists(client, auth) == ([], [])


def test_delete_account_cascade(client, auth):
    # fills every table the user owns, through the API
    post(client, auth, "word_correct", set_key="A", streak=10, set_size=10, full_set=True)
    post(client, auth, "set_completed", set_key="A", full_set=True)
    fav(client, auth)
    save_place(client, auth)
    client.post("/custom-sets", json={"name": "Mine", "word_keys": ["wai|water"]}, headers=auth)
    client.put("/unit-progress", json={"target": 1, "done_count": 1}, headers=auth)
    client.put("/tutorial-seen", json={"page": "flashcards"}, headers=auth)
    now = int(time.time() * 1000)
    client.put("/review-states", json={"items": [{"mode": "flashcards", "word_key": "wai|water", "ef": 2.5,
                                                   "interval_days": 1, "repetitions": 1, "due_at": now,
                                                   "learning_step": None, "reviewed_at": now}]}, headers=auth)
    visitor = str(uuid.uuid4())
    client.post("/study-events", json={"events": [{"kind": "set", "visitor_id": visitor, "set_key": "A",
                                                   "mode": "writing", "event_type": "set_opened"}]}, headers=auth)
    client.post("/quiz-results", headers=auth, json={
        "quiz_id": str(uuid.uuid4()), "visitor_id": visitor, "set_key": "A", "local_date": "2026-01-02",
        "question_count": 5, "score": 5.0, "writing_total": 5, "writing_correct": 5, "mc_total": 0, "mc_correct": 0,
        "connect_total": 0, "connect_score": 0.0, "unanswered": 0})
    owned = [t for t in Base.metadata.sorted_tables if t.name == "users" or any(fk.column.table.name in ("users", "custom_sets") for fk in t.foreign_keys)]
    assert {t.name for t in owned} == {"users", "user_sets", "set_completions", "unit_progress", "tutorial_seen",
                                       "review_states", "user_achievements", "custom_sets", "custom_set_cards"}
    with TestSession() as db:
        assert all(db.query(t).count() > 0 for t in owned), {t.name: db.query(t).count() for t in owned}

    assert client.post("/delete-account", json={"password": "password1"}, headers=auth).status_code == 200
    with TestSession() as db:
        assert {t.name: db.query(t).count() for t in owned} == {t.name: 0 for t in owned}
        # analytics rows outlive the account, detached from it
        for model in (SetEvent, QuizResult):
            [row] = db.query(model).all()
            assert (row.user_id, row.source) == (None, "deleted") and row.visitor_id != visitor


def test_delete_account_keeps_other_users_rows(client, auth):
    fav(client, auth)
    client.post("/register", json={"username": "other", "email": "o@example.com", "password": "password1"})
    token = client.post("/login", json={"username": "other", "password": "password1"}).json()["access_token"]
    other = {"Authorization": f"Bearer {token}"}
    fav(client, other)
    assert client.post("/delete-account", json={"password": "password1"}, headers=auth).status_code == 200
    assert lists(client, other) == (["a"], [])
