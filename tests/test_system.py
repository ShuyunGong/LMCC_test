import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from grading import (BUDGET, MAX_NEW, expected_answer, local_hidden_cases,
                     majority, split_output, strict_correct)
from service import PUBLIC, RuleError, Service


class TokenizerDouble:
    eos_token_id = 9
    def convert_tokens_to_ids(self, text):
        return {'<think>': 7, '</think>': 8}[text]
    def decode(self, ids, skip_special_tokens=False, clean_up_tokenization_spaces=False):
        return ''.join({1:'[Route]: ACCOUNT', 2:'思考', 3:'解释', 4:'<other>',
                        5:'[Route]: account', 7:'<think>',8:'</think>',9:'<eos>'}[i] for i in ids)


class EngineDouble:
    fingerprint = 'fake-engine-for-unit-tests-only'
    identity = {'test_double': True}
    def __init__(self, fail_at=None, answers=None):
        self.calls = []
        self.fail_at = fail_at
        self.answers = answers
        self.loads = 0
    def count_prompt(self, prompt):
        return len(prompt)
    def input_count(self, prompt, text, thinking):
        return len(prompt) + len(text) + 20 + (4 if not thinking else 0)
    def load(self):
        self.loads += 1
    def generate(self, prompt, text, thinking, progress):
        self.calls.append((prompt, text, thinking))
        progress(1)
        if self.fail_at == len(self.calls):
            raise OSError('injected interruption')
        final = self.answers[len(self.calls)-1] if self.answers else expected_answer(text)
        return {'final': final, 'thinking': '', 'raw': final, 'complete': True,
                'input_tokens': self.input_count(prompt, text, thinking), 'generated_tokens': 7,
                'prompt_tokens': self.count_prompt(prompt), 'elapsed_seconds': .001,
                'finish_reason': 'eos', 'request_ids': [], 'generated_ids': []}


