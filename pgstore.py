"""Persistent key/value store backed by the shared Sources Postgres.

Each 'name' holds one JSON document (the same dict/list the bot used to keep
in a local file). This replaces the ephemeral local JSON files, which were
wiped on every Railway redeploy — causing per-account data (caption
templates, content models, schedule settings, scheduled posts) to reset.

A read that fails RAISES rather than returning the default, so a transient
DB hiccup can never look like "the data was reset" and never let an empty
default overwrite real data on the next save.
"""

import json
import os
import time

DATABASE_URL = os.getenv("DATABASE_URL", "")

_initialized = False


def _connect():
    import psycopg2
    conn = psycopg2.connect(DATABASE_URL)
    conn.autocommit = True
    return conn


def _ensure_table():
    global _initialized
    if _initialized:
        return
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS bot_state ("
                "  name text PRIMARY KEY,"
                "  value jsonb NOT NULL DEFAULT '{}'::jsonb,"
                "  updated_at timestamptz NOT NULL DEFAULT now()"
                ")"
            )
        _initialized = True
    finally:
        conn.close()


def _run(fn):
    """Run fn(conn); retry once if the connection was stale."""
    import psycopg2
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not set; cannot reach the Sources database.")
    _ensure_table()
    last_error = None
    for attempt in range(2):
        conn = None
        try:
            conn = _connect()
            return fn(conn)
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as error:
            last_error = error
            time.sleep(0.3)
        finally:
            if conn is not None:
                conn.close()
    raise last_error


def load_state(name, default):
    """Return the stored JSON document for `name`, or `default` only when no
    row exists yet. Raises on a real DB error (never returns default then)."""
    def _op(conn):
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM bot_state WHERE name = %s", (name,))
            row = cur.fetchone()
        if row is not None and row[0] is not None:
            return row[0]
        return default
    return _run(_op)


def save_state(name, value):
    """Persist `value` (any JSON-serializable object) under `name`."""
    payload = json.dumps(value, ensure_ascii=False)

    def _op(conn):
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO bot_state (name, value, updated_at) "
                "VALUES (%s, %s::jsonb, now()) "
                "ON CONFLICT (name) DO UPDATE "
                "SET value = EXCLUDED.value, updated_at = now()",
                (name, payload),
            )
        return True
    return _run(_op)
