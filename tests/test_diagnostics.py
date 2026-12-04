import asyncio
import io
import json
import ssl
from threading import Event
import zipfile
import pytest
from fastapi.testclient import TestClient
from internship_agent.diagnostics import Diagnostics
from internship_agent.network import EnvironmentSetupError, tls_context
from internship_agent.web.api import create_app
from internship_agent.web.tasks import TaskManager


def config_file(tmp_path):
    path=tmp_path/'config.json'
    path.write_text(json.dumps({'llm':{'api_key':'private-api-key'},'tencent_docs':{'token':'private-docs-token'},
        'sources':{'groups':{'presets':['CONFIDENTIAL_GROUP']}},
        'paths':{'wechat_data_dir':str(tmp_path),'data_dir':str(tmp_path/'data')},
        'crawler':{'browser_path':str(tmp_path/'missing-browser.exe')}}),encoding='utf-8')
    return path


def test_persistent_trace_bundle_excludes_credentials_and_private_payloads(tmp_path):
    diagnostic=Diagnostics(config_file(tmp_path))
    try:
        raise ValueError('private-api-key private-docs-token PRIVATE_CHAT_BODY')
    except ValueError as exc:
        event_id=diagnostic.record_exception(exc,stage='digest',run_id='RUN')
    # A fresh instance models an app restart; structured events remain available.
    content=Diagnostics(diagnostic.config_path).bundle()
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert set(archive.namelist())=={'diagnostics.json','errors.jsonl','AI排查说明.txt'}
        all_text=''.join(archive.read(name).decode() for name in archive.namelist())
        assert all(x not in all_text for x in ('private-api-key','private-docs-token','CONFIDENTIAL_GROUP','PRIVATE_CHAT_BODY'))
        events=json.loads(archive.read('errors.jsonl'))
        assert events['id']==event_id and events['stage']=='digest'
        assert events['exception_chain'][0]['type']=='ValueError' and events['frames']
        assert 'locals' not in all_text


def test_export_api_local_header_guard_and_missing_paths(tmp_path,monkeypatch):
    path=config_file(tmp_path)
    monkeypatch.setenv('SSL_CERT_FILE',str(tmp_path/'gone-cert.pem'))
    with TestClient(create_app(path),base_url='http://127.0.0.1') as client:
        assert client.get('/api/diagnostics/export').status_code==403
        headers={'X-Internship-Client':'1'}
        report=client.post('/api/diagnostics/check',headers=headers).json()
        checks={x['code']:x for x in report['checks']}
        assert checks['SSL_CERT_FILE']['status']=='error' and checks['browser']['status']=='warning'
        response=client.get('/api/diagnostics/export',headers=headers)
        assert response.status_code==200 and response.headers['content-type']=='application/zip'
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert 'private-api-key' not in archive.read('diagnostics.json').decode()


def test_task_failure_has_stage_trace_and_safe_missing_filename(tmp_path):
    diagnostic=Diagnostics(config_file(tmp_path));manager=TaskManager(diagnostic)
    async def action(stop,progress):
        progress('article_fetch',0,1,'fetch')
        raise FileNotFoundError(2,'private-api-key',str(tmp_path/'gone-browser.exe'))
    task=manager.start(action,'research');manager.close()
    result=manager.get(task['id'])
    assert result['state']=='failed' and result['stage']=='article_fetch' and result['diagnostic_id']
    assert 'gone-browser.exe' in result['message'] and 'private-api-key' not in result['message']
    assert diagnostic.directory.joinpath('errors.jsonl').is_file()


def test_bad_ca_path_has_actionable_error_without_disabling_tls(tmp_path,monkeypatch):
    monkeypatch.setenv('SSL_CERT_FILE',str(tmp_path/'not-present.pem'))
    with pytest.raises(EnvironmentSetupError,match='SSL_CERT_FILE'):
        tls_context()
    monkeypatch.delenv('SSL_CERT_FILE');monkeypatch.delenv('SSL_CERT_DIR',raising=False)
    context=tls_context()
    assert context.verify_mode==ssl.CERT_REQUIRED and context.check_hostname


def test_missing_managed_runtime_resource_is_reported_before_ssl_constructor(tmp_path,monkeypatch):
    monkeypatch.setattr('internship_agent.network.runtime_ca_file',lambda:tmp_path/'codex-rejected-cas.pem')
    with pytest.raises(EnvironmentSetupError,match='SSL 运行时证书资源'):
        tls_context()


def test_invalid_config_still_exports_and_paths_are_sanitized(tmp_path):
    path=tmp_path/'config.json';path.write_text('{broken',encoding='utf-8')
    diagnostic=Diagnostics(path)
    with zipfile.ZipFile(io.BytesIO(diagnostic.bundle())) as archive:
        assert any(c['code']=='config' for c in json.loads(archive.read('diagnostics.json'))['checks'])
    assert diagnostic.safe_path(r'D:\private-company\wxid_abcdef\missing.pem')=='<EXTERNAL>/missing.pem'


def test_no_qualified_content_never_initializes_model_with_invalid_ca(tmp_path,monkeypatch):
    from test_ai_workflow import prepare
    config,service,criteria=prepare(tmp_path,monkeypatch)
    monkeypatch.setenv('SSL_CERT_FILE',str(tmp_path/'not-present.pem'))
    monkeypatch.setattr('internship_agent.pipeline.research_service.qualified',lambda *a:False)
    def forbidden(*args):raise AssertionError('No model client should be constructed')
    service.provider_factory=forbidden
    run=asyncio.run(service.execute(['A'],[],[],criteria,Event(),lambda *a:None))
    assert run.state=='ready' and not run.rows and len(run.skipped)==1
