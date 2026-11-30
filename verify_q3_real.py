"""Real API+tool loop in independent verification exam, not a candidate solution."""
import json
import time
import uuid
from q3.config import ROOT
from q3.service import Q3Service


def main():
    directory=ROOT.parent/'verification'/('q3-real-'+uuid.uuid4().hex)
    service=Q3Service(directory,background=False)
    sid=service.new()
    service.chat(sid,'这是独立系统验收，绝对不要实现TodoMVC题目功能。请实际调用read_file读取SOURCE.md，调用write_file把“工具调用验收，不是作答”写入assets/validation.txt，再调用bash执行 pwd && cat assets/validation.txt。仅完成这三项后回复验收完成。')
    start=time.monotonic()
    seen=0
    while time.monotonic()-start<750:
        with service.store.edit() as state:
            s=state['sessions'][sid]
            events=s['events']
            for e in events[seen:]:
                # No freeform model/provider text printed. Never print credentials.
                print(json.dumps({'kind':e['kind'],'request':e.get('request'),'seconds':round(time.monotonic()-start)},ensure_ascii=False),flush=True)
            seen=len(events)
            done=not s['busy']
        if done: break
        time.sleep(.5)
    view=service.view()['session']
    kinds=[e['text'].split()[0] for e in view['events'] if e['kind']=='tool_start']
    report={'session_id':sid,'directory':str(directory),'requests':view['requests'],'tokens':view['tokens'],
            'paused':view['paused'],'pause_reason':view['pause_reason'],'ledger':view['ledger'],
            'tools':kinds,'real_file_written':(service._workspace(sid)/'assets/validation.txt').exists(),
            'changed_paths':[c['path'] for c in view['changes']]}
    report['passed']=not view['paused'] and set(kinds)=={'read_file','write_file','bash'} and report['real_file_written']
    (directory/'real-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)
    service.close()
    if not report['passed']: raise SystemExit(1)


if __name__=='__main__': main()
