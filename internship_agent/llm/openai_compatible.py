"""Bounded OpenAI-compatible JSON calls with secret-safe errors."""
import asyncio
import json
import random
import httpx
from pydantic import ValidationError
from internship_agent.network import tls_context


class ProviderError(RuntimeError):
    """Only messages constructed here, never upstream response text."""


class OpenAICompatibleProvider:
    def __init__(self, config, stop=None):
        self.config = config
        self.stop = stop
        self.semaphore = asyncio.Semaphore(config.app.max_concurrency)
        self.client = httpx.AsyncClient(timeout=config.app.request_timeout_seconds, follow_redirects=False, verify=tls_context(),
            limits=httpx.Limits(max_connections=config.app.max_concurrency))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.client.aclose()

    async def complete(self, task, system, payload, schema):
        key = self.config.llm.api_key.get_secret_value()
        if not key:
            raise ProviderError('未配置 API Key，请在设置页填写。')
        body = {'model': self.config.llm.model, 'temperature': self.config.llm.temperature,
                'max_tokens': 16384 if task == 'extract' else 8192, 'response_format': {'type': 'json_object'},
                'messages': [{'role': 'system', 'content': system + '\n只返回 JSON。输出 JSON Schema：\n' + json.dumps(schema.model_json_schema(), ensure_ascii=False)},
                             {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]}
        if self.config.llm.provider == 'deepseek':
            body['thinking'] = {'type': 'disabled'}
        async with self.semaphore:
            for attempt in range(self.config.app.retry_count + 1):
                if self.stop and self.stop.is_set():
                    raise ProviderError('任务已停止，未提交新的请求。')
                try:
                    response = await self.client.post(self.config.llm.base_url + '/chat/completions',
                        headers={'Authorization': 'Bearer ' + key}, json=body)
                    status = response.status_code
                    if status in (401, 403):
                        raise ProviderError('API 鉴权失败，请检查 Key 和访问权限。')
                    if status == 402:
                        raise ProviderError('API 余额不足，请检查服务账户。')
                    if status == 429 or status >= 500:
                        raise httpx.HTTPStatusError('retryable', request=response.request, response=response)
                    if status != 200:
                        raise ProviderError(f'API 返回 HTTP {status}，请检查模型名称和接口地址。')
                    choice = response.json()['choices'][0]
                    if choice.get('finish_reason') == 'length':
                        raise ProviderError('模型输出被截断，请缩短该招聘信息后重试。')
                    content = choice['message']['content']
                    if not content:
                        raise ValueError('empty JSON')
                    return schema.model_validate_json(content)
                except ProviderError:
                    raise
                except (httpx.TransportError, httpx.HTTPStatusError, ValidationError, ValueError, KeyError, IndexError, TypeError):
                    if attempt >= self.config.app.retry_count:
                        raise ProviderError('请求失败：网络、限流或返回格式错误；重试次数已用尽。') from None
                    # Sleep in short increments so stop never submits a retry.
                    delay = min(2 ** attempt + random.random(), 20)
                    while delay > 0:
                        if self.stop and self.stop.is_set():
                            raise ProviderError('任务已停止，未提交新的请求。')
                        step = min(delay, 0.2)
                        await asyncio.sleep(step)
                        delay -= step
