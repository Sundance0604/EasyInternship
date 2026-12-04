"""Validate local CA configuration without weakening TLS verification."""
import os
from pathlib import Path
import ssl
import certifi


class EnvironmentSetupError(RuntimeError):
    pass


def runtime_ca_file():
    code = getattr(ssl.SSLContext.__new__, '__code__', None)
    if code and 'codex-rejected-cas.pem' in code.co_consts:
        return Path(ssl.__file__).with_name('codex-rejected-cas.pem')
    return None


def tls_context():
    runtime_ca = runtime_ca_file()
    if runtime_ca is not None and not runtime_ca.is_file():
        raise EnvironmentSetupError('程序缺少 SSL 运行时证书资源，请用完整的最新版 EXE 替换。')
    cafile, capath = os.getenv('SSL_CERT_FILE'), os.getenv('SSL_CERT_DIR')
    if cafile:
        if not Path(cafile).is_file():
            raise EnvironmentSetupError('SSL_CERT_FILE 指向的证书文件不存在；请修正或清除该环境变量，再重启程序。')
        return ssl.create_default_context(cafile=cafile)
    if capath:
        if not Path(capath).is_dir():
            raise EnvironmentSetupError('SSL_CERT_DIR 指向的证书目录不存在；请修正或清除该环境变量，再重启程序。')
        return ssl.create_default_context(capath=capath)
    if not Path(certifi.where()).is_file():
        raise EnvironmentSetupError('程序内置的 CA 证书文件缺失，请重新完整解压最新版程序。')
    return ssl.create_default_context(cafile=certifi.where())
