"""Download only required files from the official Qwen repository; never modify IDE."""
import hashlib
import json
import os
from pathlib import Path
import urllib.request
from settings import model_directory

ROOT = Path(__file__).resolve().parent
MODEL = model_directory()
DEFAULT_REVISION = 'c1899de289a04d12100db370d81485cdf75e47ca'
FILES = ['config.json', 'generation_config.json', 'tokenizer.json',
         'tokenizer_config.json', 'vocab.json', 'merges.txt', 'model.safetensors', 'LICENSE', 'README.md']


def download():
    MODEL.mkdir(parents=True, exist_ok=True)
    manifest_path = MODEL / 'download-manifest.json'
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        revision = manifest['revision']
    else:
        revision = DEFAULT_REVISION
        manifest = {'repo': 'Qwen/Qwen3-0.6B', 'revision': revision, 'files': {}}
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print('Official repository: Qwen/Qwen3-0.6B; revision:', revision, flush=True)
    for name in FILES:
        target = MODEL / name
        record = manifest['files'].get(name)
        if target.exists():
            digest = hashlib.file_digest(target.open('rb'), 'sha256').hexdigest()
            if record and record['sha256'] == digest:
                print('Verified, reuse:', name, flush=True)
                continue
            # Verify an existing untracked file against the pinned official revision before reusing.
            url = f'https://huggingface.co/Qwen/Qwen3-0.6B/resolve/{revision}/{name}'
            with urllib.request.urlopen(urllib.request.Request(url, method='HEAD'), timeout=60) as response:
                expected = response.headers.get('x-linked-etag', response.headers.get('etag', '')).strip('"')
            if len(expected) == 64 and expected == digest:
                manifest['files'][name] = {'sha256': digest, 'bytes': target.stat().st_size}
                manifest_path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
                continue
            raise RuntimeError(f'Existing file has no verifiable matching manifest: {target}. Keep it and select a separate model directory in model_setup.py.')
        url = f'https://huggingface.co/Qwen/Qwen3-0.6B/resolve/{revision}/{name}'
        part = MODEL / (name + '.part')
        offset = part.stat().st_size if part.exists() else 0
        request = urllib.request.Request(url, headers={'Range': f'bytes={offset}-'} if offset else {})
        print('Downloading:', name, 'resume offset:', offset, flush=True)
        with urllib.request.urlopen(request, timeout=120) as response:
            append = offset > 0 and response.status == 206
            if append and not response.headers.get('Content-Range', '').startswith(f'bytes {offset}-'):
                raise RuntimeError('Invalid resume range')
            total = int(response.headers.get('Content-Length', '0')) + (offset if append else 0)
            written = offset if append else 0
            mark = written
            with part.open('ab' if append else 'wb') as output:
                while chunk := response.read(4 * 1024 * 1024):
                    output.write(chunk)
                    written += len(chunk)
                    if written - mark >= 100 * 1024 * 1024:
                        print(name, written, '/', total, 'bytes', flush=True)
                        mark = written
            if total and written != total:
                raise RuntimeError('Incomplete transfer; rerun to resume')
        with part.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        part.replace(target)
        manifest['files'][name] = {'sha256': digest, 'bytes': target.stat().st_size}
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print('Model ready:', MODEL, flush=True)


if __name__ == '__main__':
    download()
