import copy
import json
from pathlib import Path
from types import SimpleNamespace
import uuid
import threading
import time
import unittest
from unittest.mock import patch

from q3.cases import public_cases, points
from q3.config import Client, Counter, APIError, coefficient, validate_usage
from q3.grader import differences
from q3.sandbox import safe_path
from q3.service import Q3Service


class FakeCounter:
    manifest={'verification':'fake tokenizer for lifecycle tests only'}
    def count(self, messages): return 100


class FakeClient:
    model='verification-only'
    base='https://example.invalid'
    def __init__(self, mode='text'):
        self.mode=mode
        self.calls=[]
    def clean(self,value): return value
    def complete(self,messages,max_output):
        self.calls.append((copy.deepcopy(messages),max_output))
        if self.mode=='failure': raise APIError('验收模拟回执中断')
        tool={'id':str(len(self.calls)),'type':'function','function':{'name':'read_file','arguments':'{"path":"SOURCE.md"}'}}
        response={'id':str(len(self.calls)),'usage':{'prompt_tokens':100,'completion_tokens':5,'total_tokens':105},
                  'choices':[{'finish_reason':'tool_calls' if self.mode=='tools' else 'stop',
                              'message':{'role':'assistant','content':'' if self.mode=='tools' else '验收消息',
                              **({'tool_calls':[tool]} if self.mode=='tools' else {})}}]}
        if self.mode=='bad_usage': response['usage']['total_tokens']=999
        return response


