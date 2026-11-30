"""Developer/offline resource preparation. Never reads API credentials."""
import hashlib
import json
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parent
REV = 'ff43b02e59dfa604386bb382034b2cd07c2bcd8a'


def fetch(url, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with urllib.request.urlopen(url, timeout=90) as response:
            path.write_bytes(response.read())
    return {'url': url, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def main():
    base = f'https://raw.githubusercontent.com/tastejs/todomvc/{REV}/'
    upstream = ROOT / 'q3' / 'upstream'
    names = ['index.html', 'package.json'] + ['src/' + n + '.js' for n in
             ('app', 'controller', 'helpers', 'model', 'store', 'template', 'view')]
    manifest = {'revision': REV, 'files': {}}
    for name in names:
        manifest['files'][name] = fetch(base + 'examples/javascript-es5/' + name, upstream / name)
    manifest['files']['license.md'] = fetch(base + 'license.md', upstream / 'license.md')
    (upstream / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    for package, version, filename in [('todomvc-app-css', '2.4.2', 'index.css'),
                                        ('todomvc-common', '1.0.5', 'base.css')]:
        manifest['files'][package] = fetch(f'https://cdn.jsdelivr.net/npm/{package}@{version}/{filename}',
                                          ROOT / 'q3' / 'offline' / (package + '.css'))
    api = 'https://huggingface.co/api/models/Qwen/Qwen3.5-35B-A3B'
    tok = ROOT / 'q3' / 'tokenizer'
    if (tok / 'manifest.json').exists():
        revision = json.loads((tok / 'manifest.json').read_text(encoding='utf-8'))['revision']
    else:
        revision = '59d61f3ce65a6d9863b86d2e96597125219dc754'
    token_manifest = {'repository': 'Qwen/Qwen3.5-35B-A3B', 'revision': revision, 'files': {}}
    for name in ('tokenizer.json', 'tokenizer_config.json', 'chat_template.jinja', 'LICENSE'):
        token_manifest['files'][name] = fetch(f'https://huggingface.co/Qwen/Qwen3.5-35B-A3B/resolve/{revision}/{name}', tok / name)
    (tok / 'manifest.json').write_text(json.dumps(token_manifest, indent=2), encoding='utf-8')
    (upstream / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print('Pinned upstream sources prepared. No credentials accessed.')


if __name__ == '__main__':
    main()
