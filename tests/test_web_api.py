import time
from pathlib import Path
from fastapi.testclient import TestClient
from pydantic import SecretStr
from internship_agent.config.schema import Config
from internship_agent.config.loader import save_config, load_config
from internship_agent.web.api import create_app


def test_local_web_config_tasks_and_upload(tmp_path):
    config=Config(); config.paths.data_dir=tmp_path/'data'; config.llm.api_key=SecretStr('never-return-this-secret')
    path=tmp_path/'config.json'; save_config(path,config)
    app=create_app(path)
    with TestClient(app,base_url='http://127.0.0.1',headers={'X-Internship-Client':'1'}) as client:
        result=client.get('/api/config')
        assert result.status_code==200 and result.json()['llm']['api_key_configured']
        assert 'never-return-this-secret' not in result.text and 'api_key"' not in result.text
        invalid=client.put('/api/config',json={'overrides':{'llm':{'api_key':'another-secret','base_url':'invalid'}}})
        assert invalid.status_code==422 and 'another-secret' not in invalid.text
        assert client.post('/api/tasks',json={'action':'demo'},headers={'Origin':'https://untrusted.example'}).status_code==403
        task=client.post('/api/tasks',json={'action':'demo'}).json()
        for _ in range(100):
            done=client.get('/api/tasks/'+task['id']).json()
            if done['state']!='running': break
            time.sleep(.01)
        assert done['state']=='succeeded'
        assert client.get('/api/overview').json()['stats']['raw_items']==4
        upload=client.post('/api/resume',files={'file':('resume.txt',b'actual experience','text/plain')})
        assert upload.status_code==200 and Path(upload.json()['path']).read_text()=='actual experience'
        client.put('/api/config',json={'overrides':{'profile':{'name':'Test User'}}})
        assert load_config(path).llm.api_key.get_secret_value()=='never-return-this-secret'
        assert client.get('/api/config',headers={'X-Internship-Client':''}).status_code==403
