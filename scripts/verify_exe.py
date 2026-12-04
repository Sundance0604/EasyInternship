"""Offline smoke test of the real EXE, using a clean config and no Python/Node PATH."""
import argparse
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path, default=ROOT/'dist'/'EasyInternship.exe')
    args = parser.parse_args()
    folder = ROOT/'data'/'exe-smoke'/'中文路径'
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder/'EasyInternship.exe'
    shutil.copyfile(args.exe, exe)
    config_path = folder/'配置'/'config.json'
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in ('PYTHONPATH', 'PYTHONHOME', 'INTERNSHIP_AGENT_API_KEY', 'TENCENT_DOCS_TOKEN')}
    windows = Path(env.get('SystemRoot', 'C:/Windows'))
    env['PATH'] = str(windows/'System32')+';'+str(windows)
    # A stale certificate variable on another PC must not prevent opening the UI.
    env['SSL_CERT_FILE'] = str(folder/'intentionally-missing-ca.pem')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    command = [str(exe), '--no-browser', '--port', str(port), '--config', str(config_path)]
    log_path = folder/'smoke.log'
    with log_path.open('w', encoding='utf-8') as log:
        process = subprocess.Popen(command, cwd=folder, env=env, stdout=log, stderr=log)
        try:
            base = f'http://127.0.0.1:{port}'
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            def read(path):
                request = urllib.request.Request(base+path, headers={'X-Internship-Client': '1'})
                with opener.open(request, timeout=3) as response: return response.read()
            for _ in range(120):
                if process.poll() is not None: raise RuntimeError('EXE exited before startup; inspect smoke.log')
                try:
                    health = json.loads(read('/api/health'))
                    break
                except OSError: time.sleep(0.5)
            else: raise RuntimeError('EXE startup timeout')
            assert Path(health['config_path']) == config_path
            html = read('/').decode('utf-8')
            assert '微信固收研报工作台' in html
            for asset in re.findall(r'(?:src|href)="(/assets/[^"]+)"', html):
                assert read(asset)
            config = json.loads(read('/api/config'))
            assert 'sample_max' not in config['research'] and isinstance(config['research']['include_keywords'],list)
            assert not config['llm']['api_key_configured'] and not config['tencent_docs']['token_configured']
            assert 'api_key' not in config['llm'] and 'token' not in config['tencent_docs']
            assert json.loads(read('/api/overview'))['runs'] == []
            with zipfile.ZipFile(io.BytesIO(read('/api/diagnostics/export'))) as archive:
                report=json.loads(archive.read('diagnostics.json'))
                assert any(x['code']=='SSL_CERT_FILE' and x['status']=='error' for x in report['checks'])
                assert set(archive.namelist())=={'diagnostics.json','errors.jsonl','AI排查说明.txt'}
            second = subprocess.run(command, cwd=folder, env=env, capture_output=True, timeout=45)
            (folder/'repeat-launch.log').write_bytes(second.stdout+second.stderr)
            assert second.returncode == 0, 'Repeated launch did not reuse the existing server'
            assert json.loads(read('/api/health')) == health
            print(json.dumps({'exe_smoke': 'ok', 'clean_path': True, 'unicode_paths': True,
                'frontend_assets': True, 'no_external_python_or_node': True, 'repeat_launch': True}))
        except BaseException:
            log.flush()
            print(log_path.read_text(encoding='utf-8', errors='replace'))
            raise
        finally:
            # Terminate only this temporary test instance and its one-file bootloader child.
            cleanup = subprocess.run([str(windows/'System32'/'taskkill.exe'), '/PID', str(process.pid), '/T', '/F'], capture_output=True)
            (folder/'cleanup.log').write_bytes(cleanup.stdout+cleanup.stderr)
            process.wait(timeout=30)


if __name__ == '__main__':
    main()
