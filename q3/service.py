"""Persistent timed exams, real API/tool loop, immutable automatic grading."""
import copy
from decimal import Decimal, ROUND_HALF_UP
import difflib
import hashlib
import json
from pathlib import Path
import shutil
import threading
import time
import uuid

from service import Store, RuleError
from .cases import public_cases
from .config import Client, Counter, APIError, ROOT, LOCAL, LIMITS, SYSTEM, TOOLS, coefficient, validate_usage
from .grader import grade
from .preview import Preview
from .sandbox import Sandbox, files


class Q3Service:
    def __init__(self, directory, background=True, client=None, counter=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.directory / 'q3.sqlite3')
        self.gate = threading.RLock()
        self.sandboxes, self.previews, self.workers = {}, {}, {}
        self.closing = threading.Event()
        self.background = background
        self.config_error = ''
        try:
            self.client = client or Client()
            self.counter = counter or Counter()
        except Exception:
            self.client = self.counter = None
            self.config_error = '第三题配置或官方分词器不可用，请检查根目录key.env和q3/tokenizer；密钥不会显示。'
        self.availability = Sandbox.availability()
        self.spec = (ROOT.parent / 'evidence' / 'q3-document-extracted.txt').read_text(encoding='utf-8')
        self.initial = json.loads((ROOT / 'initial-manifest.json').read_text(encoding='utf-8'))
        fingerprint_data = {'local':LOCAL,'limits':LIMITS,'system':SYSTEM,'tools':TOOLS,'spec':self.spec,'initial':self.initial,
                            'tokenizer': self.counter.manifest if self.counter else None,
                            'model':self.client.model if self.client else None,
                            'base_url':self.client.base if self.client else None}
        self.fingerprint = hashlib.sha256(json.dumps(fingerprint_data,sort_keys=True).encode()).hexdigest()
        with self.store.edit() as state:
            for s in state['sessions'].values():
                if s['busy'] or s.get('pending'):
                    s['busy'] = False
                    s['paused'] = True
                    s['pause_reason'] = '上次后端在Agent执行期间中断；已知用量保留，在途用量未知，暂停核账。请保留旧场次，另建练习。'
                    s['usage_unknown'] = bool(s.get('pending'))
                if s.get('grading') == 'running':
                    s['grading'] = 'interrupted'
                    s['grade_error'] = '评分进程中断，作品仍锁定；将在同一快照上自动恢复，不能换作品挑分。'
        if background:
            threading.Thread(target=self._watch,daemon=True).start()

    def _workspace(self, sid): return self.directory / 'sessions' / sid / 'workspace'
    def _snapshot(self, sid): return self.directory / 'sessions' / sid / 'submitted'

    def _get(self, state, sid):
        if sid not in state['sessions']:
            raise RuleError('第三题场次不存在，请刷新。')
        return state['sessions'][sid]

    def _sandbox(self, sid):
        if sid not in self.sandboxes:
            with self.store.edit() as state:
                image=state['sessions'][sid]['runtime']['sandbox'].get('image_id')
            self.sandboxes[sid] = Sandbox(self._workspace(sid),sid,image)
        return self.sandboxes[sid]

    def _event(self, s, kind, text, **fields):
        s['events'].append({'at':time.time(),'kind':kind,'text':text,**fields})

    def _persist_clean(self, value):
        return self.client.clean(value) if self.client else value

    def new(self):
        if self.config_error:
            raise RuleError(self.config_error)
        self.availability = Sandbox.availability()
        if not self.availability['ready']:
            raise RuleError(self.availability['message'])
        with self.gate, self.store.edit() as state:
            if any(s['busy'] or s.get('stop_requested') and not s['locked'] for s in state['sessions'].values()):
                raise RuleError('Agent执行或提交冻结中，请等待结束。')
            for name, expected in self.initial.items():
                if hashlib.sha256((ROOT/'initial'/name).read_bytes()).hexdigest() != expected:
                    raise RuleError('初始练习项目校验失败，未新建场次。')
            sid = uuid.uuid4().hex
            shutil.copytree(ROOT/'initial',self._workspace(sid))
            created = time.time()
            s = {'id':sid,'created_at':created,'deadline':created+LIMITS['seconds'],'tokens':0,'requests':0,
                 'locked':False,'stop_requested':False,'busy':False,'paused':False,'usage_unknown':False,
                 'pause_reason':'','pending':None,'messages':[{'role':'system','content':SYSTEM+self.spec}],
                 'events':[],'ledger':[],'fingerprint':self.fingerprint,'runtime':{'model':self.client.model,
                 'base_url':self.client.base,'local':LOCAL,'limits':LIMITS,'tokenizer':self.counter.manifest,
                 'sandbox':self.availability},'grading':None,'result':None,'preview_port':0,'preview_cap':None,
                 'lock_reason':None,'snapshot_hashes':None,'locked_tokens':None,'settled':False}
            state['sessions'][sid]=s
            state['current']=sid
            self._event(s,'new','独立练习已开始，截止时间已固定。')
        return sid

    def select(self, sid):
        with self.gate, self.store.edit() as state:
            self._get(state,sid)
            state['current']=sid

    def _usable(self, s):
        if s['locked'] or s['stop_requested']:
            raise RuleError('第三题作品已提交、到期或正在冻结，不能继续修改。')
        if s['paused']:
            raise RuleError(s['pause_reason'])
        if time.time() >= s['deadline']:
            raise RuleError('40分钟已到，作品将自动冻结评分。')
        if s['requests'] >= LIMITS['requests'] or s['tokens'] >= LIMITS['tokens']:
            raise RuleError('请求次数或Token用量已达上限，作品将自动冻结评分。')
        if s['fingerprint'] != self.fingerprint:
            raise RuleError('本地固定配置已改变，旧场次不能继续；请恢复配置或新建独立练习。')

    def chat(self, sid, text):
        if not isinstance(text,str) or not text.strip() or len(text)>16000:
            raise RuleError('请输入1—16000字符的对话消息（本地长度限制）。')
        with self.gate, self.store.edit() as state:
            s=self._get(state,sid)
            self._usable(s)
            if s['busy'] or any(x['busy'] for x in state['sessions'].values()):
                raise RuleError('Agent仍在执行，不能重复发送或并发调用。')
            s['messages'].append({'role':'user','content':self._persist_clean(text)})
            s['busy']=True
            self._event(s,'user',self._persist_clean(text))
        worker=threading.Thread(target=self._turn,args=(sid,),daemon=True)
        self.workers[sid]=worker
        worker.start()

    def _cancelled(self,sid):
        with self.store.edit() as state:
            s=state['sessions'][sid]
            return self.closing.is_set() or s['stop_requested'] or s['locked'] or s['paused'] or time.time()>=s['deadline']

    def _turn(self,sid):
        try:
            for round_index in range(4):
                with self.gate, self.store.edit() as state:
                    s=state['sessions'][sid]
                    if s['stop_requested'] or s['locked'] or time.time()>=s['deadline']: break
                    if s['requests']>=80 or s['tokens']>=160000: break
                    messages=copy.deepcopy(s['messages'])
                    counted=self.counter.count(messages)
                    reserved=counted+(counted+9)//10+512
                    available=160000-s['tokens']-reserved
                    if available<=0:
                        s['stop_requested']=True
                        s['lock_reason']='剩余额度不足以预约完整输入，停止调用并冻结当前作品（本地保守预约）。'
                        self._event(s,'budget',s['lock_reason'])
                        break
                    max_output=min(8192,available)
                    s['requests']+=1
                    pending={'request':s['requests'],'local_input_tokens':counted,'reserved_input':reserved,
                             'max_output':max_output,'started_at':time.time(),'turn_index':round_index+1}
                    s['pending']=pending
                    self._event(s,'request',f"模型请求 {s['requests']}/80，本轮 {round_index+1}/4，等待真实API响应。",**pending)
                response=self.client.complete(messages,max_output)
                # Account usage BEFORE interpreting model content; errors do not erase charges.
                usage_error=None
                with self.gate, self.store.edit() as state:
                    s=state['sessions'][sid]
                    record={**pending,'response_id':response.get('id'),'response_model':response.get('model'),'usage':response.get('usage'),
                            'seconds':round(time.time()-pending['started_at'],3)}
                    try:
                        usage=validate_usage(response,reserved,max_output)
                    except APIError as exc:
                        usage_error=exc
                        s['ledger'].append(record)
                    else:
                        s['tokens']+=usage['total_tokens']
                        s['ledger'].append(record)
                        s['pending']=None
                        self._event(s,'usage',f"实际输入{usage['prompt_tokens']}，输出{usage['completion_tokens']} Token；缓存输入照计，推理不重复计。")
                if usage_error: raise usage_error
                with self.gate,self.store.edit() as state:
                    s=state['sessions'][sid]
                    choices=response.get('choices')
                    if not isinstance(choices,list) or not choices:
                        raise APIError('API用量已计入，但没有可用的模型消息；本轮暂停。')
                    message=choices[0]['message']
                    message={k:v for k,v in message.items() if k in ('role','content','tool_calls','reasoning_content')}
                    message['role']='assistant'
                    s['messages'].append(message)
                    if message.get('content'):
                        self._event(s,'assistant',message['content'])
                    calls=message.get('tool_calls') or []
                    if s['stop_requested'] or s['locked'] or time.time()>=s['deadline']:
                        break
                    if choices[0].get('finish_reason')=='length' and not calls:
                        self._event(s,'paused_turn','本次模型输出达到上限，本轮暂停；不补写模型回答。')
                if not calls: break
                for call in calls:
                    if self._cancelled(sid): break
                    function=call.get('function',{})
                    name=function.get('name','')
                    try:
                        args=json.loads(function.get('arguments','{}'))
                        if not isinstance(args,dict): raise ValueError('工具参数须为对象。')
                        with self.gate,self.store.edit() as state:
                            self._event(state['sessions'][sid],'tool_start',name+' 正在实际执行',arguments=args)
                        value=self._sandbox(sid).execute(name,args,lambda:self._cancelled(sid))
                        value=self._persist_clean(value)
                    except (ValueError, OSError, json.JSONDecodeError):
                        value={'error':'工具执行失败：参数、路径、权限、文件或沙箱限制不满足。未假装成功。'}
                    with self.gate,self.store.edit() as state:
                        s=state['sessions'][sid]
                        s['messages'].append({'role':'tool','tool_call_id':call['id'],'content':json.dumps(value,ensure_ascii=False)})
                        self._event(s,'tool_result',name+' 已返回真实结果',result=value)
                if round_index==3:
                    with self.store.edit() as state:
                        self._event(state['sessions'][sid],'paused_turn','已达到本条消息4次请求上限；已执行工具并保留结果，等待你继续对话。')
        except Exception as exc:
            with self.gate,self.store.edit() as state:
                s=state['sessions'][sid]
                s['paused']=True
                s['usage_unknown']=bool(s['pending'])
                s['pause_reason']=str(exc) if isinstance(exc,APIError) else 'Agent发生故障，本轮已暂停；在途用量若未知须核账。'
                self._event(s,'error',s['pause_reason'])
        finally:
            with self.gate,self.store.edit() as state:
                s=state['sessions'][sid]
                s['busy']=False
                if s['locked']:
                    s['locked_tokens']=None if s['usage_unknown'] else s['tokens']
                    s['settled']=not s['usage_unknown']
            self._check_freeze(sid)

    def submit(self,sid):
        # This endpoint has no model call. Lock intent is persistent before stopping tools.
        with self.gate,self.store.edit() as state:
            s=self._get(state,sid)
            if s['locked'] or s['stop_requested']:
                raise RuleError('本场已提交或正在冻结，不能再次提交。')
            s['stop_requested']=True
            s['lock_reason']='考生最终提交'
            self._event(s,'submit','已接受最终提交，停止Agent工具并冻结当前文件；不能继续修改。')
        self._freeze(sid)

    def _check_freeze(self,sid):
        with self.gate,self.store.edit() as state:
            s=state['sessions'][sid]
            required = s['stop_requested'] or time.time()>=s['deadline'] or (not s['busy'] and s['requests']>=80) or s['tokens']>=160000
            if required and not s['locked']:
                s['stop_requested']=True
                s['lock_reason']=s['lock_reason'] or '到达截止时间、Token或请求次数上限'
            else: return
        self._freeze(sid)

    def _freeze(self,sid):
        sandbox=self._sandbox(sid)
        sandbox.stop()
        # Tools see persistent stop_requested; wait for the active shell to stop before copying.
        deadline=time.monotonic()+20
        while sandbox.active and time.monotonic()<deadline:
            time.sleep(.05)
        with self.gate,sandbox.gate,self.store.edit() as state:
            s=state['sessions'][sid]
            if s['locked']: return
            if sandbox.active:
                s['paused']=True
                s['pause_reason']='工具未完全停止，作品冻结等待处理，禁止后续修改或模型调用。'
                return
            current=files(self._workspace(sid))
            snapshot=self._snapshot(sid)
            if not snapshot.exists(): shutil.copytree(self._workspace(sid),snapshot)
            s['snapshot_hashes']={n:v['sha256'] for n,v in current.items()}
            s['locked']=True
            s['locked_at']=time.time()
            s['locked_tokens']=None if s['pending'] else s['tokens']
            s['settled']=not bool(s['pending']) and not s['usage_unknown']
            self._event(s,'locked','作品快照已锁定。自动运行公开测试，不消耗模型Token。')
            if sid in self.previews: self.previews[sid].root=snapshot
        self._start_grade(sid)

    def _start_grade(self,sid):
        if not self.background: return
        with self.gate,self.store.edit() as state:
            s=state['sessions'][sid]
            if not s['locked'] or s['result'] or s['grading'] in ('running','failed'): return
            s['grading']='running'
        threading.Thread(target=self._grade,args=(sid,),daemon=True).start()

    def _grade(self,sid):
        try:
            def progress(case,text):
                with self.store.edit() as state:
                    state['sessions'][sid]['grade_progress']=case+' '+text
            actual=files(self._snapshot(sid))
            with self.store.edit() as state:
                expected=state['sessions'][sid]['snapshot_hashes']
            if {n:v['sha256'] for n,v in actual.items()}!=expected:
                raise ValueError('锁定快照校验失败。')
            result=grade(self._snapshot(sid),self.directory/'sessions'/sid/('chrome-'+uuid.uuid4().hex),progress)
            with self.gate,self.store.edit() as state:
                s=state['sessions'][sid]
                s['result']=result
                s['grading']='complete'
                s['grade_progress']='十个独立子场景已运行；失败场景在首个差异处停止，后续步骤明确标为未执行。'
                self._event(s,'grade',f"公开功能分 {result['public_score']}/50；隐藏50分未知。")
        except Exception:
            with self.store.edit() as state:
                s=state['sessions'][sid]
                s['grading']='failed'
                s['grade_error']='自动评分基础设施故障；作品保持锁定，未伪造0分。请保留记录，由维护者在同一快照上修复后恢复。'

    def _watch(self):
        while not self.closing.wait(.3):
            try:
                with self.store.edit() as state:
                    ids=list(state['sessions'])
                for sid in ids:
                    try:
                        self._check_freeze(sid)
                        self._start_grade(sid)
                    except Exception:
                        with self.store.edit() as state:
                            s=state['sessions'][sid]
                            reason='自动冻结或评分调度故障，已暂停后续调用；作品尚未伪造评分，请保留记录。'
                            if s['pause_reason']!=reason:
                                s['paused']=True
                                s['pause_reason']=reason
                                self._event(s,'error',reason)
            except Exception:
                # Never print exception values (API configuration is private).
                pass

    def _diffs(self,sid,locked):
        actual=files(self._snapshot(sid) if locked else self._workspace(sid))
        initial=files(ROOT/'initial')
        changes=[]
        for name in sorted(set(initial)|set(actual)):
            a,b=initial.get(name),actual.get(name)
            if a and b and a['sha256']==b['sha256']: continue
            diff=''.join(difflib.unified_diff((a or {}).get('text','').splitlines(True),
                    (b or {}).get('text','').splitlines(True),fromfile='初始/'+name,tofile='当前/'+name))
            changes.append({'path':name,'diff':diff,'sha256':(b or {}).get('sha256'),'deleted':b is None})
        return self._persist_clean(changes)

    def view(self):
        with self.gate,self.store.edit() as state:
            sid=state['current']
            s=copy.deepcopy(state['sessions'].get(sid))
            summaries=[{k:x.get(k) for k in ('id','created_at','deadline','tokens','requests','locked','grading','usage_unknown')}
                       for x in reversed(list(state['sessions'].values()))]
        result={'session':None,'sessions':summaries,'config_error':self.config_error,'sandbox':self.availability,
                'spec':self.spec,'public_cases':public_cases(),'local':LOCAL,'limits':LIMITS}
        if not s: return result
        s.pop('messages',None)
        s['remaining_seconds']=max(0,int(s['deadline']-(s['locked_at'] if s['locked'] else time.time())))
        s['token_balance']=max(0,160000-s['tokens'])
        s['coefficient']=coefficient(s['tokens']) if not s['usage_unknown'] and not(s['locked'] and not s['settled']) else None
        if s['result'] and s['settled']:
            t=Decimal(s['locked_tokens'])
            factor=max(Decimal('0.5'),Decimal(1)-Decimal('0.5')*max(Decimal(0),t-Decimal(100000))/Decimal(60000))
            value=Decimal(s['result']['public_score'])*factor
            s['result']['weighted_public_score']=str(value.quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
        s['preview_url']=None
        try:
            with self.gate:
                if sid not in self.previews:
                    self.previews[sid]=Preview(self._snapshot(sid) if s['locked'] else self._workspace(sid),
                                              s['preview_port'],s['preview_cap'])
                    with self.store.edit() as state:
                        state['sessions'][sid]['preview_port']=self.previews[sid].port
                        state['sessions'][sid]['preview_cap']=self.previews[sid].capability
                s['preview_url']=self.previews[sid].url
            s['changes']=self._diffs(sid,s['locked'])
        except Exception:
            s['changes']=[]
            s['preview_error']='预览端口或工作区暂不可用；原截止时间和记录保持。'
        result['session']=s
        return self._persist_clean(result)

    def close(self):
        self.closing.set()
        for sandbox in self.sandboxes.values(): sandbox.stop()
        for preview in self.previews.values(): preview.close()
