"""Real installed Chrome, CDP. Used by trusted post-submission grader only."""
import json
from pathlib import Path
import subprocess
import time
import urllib.request

from settings import browser_executable

CHROME = browser_executable()


class PageError(RuntimeError):
    """Candidate DOM/code failure; distinguish from transport/browser infrastructure failure."""


class Browser:
    def __init__(self, profile):
        import websocket
        profile = Path(profile)
        profile.mkdir(parents=True, exist_ok=True)
        self.process = subprocess.Popen([str(CHROME), '--headless=new', '--disable-gpu', '--no-first-run',
             '--no-default-browser-check', '--disable-background-networking', '--disable-component-update',
             '--disable-sync', '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',
             '--remote-allow-origins=http://localhost', '--user-data-dir=' + str(profile), 'about:blank'],
             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic()+25
        while time.monotonic() < deadline:
            try:
                port = int((profile / 'DevToolsActivePort').read_text().splitlines()[0])
                info = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/version', timeout=2))
                self.ws = websocket.create_connection(info['webSocketDebuggerUrl'], origin='http://localhost', timeout=12)
                self.seq = 0
                self.extra_origins = set()
                return
            except Exception:
                time.sleep(.15)
        self.close()
        raise RuntimeError('本机Chrome启动失败；作品保持锁定，评分故障不记作0分。')

    def call(self, method, params=None, session=None):
        self.seq += 1
        target = self.seq
        payload = {'id': target, 'method': method, 'params': params or {}}
        if session: payload['sessionId'] = session
        self.ws.send(json.dumps(payload))
        while True:
            response = json.loads(self.ws.recv())
            if response.get('method') == 'Fetch.requestPaused':
                request = response['params']
                self.seq += 1
                allowed = any(request['request']['url'].startswith(origin + '/') for origin in ({self.allowed_origin}|self.extra_origins))
                self.ws.send(json.dumps({'id': self.seq, 'sessionId': response['sessionId'],
                    'method': 'Fetch.continueRequest' if allowed else 'Fetch.failRequest',
                    'params': {'requestId': request['requestId'], **({} if allowed else {'errorReason': 'BlockedByClient'})}}))
            if response.get('id') == target:
                if 'error' in response:
                    raise RuntimeError('浏览器操作失败：' + response['error'].get('message', 'CDP'))
                return response.get('result', {})

    def page(self, origin):
        self.allowed_origin = origin
        context = self.call('Target.createBrowserContext')['browserContextId']
        target = self.call('Target.createTarget', {'url': 'about:blank', 'browserContextId': context})['targetId']
        session = self.call('Target.attachToTarget', {'targetId': target, 'flatten': True})['sessionId']
        self.call('Page.enable', session=session)
        self.call('Runtime.enable', session=session)
        self.call('Fetch.enable', {'patterns': [{'urlPattern':'http*','requestStage':'Request'}]}, session)
        self.call('Emulation.setDeviceMetricsOverride', {'width':1280,'height':1000,'deviceScaleFactor':1,'mobile':False}, session)
        return context, session

    def js(self, session, expression):
        result = self.call('Runtime.evaluate', {'expression': expression, 'returnByValue': True, 'awaitPromise': True}, session)
        if 'exceptionDetails' in result:
            raise PageError('页面控件操作失败或缺失。')
        return result.get('result', {}).get('value')

    def navigate(self, session, url):
        self.call('Page.navigate', {'url': url}, session)
        deadline = time.monotonic()+8
        while time.monotonic() < deadline:
            if self.js(session, 'document.readyState==="complete" && !!document.querySelector(".new-todo")'):
                return
            time.sleep(.05)
        raise PageError('页面加载超时或缺少.new-todo。')

    def close(self):
        if hasattr(self, 'ws'):
            try: self.call('Browser.close')
            except Exception: pass
            self.ws.close()
        if hasattr(self, 'process'):
            try: self.process.wait(timeout=5)
            except subprocess.TimeoutExpired: self.process.terminate()
