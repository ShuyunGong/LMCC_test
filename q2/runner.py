import json
import os
from pathlib import Path
import subprocess
import sys
import time

from q2.rules import FUNCTION_CASES, LOCAL, inspect_code


def run_function(code, records, timeout=None):
    inspect_code(code)
    start=time.perf_counter()
    env=os.environ.copy();env.pop('KMP_DUPLICATE_LIB_OK',None)
    try:
        proc=subprocess.run([sys.executable,'-I','-B','-X','utf8',str(Path(__file__).with_name('function_worker.py'))],
                            input=json.dumps({'code':code,'records':records},ensure_ascii=False).encode('utf-8'),
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout or LOCAL['function_timeout_seconds'],
                            env=env,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        if proc.returncode:
            result={'ok':False,'error_type':'WorkerExit','error':f'子进程退出 {proc.returncode}：'+proc.stderr.decode('utf-8','replace')[-2000:]}
        else:
            try:result=json.loads(proc.stdout)
            except ValueError:result={'ok':False,'error_type':'WorkerProtocol','error':'函数工作进程未返回有效记录：'+proc.stdout.decode('utf-8','replace')[-1000:]}
    except subprocess.TimeoutExpired:
        result={'ok':False,'error_type':'Timeout','error':f'本地函数超时（{timeout or LOCAL["function_timeout_seconds"]} 秒），已终止该子进程。'}
    result['elapsed_seconds']=round(time.perf_counter()-start,3)
    return result


def public_function_score(code):
    results=[]
    for case in FUNCTION_CASES:
        result=run_function(code,case['input'])
        correct=result['ok'] and result['actual']==case['expected']
        results.append({'case':case,**result,'correct':correct,'score':10 if correct else 0})
    return {'results':results,'score':sum(r['score'] for r in results),'max':20,
            'label':'官方公开函数测试（两个整点，各10分）'}
