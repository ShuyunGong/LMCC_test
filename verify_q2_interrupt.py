"""Actual backend interruption + worker exit + restart recovery, independent records only."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

ROOT=Path(__file__).resolve().parent;BASE='http://127.0.0.1:8767'
PYTHON=Path(sys.executable)


def main():
    def get():
        with urllib.request.urlopen(BASE+'/api/q2/state',timeout=10) as r:return json.load(r)
    def post(op,body=None):
        data=get();request=urllib.request.Request(BASE+'/api/q2/'+op,data=json.dumps(body or {}).encode(),
                   headers={'Content-Type':'application/json','X-Session-Token':data['csrf']})
        with urllib.request.urlopen(request,timeout=15) as r:return json.load(r)
    done=json.loads((ROOT/'verification'/'q2-http-report.json').read_text(encoding='utf-8'))
    locked_sid=done['validation_session'];post('select',{'session_id':locked_sid})
    locked_before=get()['session']['submission']
    post('new');sid=get()['session']['id']
    code='def process_data(records):\n    return [{"input": "序列："+r["sequence"], "output": "[Valid]: "+r["valid"]} for r in records]\n'
    files={'train.jsonl':'{"sequence":")(","valid":"YES"}\n','submission.py':code,
           'training_params.json':json.dumps({'epochs':2,'learningRate':.0002,'loraRank':4,'batchSize':1,'gradAccum':4})}
    post('save',{'session_id':sid,'files':files});jid=post('train',{'session_id':sid})['job_id']
    deadline=time.monotonic()+180
    while True:
        j=next(x for x in get()['jobs'] if x['id']==jid)
        if j['status']!='running':raise AssertionError(('Task ended before planned interruption',j['status'],j.get('error')))
        if any(e.get('event')=='step' for e in j['logs']):break
        if time.monotonic()>deadline:raise TimeoutError('No completed optimizer step')
        time.sleep(.15)
    folder=Path(j['folder']);partial=folder/'partial'/'adapter_model.safetensors'
    assert partial.is_file();partial_hash=hashlib.sha256(partial.read_bytes()).hexdigest()
    worker_pid=j['worker_pid'];backend_pid=int((ROOT/'verification'/'q2-http.pid').read_text())
    k=c.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.TerminateProcess.argtypes=[w.HANDLE,w.UINT];k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD]
    k.CloseHandle.argtypes=[w.HANDLE]
    worker_handle=k.OpenProcess(0x00100000,False,worker_pid)
    backend_handle=k.OpenProcess(0x00100000|0x0001,False,backend_pid)
    assert backend_handle and worker_handle,'Cannot open only the owned validation processes'
    assert k.TerminateProcess(backend_handle,29)
    assert k.WaitForSingleObject(backend_handle,5000)==0
    assert k.WaitForSingleObject(worker_handle,8000)==0,'Training worker did not exit with its owner'
    k.CloseHandle(backend_handle);k.CloseHandle(worker_handle)
    assert hashlib.sha256(partial.read_bytes()).hexdigest()==partial_hash
    with (ROOT/'verification'/'q2-restart.stdout.log').open('wb') as output,(ROOT/'verification'/'q2-restart.stderr.log').open('wb') as error:
        proc=subprocess.Popen([str(PYTHON),'-B','-X','utf8',str(ROOT/'app.py'),'--no-browser','--port','8767',
                               '--data-dir',str(ROOT/'verification'/'q2-http')],cwd=ROOT,stdout=output,stderr=error,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline=time.monotonic()+60
            while True:
                try:data=get();break
                except OSError:
                    if proc.poll() is not None:raise RuntimeError('Restart failed')
                    if time.monotonic()>deadline:raise TimeoutError('Restart timeout')
                    time.sleep(.25)
            j=next(x for x in data['jobs'] if x['id']==jid)
            assert j['status']=='interrupted' and j['model_score'] is None and j['report'] is None
            assert any(e.get('event')=='step' for e in j['logs'])
            post('select',{'session_id':locked_sid})
            recovered=get()['session'];assert recovered['locked'] and recovered['submission']==locked_before
            report={'status':'passed','interrupted_session':sid,'interrupted_job':jid,'backend_pid':backend_pid,
                    'worker_pid':worker_pid,'worker_exited_with_parent':True,'partial_adapter_sha256':partial_hash,
                    'partial_preserved':True,'completed_step_logged':True,'no_false_model_score':True,
                    'locked_submission_preserved_after_process_restart':True}
            (ROOT/'verification'/'q2-interrupt-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print('PASS',ROOT/'verification'/'q2-interrupt-report.json',flush=True)
        finally:
            proc.terminate();proc.wait(timeout=10)


if __name__=='__main__':main()
