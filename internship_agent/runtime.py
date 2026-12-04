"""Separate bundled read-only assets from persistent user configuration."""
from pathlib import Path
import sys


def resource_root():
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[1]


def default_config_path():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / 'config.json'
    return resource_root() / 'config.json'
