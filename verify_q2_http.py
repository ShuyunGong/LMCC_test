"""Real independent Q2 acceptance. Never writes formal records or a complete candidate solution."""
import base64
import hashlib
import json
from pathlib import Path
import time
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parent
BASE='http://127.0.0.1:8767'


def main():
    with urllib.request.urlopen(BASE+'/api/q2/state') as response:initial=json.load(response)
    token=initial['csrf']
    def state(q2=True):
        with urllib.request.urlopen(BASE+('/api/q2/state' if q2 else '/api/state'),timeout=15) as r:return json.load(r)
    def post(path,data=None,expected=200):
        request=urllib.request.Request(BASE+path,data=json.dumps(data or {}).encode(),
                    headers={'Content-Type':'application/json','X-Session-Token':token})
        try:
            with urllib.request.urlopen(request,timeout=20) as response:code=response.status;result=json.load(response)
        except urllib.error.HTTPError as error:code=error.code;result=json.load(error)
        assert code==expected,(path,code,result)
        return result
    def wait_job(jid,q2=True):
        last=None;deadline=time.monotonic()+900
        while True:
            view=state(q2);job=next(j for j in view['jobs'] if j['id']==jid)
            progress=job.get('progress',{});summary=(job['stage'],progress.get('event'),progress.get('completed_samples'))
            if summary!=last:print(jid[:8],summary,flush=True);last=summary
            if job['status']!='running':return job
            if time.monotonic()>deadline:raise TimeoutError('验收等待超时；这不是官方训练时限')
            time.sleep(.75)
    q1before=state(False)['session']
    post('/api/q2/new');s=state()['session'];sid=s['id']
    assert s['files']['train.jsonl']=='' and 'NotImplementedError' in s['files']['submission.py']
    rows=[{'sequence':'()','valid':'YES'},{'sequence':')(','valid':'NO'}]
    raw='\r\n'.join(json.dumps(x,ensure_ascii=False) for x in rows)+'\r\n'
    # Intentionally only a formatting diagnostic, not a complete cleaning-function answer.
    code='def process_data(records):\n    return [{"input": "序列："+r["sequence"], "output": "[Valid]: "+r["valid"]} for r in records]\n'
    params={'epochs':1,'learningRate':.0002,'loraRank':4,'batchSize':1,'gradAccum':4}
    ptext=json.dumps(params,indent=2)
    post('/api/q2/upload',{'session_id':sid,'name':'train.jsonl','base64':base64.b64encode(raw.encode()).decode()})
    post('/api/q2/save',{'session_id':sid,'files':{'submission.py':code,'training_params.json':ptext}})
    for operation in ('check','function','preview'):
        jid=post('/api/q2/'+operation,{'session_id':sid})['job_id'];j=wait_job(jid)
        assert j['status']=='completed',j.get('error')
        if operation=='preview':
            assert j['processed']==[{'input':'序列：()','output':'[Valid]: YES'},{'input':'序列：)(','output':'[Valid]: NO'}]
            assert (Path(j['folder'])/'files'/'train.jsonl').read_bytes()==raw.encode()
    jid=post('/api/q2/train',{'session_id':sid})['job_id']
    post('/api/debug',{'session_id':q1before['id'],'prompt':'请只回复一个汉字。','thinking':False},400)
    assert state(False)['session']['debug_used']==q1before['debug_used']
    j=wait_job(jid)
    assert j['status']=='completed',j.get('error')
    r=j['report'];assert r['training_model_released'];assert r['training']['base_frozen']
    assert r['training']['base_before_sha256']==r['training']['base_after_sha256']
    assert r['training']['adapter_before_sha256']!=r['training']['adapter_after_sha256']
    assert r['saved_adapter_tensor_sha256']==r['reloaded_adapter_sha256']
    assert r['training']['optimizer_steps']==1 and len(r['model_results'])==4
    assert r['hidden_score'] is None
    for out in r['model_results']:
        assert out['score']==(10 if out['final'].strip()==out['case']['expected'] else 0)
        assert out['generated_tokens']==len(out['generated_ids'])<=128
    # Changed files must mark the previous artifact obsolete; exact-byte reversion restores that version.
    post('/api/q2/save',{'session_id':sid,'files':{'training_params.json':ptext+'\n'}})
    assert next(x for x in state()['jobs'] if x['id']==jid)['outdated']
    post('/api/q2/submission-preview',{'session_id':sid,'job_id':jid},400)
    post('/api/q2/save',{'session_id':sid,'files':{'training_params.json':ptext}})
    review=post('/api/q2/submission-preview',{'session_id':sid,'job_id':jid})
    post('/api/q2/submit',{'session_id':sid,'job_id':jid,'review_token':'wrong'},400)
    post('/api/q2/submit',{'session_id':sid,'job_id':jid,'review_token':review['review_token']})
    locked=state()['session'];assert locked['locked']
    locked_path=Path(locked['submission']['locked_adapter_path'])
    assert hashlib.sha256((locked_path/'adapter_model.safetensors').read_bytes()).hexdigest()==review['adapter_sha256']
    post('/api/q2/save',{'session_id':sid,'files':{'train.jsonl':''}},400)
    post('/api/q2/train',{'session_id':sid},400)
    # Q1 still makes actual independent base-model calls after Q2 finishes.
    q1jid=post('/api/debug',{'session_id':q1before['id'],'prompt':'请只回复一个汉字。','thinking':False})['job_id']
    q1job=wait_job(q1jid,False);assert q1job['status']=='completed' and len(q1job['results'])==5
    report={'status':'passed','validation_session':sid,'train_job':jid,'validation_only':True,
            'q2_public_scores':state()['scores'],'q1_real_calls_after_q2':5,'q1_job':q1jid,
            'training':r['training'],'total_seconds':r['total_seconds'],'memory_mib':r['memory_mib'],
            'training_model_released':True,'adapter_reload_verified':True,'locked_snapshot':locked['submission'],
            'raw_bytes_preserved':True,'old_versions_rejected':True,'lock_enforced':True,
            'candidate_defaults_untouched_in_formal_records':True}
    path=ROOT/'verification'/'q2-http-report.json';path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS',path,flush=True)


if __name__=='__main__':main()
