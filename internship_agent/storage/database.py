import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = '''
CREATE TABLE IF NOT EXISTS sources (
 id TEXT PRIMARY KEY, source_type TEXT NOT NULL, source_name TEXT NOT NULL,
 external_id TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 UNIQUE(source_type, external_id));
CREATE TABLE IF NOT EXISTS source_aliases (
 alias TEXT NOT NULL, source_id TEXT NOT NULL REFERENCES sources(id),
 PRIMARY KEY(alias, source_id));
CREATE TABLE IF NOT EXISTS source_checkpoints (
 source_id TEXT PRIMARY KEY REFERENCES sources(id), payload TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS raw_items (
 id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
 published_at TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS raw_items_time ON raw_items(published_at);
CREATE INDEX IF NOT EXISTS raw_items_source_time ON raw_items(source_id, published_at);
CREATE TABLE IF NOT EXISTS app_runs (
 id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, payload TEXT);

'''


@contextmanager
def connection(path: Path):
    conn = sqlite3.connect(path, timeout=30)
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        with conn:
            yield conn
    finally:
        conn.close()
