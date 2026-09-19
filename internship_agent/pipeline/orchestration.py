"""Serial source reads; one failed source never advances its checkpoint."""
import logging
from internship_agent.domain.models import SyncReport

log = logging.getLogger(__name__)


class SyncService:
    def __init__(self, collector, repository):
        self.collector = collector
        self.repository = repository

    async def sync(self, names, *, start=None, end=None, backfill=False, refresh_sources=False):
        if end is not None and not backfill:
            raise ValueError('An end boundary is only valid for explicit historical backfill')
        report = SyncReport()
        run_id = self.repository.begin_run()
        selected = {}
        for name in dict.fromkeys(names):
            try:
                sources = [] if refresh_sources else self.repository.cached_sources(name)
                if not sources:
                    sources = await self.collector.resolve_sources([name])
                    if not sources:
                        raise LookupError('No matching source')
                    self.repository.cache_sources(name, sources)
                selected.update({s.id: s for s in sources})
            except Exception as exc:
                # Exception text from providers can contain credentials; do not persist it.
                report.errors[name] = type(exc).__name__ + ': source resolution failed'
        for source in selected.values():
            try:
                previous = self.repository.checkpoint(source.id)
                batch = await self.collector.collect_batch(source, None if backfill else previous, start, end)
                inserted = self.repository.commit_batch(batch, advance=not backfill, expected=previous)
                report.inserted += inserted
                report.per_source[source.id] = inserted
                log.info('action=sync source=%s inserted=%d', source.id, inserted)
            except Exception as exc:
                report.errors[source.id] = type(exc).__name__ + ': collection/persistence failed; retry source'
                log.error('action=sync source=%s error_type=%s', source.id, type(exc).__name__)
        self.repository.finish_run(run_id, report)
        return report
