"""Submit untouched scaffold in independent exam. Expected 0/50, not a completed solution."""
import json
import uuid
from q3.config import ROOT
from q3.service import Q3Service
from q3.grader import grade


def main():
    directory=ROOT.parent/'verification'/('q3-grade-'+uuid.uuid4().hex)
    s=Q3Service(directory,background=False)
    sid=s.new()
    s.submit(sid)
    result=grade(s._snapshot(sid),directory/'chrome',lambda case,text:print(case+' '+text,flush=True))
    assert result['public_score']==0
    assert len(result['points'])==5
    assert all(len(p['scenarios'])==2 for p in result['points'])
    assert result['official_total_score'] is None
    (directory/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':True,'directory':str(directory),'public_score':result['public_score'],
           'steps_executed':sum(len(c['steps']) for p in result['points'] for c in p['scenarios'])},ensure_ascii=False))
    s.close()


if __name__=='__main__':main()
