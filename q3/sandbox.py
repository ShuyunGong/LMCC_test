"""Actual Linux isolation; no host shell evaluation and no secret environment."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import threading
import time
import uuid

from .config import LOCAL
from settings import docker_executable

DOCKER = docker_executable()


def safe_path(root, name, write=False):
    if not isinstance(name, str) or not name or '\\' in name or ':' in name or '\x00' in name:
        raise ValueError('仅允许工作区内的相对路径。')
    path = PurePosixPath(name)
    if path.is_absolute() or any(p in ('.', '..') for p in name.split('/')):
        raise ValueError('路径不可越界。')
    if any(p.casefold() in ('key.env', '.env') for p in path.parts):
        raise ValueError('工作区不提供密钥。')
    if write and not (name == 'index.html' or path.parts[0] in ('src', 'assets')):
        raise ValueError('仅可修改index.html、src/、assets/。')
    target = Path(root).joinpath(*path.parts)
    current = Path(root)
    for part in path.parts:
        current /= part
        if current.is_symlink() or (current.exists() and getattr(current.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('不允许符号链接或重解析点。')
    if not target.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError('路径不可越界。')
    return target


def files(root):
    result = {}
    total = 0
    for path in Path(root).rglob('*'):
        name = path.relative_to(root).as_posix()
        safe_path(root, name)
        if path.is_file():
            if len(result) >= LOCAL['file_count_limit']:
                raise ValueError('文件数量超出本地沙箱限制。')
            size = path.stat().st_size
            total += size
            if size > LOCAL['file_limit'] or total > LOCAL['workspace_limit']:
                raise ValueError('文件超出本地沙箱大小限制。')
            data = path.read_bytes()
            result[name] = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': size,
                            'text': data.decode('utf-8', errors='replace')}
    return result


class Sandbox:
    def __init__(self, root, sid, image=None):
        self.root = Path(root).resolve()
        self.sid = sid
        self.image = image or LOCAL['bash_image']
        self.active = set()
        self.gate = threading.RLock()

    @staticmethod
    def environment():
        return {k: v for k, v in os.environ.items() if k.upper() in
                ('SYSTEMROOT', 'WINDIR', 'PATH', 'TEMP', 'TMP', 'USERPROFILE', 'PROGRAMDATA', 'APPDATA', 'LOCALAPPDATA')}

    @staticmethod
    def availability():
        try:
            result = subprocess.run([DOCKER, 'image', 'inspect', LOCAL['bash_image'], '--format', '{{.Id}}'],
                                    env=Sandbox.environment(), capture_output=True, timeout=12, text=True)
            if result.returncode or not result.stdout.strip().startswith('sha256:'):
                return {'ready': False, 'message': '请启动Docker Desktop（Linux容器），并准备ubuntu:22.04镜像。'}
            return {'ready': True, 'image_id': result.stdout.strip()}
        except Exception:
            return {'ready': False, 'message': 'Docker Desktop尚不可用；禁止回退到宿主机bash。'}

    def stop(self):
        with self.gate:
            names = list(self.active)
        for name in names:
            subprocess.run([DOCKER, 'kill', name], env=self.environment(), capture_output=True, timeout=12)

    def bash(self, command, cancelled=lambda: False):
        if not isinstance(command, str) or not command.strip() or len(command) > 16000:
            raise ValueError('bash命令为空或超出本地长度限制。')
        # User explicitly forbids bulk deletion; shell commands that delete are refused.
        import re
        if re.search(r'(?i)(?:\b(?:rm|rmdir|unlink|shred|remove-item|del|rd)\b|find\b.*-delete)', command):
            raise ValueError('本地练习禁用删除命令；通过write_file修改具体文件。')
        before = files(self.root)
        if cancelled():
            raise ValueError('作品已锁定，工具已停止。')
        name = 'lmcc-q3-' + self.sid[:12] + '-' + uuid.uuid4().hex[:8]
        args = [DOCKER, 'run', '--rm', '--pull', 'never', '--name', name, '--network', 'none', '--read-only',
                '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--pids-limit', str(LOCAL['pids']),
                '--memory', LOCAL['memory'], '--memory-swap', LOCAL['memory'], '--cpus', LOCAL['cpus'],
                '--user', '65534:65534', '--tmpfs', '/tmp:rw,noexec,nosuid,size=16m',
                '--mount', f'type=bind,source={self.root},target=/work,readonly', '-w', '/work']
        for part in ('index.html', 'src', 'assets'):
            args.extend(['--mount', f'type=bind,source={self.root / part},target=/work/{part}'])
        args += [self.image, 'bash', '--noprofile', '--norc', '-c', command]
        with self.gate:
            self.active.add(name)
        process = subprocess.Popen(args, env=self.environment(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        chunks = bytearray()
        overflow = threading.Event()
        def reader():
            while True:
                data = process.stdout.read(4096)
                if not data:
                    break
                if len(chunks) < 131072:
                    chunks.extend(data)
                else:
                    overflow.set()
        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        started = time.monotonic()
        stopped = ''
        try:
            while process.poll() is None:
                if cancelled() or time.monotonic() - started >= 60 or overflow.is_set():
                    stopped = '已锁定/到期' if cancelled() else '60秒超时或输出超限'
                    self.stop()
                    break
                files(self.root)
                time.sleep(.15)
            process.wait(timeout=15)
            thread.join(timeout=2)
            files(self.root)
        except BaseException:
            self.stop()
            raise
        finally:
            with self.gate:
                self.active.discard(name)
        return {'exit_code': process.returncode, 'stopped': stopped,
                'output': bytes(chunks[:LOCAL['tool_output_bytes']]).decode('utf-8', errors='replace'),
                'output_truncated': len(chunks) > LOCAL['tool_output_bytes']}

    def execute(self, name, args, cancelled=lambda: False):
        if cancelled():
            raise ValueError('作品已锁定，工具已停止。')
        if name == 'read_file':
            if set(args) != {'path'}:
                raise ValueError('read_file参数错误。')
            path = safe_path(self.root, args['path'])
            if path.stat().st_size > LOCAL['file_limit']:
                raise ValueError('文件过大。')
            raw = path.read_bytes()
            raw.decode('utf-8')  # Reject binary/invalid text; only truncate at a UTF-8 boundary.
            return {'content': raw[:LOCAL['tool_output_bytes']].decode('utf-8',errors='ignore'),
                    'truncated': len(raw) > LOCAL['tool_output_bytes']}
        if name == 'write_file':
            if set(args) != {'path', 'content'} or not isinstance(args['content'], str):
                raise ValueError('write_file参数错误。')
            target = safe_path(self.root, args['path'], write=True)
            data = args['content'].encode('utf-8')
            if len(data) > LOCAL['file_limit']:
                raise ValueError('文件过大。')
            with self.gate:
                if cancelled():
                    raise ValueError('作品已锁定。')
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            files(self.root)
            return {'written': args['path'], 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        if name == 'bash' and set(args) == {'command'}:
            return self.bash(args['command'], cancelled)
        raise ValueError('仅支持read_file、write_file、bash及其规定参数。')
