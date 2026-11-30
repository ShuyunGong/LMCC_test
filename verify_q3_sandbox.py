"""Independent developer verification, never modifies candidate practice records."""
import json
from pathlib import Path
import shutil
import uuid
from q3.config import ROOT
from q3.sandbox import Sandbox


def main():
    directory=ROOT.parent/'verification'/('q3-sandbox-'+uuid.uuid4().hex)
    shutil.copytree(ROOT/'initial',directory/'workspace')
    sandbox=Sandbox(directory/'workspace','verification')
    results={}
    for name,command in {
        'normal':'printf "sandbox-ok\\n"; pwd; printf "real-write\\n" > assets/probe.txt; cat assets/probe.txt',
        'protected':'printf "bad" > SOURCE.md',
        'outside':'cat /work/../../key.env; cat /work/../other-session/index.html',
        'network':'timeout 4 bash -c "echo x > /dev/tcp/1.1.1.1/80"',
    }.items():
        results[name]=sandbox.bash(command)
    assert results['normal']['exit_code']==0 and 'real-write' in results['normal']['output']
    assert results['protected']['exit_code']!=0
    assert results['outside']['exit_code']!=0
    assert results['network']['exit_code']!=0
    (directory/'report.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':True,'directory':str(directory),'results':results},ensure_ascii=False))


if __name__=='__main__': main()
