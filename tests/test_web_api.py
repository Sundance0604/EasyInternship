import json
from fastapi.testclient import TestClient
from internship_agent.web.api import create_app

HEADERS={'X-Internship-Client':'1'}

def test_removed_mail_resume_routes_and_secret_redaction(tmp_path):
    path=tmp_path/'config.json'
    path.write_text(json.dumps({'llm':{'api_key':'secret-model-key'},'tencent_docs':{'token':'secret-docs-token'}}))
    with TestClient(create_app(path),base_url='http://127.0.0.1') as client:
        assert client.get('/api/config').status_code==403
        config=client.get('/api/config',headers=HEADERS)
        assert config.status_code==200 and 'secret-' not in config.text
        assert config.json()['tencent_docs']['token_configured']
        for route in ['/api/resume','/api/drafts','/api/gmail/authorize']:
            assert client.post(route,headers=HEADERS).status_code==404
        assert client.post('/api/tasks',headers=HEADERS,json={}).status_code==422
        assert client.get('/api/config',headers={**HEADERS,'Origin':'https://evil.example'}).status_code==403
        changed=client.put('/api/config',headers=HEADERS,json={'overrides':{'llm':{'api_key':''},'tencent_docs':{'token':''},'sources':{'private_chats':{'presets':['wxid_test']}}}})
        assert changed.status_code==200 and changed.json()['llm']['api_key_configured']
        assert json.loads(path.read_text())['tencent_docs']['token']=='secret-docs-token'
