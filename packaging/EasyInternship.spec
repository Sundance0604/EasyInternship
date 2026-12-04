# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import ssl
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
datas = [(str(ROOT / 'frontend' / 'dist'), 'frontend/dist'),
         (str(ROOT / 'config.example.json'), '.')]
binaries = []
# Some managed Python distributions require this public CA policy resource in
# SSLContext.__new__. Preserve it alongside frozen ssl.py; do not bypass it.
runtime_ca = Path(ssl.__file__).with_name('codex-rejected-cas.pem')
if runtime_ca.is_file():
    datas.append((str(runtime_ca), '.'))
hiddenimports = ['uvicorn.loops.asyncio', 'uvicorn.protocols.http.h11_impl',
                 'uvicorn.lifespan.on', 'win32crypt', 'win32api', 'pythoncom', 'pywintypes',
                 'lz4.block', 'zstandard', 'cryptography', 'wechatauto', 'DrissionPage',
                 'jsonschema_specifications', 'internship_agent.web.api',
                 'internship_agent.tencent_docs.mcp']
for package in ['DrissionPage', 'tzdata', 'jsonschema_specifications', 'certifi', 'wechatauto']:
    datas += collect_data_files(package, include_py_files=False)
    binaries += collect_dynamic_libs(package)
for package in ['comtypes', 'winrt', 'DrissionPage']:
    hiddenimports += collect_submodules(package)
datas += copy_metadata('wechatauto-replica')

a = Analysis([str(ROOT / 'scripts' / 'desktop_entry.py')], pathex=[str(ROOT)],
    binaries=binaries, datas=datas, hiddenimports=hiddenimports,
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['pytest', 'PyInstaller', 'internship_agent.mail', 'internship_agent.resume',
              'internship_agent.services.controller', 'internship_agent.storage.job_repository'],
    noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='EasyInternship',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True,
    disable_windowed_traceback=False, argv_emulation=False, target_arch=None,
    codesign_identity=None, entitlements_file=None)
