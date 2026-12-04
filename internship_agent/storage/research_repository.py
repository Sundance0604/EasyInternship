import json
from .article_repository import ArticleRepository
from internship_agent.domain.research import ResearchRun


class ResearchRepository(ArticleRepository):
    def __init__(self, data_dir):
        super().__init__(data_dir)
        with self.connect() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS research_runs(id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS research_cache(id TEXT PRIMARY KEY, payload TEXT NOT NULL)')

    def save_run(self, run):
        with self.connect() as conn:
            conn.execute('INSERT INTO research_runs VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',
                         (run.id, run.model_dump_json()))

    def runs(self):
        with self.connect() as conn:
            return [ResearchRun.model_validate_json(r[0]) for r in conn.execute('SELECT payload FROM research_runs ORDER BY rowid DESC LIMIT 100')]

    def run(self, key):
        with self.connect() as conn:
            row = conn.execute('SELECT payload FROM research_runs WHERE id=?', (key,)).fetchone()
        if not row:
            raise ValueError('找不到采集记录')
        return ResearchRun.model_validate_json(row[0])

    def cached_digest(self, key):
        with self.connect() as conn:
            row = conn.execute('SELECT payload FROM research_cache WHERE id=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def cache_digest(self, key, payload):
        with self.connect() as conn:
            conn.execute('INSERT INTO research_cache VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',
                         (key, json.dumps(payload, ensure_ascii=False)))

    def discard_digest(self, key):
        with self.connect() as conn:
            conn.execute('DELETE FROM research_cache WHERE id=?', (key,))

    def sources(self):
        from internship_agent.domain.models import ResolvedSource
        with self.connect() as conn:
            return [ResolvedSource(source_type=r[0], source_name=r[1], external_id=r[2]) for r in conn.execute(
                'SELECT source_type,source_name,external_id FROM sources WHERE enabled=1')]
