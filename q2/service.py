import base64
import copy
import gc
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import uuid

from service import Store, now
from q2.rules import (FUNCTION_CASES, LOCAL, MODEL_CASES, NAMES, SIGNATURE, SUGGESTED, SYSTEM_PROMPT,
                      Q2Error, encode_sample, inspect_code, parameters, raw_records, validate_processed, version)
from q2.runner import public_function_score, run_function

ROOT=Path(__file__).resolve().parents[1]


def implementation_hash():
    h=hashlib.sha256()
    for name in ('rules.py','runner.py','function_worker.py','lora.py','train_worker.py','lifecycle.py','official.json'):
        h.update(name.encode());h.update(Path(__file__).with_name(name).read_bytes())
    return h.hexdigest()


class Q2Service:
    def __init__(self,engine,directory=None,background=True):
        self.engine=engine;self.directory=Path(directory or ROOT/'records'/'q2')
        self.store=Store(self.directory/'practice.sqlite3');self.gate=threading.RLock();self.background=background
        self.children={}
        with self.gate,self.store.edit() as state:
            for job in state['jobs'].values():
                if job['status']=='running':
                    job.update(status='interrupted',stage='interrupted',error='上次进程在任务完成前中断。日志、已完成阶段和partial产物保留；没有完成训练/重载/评分，不计作成功。')
            if state['current'] is None:self._new(state)

    def _new(self,state):
        sid=uuid.uuid4().hex
        files={'train.jsonl':'','submission.py':SIGNATURE,'training_params.json':json.dumps(SUGGESTED,indent=2)}
        state['sessions'][sid]={'id':sid,'created_at':now(),'files':files,'locked':False,'submission':None}
        state['current']=sid
        return sid

    def _get(self,state,sid):
        if sid not in state['sessions']:raise Q2Error('第二题练习不存在，请刷新。')
        return state['sessions'][sid]

    def _idle(self,state):
        if any(j['status']=='running' for j in state['jobs'].values()):raise Q2Error('第二题当前有任务进行中，请等待完成。')

    def busy(self):
        with self.gate,self.store.edit() as st:return any(j['status']=='running' for j in st['jobs'].values())

    def new(self):
        with self.gate,self.store.edit() as st:
            self._idle(st);return self._new(st)

    def select(self,sid):
        with self.gate,self.store.edit() as st:
            self._idle(st);self._get(st,sid);st['current']=sid

    def save(self,sid,updates):
        if not isinstance(updates,dict) or not updates or any(n not in NAMES for n in updates):
            raise Q2Error('只支持编辑 train.jsonl、submission.py、training_params.json。')
        limits={'train.jsonl':256*1024,'submission.py':16*1024,'training_params.json':16*1024}
        for name,value in updates.items():
            if not isinstance(value,str):raise Q2Error(name+' 必须为UTF-8文本。')
            if len(value.encode('utf-8'))>limits[name]:
                raise Q2Error(name+f' 超过 {limits[name]} 字节；参数文件16KiB为本地传输限制。')
        with self.gate,self.store.edit() as st:
            self._idle(st);s=self._get(st,sid)
            if s['locked']:raise Q2Error('本次第二题已最终提交，三份文件均已锁定。请新建独立练习。')
            s['files'].update(updates);s['saved_at']=now()

    def upload(self,sid,name,encoded):
        if name not in NAMES or not isinstance(encoded,str):raise Q2Error('上传文件名或格式错误。')
        try:value=base64.b64decode(encoded,validate=True).decode('utf-8',errors='strict')
        except (ValueError,UnicodeDecodeError) as exc:raise Q2Error(f'{name} 不是有效的UTF-8文件：{exc}') from exc
        self.save(sid,{name:value})

    def configuration(self):
        return {'runtime_fingerprint':self.engine.fingerprint,'implementation_sha256':implementation_hash(),'local_config':LOCAL}

    def start(self,sid,kind):
        if kind not in ('check','function','preview','train'):raise Q2Error('未知第二题操作。')
        with self.gate,self.store.edit() as st:
            self._idle(st);s=self._get(st,sid)
            if s['locked']:raise Q2Error('本练习已锁定；结果可查看，不能再修改或训练。')
            jid=uuid.uuid4().hex;v,hashes=version(s['files']);folder=self.directory/'tasks'/jid
            (folder/'files').mkdir(parents=True,exist_ok=False)
            for n,c in s['files'].items():(folder/'files'/n).write_bytes(c.encode('utf-8'))
            job={'id':jid,'session_id':sid,'kind':kind,'status':'running','stage':'checking',
                 'started_at':now(),'version':v,'file_hashes':hashes,'folder':str(folder),
                 'configuration':self.configuration(),'logs':[],'function_score':None,'model_score':None,
                 'processed':None,'report':None,'error':None}
            st['jobs'][jid]=job
        if self.background:threading.Thread(target=self.run,args=(jid,),daemon=True).start()
        return jid

    def event(self,jid,event):
        # Every received event is real worker progress and persisted before UI polling.
        with self.gate,self.store.edit() as st:
            j=st['jobs'][jid];j['logs'].append(event)
            if event.get('stage'):j['stage']=event['stage']
            j['progress']=event
            if event.get('event')=='model_result':j.setdefault('model_results',[]).append(event['result'])
        folder=Path(j['folder'])
        with (folder/'events.jsonl').open('a',encoding='utf-8',newline='\n') as f:
            f.write(json.dumps(event,ensure_ascii=False,allow_nan=False)+'\n')

    def run(self,jid):
        try:
            with self.gate,self.store.edit() as st:job=copy.deepcopy(st['jobs'][jid])
            folder=Path(job['folder']);files={n:(folder/'files'/n).read_bytes().decode('utf-8') for n in NAMES}
            if version(files)!=(job['version'],job['file_hashes']):raise Q2Error('任务文件快照哈希不一致。')
            inspect_code(files['submission.py'])
            if job['kind']=='function':
                score=public_function_score(files['submission.py'])
                with self.gate,self.store.edit() as st:st['jobs'][jid]['function_score']=score
            else:
                raw=raw_records(files['train.jsonl']);params=parameters(files['training_params.json'])
                with self.gate,self.store.edit() as st:
                    st['jobs'][jid]['checks']={'raw_count':len(raw),'params':params,'code_bytes':len(files['submission.py'].encode()),
                                              'raw_bytes':len(files['train.jsonl'].encode()),'raw_preview':raw}
                if job['kind'] in ('preview','train'):
                    self.event(jid,{'event':'stage','stage':'checking','message':'在独立子进程实际执行考生清洗函数'})
                    actual=run_function(files['submission.py'],raw)
                    with self.gate,self.store.edit() as st:st['jobs'][jid]['candidate_execution']=actual
                    if not actual['ok']:raise Q2Error('考生清洗函数运行失败：'+actual['error_type']+'：'+actual['error'])
                    processed=validate_processed(actual['actual'],raw)
                    with self.engine.tokenizer_lock:
                        encoded=[encode_sample(self.engine.tokenizer,row) for row in processed]
                    with self.gate,self.store.edit() as st:
                        st['jobs'][jid]['processed']=processed
                        st['jobs'][jid]['sample_tokens']=[r['tokens'] for r in encoded]
                    (folder/'processed.json').write_text(json.dumps(processed,ensure_ascii=False,indent=2),encoding='utf-8')
                if job['kind']=='train':
                    function_score=public_function_score(files['submission.py'])
                    with self.gate,self.store.edit() as st:st['jobs'][jid]['function_score']=function_score
                    payload={'version':job['version'],'file_hashes':job['file_hashes'],'processed':processed,
                             'params':params,'runtime_fingerprint':self.engine.fingerprint,'local_config':LOCAL,
                             'owner_pid':os.getpid(),
                             'implementation_sha256':job['configuration']['implementation_sha256']}
                    (folder/'job.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
                    self.event(jid,{'event':'stage','stage':'loading','message':'即将启动真实CPU LoRA训练；平台不会替换考生返回的数据'})
                    # Release a previously loaded Q1 model at a question boundary, never between its test cases.
                    with self.engine.model_lock:
                        self.engine.model=None;gc.collect()
                    env=os.environ.copy();env.pop('KMP_DUPLICATE_LIB_OK',None);env['PYTHONDONTWRITEBYTECODE']='1'
                    with (folder/'worker.stderr.log').open('wb') as stderr:
                        proc=subprocess.Popen([sys.executable,'-I','-B','-X','utf8',str(Path(__file__).with_name('train_worker.py')),str(folder)],
                                              stdout=subprocess.PIPE,stderr=stderr,env=env,text=True,encoding='utf-8',
                                              creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                        self.children[jid]=proc
                        with self.gate,self.store.edit() as st:st['jobs'][jid]['worker_pid']=proc.pid
                        final=None;failure=None
                        for line in proc.stdout:
                            try:event=json.loads(line)
                            except ValueError:
                                self.event(jid,{'event':'worker_output','message':line.rstrip()});continue
                            self.event(jid,event)
                            if event.get('event')=='completed':final=event['report']
                            if event.get('event')=='failed':failure=event.get('error')
                        exit_code=proc.wait();self.children.pop(jid,None)
                    if exit_code or final is None:
                        tail=(folder/'worker.stderr.log').read_text(encoding='utf-8',errors='replace')[-4000:]
                        raise RuntimeError(f'训练/加载/评分工作进程失败（退出码{exit_code}）：{failure or tail}；partial产物与已完成日志保留。')
                    with self.gate,self.store.edit() as st:
                        j=st['jobs'][jid];j['report']=final;j['model_score']=final['model_public_score']
                        j['public_total']=function_score['score']+final['model_public_score']
            with self.gate,self.store.edit() as st:
                st['jobs'][jid].update(status='completed',stage='success',completed_at=now())
        except BaseException as exc:
            child=self.children.pop(jid,None)
            if child is not None and child.poll() is None:
                child.terminate()
                child.wait(timeout=10)
            with self.gate,self.store.edit() as st:
                st['jobs'][jid].update(status='failed',stage='failed',error=f'{type(exc).__name__}: {exc}',completed_at=now())

    def close(self):
        for proc in list(self.children.values()):
            if proc.poll() is None:
                proc.terminate()

    def submission_preview(self,sid,jid):
        with self.gate,self.store.edit() as st:
            self._idle(st);s=self._get(st,sid)
            if s['locked']:raise Q2Error('已经最终提交，锁定快照可直接查看。')
            j=st['jobs'].get(jid)
            if not j or j['session_id']!=sid or j['kind']!='train' or j['status']!='completed':
                raise Q2Error('请选择本会话已成功完成训练、保存、重载和评分的一轮产物。')
            if j['version']!=version(s['files'])[0]:raise Q2Error('该训练属于旧文件版本，请用当前三份文件重新训练。')
            if j['configuration']!=self.configuration():raise Q2Error('当前模型或本地实现配置已变更，请重新训练。')
            path=Path(j['report']['adapter_path'])/'adapter_model.safetensors'
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=j['report']['adapter_sha256']:
                raise Q2Error('适配器文件缺失或哈希改变，不能提交。')
            config_path=path.with_name('adapter_config.json')
            if not config_path.is_file() or hashlib.sha256(config_path.read_bytes()).hexdigest()!=j['report']['adapter_config_sha256']:
                raise Q2Error('适配器配置缺失或改变，不能提交。')
            for name,digest in j['file_hashes'].items():
                if hashlib.sha256((Path(j['folder'])/'files'/name).read_bytes()).hexdigest()!=digest:
                    raise Q2Error('训练文件快照被更改，不能提交。')
            result={'job_id':jid,'version':j['version'],'file_hashes':j['file_hashes'],
                    'params':j['report']['params'],'sample_count':len(j['processed']),
                    'adapter_path':j['report']['adapter_path'],'adapter_sha256':j['report']['adapter_sha256'],
                    'adapter_config_sha256':j['report']['adapter_config_sha256'],
                    'processed_sha256':hashlib.sha256(json.dumps(j['processed'],ensure_ascii=False,sort_keys=True).encode()).hexdigest(),
                    'function_score':j['function_score']['score'],'model_score':j['model_score'],
                    'public_total':j['public_total'],'hidden_score':None,'configuration':j['configuration']}
            result['review_token']=hashlib.sha256(json.dumps(result,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            return result

    def submit(self,sid,jid,review_token):
        with self.gate:
            result=self.submission_preview(sid,jid)
            if result['review_token']!=review_token:raise Q2Error('提交预览已失效，请重新核对将锁定的版本。')
            with self.store.edit() as st:
                s=self._get(st,sid);s['locked']=True;s['submission']={**result,'submitted_at':now()}
                path=self.directory/'submissions'/sid;path.mkdir(parents=True,exist_ok=False)
                for n,c in s['files'].items():(path/n).write_bytes(c.encode('utf-8'))
                (path/'adapter').mkdir()
                for n in ('adapter_model.safetensors','adapter_config.json'):
                    (path/'adapter'/n).write_bytes((Path(result['adapter_path'])/n).read_bytes())
                job=st['jobs'][jid]
                (path/'processed.json').write_text(json.dumps(job['processed'],ensure_ascii=False,indent=2),encoding='utf-8')
                (path/'training-report.json').write_text(json.dumps(job['report'],ensure_ascii=False,indent=2),encoding='utf-8')
                s['submission']['locked_adapter_path']=str(path/'adapter')
                (path/'submission.json').write_text(json.dumps(s['submission'],ensure_ascii=False,indent=2),encoding='utf-8')

    def view(self):
        with self.gate,self.store.edit() as st:
            s=copy.deepcopy(st['sessions'][st['current']]);v,hashes=version(s['files']);s.update(version=v,file_hashes=hashes)
            jobs=[]
            for j in st['jobs'].values():
                if j['session_id']!=s['id']:continue
                item=copy.deepcopy(j);item['outdated']=j['version']!=v
                item['logs']=item['logs'][-80:]
                jobs.append(item)
            current=[j for j in jobs if not j['outdated'] and j['status']=='completed']
            train=next((j for j in reversed(current) if j['kind']=='train'),None)
            function=next((j for j in reversed(current) if j.get('function_score')),None)
            # A model score is always paired with the function score from that same train snapshot.
            scores={'function':train['function_score']['score'] if train else function['function_score']['score'] if function else None,
                    'model':train['model_score'] if train else None,
                    'public_total':train['public_total'] if train else None,'hidden':None}
            return {'session':s,'jobs':jobs,'running':any(j['status']=='running' for j in st['jobs'].values()),
                    'sessions':[{'id':x['id'],'created_at':x['created_at'],'locked':x['locked']} for x in st['sessions'].values()],
                    'scores':scores,'system_prompt':SYSTEM_PROMPT,'official_function_cases':FUNCTION_CASES,
                    'official_model_cases':MODEL_CASES,'local_config':LOCAL,'device':'cpu',
                    'cuda_available':self.engine.torch.cuda.is_available(),
                    'runtime':{**self.engine.identity,'config':LOCAL,
                               'cpu_compatibility':self.engine.identity.get('config',{}).get('process_environment',{})}}
