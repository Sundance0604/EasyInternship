"""Double-click launcher: bundled backend and frontend, no Python/Node installer."""
import argparse
import http.client
import importlib
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
from urllib.parse import urlsplit
import webbrowser

from .runtime import resource_root, default_config_path


def configure_console():
    # Windows machines using a Western ANSI codepage must still display Chinese.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')


def ensure_config(path):
    path = Path(path).resolve()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        # Never bundle a real config.json: the template has empty credentials.
        template = resource_root() / 'config.example.json'
        with path.open('x', encoding='utf-8') as output:
            output.write(template.read_text(encoding='utf-8-sig'))
    return path


def existing_instance(address, config_path):
    connection = None
    try:
        parsed = urlsplit(address)
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=2)
        connection.request('GET', '/api/health', headers={'X-Internship-Client': '1'})
        response = connection.getresponse()
        if response.status != 200:
            return False
        health = json.loads(response.read())
        return (health.get('application') == 'internship-agent'
                and os.path.normcase(health.get('config_path', '')) == os.path.normcase(str(config_path)))
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        if connection is not None:
            connection.close()


def runtime_check():
    """Verify bundled dynamic modules without reading WeChat or contacting any API."""
    modules = ['uvicorn.loops.asyncio', 'uvicorn.protocols.http.h11_impl',
        'uvicorn.lifespan.on', 'win32crypt', 'win32api', 'cryptography', 'zstandard',
        'lz4.block', 'wechatauto', 'DrissionPage', 'jsonschema_specifications',
        'internship_agent.web.api', 'internship_agent.tencent_docs.mcp']
    for name in modules:
        try:
            importlib.import_module(name)
        except ImportError as exc:
            print(json.dumps({'runtime': 'failed', 'checking': name,
                              'missing': getattr(exc, 'name', None)}), file=sys.stderr)
            raise
    from zoneinfo import ZoneInfo
    from internship_agent.wechat.db import open_wechat
    from internship_agent.network import tls_context
    ZoneInfo('Asia/Shanghai')
    tls_context()
    frontend = resource_root() / 'frontend' / 'dist' / 'index.html'
    template = resource_root() / 'config.example.json'
    payload = json.loads(template.read_text(encoding='utf-8-sig'))
    if not frontend.is_file() or payload['llm']['api_key'] or payload['tencent_docs']['token']:
        raise RuntimeError('Missing frontend or invalid public template')
    print(json.dumps({'runtime': 'ok', 'bundled': bool(getattr(sys, 'frozen', False)),
                      'frontend': True, 'modules': len(modules)}))
    return 0


def main(argv=None):
    configure_console()
    parser = argparse.ArgumentParser(description='EasyInternship 微信固收研报工作台')
    parser.add_argument('--config', type=Path)
    parser.add_argument('--port', type=int)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--check-runtime', action='store_true')
    parser.add_argument('--diagnose', action='store_true', help='离线检查本机环境，不启动采集')
    parser.add_argument('--export-diagnostics', nargs='?', const='', default=None, metavar='ZIP_PATH', help='导出脱敏诊断 ZIP')
    args = parser.parse_args(argv)
    try:
        if args.check_runtime:
            return runtime_check()
        path = args.config or default_config_path()
        try:
            path = ensure_config(path)
        except PermissionError:
            if args.config:
                raise
            path = ensure_config(Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'EasyInternship' / 'config.json')
        from .config.loader import load_config
        from .diagnostics import Diagnostics
        if args.diagnose:
            print(json.dumps(Diagnostics(path).report(),ensure_ascii=False,indent=2))
            return 0
        if args.export_diagnostics is not None:
            print('诊断包已导出：'+str(Diagnostics(path).export(args.export_diagnostics or None)))
            return 0
        config = load_config(path)
        port = args.port if args.port is not None else config.app.web_port
        if not 1024 <= port <= 65535:
            raise ValueError('Invalid port')
        address = f'http://127.0.0.1:{port}'
        open_browser = config.app.open_browser and not args.no_browser
        if existing_instance(address, path):
            print('工作台已经运行：' + address)
            if open_browser: webbrowser.open(address)
            return 0
        # Fail before starting background jobs if another application occupies the port.
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', port))
        os.chdir(path.parent)
        frontend = resource_root() / 'frontend' / 'dist'
        if not (frontend / 'index.html').is_file():
            raise RuntimeError('Frontend is missing')
        print('EasyInternship · 微信固收研报工作台')
        print('配置文件：' + str(path))
        print('浏览器地址：' + address)
        print('请保持此窗口打开；关闭窗口或按 Ctrl+C 停止程序。', flush=True)
        if open_browser:
            def launch_browser():
                for _ in range(100):
                    if existing_instance(address, path):
                        webbrowser.open(address)
                        return
                    time.sleep(0.1)
            threading.Thread(target=launch_browser, daemon=True).start()
        from .web.api import create_app
        import uvicorn
        uvicorn.run(create_app(path, frontend_dir=frontend), host='127.0.0.1', port=port,
                    loop='asyncio', http='h11', ws='none', lifespan='on',
                    log_level='warning', access_log=False)
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        # Validation errors may contain secrets: show only the exception type.
        print(f'启动失败（{type(exc).__name__}）。请检查配置文件、目录权限和端口。', file=sys.stderr)
        try:
            from .diagnostics import Diagnostics
            diagnostic=Diagnostics(locals().get('path', args.config or default_config_path()))
            event_id=diagnostic.record_exception(exc,stage='startup')
            print('错误编号：'+event_id+'；可用 --export-diagnostics 导出排查包。',file=sys.stderr)
        except Exception: pass
        if argv is None and len(sys.argv) == 1 and getattr(sys, 'frozen', False):
            try: input('按回车关闭窗口…')
            except (EOFError, KeyboardInterrupt): pass
        return 1
