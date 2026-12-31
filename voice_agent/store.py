"""One SQLite file per business: passages, orders, tickets and callbacks. The only module that touches a database (decision 50).

A call opens only its own business's file, so no query can reach another business's rows. Every method is synchronous and short;
calls go through Desk, which runs them off the audio loop with a time limit.
"""

import os
import re
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

BUSY_S = 0.3  # wait for another writer, then report the database as unavailable
MIGRATIONS = ["""
CREATE TABLE passages (id INTEGER PRIMARY KEY, version INTEGER NOT NULL, source TEXT NOT NULL, section TEXT NOT NULL, hash TEXT NOT NULL,
                       held INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL);
CREATE VIRTUAL TABLE passage_words USING fts5(words, tokenize = 'unicode61');
CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE orders (number TEXT PRIMARY KEY, phone TEXT NOT NULL, status TEXT NOT NULL
                     CHECK (status IN ('placed','packed','shipped','out_for_delivery','delayed','delivered','cancelled')), due TEXT);
CREATE TABLE tickets (id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, number TEXT NOT NULL UNIQUE, topic TEXT NOT NULL, words TEXT NOT NULL,
                      order_number TEXT, verified INTEGER NOT NULL,
                      state TEXT NOT NULL DEFAULT 'open', at REAL NOT NULL);
CREATE TABLE callbacks (id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, phone TEXT NOT NULL, window_start REAL NOT NULL, window_end REAL NOT NULL,
                        words TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open', at REAL NOT NULL);
CREATE TABLE attempts (id INTEGER PRIMARY KEY, order_number TEXT NOT NULL, call_id TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX attempts_at ON attempts (at);
CREATE TABLE tool_calls (id INTEGER PRIMARY KEY, call_id TEXT NOT NULL, tool TEXT NOT NULL, input TEXT NOT NULL, result TEXT NOT NULL, ms REAL NOT NULL,
                         at REAL NOT NULL);
""", "ALTER TABLE tickets ADD COLUMN phone TEXT;"]
KEEP_DAYS = {"tickets": 180, "callbacks": 90, "attempts": 2, "tool_calls": 30}


class Unavailable(Exception):
    """The database cannot be used now. It says nothing about whether a record exists."""


@dataclass(frozen=True)
class Passage:
    source: str
    section: str
    text: str


