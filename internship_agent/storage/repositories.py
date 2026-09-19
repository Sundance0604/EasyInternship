from datetime import timezone
from pathlib import Path

from internship_agent.domain.models import RawSourceItem, ResolvedSource, SourceCheckpoint, now
from .database import SCHEMA, connection


def utc_text(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('Time must include a timezone')
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


class Repository:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / 'internship_agent.db'
        with self.connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.executescript(SCHEMA)

    def connect(self):
        return connection(self.path)

    @staticmethod
    def _save_source(conn, source):
        timestamp = utc_text(now())
        conn.execute('INSERT INTO sources(id,source_type,source_name,external_id,created_at,updated_at) '
                     'VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                     'source_name=excluded.source_name,updated_at=excluded.updated_at',
                     (source.id, source.source_type, source.source_name, source.external_id, timestamp, timestamp))

    def cache_sources(self, alias, sources):
        with self.connect() as conn:
            conn.execute('DELETE FROM source_aliases WHERE alias=?', (alias,))
            for source in sources:
                self._save_source(conn, source)
                conn.execute('INSERT OR IGNORE INTO source_aliases VALUES (?,?)', (alias, source.id))

    def cached_sources(self, alias):
        with self.connect() as conn:
            rows = conn.execute('SELECT s.source_type,s.source_name,s.external_id FROM sources s '
                                'JOIN source_aliases a ON a.source_id=s.id WHERE a.alias=? AND s.enabled=1',
                                (alias,)).fetchall()
        return [ResolvedSource(source_type=r[0], source_name=r[1], external_id=r[2]) for r in rows]

    def checkpoint(self, source_id):
        with self.connect() as conn:
            row = conn.execute('SELECT payload FROM source_checkpoints WHERE source_id=?', (source_id,)).fetchone()
        return SourceCheckpoint.model_validate_json(row[0]) if row else None

    def commit_batch(self, batch, *, advance=True, expected=None):
        count = 0
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if advance:
                row = conn.execute('SELECT payload FROM source_checkpoints WHERE source_id=?',
                                   (batch.source.id,)).fetchone()
                current = SourceCheckpoint.model_validate_json(row[0]) if row else None
                if current != expected:
                    raise RuntimeError('Checkpoint changed during collection; retry this source')
            self._save_source(conn, batch.source)
            for item in batch.items:
                if item.source_id != batch.source.id:
                    raise ValueError('Batch contains data from a different source')
                count += conn.execute('INSERT OR IGNORE INTO raw_items VALUES (?,?,?,?)',
                    (item.id, item.source_id, utc_text(item.published_at), item.model_dump_json())).rowcount
            if advance:
                if batch.checkpoint.source_id != batch.source.id:
                    raise ValueError('Checkpoint source mismatch')
                conn.execute('INSERT INTO source_checkpoints VALUES (?,?,?) '
                             'ON CONFLICT(source_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at',
                             (batch.source.id, batch.checkpoint.model_dump_json(), utc_text(now())))
        return count

    def raw_items(self, source_id=None, start=None, end=None):
        where, params = [], []
        for column, op, value in [('source_id', '=', source_id), ('published_at', '>=', start),
                                  ('published_at', '<=', end)]:
            if value is not None:
                where.append(f'{column} {op} ?')
                params.append(value if column == 'source_id' else utc_text(value))
        sql = 'SELECT payload FROM raw_items'
        if where:
            sql += ' WHERE ' + ' AND '.join(where)
        sql += ' ORDER BY published_at,id'
        with self.connect() as conn:
            return [RawSourceItem.model_validate_json(r[0]) for r in conn.execute(sql, params)]

    def begin_run(self):
        with self.connect() as conn:
            return conn.execute('INSERT INTO app_runs(started_at,status) VALUES (?,?)',
                                (utc_text(now()), 'COLLECTING')).lastrowid

    def finish_run(self, run_id, report):
        with self.connect() as conn:
            conn.execute('UPDATE app_runs SET finished_at=?,status=?,payload=? WHERE id=?',
                         (utc_text(now()), 'PARTIAL_FAILURE' if report.errors else 'DONE',
                          report.model_dump_json(), run_id))
