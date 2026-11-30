"""Dedicated origin for each session. No API route, CORS, credentials or directory listing."""
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import threading
from urllib.parse import unquote, urlsplit

from .sandbox import safe_path


class Preview:
    def __init__(self, root, port=0, capability=None):
        self.root = Path(root)
        self.capability = capability or secrets.token_urlsafe(24)
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get('Host') != f'127.0.0.1:{owner.port}':
                    self.send_error(403)
                    return
                path = unquote(urlsplit(self.path).path)
                prefix = '/' + owner.capability + '/'
                if not path.startswith(prefix):
                    self.send_error(404)
                    return
                name = path[len(prefix):] or 'index.html'
                try:
                    target = safe_path(owner.root, name)
                    if target.stat().st_size > 262144:
                        raise ValueError()
                    data = target.read_bytes()
                except Exception:
                    self.send_error(404)
                    return
                mime = mimetypes.guess_type(name)[0] or 'application/octet-stream'
                if name.endswith('.js'): mime = 'text/javascript'
                self.send_response(200)
                self.send_header('Content-Type', mime + ('; charset=utf-8' if mime.startswith('text/') else ''))
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'none'; worker-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
                self.end_headers()
                try: self.wfile.write(data)
                except OSError: pass

            def log_message(self, *args): pass
        self.server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_port
        self.url = f'http://127.0.0.1:{self.port}/{self.capability}/index.html'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
