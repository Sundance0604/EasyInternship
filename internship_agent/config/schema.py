from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Literal
from urllib.parse import urlsplit
from pydantic import BaseModel, Field, SecretStr, AwareDatetime, field_validator


class AppSettings(BaseModel):
    timezone: str = 'Asia/Shanghai'
    web_port: int = Field(default=8765, ge=1024, le=65535)
    open_browser: bool = True
    max_concurrency: int = Field(default=8, ge=1, le=32)
    request_timeout_seconds: int = Field(default=90, ge=5, le=600)
    retry_count: int = Field(default=3, ge=0, le=6)

    @field_validator('timezone')
    @classmethod
    def valid_timezone(cls, value):
        ZoneInfo(value)
        return value


class PathSettings(BaseModel):
    wechat_data_dir: Path | None = None
    data_dir: Path = Path('data')
    resume_path: Path | None = None


class Presets(BaseModel):
    presets: list[str] = Field(default_factory=list)


class SourceSettings(BaseModel):
    groups: Presets = Field(default_factory=Presets)
    official_accounts: Presets = Field(default_factory=Presets)


class LLMSettings(BaseModel):
    provider: Literal['deepseek', 'openai_compatible'] = 'deepseek'
    base_url: str = 'https://api.deepseek.com'
    api_key: SecretStr = SecretStr('')
    model: str = Field(default='deepseek-v4-pro', min_length=1)
    temperature: float = Field(default=0.1, ge=0, le=2)

    @field_validator('base_url')
    @classmethod
    def valid_url(cls, value):
        url = urlsplit(value)
        if url.scheme != 'https' or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError('Use an HTTPS base URL without credentials or query parameters')
        return value.rstrip('/')


class Subfields(BaseModel):
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)


class FilterSettings(BaseModel):
    cities: list[str] = Field(default_factory=lambda: ['深圳', '北京'])
    industries: list[str] = Field(default_factory=lambda: ['金融', '互联网'])
    subfields: Subfields = Field(default_factory=Subfields)


class ScreeningSettings(BaseModel):
    instructions: str = ""
    filter_mode: Literal["strict", "ai_flexible"] = "strict"
    candidate_mode: Literal["heuristic", "broad"] = "heuristic"
    start_time: AwareDatetime | None = None
    minimum_score: int = Field(default=70, ge=0, le=100)
    generate_draft_above_score: int = Field(default=80, ge=0, le=100)


class ProfileSettings(BaseModel):
    name: str = ''
    school: str = ''
    availability: str = ''
    resume_summary: str = ''


class MailSettings(BaseModel):
    provider: Literal['simulated_gmail', 'gmail'] = 'simulated_gmail'
    gmail_account: str = ''
    oauth_client_path: Path | None = None
    token_path: Path | None = None
    auto_send: Literal[False] = False


class CrawlerSettings(BaseModel):
    max_tabs: int = Field(default=20,ge=1,le=20)
    page_timeout: int = Field(default=35,ge=5,le=120)
    poll_interval: float = Field(default=0.25,ge=0.05,le=5)
    refill_pause: float = Field(default=0.05,ge=0,le=5)
    headless: bool = True
    browser_path: Path | None = None
    max_articles_per_run: int = Field(default=0,ge=0)


class Config(BaseModel):
    crawler: CrawlerSettings = Field(default_factory=CrawlerSettings)
    app: AppSettings = Field(default_factory=AppSettings)
    paths: PathSettings = Field(default_factory=PathSettings)
    sources: SourceSettings = Field(default_factory=SourceSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    filters: FilterSettings = Field(default_factory=FilterSettings)
    screening: ScreeningSettings = Field(default_factory=ScreeningSettings)
    profile: ProfileSettings = Field(default_factory=ProfileSettings)
    mail: MailSettings = Field(default_factory=MailSettings)
