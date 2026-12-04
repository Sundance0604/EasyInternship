import json
import io
from pathlib import Path
from internship_agent import runtime, desktop


def test_console_supports_chinese_with_ascii_system_default(monkeypatch):
    output = io.BytesIO()
    stream = io.TextIOWrapper(output, encoding='ascii')
    monkeypatch.setattr(desktop.sys, 'stdout', stream)
    desktop.configure_console()
    stream.write('微信固收研报')
    stream.flush()
    assert output.getvalue().decode('utf-8') == '微信固收研报'


def test_frozen_assets_and_config_are_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(runtime.sys, '_MEIPASS', str(tmp_path/'temporary-assets'), raising=False)
    monkeypatch.setattr(runtime.sys, 'executable', str(tmp_path/'portable'/'EasyInternship.exe'))
    assert runtime.resource_root() == tmp_path/'temporary-assets'
    assert runtime.default_config_path() == tmp_path/'portable'/'config.json'


def test_config_is_created_once_and_never_overwritten(tmp_path):
    path = tmp_path/'便携工作台'/'config.json'
    desktop.ensure_config(path)
    config = json.loads(path.read_text(encoding='utf-8'))
    assert not config['llm']['api_key'] and not config['tencent_docs']['token']
    path.write_text('{"personal":"preserve"}', encoding='utf-8')
    desktop.ensure_config(path)
    assert json.loads(path.read_text()) == {'personal':'preserve'}


def test_existing_instance_requires_same_configuration(tmp_path, monkeypatch):
    path = (tmp_path/'config.json').resolve()
    class Response:
        status = 200
        def read(self): return json.dumps({'application':'internship-agent','config_path':str(path)}).encode()
    class Connection:
        def __init__(self,*args,**kwargs):pass
        def request(self,*args,**kwargs):pass
        def getresponse(self):return Response()
        def close(self):pass
    monkeypatch.setattr(desktop.http.client,'HTTPConnection',Connection)
    assert desktop.existing_instance('http://127.0.0.1:8765',path)
    assert not desktop.existing_instance('http://127.0.0.1:8765',tmp_path/'different.json')
