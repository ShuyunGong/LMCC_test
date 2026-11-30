import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from engine import CONFIG
for k,v in CONFIG['process_environment'].items():os.environ[k]=v
from q2.rules import (FUNCTION_CASES,MODEL_CASES,NAMES,Q2Error,SUGGESTED,encode_sample,inspect_code,
                      parameters,raw_records,reference_format_only,strict_model_correct,validate_processed,version)
from q2.runner import public_function_score,run_function
from q2.service import Q2Service

FORMAT_ONLY='def process_data(records):\n    return [{"input": "序列："+r["sequence"], "output": "[Valid]: "+r["valid"]} for r in records]\n'


class RuleTests(unittest.TestCase):
    def test_parameter_types_ranges(self):
        self.assertEqual(parameters(json.dumps(SUGGESTED)),SUGGESTED)
        for field in SUGGESTED:
            for value in (True,False,None,'8'):
                bad={**SUGGESTED,field:value}
                with self.assertRaises(Q2Error,msg=(field,value)):parameters(json.dumps(bad))
        for field,values in {'epochs':(0,13,1.0),'loraRank':(3,32,8.0),'batchSize':(0,2,1.0),
                             'gradAccum':(1,32,8.0),'learningRate':(0,.00051,float('nan'),float('inf'),10**400)}.items():
            for value in values:
                with self.assertRaises(Q2Error,msg=(field,value)):parameters(json.dumps({**SUGGESTED,field:value}))

    def test_parameter_missing_extra_duplicate_nonobject(self):
        for text in ('[]','null','{}','{"epochs":1,"epochs":2}',json.dumps({**SUGGESTED,'extra':1})):
            with self.assertRaises(Q2Error):parameters(text)

    def test_raw_json_lines_objects_required(self):
        for text in ('','null','[]','1','{"sequence":1,"valid":"YES"}','{"sequence":"()"}',
                     '{"sequence":"()","valid":true}','\n','{}\n\n'):
            with self.assertRaises(Q2Error,msg=text):raw_records(text)
        row=json.dumps({'sequence':'()','valid':'YES'})
        self.assertEqual(len(raw_records((row+'\n')*100)),100)
        with self.assertRaises(Q2Error):raw_records((row+'\n')*101)
        with self.assertRaises(Q2Error):raw_records('x'*(256*1024+1))

    def test_forbidden_public_sequences_normalize_raw_before_function(self):
        for case in MODEL_CASES:
            seq=case['input'].removeprefix('序列：')
            for text in (seq,' \t'.join(seq)):
                with self.assertRaisesRegex(Q2Error,'公开模型'):raw_records(json.dumps({'sequence':text,'valid':'YES'}))

    def test_format_types_whitespace_boundaries_and_wrong_label_preserved(self):
        with self.assertRaises(ValueError):reference_format_only({})
        data=[None,{}, {'sequence':1,'valid':'YES'}, {'sequence':'()','valid':True},
              {'sequence':'(\t\n\v\f\r\u00a0\u3000)','valid':' yes ','extra':8},
              {'sequence':'(','valid':'YES'},{'sequence':'('*12,'valid':'NO'},
              {'sequence':'('*13,'valid':'NO'},{'sequence':'(a)','valid':'NO'},
              {'sequence':')(','valid':'YES'},{'sequence':'()','valid':'MAYBE'}]
        actual=reference_format_only(data)
        self.assertEqual(actual,[{'input':'序列：()','output':'[Valid]: YES'},
                                 {'input':'序列：'+'('*12,'output':'[Valid]: NO'},
                                 {'input':'序列：)(','output':'[Valid]: YES'}])

    def test_stable_dedup_conflicts_empty_function_result(self):
        self.assertEqual(reference_format_only([{'sequence':'( )','valid':'yes'},{'sequence':'()','valid':'YES'}]),
                         [{'input':'序列：()','output':'[Valid]: YES'}])
        with self.assertRaises(ValueError):reference_format_only([{'sequence':'()','valid':'YES'},{'sequence':'( )','valid':'no'}])
        self.assertEqual(reference_format_only([None]),[])
        with self.assertRaises(Q2Error):validate_processed([],[])

    def test_candidate_return_validated_never_replaced_or_label_fixed(self):
        raw=[{'sequence':')(','valid':'YES'}];actual=[{'input':'序列：)(','output':'[Valid]: YES'}]
        self.assertIs(validate_processed(actual,raw),actual)
        with self.assertRaises(Q2Error):validate_processed([{'input':'序列：)(','output':'[Valid]: NO'}],raw)
        with self.assertRaises(Q2Error):validate_processed(actual+actual,raw)

    def test_exact_output_no_repair(self):
        good='[Valid]: YES'
        self.assertTrue(strict_model_correct('\n '+good+'\t',good))
        for bad in ('[valid]: YES','[Valid]: yes','[Valid]:  YES','[Valid]:YES',good+'.',good+'\n解释','```'+good+'```'):
            self.assertFalse(strict_model_correct(bad,good))

    def test_source_code_policy_and_normal_builtins(self):
        inspect_code('import json, re\nfrom collections import Counter\ndef process_data(records):\n    return list(filter(None, records))\n')
        for code in ('X=1\ndef process_data(records): return []','import os\ndef process_data(records): return []',
                     'def process_data(records): return open("x")','def process_data(records): return records.__class__',
                     'def process_data(records=[]):\n    global x\n    return []', 'def process_data(a,b): return []'):
            with self.assertRaises(Q2Error,msg=code):inspect_code(code)
        with self.assertRaises(Q2Error):inspect_code('#汉'*(16*1024)+'\ndef process_data(records): return []')


