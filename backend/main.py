from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from database import engine, SessionLocal
import logging
import os
import re
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from datetime import datetime, date, timedelta
from typing import Literal, Optional

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import false, func
from sqlalchemy.exc import IntegrityError

from models import User, UserSet, SetCompletion, UserAchievement, SetEvent, AttemptEvent, QuizResult, UnitProgress, TutorialSeen, ReviewState, CustomSet, CustomSetCard, MAX_CUSTOM_SETS, is_custom_key
from schemas import CustomSetCreate, CustomSetRename, CustomSetCards, TutorialSeenIn, ReviewStateBatch, ReviewStateItem, ReviewStateDelete,UserRegister, DeleteAccount, UserEdit, PasswordEdit, UserLogin, ToggleFavoriteSet, UpdateContinueStudy, ActivityEvent, StudyEventBatch, QuizResultIn, UnitProgressIn, UNITS_PER_TARGET
import achievements
import admin_routes
from analytics_views import create_views
from auth import hash_password, create_access_token, get_current_user, get_optional_user, oauth2_scheme, oauth2_optional, verify_password, token_needs_renewal, renew_access_token

logger = logging.getLogger("study-events")

# Origins allowed to call this API, comma-separated in the CORS_ORIGINS env var.
# Falls back to the local dev origin so local testing works with no setup.
_cors_env = os.getenv("CORS_ORIGINS", "http://127.0.0.1:5501")
CORS_ORIGINS = [o.strip() for o in _cors_env.split(",") if o.strip()]

# The tables come from Alembic migrations (`alembic upgrade head` in backend/), never from the app: no create_all,
# so a missing migration stops the start with a clear message instead of being hidden. See BACKEND.md.
def check_schema_is_current(target_engine):
    config = Config(str(Path(__file__).resolve().parent / "alembic.ini"))
    head = ScriptDirectory.from_config(config).get_current_head()
    with target_engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
    if current != head:
        raise RuntimeError(f"Database schema is at revision {current}, the code expects {head}: "
                           "run `alembic upgrade head` in backend/ first")

# Runs once when uvicorn starts (tests build their own schema and skip it)
@asynccontextmanager
async def lifespan(app):
    check_schema_is_current(engine)
    # The analytics views are not part of the migrations: they are dropped and recreated on every start
    create_views(engine)
    yield

app = FastAPI(lifespan=lifespan)
# Allows my frontend to access my backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Logs a count only (never the payload) when a study-events batch is rejected
@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    if request.url.path == "/study-events":
        logger.warning("study-events batch rejected: %d validation error(s)", len(exc.errors()))
    return await request_validation_exception_handler(request, exc)

def get_db():
    database_session_local = SessionLocal()
    try:
        yield database_session_local
    finally:
        database_session_local.close()

# Usernames and emails are matched ignoring case, so "Noah" and "noah" are the same account
def _same_text(column, value):
    return func.lower(column) == value.lower() if value is not None else false()

# Login/register attempts per client per minute, counted separately from study events (same in-memory, single-worker limits)
AUTH_ATTEMPTS_PER_MINUTE = int(os.getenv("AUTH_ATTEMPTS_PER_MINUTE", "10"))
_auth_hits = {}

def _check_auth_rate(request: Request):
    client_key = request.client.host if request.client else "unknown"
    if _rate_limited(client_key, 1, _auth_hits, AUTH_ATTEMPTS_PER_MINUTE):
        raise HTTPException(status_code=429, detail="Too many attempts, wait a minute")

# Admin-only study analytics (/admin/*), gated by the ADMIN_USER_IDS env var
app.include_router(admin_routes.build_router(get_db))

# Registers a new account
@app.post("/register")
def user_register(request: Request, user_data: UserRegister, database = Depends(get_db)):
    _check_auth_rate(request)
    # Checks username and email for duplicates first because hashing is slow
    existing_user = database.query(User).filter(
        _same_text(User.username, user_data.username) | _same_text(User.email, user_data.email)
    ).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Account with this username or email already exists")

    # Creates a user and adds it to the database
    new_user = User(username=user_data.username, email=user_data.email, password_hash=hash_password(user_data.password))

    database.add(new_user)
    try:
        database.commit()
    except IntegrityError:  # two sign-ups with the same name raced past the check above
        database.rollback()
        raise HTTPException(status_code=400, detail="Account with this username or email already exists")
    return {"message": "User created successfully"}

