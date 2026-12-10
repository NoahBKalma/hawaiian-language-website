# Backend stack

A small JSON API that stores accounts and learning progress for the Hawaiian language website.
The website itself is static HTML/CSS/JS (served by VS Code Live Server on port 5501 during development);
this backend only exists so the pages can log in, save progress and track stats.

- **Language / runtime:** Python 3.14 (the project virtualenv is `backend/.venv`)
- **Web framework:** FastAPI, served by Uvicorn (ASGI server)
- **Validation:** Pydantic v2 (comes with FastAPI)
- **Database:** SQLite (one file, `backend/hawaiian.db`) accessed through SQLAlchemy 2.x
- **Passwords:** bcrypt
- **Sessions:** stateless JWT bearer tokens (python-jose, HS256)
- **Config:** a `.env` file read by python-dotenv
- **Tests:** pytest with FastAPI's `TestClient`

```
Browser (scripts/*.js)
   |  fetch() with  Authorization: Bearer <JWT>
   v
Uvicorn  ->  FastAPI app (main.py)
                |-- CORS middleware
                |-- Pydantic schemas validate the request body   (schemas.py)
                |-- auth helpers check the token                  (auth.py)
                |-- route handler runs, using a DB session        (main.py + get_db)
                v
           SQLAlchemy ORM models (models.py)  ->  SQLite file hawaiian.db
```

## Files

| File | What it does |
|---|---|
| `main.py` | Creates the app, CORS, all the routes, the activity/achievement logic, the study-events endpoint |
| `models.py` | SQLAlchemy table definitions (one class per table) |
| `schemas.py` | Pydantic models that describe and validate request bodies |
| `auth.py` | Password hashing, JWT creation/verification, the "who is this user" helpers |
| `database.py` | The SQLAlchemy engine, session factory, `Base` class, SQLite settings |
| `achievements.py` | The achievement catalog and the functions that decide what a user has unlocked |
| `analytics_views.py` | SQL views used for study analytics (see `ANALYTICS.md`) |
| `export_analytics.py` | Command-line tool that writes an analytics-only copy of the database |
| `admin_analytics.py` | Study analytics queries for the admin page (plain sqlite3, read-only connection to the live database) |
| `admin_routes.py` | The `/admin/*` routes, all behind `require_admin` (built by `build_router(get_db)` and included from `main.py`) |
| `tests/` | `conftest.py` (test setup), `test_progress.py`, `test_study_events.py`, `test_migrations.py`, ... |
| `requirements.txt` | Runtime dependencies |
| `alembic.ini`, `migrations/` | Alembic: the database schema as numbered revisions (`migrations/versions/`), see "Database migrations" |
| `ANALYTICS.md` | How the analytics tables/views work and how to pull them to your PC |

## The pieces, one by one

### FastAPI and Uvicorn
FastAPI maps a Python function to a URL, e.g. `@app.post("/login")`. It reads the JSON body, checks it against a
Pydantic model, calls your function, and turns the returned dict into JSON. It also generates interactive docs at
`http://127.0.0.1:8000/docs` while the server runs, which is the easiest way to try an endpoint by hand.

Uvicorn is the process that actually listens on a port and speaks HTTP. You start everything with:

```
cd backend
.venv/bin/uvicorn main:app --reload
```

`main:app` means "the variable `app` in `main.py`". `--reload` restarts the server when a Python file changes
(development only).

**Dependency injection.** Routes declare what they need as default arguments:
`database=Depends(get_db)` gives the handler a database session (opened for the request, closed afterwards), and
`token=Depends(oauth2_scheme)` pulls the bearer token out of the `Authorization` header.

**CORS.** Browsers block a page on one origin from calling an API on another. The page is on
`http://127.0.0.1:5501` and the API on `:8000`, so `main.py` whitelists exactly `http://127.0.0.1:5501`. When the site
moves to the Raspberry Pi, that origin has to be updated or the browser will refuse the responses.