class RunnerTests(unittest.TestCase):
    def test_isolated_function_and_normal_stdlibs(self):
        for code,expected in [('import re\ndef process_data(records): return [re.sub(r"\\s", "", "( \\t )")]', ['()']),
                              ('from re import compile\ndef process_data(records): return [compile(r"\\s").sub("", "( )")]', ['()']),
                              ('from collections import Counter\ndef process_data(records): return Counter("()(").most_common(1)',[['(',2]]),
                              ('import json\ndef process_data(records): return json.loads("[]")',[])]:
            result=run_function(code,[]);self.assertTrue(result['ok'],result);self.assertEqual(result['actual'],expected)
        result=run_function('def process_data(records):\n    if not isinstance(records,list): raise ValueError("records")\n    return []',{})
        self.assertEqual(result['error_type'],'ValueError')

    def test_timeout_output_and_illegal_operations(self):
        self.assertEqual(run_function('def process_data(records):\n    while True: pass',[],timeout=.2)['error_type'],'Timeout')
        self.assertFalse(run_function('def process_data(records):\n    print("answer")\n    return []',[])['ok'])
        with self.assertRaises(Q2Error):run_function('import socket\ndef process_data(records): return []',[])

    def test_two_official_points_whole_point_scoring(self):
        for count in (0,1,2):
            returns=[{'ok':True,'actual':c['expected'] if i<count else [],'elapsed_seconds':0} for i,c in enumerate(FUNCTION_CASES)]
            with patch('q2.runner.run_function',side_effect=returns):
                score=public_function_score('def process_data(records): return []')
            self.assertEqual(score['score'],count*10);self.assertEqual(len(score['results']),2)
        self.assertTrue(run_function('def process_data(records): return []',[])['ok'])
        self.assertEqual(run_function('def process_data(records): return tuple()',[])['error_type'],'TypeError')


class FakeTokenizer:
    eos_token_id=9
    def __init__(self,size=20):self.size=size
    def apply_chat_template(self,messages,**kwargs):return [1]*self.size
    def encode(self,text,**kwargs):return [3]*len(text)


