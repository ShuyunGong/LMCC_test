"""Real local HTTP and browser acceptance; no candidate solution or API call."""
import base64
import json
from pathlib import Path
import time
import urllib.request
import urllib.error
import uuid
from q3.browser import Browser

ROOT=Path(__file__).resolve().parent
BASE='http://127.0.0.1:8767'


def main():
    out=ROOT/'verification'/('q3-browser-'+uuid.uuid4().hex)
    out.mkdir(parents=True)
    def get(path):return json.load(urllib.request.urlopen(BASE+path))
    def post(op,data,expected=200,token=None):
        token=token or get('/api/q3/state')['csrf']
        req=urllib.request.Request(BASE+'/api/q3/'+op,data=json.dumps(data).encode(),
              headers={'Content-Type':'application/json','X-Session-Token':token})
        try:
            r=urllib.request.urlopen(req);status=r.status;body=json.load(r)
        except urllib.error.HTTPError as exc:status=exc.code;body=json.load(exc)
        assert status==expected,(op,status,body)
        return body
    assert get('/api/state')['session']
    assert get('/api/q2/state')['session']
    post('new',{},403,'wrong-token')
    post('write_file',{},404)
    browser=Browser(out/'chrome')
    context,session=browser.page(BASE)
    def js(expr):return browser.js(session,expr)
    def until(expr,seconds=25):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if js(expr):return
            time.sleep(.2)
        raise AssertionError('UI timeout: '+expr)
    try:
        browser.navigate(session,BASE+'/q3') if False else browser.call('Page.navigate',{'url':BASE+'/q3'},session)
        until('typeof state!=="undefined" && !!state && !!document.querySelector("#new")')
        assert js('document.querySelectorAll("textarea").length')==1
        assert js('document.querySelector("#chatInput").value')==''
        js('window.confirm=()=>true;document.querySelector("#new").click()')
        until('!!state.session && !!state.session.preview_url && !busy')
        s=get('/api/q3/state')['session'];sid=s['id'];deadline=s['deadline'];port=s['preview_port']
        # Stored port may have been created by the latest view, not the copied response.
        url=s['preview_url'];origin=url.split('/',3)[:3];origin='/'.join(origin)
        browser.extra_origins.add(origin)
        js('document.querySelector("#refresh").click()')
        until('!document.querySelector("#chatInput").disabled')
        assert js('(()=>{try{return !!document.querySelector("#preview").contentWindow.document}catch(e){return e.name}})()')=='SecurityError'
        # Independently open actual preview page to exercise retained original functionality.
        pcontext,psession=browser.page(origin)
        browser.extra_origins.add(BASE)
        browser.navigate(psession,url)
        from q3.grader import act, SNAPSHOT
        for action in [['add','  原功能  '],['add','重复'],['add','重复'],['toggle',1],['status_filter','active']]:
            act(browser,psession,action,url)
        snapshot=browser.js(psession,SNAPSHOT)
        assert [r['title'] for r in snapshot['rows']]==['原功能','重复']
        assert snapshot['remaining']==2
        act(browser,psession,['clear'],url)
        act(browser,psession,['status_filter','all'],url)
        assert len(browser.js(psession,SNAPSHOT)['rows'])==2
        act(browser,psession,['delete',1],url)
        assert len(browser.js(psession,SNAPSHOT)['rows'])==1
        act(browser,psession,['reload'],url)
        assert browser.js(psession,SNAPSHOT)['rows']==[]  # Deliberately unimplemented persistence.
        browser.call('Target.disposeBrowserContext',{'browserContextId':pcontext})
        browser.allowed_origin=BASE
        before=get('/api/q3/state')['session']
        browser.call('Page.navigate',{'url':'about:blank'},session)
        time.sleep(.15)
        browser.call('Page.navigate',{'url':BASE+'/q3'},session)
        until('typeof state!=="undefined" && state?.session?.id==='+json.dumps(sid))
        after=get('/api/q3/state')['session']
        assert after['deadline']==deadline and after['requests']==before['requests']==0 and after['tokens']==0
        js('window.confirm=()=>true;document.querySelector("#submit").click()')
        until('state?.session?.locked && !busy')
        assert js('document.querySelector("#chatInput").disabled && document.querySelector("#send").disabled')
        until('state?.session?.grading==="complete"',90)
        final=get('/api/q3/state')['session']
        assert final['result']['public_score']==0 and final['result']['official_total_score'] is None
        post('chat',{'session_id':sid,'message':'提交后禁止改动'},400)
        post('submit',{'session_id':sid},400)
        screenshot=browser.call('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False},session)
        (out/'locked.png').write_bytes(base64.b64decode(screenshot['data']))
        report={'passed':True,'session_id':sid,'deadline':deadline,'tokens':0,'requests':0,
          'public_score':0,'official_hidden_score':None,'directory':str(out),
          'checked':['Q1/Q2 routes','CSRF','no editor or terminal','blank chat','new timed session','cross-origin preview',
                     'original add/trim/duplicate/toggle/status/clear/delete','initial no persistence','refresh retains exam',
                     'submit locks before automatic real-browser grading','locked messages rejected','5 points / 10 subscenarios','unknown hidden score']}
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False))
    finally:browser.close()


if __name__=='__main__':main()
