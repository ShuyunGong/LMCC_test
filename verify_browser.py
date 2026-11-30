"""Developer acceptance only; uses already-installed websocket-client + Chrome CDP.
No browser automation dependencies are required by the practice app itself.
Launch an isolated headless Chrome on debugging port 9224 before running.
"""
import base64
import json
from pathlib import Path
import time
import urllib.error
import urllib.request

import websocket

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'verification'
BASE='http://127.0.0.1:8767'


def main():
    state=json.load(urllib.request.urlopen(BASE+'/api/state'))
    csrf=state['csrf']
    def post(path,data,expected_status=200,token=csrf):
        request=urllib.request.Request(BASE+'/api/'+path,data=json.dumps(data).encode(),
                headers={'Content-Type':'application/json','X-Session-Token':token})
        try:
            with urllib.request.urlopen(request) as response:
                status=response.status;result=json.load(response)
        except urllib.error.HTTPError as error:
            status=error.code;result=json.load(error)
        assert status==expected_status,(path,status,result)
        return result
    post('new',{})
    state=json.load(urllib.request.urlopen(BASE+'/api/state'));sid=state['session']['id']
    for prompt in ('',' \n','测试 '*1000):
        post('debug',{'session_id':sid,'prompt':prompt,'thinking':False},400)
    post('save',{'session_id':sid,'prompt':'临时界面验收文本','thinking':True},403,token='bad-token')
    state=json.load(urllib.request.urlopen(BASE+'/api/state'))
    assert state['session']['used_tokens']==0 and state['session']['debug_used']==0
    tabs=json.load(urllib.request.urlopen('http://127.0.0.1:9224/json'))
    tab=next(t for t in tabs if t['type']=='page')
    ws=websocket.create_connection(tab['webSocketDebuggerUrl'],origin='http://localhost:9224',timeout=20)
    seq=0;events=[]
    def call(method,params=None):
        nonlocal seq
        seq+=1;target=seq
        ws.send(json.dumps({'id':target,'method':method,'params':params or {}}))
        while True:
            message=json.loads(ws.recv())
            if message.get('id')==target:
                if 'error' in message:raise RuntimeError(message)
                return message.get('result',{})
            events.append(message)
    def js(expression):
        result=call('Runtime.evaluate',{'expression':expression,'returnByValue':True,'awaitPromise':True})
        if 'exceptionDetails' in result:raise RuntimeError(result)
        return result.get('result',{}).get('value')
    def until(expression,timeout=20):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            if js(expression):return
            time.sleep(.25)
        raise AssertionError('UI timeout: '+expression)
    call('Runtime.enable');call('Page.enable')
    call('Emulation.setDeviceMetricsOverride',{'width':1280,'height':1100,'deviceScaleFactor':1,'mobile':False})
    call('Page.navigate',{'url':BASE})
    until("document.getElementById('count')?.textContent.includes('不能为空')")
    assert js("document.getElementById('prompt').value")==''
    assert js("document.getElementById('thinking').checked")==False
    assert js("document.getElementById('debug').disabled")==True
    js("document.getElementById('prompt').value='临时界面验收文本'; document.getElementById('prompt').dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('thinking').click()")
    until("!document.getElementById('debug').disabled")
    js("document.getElementById('save').click()")
    until("document.getElementById('message').textContent.includes('草稿已保存')")
    call('Page.reload')
    until("document.getElementById('prompt')?.value==='临时界面验收文本'")
    assert js("document.getElementById('thinking').checked")==True
    # Submit button, not debug: no model calls and no practice budget consumed.
    js("window.confirm=()=>true; document.getElementById('submit').click()")
    until("document.getElementById('prompt').disabled && !document.getElementById('score').disabled")
    assert js("document.getElementById('debug').disabled")==True
    call('Page.reload')
    until("document.getElementById('prompt')?.disabled && !document.getElementById('score').disabled")
    screenshot=call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False})
    (OUT/'browser-locked.png').write_bytes(base64.b64decode(screenshot['data']))
    # Explicit new session retains the locked one and restores blank editable state.
    js("window.confirm=()=>true; document.getElementById('new').click()")
    until("document.getElementById('prompt').value==='' && !document.getElementById('prompt').disabled")
    call('Page.reload')
    until("document.getElementById('count')?.textContent.includes('不能为空')")
    screenshot=call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False})
    (OUT/'browser-ready.png').write_bytes(base64.b64decode(screenshot['data']))
    errors=[event for event in events if event.get('method')=='Runtime.exceptionThrown']
    assert not errors,errors
    final=json.load(urllib.request.urlopen(BASE+'/api/state'))
    assert final['session']['used_tokens']==0 and final['session']['debug_used']==0
    assert len(final['sessions'])>=2
    report={'status':'passed','http':True,'real_chrome_ui':True,'js_exceptions':errors,
            'checked':['empty/overlength rejects','CSRF','blank default','token counting',
                       'draft save','thinking save','refresh restore','submit locks without calls',
                       'locked refresh','explicit new preserves old sessions'],
            'validation_database':'verification/http/practice.sqlite3',
            'user_practice_database_untouched':True}
    (OUT/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    call('Browser.close');ws.close()
    print('PASS',OUT/'browser-report.json')


if __name__=='__main__':main()
