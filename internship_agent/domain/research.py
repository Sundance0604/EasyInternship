"""Validated bond research rows and provenance."""
from datetime import date
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, AwareDatetime, model_validator


class ResearchCriteria(BaseModel):
    start_time: AwareDatetime
    end_time: AwareDatetime

    @model_validator(mode='after')
    def ordered(self):
        if self.start_time > self.end_time:
            raise ValueError('开始时间不能晚于结束时间')
        return self


class Digest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    eligible: bool
    reason: str
    team: str
    team_basis: Literal['body', 'publisher', 'unknown'] = 'unknown'
    team_evidence: str = ''
    stance: str
    logic: str
    strategy: str
    report_date: date | None
    date_evidence: str
    evidence: list[str] = Field(default_factory=list)


class ResearchRun(BaseModel):
    id: str
    state: str = 'running'
    window_start: str
    window_end: str
    # Missing mode identifies a pre-0.4 historical sampled run.
    collection_mode: str = 'sample'
    seed: int | None = None
    target: int | None = None
    filter_settings: dict = Field(default_factory=dict)
    rows: list[dict] = Field(default_factory=list)
    skipped: list[dict] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)
    source_ids: list[str] = Field(default_factory=list)
    qualified_pool_size: int = 0
    source_counts: dict[str, int] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    diagnostic_ids: list[str] = Field(default_factory=list)
    publication: dict | None = None
