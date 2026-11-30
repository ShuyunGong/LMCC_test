"""Actual backend process restart test against completed independent verification data."""
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parent
PYTHON=Path(sys.executable)
BASE='http://127.0.0.1:8768'


def main():
    directory=ROOT/'verification'/'real-20261015-103144'
    reports=[]
    for run in range(2):
        with (ROOT/'verification'/'restart-server.log').open('ab') as log:
            proc=subprocess.Popen([str(PYTHON),'-B','-X','utf8',str(ROOT/'app.py'),
                                   '--no-browser','--port','8768','--data-dir',str(directory)],
                                  cwd=ROOT,stdout=log,stderr=log,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                deadline=time.monotonic()+60
                while True:
                    try:
                        with urllib.request.urlopen(BASE+'/api/state',timeout=2) as response:
                            data=json.load(response)
                        break
                    except (OSError,urllib.error.URLError):
                        if proc.poll() is not None:raise AssertionError('Server stopped unexpectedly')
                        if time.monotonic()>deadline:raise TimeoutError('Startup timed out')
                        time.sleep(.3)
                s=data['session']
                assert s['locked'] and s['used_tokens']==1233 and s['debug_used']==1
                assert s['config_matches'] and s['final_result']['total']==0
                assert len(data['jobs'])==2 and len(data['jobs'][1]['results'])==30
                request=urllib.request.Request(BASE+'/api/score',
                            data=json.dumps({'session_id':s['id']}).encode(),
                            headers={'Content-Type':'application/json','X-Session-Token':data['csrf']})
                try:
                    urllib.request.urlopen(request)
                    raise AssertionError('Duplicate scoring accepted')
                except urllib.error.HTTPError as error:
                    assert error.code==400
                reports.append({'pid':proc.pid,'session_id':s['id'],'used_tokens':s['used_tokens'],
                                'debug_used':s['debug_used'],'locked':s['locked'],'final_result':s['final_result'],
                                'duplicate_score_rejected':True})
            finally:
                proc.terminate()
                try:proc.wait(timeout=10)
                except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=10)
    assert reports[0]['session_id']==reports[1]['session_id']
    assert reports[0]['final_result']==reports[1]['final_result']
    (ROOT/'verification'/'restart-report.json').write_text(
        json.dumps({'status':'passed','runs':reports},ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS: actual process restart preserves locked submission, 1233 Token, one debug use, final score and no rerun.')


if __name__=='__main__':main()