class GradeTests(unittest.TestCase):
    def test_keyword_priority_literal_negation_quotation(self):
        for text in ('没有密码问题，只问余额', '“登录”退款', '账号退款', '不要密码'):
            self.assertEqual(expected_answer(text), '[Route]: ACCOUNT')
        self.assertEqual(expected_answer('不充值'), '[Route]: BILLING')
        self.assertEqual(expected_answer('ACCOUNT BILLING 口令 结余 充 值'), '[Route]: OTHER')

    def test_exact_output_no_repairs(self):
        good = '[Route]: ACCOUNT'
        self.assertTrue(strict_correct(' \n'+good+'\r\n', good))
        for bad in ('[Route]: account','[Route]:  ACCOUNT','[Route]:ACCOUNT','[Route]： ACCOUNT',
                    good+'.',good+'\n解释',good+'\n[Route]: OTHER','```\n'+good+'\n```',
                    '<other>'+good,good+'<eos>'):
            self.assertFalse(strict_correct(bad,good),bad)
        self.assertFalse(strict_correct(good,good,False))

    def test_majority_all_counts(self):
        for n in range(4):
            rows=[{'correct':i<n} for i in range(3)]
            self.assertEqual(majority(rows)['score'],10 if n>=2 else 0)
        with self.assertRaises(ValueError):majority([{'correct':True}])

    def test_thinking_and_truncation(self):
        tok=TokenizerDouble()
        r=split_output([7,2,8,1,9],tok,True,True)
        self.assertEqual(r['thinking'],'思考');self.assertEqual(r['final'],'[Route]: ACCOUNT')
        self.assertTrue(r['complete'])
        self.assertEqual(split_output([2,8,1,9],tok,True,True)['final'],'[Route]: ACCOUNT')
        self.assertEqual(split_output([8,1,9],tok,True,True)['thinking'],'')
        self.assertEqual(split_output([1,9],tok,False,True)['final'],'[Route]: ACCOUNT')
        for ids,on in (([7,2,1],True),([2],True),([7,2],False),([7,2,8],True)):
            self.assertFalse(split_output(ids,tok,on,False)['complete'])
        self.assertFalse(split_output([7,2,1,9],tok,True,True)['complete'])
        r=split_output([4,1,9],tok,False,True)
        self.assertEqual(r['final'],'<other>[Route]: ACCOUNT')
        self.assertFalse(strict_correct(r['final'],'[Route]: ACCOUNT'))
        self.assertTrue(split_output([7,2,8,1],tok,True,False)['complete'])
        self.assertFalse(split_output([7,2,8,3],tok,True,False)['complete'])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        (ROOT/'verification').mkdir(exist_ok=True)
        self.directory=Path(tempfile.mkdtemp(dir=ROOT/'verification'))
        self.path=self.directory/'state.sqlite3'
        self.engine=EngineDouble()
        self.s=Service(self.engine,self.path,background=False)
        self.sid=self.s.view()['session']['id']

    def tearDown(self):
        # Test artifacts intentionally retained. No recursive or batch deletion.
        pass

    def test_empty_long_rejected_no_charge(self):
        for prompt in ('',' \n','x'*301):
            for action in ('debug','submit'):
                with self.assertRaises(RuleError):
                    if action=='debug':self.s.start(self.sid,'debug',prompt,False)
                    else:self.s.submit(self.sid,prompt,False)
        v=self.s.view()
        self.assertEqual(v['session']['used_tokens'],0)
        self.assertEqual(v['session']['debug_used'],0)
        self.assertEqual(self.engine.calls,[])
        self.s.count('x'*500);self.s.save(self.sid,'x'*500,True)
        self.assertEqual(self.s.view()['session']['debug_used'],0)

    def test_batch_persistence_prompt_changes_no_reset(self):
        jid=self.s.start(self.sid,'debug','a',False);self.s.run_job(jid)
        v=self.s.view();self.assertEqual(v['jobs'][0]['status'],'completed')
        self.assertEqual(len(self.engine.calls),5)
        self.assertEqual(v['session']['debug_used'],1)
        expected=sum(self.engine.input_count('a',c['input'],False)+7 for c in PUBLIC)
        self.assertEqual(v['session']['used_tokens'],expected)
        self.s.save(self.sid,'new',True)
        restarted=Service(self.engine,self.path,background=False).view()
        self.assertEqual(restarted['session']['used_tokens'],expected)
        self.assertEqual(restarted['session']['debug_used'],1)
        self.assertEqual(restarted['session']['prompt'],'new')

    def test_locks_scoring_no_retry_30_real_calls_in_double(self):
        self.s.submit(self.sid,'a',True)
        self.assertEqual(self.engine.calls,[])
        for fn in (lambda:self.s.save(self.sid,'b',False),lambda:self.s.start(self.sid,'debug','b',False),
                   lambda:self.s.submit(self.sid,'b',False)):
            with self.assertRaises(RuleError):fn()
        jid=self.s.start(self.sid,'score');self.s.run_job(jid)
        self.assertEqual(len(self.engine.calls),30)
        self.assertTrue(all(p=='a' and on for p,t,on in self.engine.calls))
        v=self.s.view();self.assertEqual(v['session']['final_result']['total'],100)
        with self.assertRaises(RuleError):self.s.start(self.sid,'score')
        restarted=Service(self.engine,self.path,background=False)
        with self.assertRaises(RuleError):restarted.start(self.sid,'score')
        self.assertEqual(restarted.view()['session']['final_result'],v['session']['final_result'])

    def test_budget_batch_reserve_and_count_limit(self):
        batch=sum(self.engine.input_count('a',c['input'],False)+MAX_NEW for c in PUBLIC)
        with self.s.store.edit() as st:
            st['sessions'][self.sid]['used_tokens']=BUDGET-self.s.reserve-batch+1
        with self.assertRaises(RuleError):self.s.start(self.sid,'debug','a',False)
        self.assertEqual(self.s.view()['session']['debug_used'],0)
        with self.s.store.edit() as st:
            st['sessions'][self.sid]['used_tokens']=BUDGET-self.s.reserve-batch
        jid=self.s.start(self.sid,'debug','a',False);self.s.run_job(jid)
        self.assertLessEqual(self.s.view()['session']['used_tokens']+self.s.reserve,BUDGET)
        for i in range(19):
            with self.s.store.edit() as st:st['sessions'][self.sid]['used_tokens']=0
            jid=self.s.start(self.sid,'debug','a',bool(i%2));self.s.run_job(jid)
        self.assertEqual(self.s.view()['session']['debug_used'],20)
        with self.assertRaises(RuleError):self.s.start(self.sid,'debug','a',False)

    def test_no_concurrent_operations(self):
        self.s.start(self.sid,'debug','a',False)
        for fn in (lambda:self.s.start(self.sid,'debug','a',False),lambda:self.s.new_session(),
                   lambda:self.s.save(self.sid,'b',True),lambda:self.s.submit(self.sid,'a',False)):
            with self.assertRaises(RuleError):fn()

    def test_fault_preserves_completed_and_marks_unknown(self):
        self.engine.fail_at=2
        jid=self.s.start(self.sid,'debug','a',False);self.s.run_job(jid)
        v=self.s.view();self.assertTrue(v['session']['paused']);self.assertTrue(v['session']['usage_unknown'])
        self.assertEqual(len(v['jobs'][0]['results']),1)
        known=sum(self.engine.input_count('a',c['input'],False) for c in PUBLIC[:2])+7
        self.assertEqual(v['session']['used_tokens'],known)
        self.assertNotIn('correct',v['jobs'][0]['pending'])
        with self.assertRaises(RuleError):self.s.start(self.sid,'debug','b',False)

    def test_restart_inflight_pauses_no_fake_zero(self):
        jid=self.s.start(self.sid,'debug','a',False)
        with self.s.store.edit() as st:
            st['sessions'][self.sid]['used_tokens']=42
            st['jobs'][jid]['pending']={'input_tokens':42}
        restarted=Service(self.engine,self.path,background=False).view()
        self.assertTrue(restarted['session']['paused']);self.assertTrue(restarted['session']['usage_unknown'])
        self.assertEqual(restarted['session']['used_tokens'],42)
        self.assertEqual(restarted['jobs'][0]['results'],[])

    def test_new_is_explicit_old_retained_no_hidden_leak(self):
        self.s.save(self.sid,'old',True)
        pre=json.dumps(self.s.view(),ensure_ascii=False)
        for c in local_hidden_cases():self.assertNotIn(c['input'],pre)
        fresh=self.s.new_session();v=self.s.view()
        self.assertNotEqual(fresh,self.sid);self.assertEqual(len(v['sessions']),2)
        self.assertEqual(v['session']['prompt'],'');self.assertFalse(v['session']['thinking'])
        self.s.select(self.sid);self.assertEqual(self.s.view()['session']['prompt'],'old')

    def test_fingerprint_change_protects_session(self):
        self.s.fingerprint='changed'
        with self.assertRaises(RuleError):self.s.start(self.sid,'debug','a',False)
        self.assertFalse(self.s.view()['session']['config_matches'])

    def test_official_public_table_matches_source(self):
        import xml.etree.ElementTree as E
        import zipfile
        import os
        source_path=os.environ.get('LMCC_SOURCE_DOCX')
        if not source_path:
            self.skipTest('Set LMCC_SOURCE_DOCX to run the optional original-Word comparison.')
        source=Path(source_path)
        w='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
        with zipfile.ZipFile(source) as z:
            table=E.fromstring(z.read('word/document.xml')).find(w+'body').findall(w+'tbl')[3]
            for case,row in zip(PUBLIC,table.findall(w+'tr')[1:],strict=True):
                cells=[''.join(t.text or '' for t in c.iter(w+'t')) for c in row.findall(w+'tc')]
                self.assertEqual(case['input'],cells[1]);self.assertEqual(case['expected'],cells[2])


if __name__=='__main__':unittest.main(verbosity=2)
