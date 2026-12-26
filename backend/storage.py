"""Small transactional SQL adapter. Local SQLite; production PostgreSQL."""
import os, sqlite3, time
from contextlib import contextmanager

SCHEMA = [
"""CREATE TABLE IF NOT EXISTS ns_monitors (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
 interval_s INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
 public INTEGER NOT NULL DEFAULT 0, next_due DOUBLE PRECISION NOT NULL,
 lease_until DOUBLE PRECISION NOT NULL DEFAULT 0, lease_token TEXT NOT NULL DEFAULT '')""",
"""CREATE TABLE IF NOT EXISTS ns_checks (
 id TEXT PRIMARY KEY, monitor_id TEXT NOT NULL REFERENCES ns_monitors(id) ON DELETE CASCADE,
 checked_at DOUBLE PRECISION NOT NULL, ok INTEGER NOT NULL, status INTEGER,
 latency DOUBLE PRECISION, reason TEXT NOT NULL, details TEXT NOT NULL,
 wake INTEGER NOT NULL DEFAULT 0)""",
"""CREATE TABLE IF NOT EXISTS ns_incidents (
 id TEXT PRIMARY KEY, monitor_id TEXT NOT NULL REFERENCES ns_monitors(id) ON DELETE CASCADE,
 kind TEXT NOT NULL, opened DOUBLE PRECISION NOT NULL, closed DOUBLE PRECISION,
 evidence TEXT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS ns_uploads (
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, filename TEXT NOT NULL,
 created DOUBLE PRECISION NOT NULL, summary TEXT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS ns_alerts (
 id TEXT PRIMARY KEY, message TEXT NOT NULL, created DOUBLE PRECISION NOT NULL,
 sent DOUBLE PRECISION, attempts INTEGER NOT NULL DEFAULT 0, next_try DOUBLE PRECISION NOT NULL DEFAULT 0)""",
"CREATE INDEX IF NOT EXISTS ns_check_history ON ns_checks(monitor_id, checked_at DESC)",
"CREATE INDEX IF NOT EXISTS ns_monitor_due ON ns_monitors(enabled, next_due)",
"CREATE INDEX IF NOT EXISTS ns_incident_open ON ns_incidents(monitor_id, closed)",
"CREATE UNIQUE INDEX IF NOT EXISTS ns_one_open_incident ON ns_incidents(monitor_id) WHERE closed IS NULL",
]

class DB:
    def __init__(self):
        self.url = os.environ.get('DATABASE_URL', '')
        self.pg = self.url.startswith(('postgres://', 'postgresql://'))
    @contextmanager
    def transaction(self):
        if self.pg:
            import psycopg2
            from psycopg2.extras import RealDictCursor
            conn = psycopg2.connect(self.url, connect_timeout=5)
            cur = conn.cursor(cursor_factory=RealDictCursor)
        else:
            conn = sqlite3.connect(os.environ.get('SQLITE_PATH', 'netscope.db'), timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            conn.execute('BEGIN IMMEDIATE')
            cur = conn.cursor()
        try:
            yield SQL(cur, self.pg)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
    def init(self):
        with self.transaction() as t:
            if self.pg:
                t.execute('SELECT pg_advisory_xact_lock(91786712)')
            for statement in SCHEMA:
                t.execute(statement)

class SQL:
    def __init__(self, cursor, pg): self.cursor, self.pg = cursor, pg
    def execute(self, query, params=()):
        self.cursor.execute(query.replace('?', '%s') if self.pg else query, params)
        return self.cursor
    def all(self, query, params=()):
        return [dict(r) for r in self.execute(query, params).fetchall()]
    def one(self, query, params=()):
        r = self.execute(query, params).fetchone()
        return dict(r) if r is not None else None

db = DB()
