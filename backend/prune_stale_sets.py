"""Remove saved rows that point at sets (or words) that no longer exist in the word bank.

Run from backend/ after pushing new word data:
    python prune_stale_sets.py                 # dry run: only prints what would go
    python prune_stale_sets.py --apply         # copies hawaiian.db to hawaiian.db.bak-<time>, then deletes
Options:
    --words        also prune review_states whose "hawaiian|english" word no longer exists
    --analytics    also prune set_events / attempt_events for dead sets (history; off by default)
    --db PATH      database file (default backend/hawaiian.db)

Valid set keys: path ids from index.json, `freq-N`, `type:<pos>`, `cat:<pos>/<in_category_english>`,
`type:custom`, and `custom:<id>` for sets still in custom_sets. With --words, custom set cards for dead words go too.
Accounts, achievements, stats, unit progress and quiz results are never touched.
"""
import argparse
import json
import shutil
import sqlite3
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORDS = ROOT / "pages" / "word-bank" / "words"
PREFIX = "/pages/word-bank/words/data/"

SET_TABLES = ["user_sets", "set_completions"]
ANALYTICS_TABLES = ["set_events", "attempt_events"]


def load_valid():
    paths = json.loads((WORDS / "index.json").read_text(encoding="utf-8"))
    ids, words = set(), set()
    pos_seen, cats = set(), set()
    for p in paths:
        ids.add(p.replace(PREFIX, "", 1).removesuffix(".json"))
        data = json.loads((ROOT / p.lstrip("/")).read_text(encoding="utf-8"))
        pos = data.get("part_of_speech", "")
        pos_seen.add(pos)
        if data.get("in_category_english"):
            cats.add(f"{pos}/{data['in_category_english']}")
        for w in data.get("words", []):
            words.add(unicodedata.normalize("NFC", f"{w['hawaiian']}|{w['english']}"))
    return ids, pos_seen, cats, words


def key_ok(key, ids, pos_seen, cats, custom_ids):
    if key in ids or key.startswith("freq-") or key == "type:custom":
        return True
    if key.startswith("custom:"):
        return key[7:] in custom_ids
    if key.startswith("type:"):
        return key[5:] in pos_seen
    if key.startswith("cat:"):
        return key[4:] in cats
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--words", action="store_true")
    ap.add_argument("--analytics", action="store_true")
    ap.add_argument("--db", default=str(Path(__file__).resolve().parent / "hawaiian.db"))  # same file as the app, from any folder
    a = ap.parse_args()

    ids, pos_seen, cats, words = load_valid()
    print(f"word bank: {len(ids)} sets, {len(words)} words")

    if a.apply:
        bak = f"{a.db}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(a.db, bak)
        print("backup:", bak)

    con = sqlite3.connect(a.db)
    try:
        custom_ids = {str(i) for (i,) in con.execute("SELECT id FROM custom_sets")}
    except sqlite3.OperationalError:  # database from before custom sets
        custom_ids = set()
    tables = SET_TABLES + (ANALYTICS_TABLES if a.analytics else [])
    for t in tables:
        stale = [k for (k,) in con.execute(f"SELECT DISTINCT set_key FROM {t}") if not key_ok(k, ids, pos_seen, cats, custom_ids)]
        n = 0
        for k in stale:
            n += con.execute(f"SELECT COUNT(*) FROM {t} WHERE set_key=?", (k,)).fetchone()[0]
            if a.apply:
                con.execute(f"DELETE FROM {t} WHERE set_key=?", (k,))
        print(f"{t}: {n} stale rows across {len(stale)} keys" + (f"  e.g. {stale[:3]}" if stale else ""))

    if a.words:
        rows = con.execute("SELECT id, word_key FROM review_states").fetchall()
        dead = [i for i, k in rows if unicodedata.normalize("NFC", k) not in words]
        print(f"review_states: {len(dead)} of {len(rows)} point at words that no longer exist")
        if a.apply:
            con.executemany("DELETE FROM review_states WHERE id=?", [(i,) for i in dead])
        try:
            cards = con.execute("SELECT id, word_key FROM custom_set_cards").fetchall()
        except sqlite3.OperationalError:  # database from before custom sets
            cards = []
        dead = [i for i, k in cards if unicodedata.normalize("NFC", k) not in words]
        print(f"custom_set_cards: {len(dead)} of {len(cards)} point at words that no longer exist")
        if a.apply and dead:   # an empty executemany still fails on a database without the table
            con.executemany("DELETE FROM custom_set_cards WHERE id=?", [(i,) for i in dead])

    if a.apply:
        con.commit()
        print("applied.")
    else:
        print("dry run only; re-run with --apply to delete.")
    con.close()


if __name__ == "__main__":
    main()
