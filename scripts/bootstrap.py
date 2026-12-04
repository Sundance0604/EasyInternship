"""Portable Windows launcher using only stdlib until dependencies are installed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import webbrowser

ROOT=Path(__file__).resolve().parents[1]

def run(args):
    subprocess.run(args,cwd=ROOT,check=True)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',default=str(ROOT/'config.json'))
    parser.add_argument('--setup',action='store_true')
    args=parser.parse_args()
    if sys.version_info<(3,11):
        raise RuntimeError('Python 3.11+ is required.')
    target=Path(args.config).resolve()
    if not target.exists():
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/'config.example.json',target)
        print('Created configuration:',target)
        print('Edit this JSON with your own WeChat sources, model API key and Tencent Docs token. No existing configuration was replaced.')
    try:
        raw_config=json.loads(target.read_text(encoding='utf-8-sig'))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f'Invalid JSON at line {exc.lineno}, column {exc.colno}. Use / in Windows paths.') from None
    print('Python environment:',sys.executable,flush=True)
    requirements=ROOT/'requirements.txt'
    signature=hashlib.sha256((str(sys.executable)+requirements.read_text()).encode()).hexdigest()
    marker=ROOT/'data'/'runtime'/f'dependencies-{signature}.ok'
    if args.setup or not marker.exists():
        run([sys.executable,'-m','pip','install','-r',str(requirements)])
        marker.parent.mkdir(parents=True,exist_ok=True);marker.write_text('installed')
    npm=shutil.which('npm.cmd' if os.name=='nt' else 'npm')
    built=ROOT/'frontend'/'dist'/'index.html'
    inputs=list((ROOT/'frontend'/'src').rglob('*'))+[ROOT/'frontend'/'package-lock.json',ROOT/'frontend'/'index.html',ROOT/'frontend'/'vite.config.js']
    outdated=not built.exists() or any(p.is_file() and p.stat().st_mtime>built.stat().st_mtime for p in inputs)
    if args.setup or outdated:
        if not npm: raise RuntimeError('Install Node.js 22.12+ LTS, then reopen this launcher.')
        run([npm,'--prefix','frontend','ci'])
        run([npm,'--prefix','frontend','run','build'])
    run([sys.executable,'-m','internship_agent','--config',str(target),'check-config'])
    if not args.setup:
        port=raw_config.get('app',{}).get('web_port',8765)
        address=f'http://127.0.0.1:{port}'
        try:
            request=urllib.request.Request(address+'/api/health',headers={'X-Internship-Client':'1'})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=2) as response:
                health=json.load(response)
            same_config=os.path.normcase(str(Path(health.get('config_path','')).resolve()))==os.path.normcase(str(target))
            if health.get('application')=='internship-agent' and same_config:
                print('Already running:',address,flush=True)
                if raw_config.get('app',{}).get('open_browser',True):webbrowser.open(address)
                return
        except (OSError,ValueError):
            pass
        print('Opening '+address+' . Keep this window open.',flush=True)
        run([sys.executable,'-m','internship_agent','--config',str(target),'web'])
    else:
        print('Setup complete. Edit the configuration, then run start_web.bat.')

if __name__=='__main__':
    try: main()
    except (RuntimeError,OSError,subprocess.CalledProcessError) as exc:
        print('Setup/start failed:',exc)
        sys.exit(1)