class TrainingPreparationTests(unittest.TestCase):
    def test_input_mask_and_512_rejection(self):
        s=encode_sample(FakeTokenizer(),{'input':'序列：()','output':'[Valid]: YES'})
        self.assertEqual(s['labels'][:20],[-100]*20)
        self.assertEqual(s['labels'][20:],s['input_ids'][20:])
        self.assertEqual(s['labels'][-1],9)
        with self.assertRaisesRegex(Q2Error,'512'):encode_sample(FakeTokenizer(510),{'input':'x','output':'[Valid]: YES'})

    def test_lora_freeze_update_save_reload_padding(self):
        import importlib.util
        if importlib.util.find_spec('torch') is None or importlib.util.find_spec('safetensors') is None:
            self.skipTest('Install requirements.txt to run the real PyTorch LoRA check.')
        import torch
        torch.set_num_threads(1)
        from q2.lora import inject,adapter_state,base_digest,collate,save_adapter,load_adapter,tensor_digest
        class Tiny(torch.nn.Module):
            def __init__(self):
                super().__init__();self.block=torch.nn.ModuleDict({'q_proj':torch.nn.Linear(3,4),'v_proj':torch.nn.Linear(3,4)})
            def forward(self,x):return self.block['q_proj'](x)+self.block['v_proj'](x)
        model=Tiny();fresh=copy.deepcopy(model);names=inject(model,4);before=base_digest(model)
        a0=tensor_digest(adapter_state(model).items())
        opt=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=.001)
        loss=model(torch.ones(2,3)).pow(2).mean();loss.backward();opt.step()
        self.assertEqual(before,base_digest(model));self.assertNotEqual(a0,tensor_digest(adapter_state(model).items()))
        directory=Path(tempfile.mkdtemp(prefix='q2-unit-lora-',dir=ROOT/'verification'))
        identity={'revision':'unit-tiny','model_files':{'model.safetensors':{'sha256':'unit-only'}}}
        config={'format':'lmcc-native-lora-v1','base_revision':'unit-tiny','base_weight_sha256':'unit-only',
                'rank':4,'alpha':8,'dropout':0,'target_modules':['q_proj','v_proj'],'module_names':names}
        save_adapter(model,directory,config);load_adapter(fresh,directory,identity)
        self.assertEqual(tensor_digest(adapter_state(model).items()),tensor_digest(adapter_state(fresh).items()))
        batch=collate([{'input_ids':[1,2],'labels':[-100,2],'attention_mask':[1,1]},
                       {'input_ids':[1],'labels':[1],'attention_mask':[1]}],0)
        self.assertEqual(batch['labels'].tolist()[1],[1,-100]);self.assertEqual(batch['attention_mask'].tolist()[1],[1,0])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.path=Path(tempfile.mkdtemp(prefix='q2-state-',dir=ROOT/'verification'))
        self.engine=SimpleNamespace(fingerprint='unit-only',identity={'test':True},tokenizer=FakeTokenizer(),
                                    tokenizer_lock=threading.RLock(),torch=SimpleNamespace(cuda=SimpleNamespace(is_available=lambda:False)))
        self.service=Q2Service(self.engine,self.path,background=False);self.sid=self.service.view()['session']['id']
    def files(self):
        return {'train.jsonl':json.dumps({'sequence':'()','valid':'YES'})+'\r\n','submission.py':FORMAT_ONLY,
                'training_params.json':json.dumps(SUGGESTED)}
    def test_blank_defaults_and_independent_limits(self):
        v=self.service.view();self.assertEqual(v['session']['files']['train.jsonl'],'')
        self.assertIn('NotImplementedError',v['session']['files']['submission.py'])
        self.assertNotIn('debug_remaining',v);self.assertNotIn('remaining_tokens',v)
    def test_actual_preview_hash_bytes_and_old_versions(self):
        files=self.files();self.service.save(self.sid,files)
        jid=self.service.start(self.sid,'preview');self.service.run(jid);view=self.service.view();job=view['jobs'][-1]
        self.assertEqual(job['status'],'completed',job.get('error'))
        self.assertEqual(job['processed'],[{'input':'序列：()','output':'[Valid]: YES'}])
        self.assertEqual((Path(job['folder'])/'files'/'train.jsonl').read_bytes(),files['train.jsonl'].encode())
        self.service.save(self.sid,{'train.jsonl':files['train.jsonl']+' '})
        self.assertTrue(self.service.view()['jobs'][-1]['outdated'])
    def test_wrong_label_not_corrected_by_platform(self):
        f=self.files();f['train.jsonl']=json.dumps({'sequence':')(','valid':'YES'})
        self.service.save(self.sid,f);jid=self.service.start(self.sid,'preview');self.service.run(jid)
        self.assertEqual(self.service.view()['jobs'][-1]['processed'][0]['output'],'[Valid]: YES')
    def test_contract_error_not_replaced(self):
        f=self.files();f['submission.py']='def process_data(records): return []'
        self.service.save(self.sid,f);jid=self.service.start(self.sid,'preview');self.service.run(jid)
        job=self.service.view()['jobs'][-1];self.assertEqual(job['status'],'failed');self.assertIsNone(job['processed'])
    def test_lock_independent_new_and_interrupted_recovery(self):
        self.service.save(self.sid,self.files());self.service.start(self.sid,'check')
        recovered=Q2Service(self.engine,self.path,background=False)
        self.assertEqual(recovered.view()['jobs'][0]['status'],'interrupted')
        with recovered.store.edit() as st:st['sessions'][self.sid]['locked']=True
        with self.assertRaises(Q2Error):recovered.save(self.sid,{'train.jsonl':''})
        new=recovered.new();self.assertNotEqual(new,self.sid);self.assertEqual(len(recovered.view()['sessions']),2)
        recovered.select(self.sid);self.assertTrue(recovered.view()['session']['locked'])


if __name__=='__main__':unittest.main(verbosity=2)


def setUpModule():
    (Path(__file__).resolve().parents[1] / "verification").mkdir(exist_ok=True)
