import asyncio
import httpx
import pytest
from internship_agent.tencent_docs.mcp import MCPClient, DocsError

def test_transport_session_sse_and_tool_name_argument_collision():
    requests=[]
    def handler(request):
        import json
        body=json.loads(request.content);requests.append(body)
        if body['method']=='notifications/initialized':return httpx.Response(202)
        if body['method']=='initialize':result={'protocolVersion':'2024-11-05'}
        elif body['method']=='tools/list':result={'tools':[{'name':'add_sheet','inputSchema':{'type':'object','properties':{'name':{'type':'string'}}}}]}
        else:
            assert body['params']['arguments']['name']=='12.4'
            assert request.headers['Mcp-Session-Id']=='test-session'
            result={'content':[{'type':'text','text':'{"sheet_id":"NEW"}'}]}
        return httpx.Response(200,headers={'content-type':'text/event-stream','mcp-session-id':'test-session'},text='data: '+json.dumps({'jsonrpc':'2.0','id':body['id'],'result':result})+'\n\n')
    async def run():
        client=MCPClient('private-test-token')
        await client.client.aclose()
        client.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async with client:
            assert (await client.call('add_sheet',name='12.4'))['sheet_id']=='NEW'
    asyncio.run(run())
    assert len([x for x in requests if x['method']=='tools/call'])==1