### Pydantic (schemas.py)
Every request body has a class: `UserRegister`, `UpdateContinueStudy`, `ActivityEvent`, `StudyEventBatch` and so on.
They enforce types and limits before your code runs (usernames match `^[a-zA-Z0-9_.-]+$`, emails are valid,
`min_frequency` is 1 to 5, `local_date` looks like `YYYY-MM-DD`). Bad input gets an automatic HTTP 422 response.
`ActivityEvent.type` is a `Literal` of three allowed values, and the study-event models use `extra='forbid'` so a client
can never smuggle in fields like `user_id` or `source`.

### SQLite and SQLAlchemy (database.py, models.py)
SQLite is a database in a single file, with no server to run. SQLAlchemy lets you describe tables as Python classes
and query them without writing SQL strings. `database.py` holds:

- `engine`: the connection factory for `backend/hawaiian.db`. The path is resolved from `database.py` itself, so it does
  not matter which folder you start the server (or alembic) from. Set the `DATABASE_URL` environment variable to use
  another database; alembic reads the same value.
- `SessionLocal`: makes a session (a unit of work) per request.
- `Base`: the parent class all models inherit from.
- `configure_sqlite()`: sets a 5 second busy timeout on every connection, so a write that hits a lock waits instead of
  failing, and turns on `PRAGMA foreign_keys` (SQLite ignores foreign keys unless each connection asks for them). Write-ahead logging is opt-in via the environment variable `SQLITE_WAL=1` (recommended on the Pi, left off in
  development because its extra `-wal`/`-shm` files made Live Server reload the page).

The tables are created and changed only by **Alembic migrations** (see "Database migrations" below). At startup
(`lifespan` in `main.py`) the app checks that the database is at the newest revision and refuses to start otherwise, with
a message telling you to run `alembic upgrade head`; it never creates or migrates tables itself, so a forgotten migration
cannot hide. It then runs `create_views(engine)`: the analytics views are dropped and recreated on every start and are
not part of the migrations.

### Tables

| Table | Purpose |
|---|---|
| `users` | `user_id`, `username`, `email` (both unique, also ignoring case), `password_hash`, `token_version`, and the activity counters: cards studied, words written, sets completed, current/best daily streak, last active date. IDs are never reused (`sqlite_autoincrement`) |
| `user_sets` | One row per user and set (unique): the favorite, the "resume here" place and the writing progress, see below |
| `set_completions` | One row per user, set and frequency level that was finished (unique, so it counts once) |
| `unit_progress` | Per user, level and target (column `target`) (unique): `done_count` units finished (0-12) |
| `tutorial_seen` | Per user and page (`flashcards` or `writing`) (unique): the first-visit tutorial was shown |
| `review_states` | Spaced-repetition schedule per user, mode and word |
| `user_achievements` | Which achievements a user has unlocked, and when |
| `custom_sets`, `custom_set_cards` | User-made sets (`set_key` `custom:<id>`) and their cards |
| `set_events`, `attempt_events`, `quiz_results` | Analytics logs (see `ANALYTICS.md`) |

**Foreign keys.** Every table a user owns (`user_sets`, `set_completions`, `unit_progress`, `tutorial_seen`,
`review_states`, `user_achievements`, `custom_sets`) has `user_id REFERENCES users ON DELETE CASCADE`, and
`custom_set_cards.set_id` cascades from `custom_sets`. So `/delete-account` only anonymizes the analytics rows and then
deletes the user row; the database removes everything else. The analytics tables have **no** foreign key on purpose:
their rows outlive the account (`user_id` set to NULL, `source` to `deleted`, one fresh random `visitor_id`).

**`user_sets`** replaced three older tables (`favorites`, `continue_sets`, `set_progress`). Columns:

- `set_name_haw`, `set_name_eng`: the names the browser sent with the first favorite or saved place (custom sets are
  always shown with their live name).
- Favorite: `is_favorite`, `set_size` (card count when favorited).
- Saved place: `last_studied`, `min_frequency`, `continue_set_size`, `time_studied`. All NULL means "no saved place";
  `/continue-sets` lists rows where `last_studied` is not NULL. `continue_set_size` is separate from `set_size` because it
  is the card count at the saved frequency level, which the profile shows as "n of total".
