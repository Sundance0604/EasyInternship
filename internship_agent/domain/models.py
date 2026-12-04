"""Validated data exchanged between collectors, services and storage."""
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, Field


def stable_id(*parts: object) -> str:
    import json
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def now() -> datetime:
    return datetime.now(timezone.utc)


class ResolvedSource(BaseModel):
    source_type: Literal['wechat_group', 'wechat_private', 'wechat_official_account'] = 'wechat_group'
    source_name: str = Field(min_length=1)
    external_id: str = Field(min_length=1)

    @property
    def id(self) -> str:
        return stable_id(self.source_type, self.external_id)


class ShardCheckpoint(BaseModel):
    last_sort_seq: int = 0
    last_local_id: int = 0
    cursor_mode: Literal['sort_seq', 'local_id'] = 'sort_seq'
    sender_votes: dict[str, dict[str, int]] = Field(default_factory=dict)


class SourceCheckpoint(BaseModel):
    source_id: str
    last_collected_at: AwareDatetime = Field(default_factory=now)
    shards: dict[str, ShardCheckpoint] = Field(default_factory=dict)


class RawSourceItem(BaseModel):
    id: str
    source_type: Literal['wechat_group', 'wechat_private', 'wechat_official_account']
    source_id: str
    source_name: str
    published_at: AwareDatetime
    collected_at: AwareDatetime = Field(default_factory=now)
    speaker: str | None = None
    title: str | None = None
    content: str
    url: str | None = None
    raw_type: str | int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def legacy_record(self) -> dict[str, str]:
        return {'time': self.metadata.get('legacy_time', self.published_at.strftime('%Y-%m-%d %H:%M:%S')),
                'speaker': self.speaker or '', 'content': self.content}


class CollectionBatch(BaseModel):
    source: ResolvedSource
    items: list[RawSourceItem]
    checkpoint: SourceCheckpoint


class SyncReport(BaseModel):
    inserted: int = 0
    per_source: dict[str, int] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)