# Logs user in - gives JWT token
@app.post("/login")
def user_login(request: Request, login_data: UserLogin, database = Depends(get_db)):
    _check_auth_rate(request)

    # Checks for an existing user, then checks password equality
    existing_user = database.query(User).filter(
        _same_text(User.username, login_data.username) | _same_text(User.email, login_data.email)
    ).first()

    # One message for a missing account and a wrong password, so login can't be used to find out which accounts exist
    if not existing_user or not verify_password(login_data.password, existing_user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    return {"access_token": create_access_token(existing_user.user_id, existing_user.token_version)}

# Deletes user account
@app.post("/delete-account")
def user_delete(password: DeleteAccount, token=Depends(oauth2_scheme), database = Depends(get_db)):
    user = get_current_user(token, database)
        
    if verify_password(password.password, user.password_hash):
        # Analytics history is kept but detached from the account: one fresh random visitor id per
        # deleted account keeps that person's rows linked to each other, not to the account or browser.
        # Same transaction as the delete below, so it rolls back with it.
        anonymous_visitor_id = str(uuid.uuid4())
        for event_model in (SetEvent, AttemptEvent, QuizResult):
            database.query(event_model).filter(event_model.user_id == user.user_id).update(
                {"user_id": None, "visitor_id": anonymous_visitor_id, "source": "deleted"})

        # Every table the user owns has ON DELETE CASCADE to users (custom set cards cascade from their set),
        # so deleting the user row removes all of it. The analytics tables have no foreign key and are kept.
        database.delete(user)
        database.commit()
        return { "deleted": True }
    else:
        raise HTTPException(status_code=403, detail="Confirm password is incorrect")

# Signs out every device: older tokens stop working, because tokens are stateless and there is no per-token list to revoke from
@app.post("/logout")
def user_logout(token=Depends(oauth2_scheme), database = Depends(get_db)):
    user = get_current_user(token, database)
    user.token_version += 1
    database.commit()
    return {"logged_out": True}

# Gets user data from currently signed in
@app.get("/signed-in-user")
def user_fetch(token=Depends(oauth2_scheme), database = Depends(get_db)):
    user = get_current_user(token, database)
    seen = database.query(TutorialSeen.page).filter(TutorialSeen.user_id == user.user_id).all()
    result = { "username" : user.username, "email" : user.email, "tutorials_seen" : sorted(p for (p,) in seen) }
    # Sliding login: every page load calls this, so a token past half its life is swapped for a fresh one
    if token_needs_renewal(token):
        result["new_token"] = renew_access_token(token, user.user_id, user.token_version)
    return result

# Edit user username/email
@app.post("/edit-user")
def user_edit(user_data: UserEdit, token=Depends(oauth2_scheme), database = Depends(get_db)):
    user = get_current_user(token, database)

    # Checks if another account already has the new username or email
    existing_user = database.query(User).filter(
        (_same_text(User.username, user_data.new_username) | _same_text(User.email, user_data.new_email)) &
        (User.user_id != user.user_id)
    ).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Username or email is already taken")

    user.username = user_data.new_username
    user.email = user_data.new_email
    try:
        database.commit()
    except IntegrityError:  # someone took the name between the check and the save
        database.rollback()
        raise HTTPException(status_code=400, detail="Username or email is already taken")

    return { "username" : user.username, "email" : user.email }

# Edit user password
@app.post("/edit-password")
def password_edit(password_data: PasswordEdit, token=Depends(oauth2_scheme), database = Depends(get_db)):
    user = get_current_user(token, database)

    if verify_password(password_data.curr_password, user.password_hash):
        user.password_hash = hash_password(password_data.new_password)
        # Every token issued so far stops working (other devices are signed out); this device gets a fresh one
        user.token_version += 1
        database.commit()
        return {"access_token": create_access_token(user.user_id, user.token_version)}
    else:
        raise HTTPException(status_code=403, detail="Password is incorrect")

# Custom sets. A set that is not the caller's is a 404, the same as a missing one.
def _owned_set(database, user_id, set_id):
    custom_set = database.query(CustomSet).filter((CustomSet.id == set_id) & (CustomSet.user_id == user_id)).first()
    if not custom_set:
        raise HTTPException(status_code=404, detail="Set not found")
    return custom_set

# Saving a favorite or a place in "custom:<id>" needs an owned set
def _check_custom_key(database, user_id, set_key):
    if set_key.startswith("custom:"):
        match = re.fullmatch(r"custom:([1-9][0-9]{0,17})", set_key)
        if not match:
            raise HTTPException(status_code=404, detail="Set not found")
        _owned_set(database, user_id, int(match.group(1)))

def _card_keys(database, set_id):
    rows = database.query(CustomSetCard.word_key).filter(CustomSetCard.set_id == set_id).order_by(CustomSetCard.position).all()
    return [key for (key,) in rows]

def _add_cards(database, set_id, word_keys):
    database.add_all([CustomSetCard(set_id=set_id, word_key=key, position=i) for i, key in enumerate(word_keys)])

def _set_out(database, custom_set):
    return {"id": custom_set.id, "name": custom_set.name, "word_keys": _card_keys(database, custom_set.id)}

# Serializes every /activity request so counters and unlocks stay exact, and every write to user_sets
# (favorites, saved places, writing progress, custom set changes): those share one row per set, so two
# requests creating or emptying the same row at once could otherwise collide (unique-key 500 or a lost update).
# Only valid for a single uvicorn worker (the lock is process-level).
activity_lock = threading.Lock()

# user_sets: one row per user and set holding the favorite, the saved place and the writing progress.
def _user_set(database, user_id, set_key, create=False):
    row = database.query(UserSet).filter((UserSet.user_id == user_id) & (UserSet.set_key == set_key)).first()
    if not row and create:
        row = UserSet(user_id=user_id, set_key=set_key, is_favorite=False, best_writing_streak=0, perfect_run=False)
        database.add(row)
    return row

# One pair of names per row: the favorite or saved place that comes first brings them, later ones keep them
def _set_names_if_new(row, data):
    if not row.is_favorite and row.last_studied is None:
        row.set_name_haw, row.set_name_eng = data.set_name_haw, data.set_name_eng

def _clear_continue(row):
    row.last_studied = row.min_frequency = row.continue_set_size = row.time_studied = None

# A row with nothing left in it is deleted, so the table only holds sets the user did something with
def _delete_if_empty(database, row):
    if not row.is_favorite and row.last_studied is None and row.best_writing_streak == 0 and not row.perfect_run:
        database.delete(row)

# Saved places in a changed or deleted set (and in the merged deck of all sets) no longer line up
def _drop_continue_rows(database, user_id, set_id):
    rows = database.query(UserSet).filter(
        (UserSet.user_id == user_id) & UserSet.set_key.in_([f"custom:{set_id}", "type:custom"])).all()
    for row in rows:
        _clear_continue(row)
        _delete_if_empty(database, row)

# The JSON each list returned when favorites and continue_sets were separate tables (the frontend reads these keys)
def _favorite_out(row):
    return {"set_id": row.id, "user_id": row.user_id, "set_key": row.set_key, "set_name_haw": row.set_name_haw,
            "set_name_eng": row.set_name_eng, "set_size": row.set_size}

def _continue_out(row):
    return {**_favorite_out(row), "set_size": row.continue_set_size, "min_frequency": row.min_frequency,
            "last_studied": row.last_studied, "time_studied": row.time_studied}

# Favorites/continue rows store names and sizes from save time; custom rows get the live ones.
# Takes the response dicts (from _favorite_out / _continue_out); rows whose set is gone are left out.
def _with_live_custom(database, user_id, rows):
    if not any(is_custom_key(row["set_key"]) for row in rows):
        return rows
    names = dict(database.query(CustomSet.id, CustomSet.name).filter(CustomSet.user_id == user_id).all())
    cards = database.query(CustomSetCard.set_id, CustomSetCard.word_key).filter(CustomSetCard.set_id.in_(list(names))).all()
    live = {f"custom:{set_id}": (name, sum(1 for card in cards if card.set_id == set_id)) for set_id, name in names.items()}
    result = []
    for row in rows:
        if row["set_key"] == "type:custom":
            if not names:
                continue
            # the client saves this deck's label in one language only
            row["set_name_haw"] = row["set_name_eng"] = row["set_name_eng"] or row["set_name_haw"]
            row["set_size"] = len({card.word_key for card in cards})
        elif is_custom_key(row["set_key"]):
            if row["set_key"] not in live:
                continue
            name, row["set_size"] = live[row["set_key"]]
            row["set_name_haw"] = row["set_name_eng"] = name
        result.append(row)
    return result

@app.get("/custom-sets")
def get_custom_sets(token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    sets = database.query(CustomSet).filter(CustomSet.user_id == user.user_id).order_by(CustomSet.id).all()
    return {"sets": [_set_out(database, s) for s in sets]}

@app.post("/custom-sets")
def create_custom_set(data: CustomSetCreate, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    if database.query(CustomSet).filter(CustomSet.user_id == user.user_id).count() >= MAX_CUSTOM_SETS:
        raise HTTPException(status_code=409, detail="You can have at most 50 sets")
    custom_set = CustomSet(user_id=user.user_id, name=data.name)
    database.add(custom_set)
    database.flush()  # assigns the id
    _add_cards(database, custom_set.id, dict.fromkeys(data.word_keys))
    database.commit()
    return _set_out(database, custom_set)

@app.patch("/custom-sets/{set_id}")
def rename_custom_set(set_id: int, data: CustomSetRename, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    custom_set = _owned_set(database, user.user_id, set_id)
    custom_set.name = data.name
    custom_set.updated_at = datetime.utcnow()
    database.commit()
    return _set_out(database, custom_set)

# Replaces the whole card list (add, remove and reorder); duplicates keep their first place
@app.put("/custom-sets/{set_id}/cards")
def put_custom_set_cards(set_id: int, data: CustomSetCards, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    custom_set = _owned_set(database, user.user_id, set_id)
    word_keys = list(dict.fromkeys(data.word_keys))
    if word_keys != _card_keys(database, set_id):
        with activity_lock:
            database.query(CustomSetCard).filter(CustomSetCard.set_id == set_id).delete()
            _add_cards(database, set_id, word_keys)
            _drop_continue_rows(database, user.user_id, set_id)
            custom_set.updated_at = datetime.utcnow()
            database.commit()
    return _set_out(database, custom_set)

# Review schedules are per word and shared with the built-in sets, so they stay
@app.delete("/custom-sets/{set_id}")
def delete_custom_set(set_id: int, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    custom_set = _owned_set(database, user.user_id, set_id)
    with activity_lock:
        _drop_continue_rows(database, user.user_id, set_id)   # clears the place in the merged deck "type:custom"
        for model in (UserSet, SetCompletion):
            database.query(model).filter((model.user_id == user.user_id) & (model.set_key == f"custom:{set_id}")).delete()
        database.delete(custom_set)   # its cards go with it (ON DELETE CASCADE)
        database.commit()
    return {"deleted": True}

# Get user's favorites
@app.get("/favorites")
def get_favorites(token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    favorites = database.query(UserSet).filter((UserSet.user_id == user.user_id) & UserSet.is_favorite.is_(True)).order_by(UserSet.id).all()
    return {"favorites": _with_live_custom(database, user.user_id, [_favorite_out(row) for row in favorites])}

# Add/remove a favorite set
@app.post("/favorites")
def toggle_favorite(set_data: ToggleFavoriteSet, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    _check_custom_key(database, user.user_id, set_data.set_key)
    with activity_lock:
        row = _user_set(database, user.user_id, set_data.set_key, create=True)
        was_favorite = row.is_favorite
        if was_favorite:
            # only the favorite goes: a saved place or writing progress in the same row stays
            row.is_favorite, row.set_size = False, None
            _delete_if_empty(database, row)
        else:
            _set_names_if_new(row, set_data)
            row.is_favorite, row.set_size = True, set_data.set_size
        database.commit()

    return {"favorited": 'unfavorited' if was_favorite else 'favorited'}

# Gets the user's per-unit progress for level 1: units finished per target (0 when no row)
@app.get("/unit-progress")
def get_unit_progress(token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    rows = database.query(UnitProgress).filter((UnitProgress.user_id == user.user_id) & (UnitProgress.level == 1)).all()
    targets = {str(c): 0 for c in range(1, 6)}
    for row in rows:
        targets[str(row.target)] = row.done_count
    return { "level": 1, "targets": targets }

# Saves units finished for one target (upsert; done_count 0 resets it)
@app.put("/unit-progress")
def put_unit_progress(data: UnitProgressIn, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    # A target can only have progress once the previous target is complete (resets to 0 are always allowed)
    if data.done_count > 0 and data.target > 1:
        prev = database.query(UnitProgress).filter((UnitProgress.user_id == user.user_id) & (UnitProgress.level == data.level) & (UnitProgress.target == data.target - 1)).first()
        if not prev or prev.done_count < UNITS_PER_TARGET:
            raise HTTPException(status_code=422, detail="Finish the previous target first")
    row = database.query(UnitProgress).filter((UnitProgress.user_id == user.user_id) & (UnitProgress.level == data.level) & (UnitProgress.target == data.target)).first()
    if row:
        row.done_count = data.done_count
        row.updated_at = datetime.utcnow()
    else:
        database.add(UnitProgress(user_id=user.user_id, level=data.level, target=data.target, done_count=data.done_count))
    database.commit()
    return { "level": data.level, "target": data.target, "done_count": data.done_count }

# Marks a first-visit tutorial as seen (idempotent upsert)
@app.put("/tutorial-seen")
def put_tutorial_seen(data: TutorialSeenIn, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    exists = database.query(TutorialSeen).filter((TutorialSeen.user_id == user.user_id) & (TutorialSeen.page == data.page)).first()
    if not exists:
        database.add(TutorialSeen(user_id=user.user_id, page=data.page))
        try:
            database.commit()
        except IntegrityError:
            database.rollback()  # a parallel request already saved it
    return { "page": data.page }

# Gets the user's spaced-repetition schedules: {"states": {mode: {word_key: {...}}}}
@app.get("/review-states")
def get_review_states(mode: Optional[Literal["flashcards", "writing"]] = None, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    query = database.query(ReviewState).filter(ReviewState.user_id == user.user_id)
    if mode:
        query = query.filter(ReviewState.mode == mode)
    states = {m: {} for m in ([mode] if mode else ["flashcards", "writing"])}
    for row in query.all():
        states[row.mode][row.word_key] = {"ef": row.ef, "interval_days": row.interval_days, "repetitions": row.repetitions,
                                          "due_at": row.due_at, "learning_step": row.learning_step,
                                          "reviewed_at": row.reviewed_at}
    return {"states": states}

# Saves a batch of schedules. Invalid items are skipped and counted, never reject the batch.
# Newest reviewed_at wins, both inside the batch and against what is stored.
@app.put("/review-states")
def put_review_states(batch: ReviewStateBatch, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    now_ms = int(time.time() * 1000)
    skipped = 0
    best = {}
    for raw in batch.items:
        try:
            item = ReviewStateItem.model_validate(raw)
        except ValueError:
            skipped += 1
            continue
        if item.reviewed_at > now_ms + 300000:
            skipped += 1
            continue
        key = (item.mode, item.word_key)
        if key in best:
            skipped += 1
            if item.reviewed_at <= best[key].reviewed_at:
                continue
        best[key] = item

    existing = {}
    if best:
        rows = database.query(ReviewState).filter(
            (ReviewState.user_id == user.user_id) & ReviewState.word_key.in_({k[1] for k in best})).all()
        existing = {(row.mode, row.word_key): row for row in rows}

    saved = 0
    for key, item in best.items():
        row = existing.get(key)
        if row is None:
            database.add(ReviewState(user_id=user.user_id, mode=item.mode, word_key=item.word_key, ef=item.ef,
                                     interval_days=item.interval_days, repetitions=item.repetitions,
                                     due_at=item.due_at, learning_step=item.learning_step,
                                     reviewed_at=item.reviewed_at, updated_at=datetime.utcnow()))
        elif item.reviewed_at >= row.reviewed_at:
            row.ef, row.interval_days, row.repetitions = item.ef, item.interval_days, item.repetitions
            row.due_at, row.learning_step = item.due_at, item.learning_step
            row.reviewed_at, row.updated_at = item.reviewed_at, datetime.utcnow()
        else:
            continue
        saved += 1
    database.commit()
    return {"saved": saved, "skipped": skipped}

# Deletes the caller's schedules for one mode and the given word keys (one set's words). Other modes, words and users are untouched.
@app.delete("/review-states")
def delete_review_states(body: ReviewStateDelete, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    keys = list(set(body.word_keys))
    deleted = 0
    for start in range(0, len(keys), 500):    # stay under SQLite's bound-variable limit
        deleted += database.query(ReviewState).filter(
            (ReviewState.user_id == user.user_id) & (ReviewState.mode == body.mode)
            & ReviewState.word_key.in_(keys[start:start + 500])).delete(synchronize_session=False)
    database.commit()
    return {"deleted": deleted}

# Gets a list of user's sets to continue
@app.get("/continue-sets")
def get_continue_sets(token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    continue_sets = database.query(UserSet).filter((UserSet.user_id == user.user_id) & UserSet.last_studied.is_not(None)
                                                   ).order_by(UserSet.time_studied.desc()).all()

    return { "continue_sets": _with_live_custom(database, user.user_id, [_continue_out(row) for row in continue_sets]) }

# Saves a user's place in a set
@app.post("/continue-sets")
def update_continue_sets(continue_data: UpdateContinueStudy, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    _check_custom_key(database, user.user_id, continue_data.set_key)

    with activity_lock:
        # one saved place per set, whatever the frequency level
        row = _user_set(database, user.user_id, continue_data.set_key)

        # if saved on last card (set is done), clear the place if one was saved before (a favorite stays)
        if continue_data.last_studied == continue_data.set_size:
            if row and row.last_studied is not None:
                _clear_continue(row)
                _delete_if_empty(database, row)
                database.commit()
            return { "action": "completed" }

        row = row or _user_set(database, user.user_id, continue_data.set_key, create=True)
        _set_names_if_new(row, continue_data)
        row.last_studied = continue_data.last_studied
        row.continue_set_size = continue_data.set_size
        row.min_frequency = continue_data.min_frequency
        row.time_studied = datetime.utcnow()

        database.commit()
    return { "action": "saved" }

def utc_today():
    return datetime.utcnow().date()

def _parse_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid local_date")

# Advances the user's daily streak for activity on event_date (a date); local_date is the same day as a string
def _touch_streak(user, event_date, local_date):
    last = date.fromisoformat(user.last_active_date) if user.last_active_date else None
    if last is None:
        user.current_streak = 1
    elif event_date == last + timedelta(days=1):
        user.current_streak += 1
    elif event_date > last + timedelta(days=1):
        user.current_streak = 1
    # same day or a late event (event_date < last): streak unchanged
    if last is None or event_date > last:
        user.last_active_date = local_date
    user.best_streak = max(user.best_streak, user.current_streak)

# Stores any newly earned achievements and returns them. Caller commits.
def _unlock_new(database, user_id):
    database.flush()  # sessions use autoflush=False; pending rows must be visible to values_for
    earned = achievements.unlocked_ids(achievements.values_for(database, user_id))
    stored = {row.achievement_id for row in
              database.query(UserAchievement).filter(UserAchievement.user_id == user_id).all()}
    new_achievements = []
    for achievement in achievements.ACHIEVEMENTS:
        if achievement["id"] in earned and achievement["id"] not in stored:
            database.add(UserAchievement(user_id=user_id, achievement_id=achievement["id"],
                                         unlocked_at=datetime.utcnow()))
            new_achievements.append({k: achievement[k] for k in ("id", "title", "icon", "ladder", "tier")})
    return new_achievements

# Records a study event: updates streak, counters and unlocks achievements
@app.post("/activity")
def record_activity(event: ActivityEvent, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    event_date = _parse_date(event.local_date)
    if abs((event_date - utc_today()).days) > 2:
        raise HTTPException(status_code=422, detail="local_date is too far from the server date")

    with activity_lock:
        # the counters live on the user row, loaded before the lock: re-read it so a parallel request's update is not lost
        database.refresh(user)

        if event.type in ("card_graded", "word_correct"):
            _touch_streak(user, event_date, event.local_date)

        if event.type == "card_graded":
            user.cards_studied += 1
        elif event.type == "word_correct":
            user.words_written += 1
            if event.set_key and event.streak is not None:
                progress = _user_set(database, user.user_id, event.set_key, create=True)
                progress.best_writing_streak = max(progress.best_writing_streak, event.streak)
                if event.full_set and event.set_size and event.streak >= event.set_size:
                    progress.perfect_run = True
        elif event.type == "set_completed" and event.full_set and event.set_key and not is_custom_key(event.set_key):
            # Each (set, frequency level) counts once
            level = event.min_frequency
            already = database.query(SetCompletion).filter(
                (SetCompletion.user_id == user.user_id) & (SetCompletion.set_key == event.set_key)
                & (SetCompletion.min_frequency == level)).first() is not None
            if not already:
                database.add(SetCompletion(user_id=user.user_id, set_key=event.set_key,
                                           min_frequency=level, completed_at=datetime.utcnow()))
                user.sets_completed += 1

        database.flush()
        new_achievements = _unlock_new(database, user.user_id)
        database.commit()

    return {"new_achievements": new_achievements}

# Analytics event intake. Open to logged-out visitors; a valid token links the rows to the user.
# The rate limit is in memory and per process (single uvicorn worker, like activity_lock). Behind a
# reverse proxy start uvicorn with --proxy-headers so request.client.host is the real client.
STUDY_EVENTS_PER_MINUTE = int(os.getenv("STUDY_EVENTS_PER_MINUTE", "300"))
_RATE_WINDOW_SECONDS = 60
_rate_hits = {}  # client ip -> deque of monotonic timestamps, one per event

def reset_rate_limit():
    _rate_hits.clear()
    _auth_hits.clear()

_rate_lock = threading.Lock()  # sync endpoints run in a threadpool; the limiter dicts need one writer at a time

def _rate_limited(client_key, event_count, all_hits=None, limit=None):
    with _rate_lock:
        return _rate_limited_locked(client_key, event_count, all_hits, limit)

def _rate_limited_locked(client_key, event_count, all_hits, limit):
    all_hits = _rate_hits if all_hits is None else all_hits
    limit = STUDY_EVENTS_PER_MINUTE if limit is None else limit
    now = time.monotonic()
    hits = all_hits.setdefault(client_key, deque())
    while hits and now - hits[0] > _RATE_WINDOW_SECONDS:
        hits.popleft()
    if len(hits) + event_count > limit:
        return True
    hits.extend([now] * event_count)

    # keeps the dict from growing without bound: forget clients with no recent events
    if len(all_hits) > 1000:
        for key in [k for k, v in all_hits.items() if not v or now - v[-1] > _RATE_WINDOW_SECONDS]:
            del all_hits[key]
    return False

@app.post("/study-events")
def record_study_events(batch: StudyEventBatch, request: Request,
                        token=Depends(oauth2_optional), database=Depends(get_db)):
    client_key = request.client.host if request.client else "unknown"
    if _rate_limited(client_key, len(batch.events)):
        logger.warning("study-events rate limit hit (%d events)", len(batch.events))
        raise HTTPException(status_code=429, detail="Too many events, slow down")

    user = get_optional_user(token, database)
    user_id = user.user_id if user else None
    source = "account" if user else "anonymous"
    occurred_at = datetime.utcnow()

    for event in batch.events:
        shared = dict(occurred_at=occurred_at, user_id=user_id, visitor_id=event.visitor_id, source=source,
                      set_key=event.set_key, min_frequency=event.min_frequency, mode=event.mode,
                      variant=event.variant)
        if event.kind == "set":
            database.add(SetEvent(event_type=event.event_type, **shared))
        else:
            database.add(AttemptEvent(word_hawaiian=event.word_hawaiian, outcome=event.outcome,
                                      is_retry=event.is_retry, is_spaced=event.is_spaced, **shared))
    database.commit()
    return {"stored": len(batch.events)}

# Stores one submitted quiz (idempotent on quiz_id). Open to logged-out visitors; a valid token links
# the row to the user, advances the streak (date in range only) and unlocks quiz achievements.
@app.post("/quiz-results")
def record_quiz_result(result: QuizResultIn, request: Request,
                       token=Depends(oauth2_optional), database=Depends(get_db)):
    client_key = request.client.host if request.client else "unknown"
    if _rate_limited(client_key, 1):
        raise HTTPException(status_code=429, detail="Too many events, slow down")

    user = get_optional_user(token, database)
    user_id = user.user_id if user else None
    result_date = _parse_date(result.local_date)  # an impossible date is a 422
    in_range = abs((result_date - utc_today()).days) <= 2
    stored_date = result.local_date if in_range else utc_today().isoformat()

    duplicate = {"stored": False, "duplicate": True, "streak_skipped": False, "new_achievements": []}
    with activity_lock:
        try:
            if database.query(QuizResult.id).filter(QuizResult.quiz_id == result.quiz_id).first():
                return duplicate
            database.add(QuizResult(
                occurred_at=datetime.utcnow(), user_id=user_id, visitor_id=result.visitor_id,
                source="account" if user else "anonymous", quiz_id=result.quiz_id, set_key=result.set_key,
                local_date=stored_date, question_count=result.question_count, score=result.score,
                writing_total=result.writing_total, writing_correct=result.writing_correct,
                mc_total=result.mc_total, mc_correct=result.mc_correct,
                connect_total=result.connect_total, connect_score=result.connect_score,
                unanswered=result.unanswered))
            database.flush()  # autoflush is off: the row must be visible to values_for

            new_achievements = []
            if user and in_range:
                database.refresh(user)   # see /activity: the streak lives on the user row
                _touch_streak(user, result_date, result.local_date)
                new_achievements = _unlock_new(database, user_id)
            database.commit()
        except IntegrityError:
            database.rollback()
            return duplicate

    return {"stored": True, "duplicate": False, "streak_skipped": not in_range,
            "new_achievements": new_achievements}

# Gets the user's stats, display streak and all achievements with progress
@app.get("/progress")
def get_progress(today: str, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    today_date = _parse_date(today)
    display_streak = 0
    if user.last_active_date:
        last = date.fromisoformat(user.last_active_date)
        if last in (today_date, today_date - timedelta(days=1)):
            display_streak = user.current_streak

    values = achievements.values_for(database, user.user_id)
    unlocked_at = {row.achievement_id: row.unlocked_at for row in
                   database.query(UserAchievement).filter(UserAchievement.user_id == user.user_id).all()}
    result = []
    for achievement in achievements.ACHIEVEMENTS:
        value = achievements.value_of(achievement, values)
        when = unlocked_at.get(achievement["id"])
        result.append({
            **achievement,
            "value": value,
            "progress": min(value, achievement["threshold"]),
            "unlocked": when is not None,
            "unlocked_at": when.isoformat() if when else None,
        })

    return {
        "stats": {
            "cards_studied": user.cards_studied,
            "words_written": user.words_written,
            "sets_completed": user.sets_completed,
            "current_streak": user.current_streak,
            "best_streak": user.best_streak,
            "last_active_date": user.last_active_date,
            "quizzes_completed": values["quizzes"],
            "perfect_quizzes": values["quizperfect"],
        },
        "display_streak": display_streak,
        "achievements": result,
    }

# Gets the best writing streak stored for a set
@app.get("/set-progress")
def get_set_progress(set_key: str, token=Depends(oauth2_scheme), database=Depends(get_db)):
    user = get_current_user(token, database)
    progress = _user_set(database, user.user_id, set_key)
    return {"set_key": set_key, "best_writing_streak": progress.best_writing_streak if progress else 0}
