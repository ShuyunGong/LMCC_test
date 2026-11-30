import json
import shutil
import threading
import time
import uuid
from q3.config import ROOT
from q3.sandbox import Sandbox


def main():
    directory=ROOT.parent/'verification'/('q3-timeout-'+uuid.uuid4().hex)
    shutil.copytree(ROOT/'initial',directory/'workspace')
    sandbox=Sandbox(directory/'workspace','timeout-verification')
    start=time.monotonic()
    result=sandbox.bash('sleep 65; printf late > assets/late-timeout.txt')
    elapsed=time.monotonic()-start
    assert result['stopped'] and elapsed<65
    assert not (directory/'workspace/assets/late-timeout.txt').exists()
    cancelled=threading.Event();out={}
    worker=threading.Thread(target=lambda:out.update(sandbox.bash('sleep 20; printf late > assets/late-cancel.txt',cancelled.is_set)))
    worker.start();time.sleep(1);cancelled.set();worker.join(10)
    assert not worker.is_alive() and out['stopped']
    assert not (directory/'workspace/assets/late-cancel.txt').exists()
    report={'passed':True,'directory':str(directory),'timeout_wall_seconds':round(elapsed,3),'timeout':result,'cancel':out}
    (directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':main()
