import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = '''
CREATE TABLE IF NOT EXISTS challenges (hash TEXT PRIMARY KEY, email TEXT NOT NULL, channel TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (hash TEXT PRIMARY KEY, principal TEXT NOT NULL, role TEXT NOT NULL, channel TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS orders (
 id TEXT PRIMARY KEY, email TEXT NOT NULL, channel TEXT NOT NULL,
 status TEXT NOT NULL, quote TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
 created INTEGER NOT NULL, updated INTEGER NOT NULL, expires INTEGER NOT NULL,
 reconfirmed INTEGER, paid_cents INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_email ON orders(email)
 WHERE status IN ('verified', 'reconfirmed', 'confirmed', 'flagged');
CREATE TABLE IF NOT EXISTS idempotency (principal TEXT NOT NULL, key TEXT NOT NULL, fingerprint TEXT NOT NULL, order_id TEXT NOT NULL, PRIMARY KEY(principal,key));
CREATE TABLE IF NOT EXISTS rates (key TEXT PRIMARY KEY, count INTEGER NOT NULL, until_time INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, order_id TEXT NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL, timestamp INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS drop_settings (id TEXT PRIMARY KEY, status TEXT NOT NULL, announcement TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, updated INTEGER NOT NULL);
'''


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = self.connect()
        try:
            db.executescript(SCHEMA)
            if 'announcement_zh' not in {row[1] for row in db.execute('PRAGMA table_info(drop_settings)')}:
                db.execute('ALTER TABLE drop_settings ADD COLUMN announcement_zh TEXT')
        finally:
            db.close()
        os.chmod(self.path, 0o600)

    def healthy(self):
        with self.transaction() as db:db.execute('SELECT 1').fetchone()
        return True

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA busy_timeout=10000')
        return db

    @contextmanager
    def transaction(self):
        db = self.connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


def order_dict(row, catalog_version):
    order = dict(row)
    order.pop('expires', None)  # Historical deadlines no longer apply.
    order['quote'] = json.loads(order['quote'])
    order['stale'] = order['quote']['version'] != catalog_version
    return order
