"""Job extraction, screening and draft boundaries; external JSON is validated here."""
from typing import Literal
from pydantic import BaseModel, Field, AwareDatetime, ConfigDict, model_validator, field_validator
from .models import now
import re


class JobCandidate(BaseModel):
    source_url: str | None = None
    source_status: str | None = None
    id: str
    source_item_ids: list[str]
    source_type: str
    source_id: str
    source_name: str
    published_at: AwareDatetime
    raw_text: str


class ExtractedJob(BaseModel):
    model_config = ConfigDict(extra='forbid')
    company: str | None = None
    department: str | None = None
    role: str = Field(min_length=1)
    cities: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    subfields: list[str] = Field(default_factory=list)
    job_type: str | None = None
    requirements: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    email: str | None = None
    email_subject_rule: str | None = None
    deadline: AwareDatetime | None = None
    raw_text: str = Field(min_length=1)

    @field_validator('email')
    @classmethod
    def valid_email(cls, value):
        if value and not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value):
            raise ValueError('Invalid email')
        return value


class Extraction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    jobs: list[ExtractedJob] = Field(max_length=30)


class JobPosting(ExtractedJob):
    source_status: str | None = None
    id: str
    fingerprint: str
    candidate_id: str
    source_type: str
    source_name: str
    source_url: str | None = None
    source_published_at: AwareDatetime


class ScreeningCriteria(BaseModel):
    instructions: str = ""
    filter_mode: Literal["strict", "ai_flexible"] = "strict"
    candidate_mode: Literal["heuristic", "broad"] = "heuristic"
    cities: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    include_subfields: list[str] = Field(default_factory=list)
    exclude_subfields: list[str] = Field(default_factory=list)
    start_time: AwareDatetime
    end_time: AwareDatetime
    minimum_score: int = Field(default=70, ge=0, le=100)

    @model_validator(mode='after')
    def time_order(self):
        if self.start_time > self.end_time:
            raise ValueError('Start must precede end')
        return self


class Evaluation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    matched: bool
    score: int = Field(ge=0, le=100)
    city_match: bool
    industry_match: bool
    subfield_match: bool
    detected_city: list[str]
    detected_industry: list[str]
    detected_subfield: list[str]
    reasons: list[str]
    risks: list[str]
    recommended_resume_focus: list[str]


class ScreeningResult(Evaluation):
    id: str
    job_id: str
    evaluated_at: AwareDatetime = Field(default_factory=now)
    model_name: str
    prompt_version: str


class ResumeContext(BaseModel):
    name: str = ''
    school: str = ''
    availability: str = ''
    summary: str = ''
    education: list[str] = Field(default_factory=list)
    internships: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    finance_experience: list[str] = Field(default_factory=list)
    software_experience: list[str] = Field(default_factory=list)
    file_hash: str = ''


class MailDraftRequest(BaseModel):
    job_id: str
    to: list[str] = Field(min_length=1)
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)
    attachment_paths: list[str] = Field(default_factory=list)
    attachment_names: list[str] = Field(default_factory=list)
    from_address: str | None = None
    cc: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def mail_metadata(self):
        if self.from_address:
            self.valid_recipients([self.from_address])
        if self.attachment_names and len(self.attachment_names) != len(self.attachment_paths):
            raise ValueError('Attachment names must match paths')
        if any(not n or any(c in n for c in '\r\n/\\') for n in self.attachment_names):
            raise ValueError('Invalid attachment filename')
        return self

    @field_validator('to', 'cc')
    @classmethod
    def valid_recipients(cls, values):
        for value in values:
            if not re.fullmatch(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}', value):
                raise ValueError('Invalid recipient')
        return values

    @field_validator('subject')
    @classmethod
    def no_header_injection(cls, value):
        if '\r' in value or '\n' in value:
            raise ValueError('Invalid subject')
        return value


class MailDraftResult(BaseModel):
    id: str
    job_id: str
    provider: Literal['simulated_gmail', 'gmail'] = 'simulated_gmail'
    status: Literal['draft_ready'] = 'draft_ready'
    simulated: bool = True
    gmail_draft_id: str | None = None
    gmail_message_id: str | None = None
    gmail_account: str | None = None
    gmail_synced: bool = False
    eml_path: str
    request: MailDraftRequest
    created_at: AwareDatetime = Field(default_factory=now)


class ScreeningReport(BaseModel):
    run_id: str
    candidates: int = 0
    jobs: int = 0
    evaluated: int = 0
    cached: int = 0
    rejected: int = 0
    failed: int = 0
    cancelled: bool = False
