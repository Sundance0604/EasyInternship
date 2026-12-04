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


class Presets(BaseModel):
    presets: list[str] = Field(default_factory=list)


class SourceSettings(BaseModel):
    groups: Presets = Field(default_factory=Presets)
    private_chats: Presets = Field(default_factory=Presets)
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


class TencentDocsSettings(BaseModel):
    token: SecretStr = SecretStr('')
    file_id: str = 'baOizPbFqxAa'
    file_url: str = 'https://docs.qq.com/sheet/DYmFPaXpQYkZxeEFh'


class ResearchSettings(BaseModel):
    days: int = Field(default=7, ge=1, le=365)
    minimum_chinese_chars: int = Field(default=500, ge=100)
    minimum_bond_hits: int = Field(default=6, ge=1)
    include_keywords: list[str] = Field(default_factory=lambda: [
        '债', '国债', '利率', '信用', '城投', '二永', '国开', '政金', '利差', '资金面',
        'DR001', 'DR007', 'MLF', '逆回购', '降息', '降准', '理财赎回', '久期', '票息', '收益率', '固收'], max_length=200)
    exclude_keywords: list[str] = Field(default_factory=lambda: [
        '日报', '晨报', '晨会', '快讯', '白皮书', '公告', '个股', '公司点评', '首次覆盖', '目标价', '金股', '基金产品'], max_length=200)
    require_title_keyword: bool = True
    exclude_in_body: bool = False
    instructions: str = ''

    @field_validator('include_keywords', 'exclude_keywords')
    @classmethod
    def normalize_keywords(cls, values):
        result, seen = [], set()
        for value in values:
            word = value.strip()
            if len(word) > 80: raise ValueError('每个关键词最多80个字符')
            if word and word.casefold() not in seen:
                result.append(word); seen.add(word.casefold())
        return result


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
    research: ResearchSettings = Field(default_factory=ResearchSettings)
    tencent_docs: TencentDocsSettings = Field(default_factory=TencentDocsSettings)
