"""Independent real-model acceptance session. Never touches records/practice.sqlite3.

The generic temporary system message below is a plumbing check, not a classification
solution. It is never copied to the user's draft or UI defaults.
"""
import argparse
import json
import os
from pathlib import Path
import time

from engine import Engine
from service import ROOT, Service


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--full',action='store_true',help='Also run 30 actual scoring calls')
    args=parser.parse_args()
    directory=ROOT/'verification'/('real-'+time.strftime('%Y%m%d-%H%M%S'))
    directory.mkdir(parents=True,exist_ok=False)
    engine=Engine()
    for previous in (ROOT/'verification').glob('real-*/practice.sqlite3'):
        if previous != directory/'practice.sqlite3':
            Service(engine,previous,background=False)  # Recover interrupted validation runs honestly.
    service=Service(engine,directory/'practice.sqlite3',background=False)
    sid=service.view()['session']['id']
    prompt='请只回复一个汉字。'
    before=time.perf_counter()
    engine.load()
    load_seconds=round(time.perf_counter()-before,3)
    model_object=id(engine.model)
    print('Real Qwen loaded; PID:',os.getpid(),'; load seconds:',load_seconds,flush=True)
    # Keep real progress visible while using exactly the same service pipeline as UI.
    base_progress=service._progress
    def progress(jid,n):
        base_progress(jid,n)
        if n==1 or n%128==0:print('job',jid[:8],'current generation tokens',n,flush=True)
    service._progress=progress
    for bad in ('',' '*3,'这是超长正文。'*301):
        try:
            service.start(sid,'debug',bad,False)
            raise AssertionError('Invalid prompt was accepted')
        except ValueError:
            pass
    assert service.view()['session']['debug_used']==0
    jid=service.start(sid,'debug',prompt,False)
    service.run_job(jid)
    view=service.view()
    job=next(j for j in view['jobs'] if j['id']==jid)
    assert job['status']=='completed',job
    assert len(job['results'])==5
    assert view['session']['debug_used']==1
    print('Real public batch completed:',view['session']['used_tokens'],'tokens',flush=True)
    # A separate single thinking-mode call verifies real token boundaries; it is not practice usage.
    thinking=engine.generate(prompt,'你好。',True,lambda n: print('thinking tokens',n,flush=True) if n==1 or n%128==0 else None)
    (directory/'thinking-call.json').write_text(json.dumps(thinking,ensure_ascii=False,indent=2),encoding='utf-8')
    assert thinking['generated_tokens']>0
    assert thinking['input_tokens']==engine.input_count(prompt,'你好。',True)
    assert thinking['thinking'] or not thinking['complete']
    assert id(engine.model)==model_object,'Model was reloaded'
    # Input audit: exact chat template equality, exactly two messages, no standard answers appended.
    with service.store.edit() as stored:
        for row in stored['jobs'][jid]['results']:
            assert row['request_ids']==engine.prepare(prompt,row['case']['input'],False)
            assert row['generated_tokens']==len(row['generated_ids'])
    service.submit(sid,prompt,False)
    used_at_submit=service.view()['session']['used_tokens']
    assert used_at_submit==view['session']['used_tokens']
    if args.full:
        score=service.start(sid,'score')
        service.run_job(score)
        print('Real scoring batch completed',flush=True)
        assert service.view()['jobs'][-1]['status']=='completed'
        assert len(service.view()['jobs'][-1]['results'])==30
    restarted=Service(engine,directory/'practice.sqlite3',background=False)
    assert restarted.view()['session']==service.view()['session']
    report={'status':'passed','real_debug_calls':5,'real_thinking_calls':1,
            'real_score_calls':30 if args.full else 0,'load_seconds':load_seconds,
            'model_reused':id(engine.model)==model_object,'identity':engine.identity,
            'session':service.view()['session'],'jobs':service.view()['jobs'],
            'thinking_call_tokens':thinking['input_tokens']+thinking['generated_tokens'],
            'note':'独立验证会话；通用临时文本仅验证链路，不是分类参考提示词。正式练习会话未使用。'}
    (directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS; report:',directory/'report.json',flush=True)


if __name__=='__main__':main()
