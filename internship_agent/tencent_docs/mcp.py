"""Small Streamable HTTP client. Never retries a mutating request."""
import json
import httpx
import jsonschema
from internship_agent.network import tls_context

ENDPOINTS = {'tencent-docs': 'https://docs.qq.com/openapi/mcp',
             'sheet-mcp': 'https://docs.qq.com/api/v6/sheet/mcp'}


class DocsError(RuntimeError):
    pass


def unwrap(result):
    if result.get('isError'):
        raise DocsError('腾讯文档工具返回错误，请核对权限与参数。')
    if result.get('structuredContent') is not None:
        return result['structuredContent']
    texts = [x['text'] for x in result.get('content', []) if x.get('type') == 'text']
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except ValueError:
            pass
    return {'text': '\n'.join(texts)}


class MCPClient:
    def __init__(self, token, service='sheet-mcp'):
        if not token:
            raise DocsError('请先配置腾讯文档 Token。')
        self.service = service
        self.client = httpx.AsyncClient(timeout=90, follow_redirects=False, verify=tls_context(),
            headers={'Authorization': token, 'Accept': 'application/json, text/event-stream'})
        self.counter = 0
        self.tools = {}

    async def rpc(self, method, params=None, notification=False):
        self.counter += 1
        body = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
        if not notification:
            body['id'] = self.counter
        try:
            response = await self.client.post(ENDPOINTS[self.service], json=body)
            if response.status_code in (401, 403):
                raise DocsError('腾讯文档鉴权失败，请更新 Token 或检查文档权限。')
            response.raise_for_status()
            if response.headers.get('mcp-session-id'):
                self.client.headers['Mcp-Session-Id'] = response.headers['mcp-session-id']
            if notification:
                return None
            if 'text/event-stream' in response.headers.get('content-type', ''):
                messages = [json.loads(line[5:].strip()) for line in response.text.splitlines()
                            if line.startswith('data:') and line[5:].strip() != '[DONE]']
                message = next(x for x in messages if x.get('id') == self.counter)
            else:
                message = response.json()
            if 'error' in message:
                raise DocsError('腾讯文档 MCP 请求失败，请检查授权与工具定义。')
            return message['result']
        except (httpx.HTTPError, ValueError, KeyError, StopIteration):
            raise DocsError('腾讯文档连接或响应异常；写入请求不会自动重试，请先核对目标表。') from None

    async def __aenter__(self):
        try:
            await self.rpc('initialize', {'protocolVersion': '2024-11-05', 'capabilities': {},
                'clientInfo': {'name': 'wechat-research', 'version': '0.3.0'}})
            self.client.headers['MCP-Protocol-Version'] = '2024-11-05'
            await self.rpc('notifications/initialized', notification=True)
            cursor = None
            while True:
                result = await self.rpc('tools/list', {'cursor': cursor} if cursor else {})
                self.tools.update({x['name']: x for x in result['tools']})
                cursor = result.get('nextCursor')
                if not cursor:
                    break
            return self
        except BaseException:
            await self.client.aclose()
            raise

    async def __aexit__(self, *args):
        await self.client.aclose()

    async def call(self, tool_name, **arguments):
        actual = next((x for x in (tool_name, 'sheet.' + tool_name) if x in self.tools), None)
        if not actual:
            raise DocsError('当前腾讯文档服务不支持所需工具：' + tool_name)
        try:
            jsonschema.validate(arguments, self.tools[actual]['inputSchema'])
        except jsonschema.ValidationError:
            raise DocsError('腾讯文档参数与当前工具定义不一致：' + tool_name) from None
        result = unwrap(await self.rpc('tools/call', {'name': actual, 'arguments': arguments}))
        if isinstance(result, dict) and (result.get('code', 0) not in (0, '0', None) or result.get('success') is False or result.get('error')):
            raise DocsError('腾讯文档业务操作失败：' + tool_name)
        return result
