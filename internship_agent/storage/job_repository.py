"""All job, audit and draft SQL stays behind this repository."""
import json
from uuid import uuid4
from .repositories import Repository, utc_text
from internship_agent.domain.models import now
from internship_agent.domain.jobs import JobCandidate, JobPosting, ScreeningResult, MailDraftResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS job_candidates(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candidate_raw(candidate_id TEXT NOT NULL REFERENCES job_candidates(id),
 raw_id TEXT NOT NULL REFERENCES raw_items(id), PRIMARY KEY(candidate_id,raw_id));
CREATE TABLE IF NOT EXISTS job_postings(id TEXT PRIMARY KEY, payload TEXT NOT NULL, user_status TEXT NOT NULL DEFAULT 'active');
CREATE TABLE IF NOT EXISTS job_origins(job_id TEXT NOT NULL REFERENCES job_postings(id),
 candidate_id TEXT NOT NULL REFERENCES job_candidates(id), PRIMARY KEY(job_id,candidate_id));
CREATE TABLE IF NOT EXISTS extraction_cache(cache_key TEXT PRIMARY KEY, state TEXT NOT NULL, payload TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS screening_runs(id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
 state TEXT NOT NULL, criteria TEXT NOT NULL, report TEXT);
CREATE TABLE IF NOT EXISTS screening_results(id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES job_postings(id),
 state TEXT NOT NULL, payload TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS run_jobs(run_id TEXT NOT NULL REFERENCES screening_runs(id),
 job_id TEXT NOT NULL REFERENCES job_postings(id), result_id TEXT NOT NULL, PRIMARY KEY(run_id,job_id));
CREATE TABLE IF NOT EXISTS mail_drafts(id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES job_postings(id), payload TEXT NOT NULL);
PRAGMA user_version=2;
"""


class JobRepository(Repository):
    def __init__(self, data_dir):
        super().__init__(data_dir)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            if 'job_payload' not in {r[1] for r in conn.execute('PRAGMA table_info(run_jobs)')}:
                conn.execute('ALTER TABLE run_jobs ADD COLUMN job_payload TEXT')

    def save_candidate(self, candidate):
        with self.connect() as conn:
            conn.execute('INSERT OR IGNORE INTO job_candidates VALUES(?,?)', (candidate.id,candidate.model_dump_json()))
            for raw_id in candidate.source_item_ids:
                conn.execute('INSERT OR IGNORE INTO candidate_raw VALUES(?,?)', (candidate.id,raw_id))

    def extraction(self, key):
        with self.connect() as conn:
            row = conn.execute("SELECT payload FROM extraction_cache WHERE cache_key=? AND state='succeeded'", (key,)).fetchone()
        return [JobPosting.model_validate(j) for j in json.loads(row[0])] if row else None

    def extraction_state(self, key, state, jobs=None, error=None):
        payload = json.dumps([j.model_dump(mode='json') for j in jobs], ensure_ascii=False) if jobs is not None else None
        with self.connect() as conn:
            conn.execute('INSERT INTO extraction_cache VALUES(?,?,?,?) ON CONFLICT(cache_key) '
                'DO UPDATE SET state=excluded.state,payload=excluded.payload,error=excluded.error', (key,state,payload,error))

    def save_jobs(self, candidate, jobs):
        with self.connect() as conn:
            for job in jobs:
                conn.execute('INSERT OR IGNORE INTO job_postings(id,payload) VALUES(?,?)', (job.id,job.model_dump_json()))
                conn.execute('INSERT OR IGNORE INTO job_origins VALUES(?,?)', (job.id,candidate.id))

    def start_screening(self, criteria):
        run_id=uuid4().hex
        with self.connect() as conn:
            conn.execute('INSERT INTO screening_runs VALUES(?,?,NULL,?,?,NULL)',
                (run_id,utc_text(now()),'running',criteria.model_dump_json()))
        return run_id

    def finish_screening(self, report):
        state = 'cancelled' if report.cancelled else ('partial_failure' if report.failed else 'succeeded')
        with self.connect() as conn:
            conn.execute('UPDATE screening_runs SET finished_at=?,state=?,report=? WHERE id=?',
                (utc_text(now()),state,report.model_dump_json(),report.run_id))

    def link_run_job(self, run_id, job, result_id):
        with self.connect() as conn:
            conn.execute('INSERT OR REPLACE INTO run_jobs(run_id,job_id,result_id,job_payload) VALUES(?,?,?,?)',
                         (run_id,job.id,result_id,job.model_dump_json()))

    def evaluation(self, key):
        with self.connect() as conn:
            row=conn.execute("SELECT payload FROM screening_results WHERE id=? AND state='succeeded'", (key,)).fetchone()
        return ScreeningResult.model_validate_json(row[0]) if row else None

    def evaluation_state(self, key, job_id, state, result=None, error=None):
        with self.connect() as conn:
            conn.execute('INSERT INTO screening_results VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                'state=excluded.state,payload=excluded.payload,error=excluded.error',
                (key,job_id,state,result.model_dump_json() if result else None,error))

    def latest_run(self):
        with self.connect() as conn:
            row=conn.execute('SELECT id FROM screening_runs ORDER BY started_at DESC LIMIT 1').fetchone()
        return row[0] if row else None

    def results(self, run_id=None):
        run_id=run_id or self.latest_run()
        if not run_id:
            return []
        with self.connect() as conn:
            rows=conn.execute('SELECT COALESCE(x.job_payload,j.payload),j.user_status,r.state,r.payload,r.error, '
                'EXISTS(SELECT 1 FROM mail_drafts m WHERE m.job_id=j.id) FROM run_jobs x '
                'JOIN job_postings j ON j.id=x.job_id LEFT JOIN screening_results r ON r.id=x.result_id '
                'WHERE x.run_id=?', (run_id,)).fetchall()
        return [{'job':JobPosting.model_validate_json(r[0]), 'user_status':r[1], 'state':r[2] or 'queued',
                 'result':ScreeningResult.model_validate_json(r[3]) if r[3] else None,
                 'error':r[4], 'has_draft':bool(r[5])} for r in rows]

    def job(self, job_id):
        with self.connect() as conn:
            row=conn.execute('SELECT payload FROM job_postings WHERE id=?', (job_id,)).fetchone()
        if not row:
            raise LookupError('找不到该岗位')
        return JobPosting.model_validate_json(row[0])

    def audit_raw(self, job_id):
        from internship_agent.domain.models import RawSourceItem
        with self.connect() as conn:
            rows=conn.execute('SELECT DISTINCT r.payload FROM job_origins o JOIN candidate_raw c '
                'ON c.candidate_id=o.candidate_id JOIN raw_items r ON r.id=c.raw_id WHERE o.job_id=?', (job_id,)).fetchall()
        return [RawSourceItem.model_validate_json(r[0]) for r in rows]

    def mark_job(self, job_id, state):
        if state not in ('active','ignored','applied'):
            raise ValueError('Invalid job status')
        with self.connect() as conn:
            conn.execute('UPDATE job_postings SET user_status=? WHERE id=?', (state,job_id))

    def save_draft(self, draft):
        with self.connect() as conn:
            conn.execute('INSERT INTO mail_drafts VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',
                (draft.id,draft.job_id,draft.model_dump_json()))

    def drafts(self):
        with self.connect() as conn:
            return [MailDraftResult.model_validate_json(r[0]) for r in conn.execute('SELECT payload FROM mail_drafts ORDER BY rowid DESC')]

    def sources(self):
        from internship_agent.domain.models import ResolvedSource
        with self.connect() as conn:
            rows=conn.execute('SELECT source_type,source_name,external_id FROM sources WHERE enabled=1').fetchall()
        return [ResolvedSource(source_type=r[0],source_name=r[1],external_id=r[2]) for r in rows]

    def stats(self):
        with self.connect() as conn:
            counts = {table:conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                      for table in ['raw_items','job_candidates','job_postings','mail_drafts']}
            latest=conn.execute('SELECT state,report FROM screening_runs ORDER BY started_at DESC LIMIT 1').fetchone()
        counts['latest_state']=latest[0] if latest else 'not_started'
        counts['latest_report']=json.loads(latest[1]) if latest and latest[1] else None
        return counts
