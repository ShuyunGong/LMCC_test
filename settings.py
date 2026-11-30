"""Portable host paths. These settings never change exam or scoring rules."""
import os
from pathlib import Path
import shutil

PROJECT_ROOT = Path(__file__).resolve().parent


def project_path(value):
    path = Path(value).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def model_directory():
    return project_path(os.environ.get('LMCC_MODEL_DIR') or 'models/Qwen3-0.6B')


def credentials_file():
    return project_path(os.environ.get('LMCC_KEY_FILE') or 'key.env')


def browser_executable():
    if os.environ.get('LMCC_BROWSER_PATH'):
        return project_path(os.environ['LMCC_BROWSER_PATH'])
    for name in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'msedge', 'chrome'):
        found = shutil.which(name)
        if found:
            return Path(found)
    candidates = [
        Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe',
        Path(os.environ.get('LOCALAPPDATA', '~')).expanduser() / 'Google/Chrome/Application/chrome.exe',
        Path(os.environ.get('PROGRAMFILES(X86)', 'C:/Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe',
        Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
    ]
    return next((path for path in candidates if path.is_file()), Path('chrome'))


def docker_executable():
    if os.environ.get('LMCC_DOCKER_PATH'):
        return str(project_path(os.environ['LMCC_DOCKER_PATH']))
    found = shutil.which('docker')
    if found:
        return found
    bundled = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Docker/Docker/resources/bin/docker.exe'
    return str(bundled) if bundled.is_file() else 'docker'