- Writing progress: `best_writing_streak`, `perfect_run`.

Unfavoriting only clears the favorite columns, and finishing a set (or changing a custom set's cards) only clears the
place, so nothing else in the row is lost. A row whose favorite, place and progress are all back to their defaults is
deleted. The API still answers in the old shapes (`/favorites` and `/continue-sets` build the same JSON keys as before,
including `set_id`), so the front end did not change.

### Authentication (auth.py)
1. **Register:** `/register` hashes the password with **bcrypt** (slow on purpose, salted automatically) and stores only
   the hash. It checks for a duplicate username or email first because hashing is the expensive step.
2. **Login:** `/login` verifies the password with `bcrypt.checkpw` and returns a **JWT**: a signed token containing the
   `user_id` and an expiry time (7 days). It is signed with `HS256` using `SECRET_KEY`. Nothing about the session is
   stored on the server.
3. **Every later request:** the page sends `Authorization: Bearer <token>`. `get_current_user` verifies the signature and
   expiry, loads the user from the database, and raises HTTP 401 if the token is bad, expired, or the account was deleted.
4. **Front end:** `scripts/auth.js` keeps the token in `localStorage`. `authFetch` adds the header and, if the server
   answers 401, logs out and redirects to the login page.
5. **Optional auth:** `get_optional_user` and `oauth2_optional` are the "maybe logged in" versions used by
   `/study-events`; any failure quietly means "anonymous".

`SECRET_KEY` lives in `.env` at the repository root, next to the optional `ADMIN_USER_IDS` (see Admin analytics below). `load_dotenv()` walks up the folders from
`auth.py` to find it. `.env` is git-ignored. If the key changes, all existing tokens stop working.

## The API

All bodies are JSON. "Auth" means a valid bearer token is required.

| Method and path | Auth | Purpose |
|---|---|---|
| `POST /register` | no | Create an account |
| `POST /login` | no | Returns `access_token` |
| `GET /signed-in-user` | yes | Username and email of the current user, plus `tutorials_seen: [pages]` (first-visit tutorials already shown) |
| `POST /edit-user` | yes | Change username/email (rejects duplicates) |
| `POST /edit-password` | yes | Change password (needs the current one) |
| `POST /delete-account` | yes | Deletes the account after a password check |
| `GET` / `POST /favorites` | yes | List favorites / toggle one |
| `GET` / `POST /continue-sets` | yes | List resume slots / save one (finishing the set clears it) |
| `POST /activity` | yes | Report a study event; updates streaks, counters and achievements |
| `GET /progress?today=YYYY-MM-DD` | yes | Stats, display streak and every achievement with its progress |
| `GET /set-progress?set_key=...` | yes | Best writing streak for one set |
| `GET` / `PUT /unit-progress` | yes | Units finished per target (`{level, targets:{"1".."5"}}`) / upsert one target (`target` 1-5, `done_count` 0-12) |
| `PUT /tutorial-seen` | yes | Mark a first-visit tutorial as seen (idempotent): `{page: "flashcards"\|"writing"}` returns `{page}`. Deleted with the account |
| `POST /study-events` | optional | Analytics event intake (works logged out) |
| `POST /quiz-results` | optional | One submitted quiz summary (idempotent on `quiz_id`); logged-in callers also get a streak touch and quiz achievements |

Handlers follow the same pattern: resolve the user, read or change rows through the session, call `commit()`, return a
small dict. SQLAlchemy sessions here do not auto-flush or auto-commit, so nothing is saved until an explicit commit.

### How `/activity` works
The front end reports three kinds of event: `card_graded`, `word_correct` and `set_completed`. For each one the server:

1. Checks `local_date` (the user's local calendar day, sent by the browser) is within two days of the server's UTC date.
2. Takes a process-wide lock (`activity_lock`), so two simultaneous events cannot both read and overwrite the same counters.
   This is correct for **one Uvicorn worker only**; running several workers would need a different approach.
3. Updates the **daily streak** for graded cards and correct words: consecutive days extend it, a gap resets it to 1, a
   late event from an earlier day leaves it alone.
4. Increments the counters, records the best writing streak for a set, and sets the perfect-run flag when a full run
   reaches the set size with no help.
5. On `set_completed`, records each (set, frequency level) **once**.
6. Asks `achievements.py` what is now earned, stores any newly unlocked ones, and returns them so the page can show a toast.

Retry rounds, hints and given-up words deliberately report nothing here, so they cannot inflate counters or unlock
perfect-run achievements.

### Achievements (achievements.py)
Six ladders (cards studied, words written, sets completed, daily streak, in-a-row streak, plus a one-off "Perfect Set"),
each with tiers defined by thresholds in one list. The catalog is data, so adding a tier means editing a list. A user's
current values come from the counters on `users` and from `user_sets`; an achievement is earned when its value reaches its threshold.
Old thresholds were kept so achievements unlocked earlier keep the same ids.

## Study analytics (summary)
`POST /study-events` accepts batches of up to 50 events from logged-in users and anonymous visitors, stores them in
`set_events` and `attempt_events`, and the views in `analytics_views.py` answer questions such as "which sets are missed
most" and "which sets are opened but never finished". It has a per-IP rate limit, deleted accounts are anonymized rather
than erased, and `export_analytics.py` produces a copy with no user data in it for your PC.
Everything about it is documented in `ANALYTICS.md`.

## Admin analytics (`/admin/*`)
The admin page (`pages/admin/analytics.html`) reads study analytics from the live database. Access is a list of user ids
in `.env`:

```
ADMIN_USER_IDS=1
```

Comma-separated whole numbers (`1,7`). Unset or blank means nobody is an admin; entries that are not whole numbers are
ignored. It is read on every request, but restart the server after editing `.env`. `require_admin` (in `admin_routes.py`)
checks the bearer token like any other route (401 for a missing, invalid or expired token) and then the user id (403 when
the id is not listed). Every route below has the check itself; hiding the page link is not the protection.

Data comes from a **read-only** SQLite connection (`mode=ro`) that only reads `set_events`, `attempt_events` and
`quiz_results`. The `users` table is never read and no email, username or password field is returned.

| Route | Returns |
|---|---|
| `GET /admin/me` | `{admin: true, user_id}` (the page uses it to decide what to show) |
| `GET /admin/analytics/options` | `set_keys`, `min_frequencies`, `variants`, `has_spaced`, `has_quiz`, `date_min`, `date_max` (`include_quiz`) |
| `GET /admin/analytics/summary` | the dashboard tiles for `date_from`..`date_to` (both required) plus `previous` for the equal-length window before |
| `GET /admin/analytics/sets`, `/words` | `rows`, `hidden_count`, `truncated` (set / word difficulty) |
| `GET /admin/analytics/funnel` | `rows`, `rollup`, `detail`, `detail_truncated` |
| `GET /admin/analytics/activity` | `rows` of `{day, opens, starts, attempts}` (UTC days, zero-filled) |
| `GET /admin/analytics/quiz/trend`, `/quiz/types`, `/quiz/results`, `/quiz/words` | quiz views (they ignore direction and level, except `/quiz/words`, which keeps direction) |

Shared query parameters (all optional): `tab` (`total`, `flashcards`, `writing`), `include_quiz`, `visitor_id`, `user_id`,
`set_key`, `min_frequency`, `audience` (`account`, `anonymous`, `deleted`), `direction` (`hawaiian_to_english`,
`english_to_hawaiian`), `spaced` (`normal`, `spaced`), `date_from` / `date_to` (`YYYY-MM-DD`, UTC), `split_by_direction`
(default true), `min_set_words`, `min_word_attempts`. Bad values answer 422. The first-try and funnel rules are written
at the top of `admin_analytics.py`.

## Tests
`tests/` uses pytest and FastAPI's `TestClient`, which calls the app in-process without a network.
`conftest.py` does the important setup **before** `main` is imported: it creates a temporary SQLite file, points
`database.engine` at it, then imports the app, so tests never touch `hawaiian.db`. Each test starts with a dropped and
recreated schema built straight from `models.py` (`create_all`, fast) plus the analytics views, a pinned server date (so literal dates like `2026-01-02` work) and a reset
rate limiter. The `auth` fixture registers a user and returns ready-to-use bearer headers.

Run them from `backend/`:

```
.venv/bin/python -m pytest tests -q
```

`test_migrations.py` is the safety net for that shortcut: it runs `alembic upgrade head` on a temp file and asserts the
result matches the models (alembic's `compare_metadata` finds no difference, plus the two `lower()` indexes, which SQLite
cannot reflect). If you change `models.py` without a migration, it fails.

`pytest` and `httpx` (used by `TestClient`) are listed in `requirements.txt`, so `pip install -r requirements.txt`
sets up everything needed to run the tests.

## Running it

```
cd backend
.venv/bin/pip install -r requirements.txt                # first time, and after requirements change
.venv/bin/alembic upgrade head                           # first time, and after every pull that adds a migration
.venv/bin/uvicorn main:app --reload                      # http://127.0.0.1:8000, docs at /docs
```

The front end finds the API through `scripts/config.js` (`API_BASE_URL`). On the Raspberry Pi: drop `--reload`, run a
single worker, set `SQLITE_WAL=1` if you want write-ahead logging, update the CORS origin in `main.py`, and start Uvicorn
with `--proxy-headers` if a reverse proxy sits in front (so the rate limiter sees real client addresses).

## Database migrations (Alembic)

Every schema change is an Alembic revision in `migrations/versions/`; the database remembers which one it is at (table
`alembic_version`). `migrations/env.py` uses `models.Base.metadata` and the same database URL as `database.py`, with
`render_as_batch=True` because SQLite cannot `ALTER` most columns (Alembic rebuilds the table instead). Run everything
from `backend/` with the venv (`.venv/bin/alembic` on Linux/the Pi, `.\.venv\Scripts\python.exe -m alembic` on Windows).

- **First-time setup:** `alembic upgrade head` creates every table in a new `hawaiian.db`.
- **One-time reset (the move to Alembic):** revision `0001` is a fresh baseline, not an upgrade of the old schema. Delete
  (or move away) the old `hawaiian.db` **before** the first `alembic upgrade head`, on your PC and on the Pi. All old
  accounts and progress are lost; the analytics rows too, unless you export them first (`export_analytics.py`).
- **Making a schema change:**
  1. Edit `models.py`.
  2. `alembic revision --autogenerate -m "add xyz"` writes a new file in `migrations/versions/`.
  3. Read it and fix it by hand: autogenerate misses some things (expression indexes such as `lower(username)`, column
     renames, which it sees as drop + add, and data that must be copied or filled in). Give new NOT NULL columns a
     `server_default` so existing rows get a value.
  4. `alembic upgrade head` on your dev database, then run the tests (`test_migrations.py` checks the models and the
     migrations agree).
  5. Commit the model change and the revision file together.
- **Deploying to the Pi, in this order:** `git pull`; `cd backend`; `.venv/bin/pip install -r requirements.txt` (new
  packages, e.g. alembic the first time); `.venv/bin/alembic upgrade head` (copy `hawaiian.db` first if you want a safety
  net); restart uvicorn; then deploy the front end. The backend refuses to start until the database is at the newest
  revision, so a skipped step shows up immediately.
- **On the Pi the venv is at the repo root** (`~/hawaiian-language-website/.venv`), so from the repo root run
  `.venv/bin/pip install -r backend/requirements.txt` and `.venv/bin/alembic -c backend/alembic.ini upgrade head`
  (`alembic.ini` resolves its own paths, so `-c` works from any folder).
- **First deploy of the baseline on the Pi:** stop uvicorn, run `export_analytics.py` if you want the old study history,
  move the old `hawaiian.db` aside, then `pip install` and `alembic upgrade head` as above. Running the upgrade on the old
  database fails with "table already exists", which is the safe outcome.
- **Never `alembic stamp head`** to get past an error: it marks the database as migrated without changing it, the app
  then starts on the old schema and every request that touches a changed table fails.
- `alembic current` shows the database's revision, `alembic history` lists them, `alembic upgrade head --sql` prints the
  SQL without running it.
- The analytics views are **not** migrations: `create_views()` drops and recreates them on every app start, so changing
  one is just an edit to `analytics_views.py` and a restart.

## Known limitations and things to watch

- **Token storage:** the JWT is kept in `localStorage`, so any cross-site scripting bug on the site could read it. There
  are no refresh tokens; it simply expires after 7 days.
- **Weak password rule:** the only requirement is one character. There is no login rate limiting or lockout.
- **Single worker:** the activity lock and the study-events rate limiter are in-memory per process.
- **Hard-coded CORS origin:** only `http://127.0.0.1:5501` is allowed.
- **Deprecation warnings:** the code uses `datetime.utcnow()`, which Python 3.12+ flags as deprecated; it works today.

## Quiz results (`POST /quiz-results`)

- Table `quiz_results` (one row per submitted quiz, no foreign key, anonymized on account deletion), part of the
  baseline migration. `mode` and `variant` are plain VARCHAR; `'quiz'` and the `{writing,mc,connect}_{to_haw,to_eng}`
  variants are only a `schemas.py` Literal change.
- Validation: `question_count` is 5 or 10, per-type totals sum to it, correct counts do not exceed totals, `score` equals the
  per-type sum, and `unanswered < question_count` (a quiz with no answers is a 422).
- Idempotent: a repeated `quiz_id` (sequential or a race lost at the UNIQUE index) returns `{duplicate: true}` and writes
  nothing else. The check, insert, flush, streak and commit all run inside `activity_lock`.
- `local_date`: an impossible or malformed date is a 422. A valid date more than 2 days from the server UTC date is stored
  with the server date, skips the streak and achievements, and returns `streak_skipped: true`. Such rows still count toward
  later quiz and perfect-quiz achievements (the quiz really happened); only the streak credit is withheld.
- Achievement ladders `quizzes` (1/5/10/25/50/100) and `quizperfect` (1/5/10/20) bring the catalog to 60. `/progress` `stats`
  gains `quizzes_completed` and `perfect_quizzes`.
- `quiz_results` columns: `id`, `occurred_at` (server UTC), `user_id` (NULL when anonymous or deleted), `visitor_id`,
  `source` (`account` / `anonymous` / `deleted`), `quiz_id` (UUID, UNIQUE), `set_key`, `local_date` (the stored date; the server
  date when the client date was out of range), `question_count` (5 or 10), `score` (float; connect questions give partial
  credit), `writing_total`, `writing_correct`, `mc_total`, `mc_correct`, `connect_total`, `connect_score` (float, the sum of the
  per-question fractions), `unanswered`.
- Response: `{stored, duplicate, streak_skipped, new_achievements}`. Anonymous callers always get `new_achievements: []`.
- Variant vocabulary on `set_events` / `attempt_events` for `mode='quiz'`: `writing_to_haw`, `writing_to_eng`, `mc_to_haw`,
  `mc_to_eng`, `connect_to_haw`, `connect_to_eng`. Quiz `set_events` have a NULL variant.
- Quiz logging semantics (client side, `scripts/quiz-engine.js` `attemptEventsFor`): attempts are written only at submit.
  Writing and multiple choice log one `attempt_event` per answered question. An answered connect question (at least one pair)
  logs one event per pair, keyed by the Hawaiian word (`correct` iff that word was paired with its own English). Unanswered
  questions are not logged at all; they only raise `quiz_results.unanswered`. Within one quiz the first occurrence of a
  Hawaiian word has `is_retry=false` and later occurrences `is_retry=true`. Begin Quiz and Retake each log a fresh `set_opened`
  (which also re-arms `set_started` and `set_completed`), so a retake produces its own opened/started/completed triple.
