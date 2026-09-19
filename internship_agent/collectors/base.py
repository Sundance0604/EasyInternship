from datetime import datetime
from typing import Protocol
from internship_agent.domain.models import CollectionBatch, RawSourceItem, ResolvedSource, SourceCheckpoint


class SourceCollector(Protocol):
    async def resolve_sources(self, names: list[str]) -> list[ResolvedSource]: ...

    async def collect(self, source: ResolvedSource,
                      checkpoint: SourceCheckpoint | None) -> list[RawSourceItem]: ...

    async def collect_batch(self, source: ResolvedSource,
                            checkpoint: SourceCheckpoint | None,
                            start: datetime | None = None,
                            end: datetime | None = None) -> CollectionBatch: ...