class Store:
    def __init__(self, business: str, folder: Path):
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", business):
            raise ValueError("bad business id")
        self.path = Path(folder) / f"{business}.db"

    def setup(self):
        """Create or upgrade the file. Run at startup and by the ingest tool, never during a call."""
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        os.chmod(self.path, 0o600)
        with self._open() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA auto_vacuum = NONE")
            at = db.execute("PRAGMA user_version").fetchone()[0]
            for n, sql in enumerate(MIGRATIONS[at:], at + 1):
                db.executescript(f"BEGIN; {sql} PRAGMA user_version = {n}; COMMIT;")

    @contextmanager
    def _open(self):
        try:
            db = sqlite3.connect(f"file:{self.path}?mode=rw", uri=True, timeout=BUSY_S, isolation_level=None)
        except sqlite3.Error as e:
            raise Unavailable(type(e).__name__) from None
        try:
            db.execute("PRAGMA secure_delete = ON")  # a deleted row leaves nothing readable behind
            yield db
        except sqlite3.IntegrityError:
            raise
        except sqlite3.Error as e:  # locked, full, damaged or missing
            raise Unavailable(type(e).__name__) from None
        finally:
            db.close()

    @contextmanager
    def _write(self):
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    # --- knowledge
    def replace_passages(self, passages, words, held=()):
        """Switch to a new set in one step. If anything fails, the old set stays in use."""
        with self._write() as db:
            version = 1 + int((db.execute("SELECT value FROM settings WHERE name = 'version'").fetchone() or [0])[0])
            db.execute("DELETE FROM passages")
            db.execute("DELETE FROM passage_words")
            for (p, digest), w in zip(passages, words, strict=True):
                bad = p.text in held
                row = db.execute("INSERT INTO passages (version, source, section, hash, held, text) VALUES (?, ?, ?, ?, ?, ?)",
                                 (version, p.source, p.section, digest, bad, p.text)).lastrowid
                if not bad:
                    db.execute("INSERT INTO passage_words (rowid, words) VALUES (?, ?)", (row, w))
            db.execute("INSERT OR REPLACE INTO settings VALUES ('version', ?)", (str(version),))
            return version

    def candidates(self, words: list[str], limit=8) -> list[Passage]:
        words = [w for w in words if re.fullmatch(r"[a-z0-9']+", w)]
        if not words:
            return []
        query = " OR ".join('"' + w.replace("'", " ") + '"' for w in dict.fromkeys(words))
        with self._open() as db:
            rows = db.execute("SELECT p.source, p.section, p.text FROM passage_words w JOIN passages p ON p.id = w.rowid "
                              "WHERE passage_words MATCH ? AND p.held = 0 ORDER BY bm25(passage_words) LIMIT ?", (query, limit)).fetchall()
        return [Passage(*r) for r in rows]

    def all_text(self) -> list[str]:
        with self._open() as db:
            return [r[0] for r in db.execute("SELECT text FROM passages WHERE held = 0")]

    # --- orders and identity
    def put_order(self, number, phone, status, due=None):
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO orders VALUES (?, ?, ?, ?)", (number, phone, status, due))

    def order(self, number: str):
        """(phone, status, due) or None. Callers of this must check identity before saying anything about it."""
        with self._open() as db:
            return db.execute("SELECT phone, status, due FROM orders WHERE number = ?", (number,)).fetchone()

    def add_attempt(self, number, call_id) -> int:
        with self._write() as db:
            return db.execute("INSERT INTO attempts (order_number, call_id, at) VALUES (?, ?, ?)", (number, call_id, time.time())).lastrowid

    def remove_attempt(self, row):
        with self._write() as db:
            db.execute("DELETE FROM attempts WHERE id = ?", (row,))

    def attempts(self, number: str, call_id: str, since: float) -> tuple[int, int, int]:
        """Failed attempts in this call, on this order number, and in this business, since a time."""
        with self._open() as db:
            return db.execute("SELECT COALESCE(SUM(call_id = ?), 0), COALESCE(SUM(order_number = ?), 0), COUNT(*) FROM attempts WHERE at > ?",
                              (call_id, number, since)).fetchone()

    # --- writes: each has a key, and the same key always gives the first result
    def add_ticket(self, key, topic, words, order_number, verified, phone=None) -> str:
        with self._write() as db:
            if row := db.execute("SELECT number FROM tickets WHERE key = ?", (key,)).fetchone():
                return row[0]
            # counted from a kept figure, not the table, so a number is never handed out again after old tickets expire
            kept = db.execute("SELECT value FROM settings WHERE name = 'last_ticket'").fetchone()
            last = max(int(kept[0]) if kept else 1000, db.execute("SELECT COALESCE(MAX(CAST(number AS INTEGER)), 1000) FROM tickets").fetchone()[0])
            number = str(last + 1)
            db.execute("INSERT OR REPLACE INTO settings VALUES ('last_ticket', ?)", (number,))
            db.execute("INSERT INTO tickets (key, number, topic, words, order_number, verified, at, phone) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (key, number, topic, words, order_number, bool(verified), time.time(), phone))
            return number

    def add_to_ticket(self, number, words, phone=None) -> bool:
        with self._write() as db:
            more = f" / later: {words[:200]}" if words else ""
            return db.execute("UPDATE tickets SET words = substr(words || ?, 1, 1500), phone = COALESCE(?, phone) WHERE number = ? AND state = 'open'",
                              (more, phone, number)).rowcount == 1

    def ticket(self, key) -> str | None:
        with self._open() as db:
            row = db.execute("SELECT number FROM tickets WHERE key = ?", (key,)).fetchone()
        return row and row[0]

    def add_callback(self, key, phone, start, end, words) -> bool:
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO callbacks (key, phone, window_start, window_end, words, at) VALUES (?, ?, ?, ?, ?, ?)",
                       (key, phone, start, end, words, time.time()))
            return True

    def callback(self, key) -> bool:
        with self._open() as db:
            return db.execute("SELECT 1 FROM callbacks WHERE key = ?", (key,)).fetchone() is not None

    def open_requests(self) -> dict[str, list[dict]]:
        with self._open() as db:
            db.row_factory = sqlite3.Row
            return {t: [dict(r) for r in db.execute(f"SELECT * FROM {t} WHERE state = 'open' ORDER BY at")] for t in ("tickets", "callbacks")}

    def close_request(self, item: str) -> bool:
        """A ticket number, or c and a callback's ID."""
        table, column, value = ("callbacks", "id", item[1:]) if item.startswith("c") else ("tickets", "number", item)
        with self._write() as db:
            return db.execute(f"UPDATE {table} SET state = 'done' WHERE {column} = ? AND state = 'open'", (value,)).rowcount == 1

    # --- records and retention
    def add_tool_call(self, call_id, tool, given, result, ms):
        with self._write() as db:
            db.execute("INSERT INTO tool_calls (call_id, tool, input, result, ms, at) VALUES (?, ?, ?, ?, ?, ?)",
                       (call_id, tool, given, result, ms, time.time()))

    def delete_expired(self, days=None, at=None) -> dict[str, int]:
        """Safe to run twice. Checkpoints the log too, so no copy of a deleted row stays in the side file."""
        gone, at = {}, at or time.time()
        with self._write() as db:
            for table, keep in {**KEEP_DAYS, **(days or {})}.items():
                if table not in KEEP_DAYS:
                    raise ValueError(table)
                gone[table] = db.execute(f"DELETE FROM {table} WHERE at < ?", (at - keep * 86400,)).rowcount
        with self._open() as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return gone