class Q3Tests(unittest.TestCase):
    def setUp(self):
        directory=Path(__file__).resolve().parents[1]/'verification'/('q3-unit-'+uuid.uuid4().hex)
        directory.mkdir(parents=True)
        self.temp=SimpleNamespace(name=str(directory))
        self.available=patch('q3.service.Sandbox.availability',return_value={'ready':True,'image_id':'verification-only'})
        self.available.start();self.addCleanup(self.available.stop)
        self.services=[]
        self.addCleanup(lambda:[s.close() for s in self.services])
    def service(self,mode='text',directory=None):
        s=Q3Service(directory or Path(self.temp.name)/str(len(self.services)),background=False,client=FakeClient(mode),counter=FakeCounter())
        self.services.append(s)
        return s
    def idle(self,s,sid):
        s.workers[sid].join(10)
        self.assertFalse(s.workers[sid].is_alive())
    def raw(self,s,sid):
        with s.store.edit() as state:return copy.deepcopy(state['sessions'][sid])

    def test_public_scenarios_transcription(self):
        cases=public_cases()
        self.assertEqual([len(c['steps']) for c in cases],[11,20,16,9,18,11,16,18,17,21])
        self.assertEqual([c['page'] for c in cases],list(range(13,23)))
        self.assertEqual(cases[6]['steps'][13]['rows'],[
            {'title':t,'completed':False,'subject':sub} for t,sub in [('计算E','math'),('英语B','english'),('计算C','math'),('未分D','unassigned'),('计算A','math')]])
        self.assertEqual(cases[-1]['steps'][-1]['remaining'],3)
        self.assertEqual(cases[-2]['steps'][-1]['remaining'],3)
        self.assertEqual(cases[1]['steps'][-1]['remaining'],2)

    def test_two_subscenarios_all_or_nothing(self):
        scenarios=[{'passed':True} for _ in range(10)]
        scenarios[1]['passed']=False
        self.assertEqual([p['score'] for p in points(scenarios)],[0,10,10,10,10])
        self.assertEqual(points([])[0]['score'],0)
        self.assertEqual(points(scenarios[:-1])[-1]['score'],0)

    def test_usage_receipts(self):
        for value in ({},{'prompt_tokens':True,'completion_tokens':1,'total_tokens':2},
                      {'prompt_tokens':100,'completion_tokens':10,'total_tokens':111}):
            with self.assertRaises(APIError):validate_usage({'usage':value},100,10)
        self.assertEqual(validate_usage({'usage':{'prompt_tokens':100,'completion_tokens':10,'total_tokens':110}},100,10)['total_tokens'],110)
        with self.assertRaises(APIError):validate_usage({'usage':{'prompt_tokens':101,'completion_tokens':1,'total_tokens':102}},100,10)

    def test_coefficient(self):
        self.assertEqual([coefficient(t) for t in [0,100000,130000,160000,170000]],[1,1,.75,.5,.5])

    def test_paths(self):
        root=Path(self.temp.name)
        for name in ('../key.env','/etc/passwd','E:/key.env','src/../../key.env','key.env','src\\a','src/a:stream'):
            with self.assertRaises(ValueError):safe_path(root,name)
        for name in ('SOURCE.md','LICENSE','TASK.txt','start.cmd'):
            with self.assertRaises(ValueError):safe_path(root,name,True)
        self.assertEqual(safe_path(root,'src/new.js',True),root/'src/new.js')

    def test_field_mapping_and_redaction(self):
        p=Path(self.temp.name)/'probe.env'
        p.write_text('Base URL = [https://example.invalid/v1](https://example.invalid/v1)\\\nModel = Qwen/Qwen3.5-35B-A3B\nKey = verification-fake-secret\n',encoding='utf-8')
        c=Client(p)
        self.assertEqual(c.base,'https://example.invalid/v1')
        self.assertNotIn('verification-fake-secret',json.dumps(c.clean({'text':'verification-fake-secret Bearer verification-fake-secret'})))

    def test_four_request_loop_and_history(self):
        s=self.service('tools');sid=s.new();s.chat(sid,'测试只读工具');self.idle(s,sid)
        first=self.raw(s,sid)
        self.assertEqual(first['requests'],4)
        self.assertEqual(first['tokens'],420)
        self.assertFalse(first['paused'])
        self.assertEqual(len([e for e in first['events'] if e['kind']=='tool_result']),4)
        self.assertTrue(any(m['role']=='tool' for m in s.client.calls[-1][0]))
        s.chat(sid,'继续');self.idle(s,sid)
        self.assertEqual(self.raw(s,sid)['requests'],8)
        self.assertEqual(self.raw(s,sid)['deadline'],first['deadline'])

    def test_bad_receipt_retained_and_pauses(self):
        s=self.service('bad_usage');sid=s.new();s.chat(sid,'验收');self.idle(s,sid)
        x=self.raw(s,sid)
        self.assertTrue(x['paused'] and x['usage_unknown'])
        self.assertEqual(x['ledger'][0]['usage']['total_tokens'],999)
        self.assertIsNotNone(x['pending'])
        with self.assertRaises(ValueError):s.chat(sid,'继续')

    def test_failed_request_does_not_fake_zero(self):
        s=self.service('failure');sid=s.new();s.chat(sid,'验收');self.idle(s,sid)
        x=self.raw(s,sid)
        self.assertEqual(x['requests'],1)
        self.assertTrue(x['usage_unknown'])
        self.assertIsNotNone(x['pending'])

    def test_submit_locks_and_new_isolated(self):
        s=self.service();sid=s.new();original=self.raw(s,sid)
        s.submit(sid)
        locked=self.raw(s,sid)
        self.assertTrue(locked['locked'])
        self.assertEqual(locked['tokens'],0)
        with self.assertRaises(ValueError):s.chat(sid,'不能修改')
        with self.assertRaises(ValueError):s.submit(sid)
        sid2=s.new();self.assertNotEqual(sid,sid2)
        self.assertEqual(self.raw(s,sid)['deadline'],original['deadline'])
        self.assertEqual(len(list(s._workspace(sid2).glob('**/validation.txt'))),0)

    def test_deadline_and_budget_freeze(self):
        s=self.service();sid=s.new()
        with s.store.edit() as state:state['sessions'][sid]['deadline']=time.time()-1
        s._check_freeze(sid);self.assertTrue(self.raw(s,sid)['locked'])
        sid=s.new()
        with s.store.edit() as state:state['sessions'][sid]['tokens']=159400
        s.chat(sid,'验收');self.idle(s,sid)
        self.assertTrue(self.raw(s,sid)['locked'])
        self.assertEqual(len(s.client.calls),0)

    def test_reduced_output_and_request_limit(self):
        s=self.service();sid=s.new()
        with s.store.edit() as state:
            state['sessions'][sid]['tokens']=158000
            state['sessions'][sid]['requests']=79
        s.chat(sid,'验收');self.idle(s,sid)
        self.assertEqual(s.client.calls[0][1],1378)
        self.assertEqual(self.raw(s,sid)['requests'],80)
        self.assertTrue(self.raw(s,sid)['locked'])

    def test_restart_retains_usage_and_deadline(self):
        path=Path(self.temp.name)/'restart'
        s=self.service(directory=path);sid=s.new();s.chat(sid,'验收');self.idle(s,sid)
        before=self.raw(s,sid)
        restored=self.service(directory=path);after=self.raw(restored,sid)
        for k in ('deadline','tokens','requests','messages'):self.assertEqual(before[k],after[k])

    def test_restart_pending_pauses(self):
        path=Path(self.temp.name)/'pending'
        s=self.service(directory=path);sid=s.new()
        with s.store.edit() as state:
            state['sessions'][sid]['busy']=True
            state['sessions'][sid]['pending']={'request':1}
        restored=self.service(directory=path)
        self.assertTrue(self.raw(restored,sid)['usage_unknown'])

    def test_submit_during_request_accounts_late_receipt_but_no_tool(self):
        s=self.service('tools');sid=s.new()
        entered=threading.Event();release=threading.Event()
        original=s.client.complete
        def delayed(messages,max_output):
            entered.set();release.wait(10)
            result=original(messages,max_output)
            result['choices'][0]['message']['tool_calls'][0]['function']={
                'name':'write_file','arguments':'{"path":"assets/late.txt","content":"must not be written"}'}
            return result
        s.client.complete=delayed
        s.chat(sid,'验收');self.assertTrue(entered.wait(5))
        s.submit(sid)
        locked=self.raw(s,sid)
        self.assertTrue(locked['locked'])
        self.assertIsNone(locked['locked_tokens'])
        release.set();self.idle(s,sid)
        after=self.raw(s,sid)
        self.assertEqual(after['locked_tokens'],105)
        self.assertTrue(after['settled'])
        self.assertFalse((s._workspace(sid)/'assets/late.txt').exists())
        self.assertEqual(locked['snapshot_hashes'],after['snapshot_hashes'])

    def test_grader_strict_rows_count_boundary(self):
        expected={'rows':[{'title':'同名','completed':False,'subject':'math'}], 'remaining':3,'boundary':True}
        actual={'rows':copy.deepcopy(expected['rows']),'ids':['one'],'remaining':3,'controls':True,
                'subjectOptions':['all','unassigned','chinese','math','english'],
                'rowOptions':[['unassigned','chinese','math','english']],'boundary':[{'up':True,'down':True}]}
        self.assertEqual(differences(expected,actual),[])
        actual['boundary'][0]['down']=False
        self.assertTrue(differences(expected,actual))
        actual['remaining']=1
        self.assertTrue(differences(expected,actual,True))


if __name__=='__main__':unittest.main()


def setUpModule():
    (Path(__file__).resolve().parents[1] / "verification").mkdir(exist_ok=True)
