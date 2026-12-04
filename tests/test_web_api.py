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
        assert json.loads(path.read_text(encoding='utf-8'))['tencent_docs']['token']=='secret-docs-token'


def test_keyword_preferences_can_be_saved_and_reloaded(tmp_path):
    path=tmp_path/'config.json'
    with TestClient(create_app(path),base_url='http://127.0.0.1') as client:
        response=client.put('/api/config',headers=HEADERS,json={'overrides':{'research':{
            'include_keywords':[' 国债 ','国债','DR007','dr007'], 'exclude_keywords':['广告'],
            'require_title_keyword':False,'exclude_in_body':True,'minimum_bond_hits':1,
            'instructions':'重点关注久期策略'}}})
        assert response.status_code==200
        settings=client.get('/api/config',headers=HEADERS).json()['research']
        assert settings['include_keywords']==['国债','DR007'] and settings['exclude_keywords']==['广告']
        assert not settings['require_title_keyword'] and settings['exclude_in_body']
        assert settings['minimum_bond_hits']==1 and 'sample_max' not in settings
    assert json.loads(path.read_text(encoding='utf-8'))['research']['instructions']=='重点关注久期策略'
