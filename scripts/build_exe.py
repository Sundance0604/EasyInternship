"""Reproducible Windows build with an explicit, credential-free release allowlist."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def run(command):
    subprocess.run(command, cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--skip-frontend', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'win32' or sys.maxsize <= 2**32:
        raise RuntimeError('Build this Windows x64 executable on 64-bit Windows.')
    template = json.loads((ROOT/'config.example.json').read_text(encoding='utf-8-sig'))
    if template['llm']['api_key'] or template['tencent_docs']['token']:
        raise RuntimeError('Public configuration template must not contain credentials.')
    try:
        importlib.metadata.version('pyinstaller')
    except importlib.metadata.PackageNotFoundError:
        run([sys.executable, '-m', 'pip', 'install', '-r', 'requirements-build.txt'])
    if not args.skip_frontend:
        npm = shutil.which('npm.cmd')
        if not npm: raise RuntimeError('Node.js is required on the build machine only.')
        run([npm, '--prefix', 'frontend', 'ci'])
        run([npm, '--prefix', 'frontend', 'run', 'build'])
    run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
         '--distpath', str(ROOT/'dist'), '--workpath', str(ROOT/'build'/'pyinstaller'),
         str(ROOT/'packaging'/'EasyInternship.spec')])
    exe = ROOT/'dist'/'EasyInternship.exe'
    # This starts only an offline dependency check, never the server or a collection task.
    run([str(exe), '--check-runtime'])
    version = tomllib.loads((ROOT/'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
    archive = exe.parent/f'EasyInternship-v{version}-windows-x64.zip'
    readme = ('EasyInternship 微信固收研报工作台\n\n'
        '解压后双击 EasyInternship.exe，浏览器会自动打开本地工作台。\n'
        '无需安装 Python、Node.js、Codex 或 WorkBuddy。\n'
        '请保持启动窗口打开；关闭窗口或按 Ctrl+C 停止。\n'
        '首次启动自动创建 config.json，在页面填写来源和 API 凭证。\n'
        '需要兼容的本机微信数据库、Chrome/Edge 和网络。\n'
        'config.json 和 data/ 包含个人凭证和记录，不要上传或转发。\n'
        '升级时替换 EXE 即可；保留 config.json 和 data/。\n'
        '若程序目录不可写，默认使用 %LOCALAPPDATA%/EasyInternship。\n'
        '高级参数：--config PATH --port 8766 --no-browser --check-runtime\n')
    readme += '排查错误：在网页点击“检查本机环境”和“导出诊断日志”；也可执行 EasyInternship.exe --export-diagnostics。\n诊断包可交给 AI 排查，默认不含密钥、微信正文或数据库。\n'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as output:
        output.write(exe, 'EasyInternship.exe')
        output.write(ROOT/'config.example.json', 'config.example.json')
        output.write(ROOT/'LICENSE', 'LICENSE')
        output.writestr('使用说明.txt', readme)
    sums = exe.parent/'SHA256SUMS.txt'
    sums.write_text(''.join(hashlib.file_digest(p.open('rb'), 'sha256').hexdigest()+'  '+p.name+'\n'
                            for p in (exe, archive)), encoding='ascii')
    print('Release archive:', archive)


if __name__ == '__main__':
    main()
