"""Loopback-only browser app, Python standard library HTTP + SQLite."""
import argparse
import json
import os
from pathlib import Path
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from engine import Engine
from service import ROOT, RuleError, Service
from q2.service import Q2Service
from q3.service import Q3Service


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--page', choices=('/', '/q2', '/q3'), default='/')
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'records')
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    # OS releases this lock after crashes. Prevent two processes using one session store.
    lock_file = (args.data_dir / 'server.lock').open('a+b')
    lock_file.seek(0)
    lock_file.write(b'0')
    lock_file.flush()
    lock_file.seek(0)
    if os.name == 'nt':
        import msvcrt
        try:
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise SystemExit('同一记录目录已有后端在运行。若刚更新项目，请等待评测结束后关闭原启动窗口并重启；否则请打开已有页面。')
    print('正在校验本地模型、加载分词器。不会下载或修改 IDE。', flush=True)
    # Do not inherit a flag that hides OpenMP conflicts from a shell profile.
    os.environ.pop('KMP_DUPLICATE_LIB_OK', None)
    engine = Engine()
    service = Service(engine, args.data_dir / 'practice.sqlite3')
    q2 = Q2Service(engine, args.data_dir / 'q2')
    q3 = Q3Service(args.data_dir / 'q3')
    actions = threading.RLock()
    (args.data_dir / 'runtime.json').write_text(json.dumps(engine.identity, ensure_ascii=False, indent=2), encoding='utf-8')
    csrf = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def valid_host(self):
            return self.headers.get('Host') in (f'127.0.0.1:{args.port}', f'localhost:{args.port}')

        def send(self, status, body, content_type='application/json; charset=utf-8'):
            raw = (json.dumps(body, ensure_ascii=False).encode() if content_type.startswith('application/json')
                   else body if isinstance(body, bytes) else body.encode())
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; frame-src http://127.0.0.1:*; frame-ancestors 'none'")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def do_GET(self):
            if not self.valid_host():
                return self.send(403, {'error': '仅允许本机页面访问。'})
            if self.path == '/api/state':
                return self.send(200, {**service.view(), 'csrf': csrf})
            if self.path == '/api/q2/state':
                return self.send(200, {**q2.view(), 'csrf': csrf})
            if self.path == '/api/q3/state':
                return self.send(200, {**q3.view(), 'csrf': csrf})
            routes = {'/': ('index.html', 'text/html; charset=utf-8'),
                      '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                      '/q2': ('q2.html', 'text/html; charset=utf-8'),
                      '/q2/': ('q2.html', 'text/html; charset=utf-8'),
                      '/q2.js': ('q2.js', 'text/javascript; charset=utf-8'),
                      '/q2.css': ('q2.css', 'text/css; charset=utf-8'),
                      '/q3': ('q3.html', 'text/html; charset=utf-8'),
                      '/q3/': ('q3.html', 'text/html; charset=utf-8'),
                      '/q3.js': ('q3.js', 'text/javascript; charset=utf-8'),
                      '/q3.css': ('q3.css', 'text/css; charset=utf-8'),
                      '/style.css': ('style.css', 'text/css; charset=utf-8')}
            if self.path in routes:
                name, mime = routes[self.path]
                return self.send(200, (ROOT / 'web' / name).read_bytes(), mime)
            self.send(404, {'error': '未找到。'})

        def do_POST(self):
            if not self.valid_host() or self.headers.get('X-Session-Token') != csrf:
                return self.send(403, {'error': '页面验证失败，请刷新本机页面。'})
            origin = self.headers.get('Origin')
            if origin and origin not in (f'http://127.0.0.1:{args.port}', f'http://localhost:{args.port}'):
                return self.send(403, {'error': '来源无效。'})
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 1_000_000:
                    raise RuleError('请求大小不正确。')
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise RuleError('请求格式不正确。')
                sid = data.get('session_id')
                if self.path.startswith('/api/q3/'):
                    operation = self.path.removeprefix('/api/q3/')
                    if operation == 'new':
                        result = {'session_id': q3.new()}
                    elif operation == 'select':
                        q3.select(sid)
                        result = {'message': '已切换第三题历史场次，原截止时间和用量保持。'}
                    elif operation == 'chat':
                        q3.chat(sid, data.get('message'))
                        result = {'message': '消息已发送；正在实际调用模型。'}
                    elif operation == 'submit':
                        q3.submit(sid)
                        result = {'message': '作品已锁定，自动运行公开测试，不能继续修改。'}
                    else:
                        return self.send(404, {'error': '未知第三题操作。'})
                elif self.path.startswith('/api/q2/'):
                    with actions:
                        operation = self.path.removeprefix('/api/q2/')
                        if operation == 'save':
                            q2.save(sid, data.get('files'))
                            result = {'message': '第二题文件已保存；修改后旧训练会标为旧版本。'}
                        elif operation == 'upload':
                            q2.upload(sid, data.get('name'), data.get('base64'))
                            result = {'message': 'UTF-8文件已上传，字节内容保留。'}
                        elif operation in ('check', 'function', 'preview', 'train'):
                            if operation == 'train' and service.view()['running']:
                                raise RuleError('第一题模型评测进行中，请完成后再启动第二题训练。这是本机内存协调措施。')
                            result = {'job_id': q2.start(sid, operation)}
                        elif operation == 'submission-preview':
                            result = q2.submission_preview(sid, data.get('job_id'))
                        elif operation == 'submit':
                            q2.submit(sid, data.get('job_id'), data.get('review_token'))
                            result = {'message': '第二题当前三份文件、参数、清洗数据和同一LoRA版本已锁定。官方隐藏40分仍未知。'}
                        elif operation == 'new':
                            result = {'session_id': q2.new()}
                        elif operation == 'select':
                            q2.select(sid)
                            result = {'message': '已切换第二题历史练习。'}
                        else:
                            return self.send(404, {'error': '未知第二题操作。'})
                elif self.path == '/api/count':
                    result = service.count(data.get('prompt', ''))
                elif self.path == '/api/save':
                    service.save(sid, data.get('prompt'), data.get('thinking'))
                    result = {'message': '草稿已保存，不消耗次数或 Token。'}
                elif self.path == '/api/debug':
                    with actions:
                        if q2.busy():
                            raise RuleError('第二题任务进行中，请完成后再运行第一题模型评测。')
                        result = {'job_id': service.start(sid, 'debug', data.get('prompt'), data.get('thinking'))}
                elif self.path == '/api/submit':
                    service.submit(sid, data.get('prompt'), data.get('thinking'))
                    result = {'message': '最终提交已锁定，本操作未调用模型。'}
                elif self.path == '/api/score':
                    with actions:
                        if q2.busy():
                            raise RuleError('第二题任务进行中，请完成后再运行第一题模型评测。')
                        result = {'job_id': service.start(sid, 'score')}
                elif self.path == '/api/new':
                    result = {'session_id': service.new_session()}
                elif self.path == '/api/select':
                    service.select(sid)
                    result = {'message': '已切换历史会话。'}
                else:
                    return self.send(404, {'error': '未知操作。'})
                self.send(200, result)
            except (RuleError, ValueError, TypeError, KeyError) as exc:
                self.send(400, {'error': str(exc)})
            except Exception as exc:
                self.send(500, {'error': '第三题后端故障，请保留记录；错误详情已隐藏。'} if self.path.startswith('/api/q3/') else
                          {'error': f'后端故障，请保留记录：{type(exc).__name__}: {exc}'})

        def log_message(self, fmt, *values):
            # Polling is frequent; keep console useful.
            if len(values) > 1 and str(values[1]) not in ('200', '304'):
                super().log_message(fmt, *values)

    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.daemon_threads = True
    print(f'已启动：http://127.0.0.1:{args.port} ；关闭窗口或 Ctrl+C 停止。', flush=True)
    print('评测时请等待完成后再停止。中断的在途用量未知会暂停会话。', flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(f'http://127.0.0.1:{args.port}{args.page}')).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('服务已停止。状态已保留。', flush=True)
    finally:
        q2.close()
        q3.close()
        server.server_close()
        lock_file.close()


if __name__ == '__main__':
    main()
