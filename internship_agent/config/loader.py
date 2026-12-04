import json
import os
from pathlib import Path
from .schema import Config


def merge(base, overrides):
    result = dict(base)
    for key, value in overrides.items():
        result[key] = merge(result.get(key, {}), value) if isinstance(value, dict) else value
    return result


def load_config(path, overrides=None):
    path = Path(path).resolve()
    raw = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    env_key = os.getenv('INTERNSHIP_AGENT_API_KEY')
    if env_key:
        raw = merge(raw, {'llm': {'api_key': env_key}})
    if os.getenv('TENCENT_DOCS_TOKEN'):
        raw = merge(raw, {'tencent_docs': {'token': os.environ['TENCENT_DOCS_TOKEN']}})
    config = Config.model_validate(merge(raw, overrides or {}))
    for field in ('data_dir', 'wechat_data_dir'):
        value = getattr(config.paths, field)
        if value is not None and not value.is_absolute():
            setattr(config.paths, field, (path.parent / value).resolve())
    if config.crawler.browser_path is not None and not config.crawler.browser_path.is_absolute():
        config.crawler.browser_path=(path.parent/config.crawler.browser_path).resolve()
    return config


def save_config(path, config):
    """Only this explicit action writes secrets to local JSON. Never log the payload."""
    path = Path(path)
    existing = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    payload = config.model_dump(mode='json')
    payload['llm']['api_key'] = config.llm.api_key.get_secret_value()
    payload['tencent_docs']['token'] = config.tencent_docs.token.get_secret_value()
    for key in ('mail', 'profile', 'screening', 'filters'):
        existing.pop(key, None)
    if isinstance(existing.get('paths'), dict):
        existing['paths'].pop('resume_path', None)
    if isinstance(existing.get('research'), dict):
        for key in ('sample_min', 'sample_max'):
            existing['research'].pop(key, None)
    payload = merge(existing, payload)
    from internship_agent.storage.files import atomic_text
    atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2))
