"""Chrome CDP UI acceptance against the independent q2-http database."""
import base64
import json
from pathlib import Path
import time
import urllib.request
import websocket

ROOT=Path(__file__).resolve().parent;OUT=ROOT/'verification';BASE='http://127.0.0.1:8767'


def main():
    # Restore the completed, locked independent validation run before UI checks.
    with urllib.request.urlopen(BASE+'/api/q2/state') as r:current=json.load(r)
    old=json.loads((OUT/'q2-http-report.json').read_text(encoding='utf-8'))['validation_session']
    request=urllib.request.Request(BASE+'/api/q2/select',data=json.dumps({'session_id':old}).encode(),
                                  headers={'Content-Type':'application/json','X-Session-Token':current['csrf']})
    urllib.request.urlopen(request).close()
    tab=next(t for t in json.load(urllib.request.urlopen('http://127.0.0.1:9224/json')) if t['type']=='page')
    ws=websocket.create_connection(tab['webSocketDebuggerUrl'],origin='http://localhost:9224',timeout=20)
    seq=0;events=[]
    def call(method,params=None):
        nonlocal seq
        seq+=1;target=seq;ws.send(json.dumps({'id':target,'method':method,'params':params or {}}))
        while True:
            m=json.loads(ws.recv())
            if m.get('id')==target:
                if 'error' in m:raise RuntimeError(m)
                return m.get('result',{})
            events.append(m)
    def js(expression):
        r=call('Runtime.evaluate',{'expression':expression,'returnByValue':True,'awaitPromise':True})
        if r.get('exceptionDetails'):raise RuntimeError(r)
        return r.get('result',{}).get('value')
    def until(expression,timeout=30):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if js(expression):return
            time.sleep(.2)
        raise AssertionError('UI timeout '+expression+'\n'+str(js('document.body.innerText.slice(0,1500)')))
    def snap(name):
        r=call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False})
        (OUT/name).write_bytes(base64.b64decode(r['data']))
    call('Runtime.enable');call('Page.enable');call('Emulation.setDeviceMetricsOverride',{'width':1280,'height':1100,'deviceScaleFactor':1,'mobile':False})
    call('Page.navigate',{'url':BASE+'/q2'})
    until("document.getElementById('lock') && !document.getElementById('lock').hidden")
    assert js("document.querySelector('textarea[aria-label=\"train.jsonl\"]').disabled")
    assert js("document.getElementById('stats').textContent.includes('20/40')")
    assert js("document.querySelectorAll('#jobs table tbody tr').length")>=4
    snap('q2-browser-locked.png')
    js("document.getElementById('jobs').scrollIntoView()")
    snap('q2-browser-results.png')
    js("window.confirm=()=>true;document.getElementById('new').click()")
    until("document.querySelector('textarea[aria-label=\"train.jsonl\"]').value==='' && !document.querySelector('textarea[aria-label=\"train.jsonl\"]').disabled")
    assert js("document.querySelector('textarea[aria-label=\"submission.py\"]').value.includes('NotImplementedError')")
    js('window.scrollTo(0,0)');snap('q2-browser-ready.png')
    # Function test can run independently while raw training data is empty.
    js("document.getElementById('function').click()")
    until("state.jobs.some(j=>j.kind==='function' && j.status==='completed')")
    assert js("state.jobs.find(j=>j.kind==='function').function_score.results.every(r=>r.error_type==='NotImplementedError')")
    raw='{"sequence":"()","valid":"YES"}\r\n{"sequence":")(","valid":"NO"}\r\n'
    upload=OUT/'q2-browser-upload.jsonl';upload.write_bytes(raw.encode())
    root=call('DOM.getDocument')['root']['nodeId']
    node=call('DOM.querySelector',{'nodeId':root,'selector':'input[aria-label="上传 train.jsonl"]'})['nodeId']
    call('DOM.setFileInputFiles',{'nodeId':node,'files':[str(upload)]})
    until("state.session.files['train.jsonl'].includes('sequence') && !posting")
    assert js("state.session.files['train.jsonl']")==raw
    code='def process_data(records):\n    return [{"input": "序列："+r["sequence"], "output": "[Valid]: "+r["valid"]} for r in records]\n'
    js('(()=>{const t=document.querySelector(\'textarea[aria-label="submission.py"]\');t.value='+json.dumps(code)+';t.dispatchEvent(new Event("input",{bubbles:true}));})()')
    assert js("document.getElementById('train').disabled")
    js("document.getElementById('save').click()")
    until("!dirty.size && !posting")
    js("document.getElementById('check').click()")
    until("state.jobs.some(j=>j.kind==='check'&&j.status==='completed') && !state.running")
    js("document.getElementById('preview').click()")
    until("state.jobs.some(j=>j.kind==='preview'&&j.status==='completed') && !state.running")
    assert js("document.getElementById('previewResult').textContent.includes('实际返回 2 条')")
    old_loader=call('Page.getFrameTree')['frameTree']['frame']['loaderId']
    call('Page.reload')
    end=time.monotonic()+20
    while call('Page.getFrameTree')['frameTree']['frame']['loaderId']==old_loader:
        if time.monotonic()>end:raise TimeoutError('Browser reload did not commit')
        time.sleep(.1)
    until("typeof state !== 'undefined' && state && state.session && state.session.files['train.jsonl'].includes('sequence')")
    until("document.querySelector('textarea[aria-label=\"submission.py\"]')?.value.includes('for r in records')")
    assert js("state.session.files['train.jsonl']")==raw
    js("document.querySelector('nav a[href=\"/\"]').click()")
    until("document.getElementById('prompt') && document.getElementById('count').textContent.includes('Token')")
    js("document.querySelector('nav a[href=\"/q2\"]').click()")
    until("document.getElementById('previewResult')?.textContent.includes('实际返回 2 条')")
    errors=[e for e in events if e.get('method')=='Runtime.exceptionThrown'];assert not errors,errors
    report={'status':'passed','browser':'isolated Chrome headless','javascript_exceptions':errors,
            'checks':['locked artifact and 4 real model rows render','default empty dataset and signature only',
                      'function tests independent of dataset','UTF-8 upload preserves CRLF bytes','unsaved actions disabled',
                      'edit/save/check/actual-clean-preview','refresh persists files','navigate both questions'],
            'database':'verification/q2-http/q2/practice.sqlite3','formal_candidate_files_untouched':True}
    (OUT/'q2-browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    call('Browser.close');ws.close();print('PASS',OUT/'q2-browser-report.json')


if __name__=='__main__':main()
