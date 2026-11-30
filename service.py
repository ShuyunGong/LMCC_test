import copy
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import uuid

from grading import (BUDGET, DEBUG_LIMIT, MAX_NEW, PROMPT_LIMIT, local_hidden_cases,
                     majority, strict_correct)

ROOT = Path(__file__).resolve().parent
PUBLIC = json.loads((ROOT / 'public_cases.json').read_text(encoding='utf-8'))


def now():
    return datetime.now(timezone.utc).isoformat()


class RuleError(ValueError):
    pass


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, body TEXT NOT NULL)')
            conn.execute('INSERT OR IGNORE INTO state VALUES (1, ?)',
                         (json.dumps({'current': None, 'sessions': {}, 'jobs': {}}),))

    @contextmanager
    def edit(self):
        conn = sqlite3.connect(self.path, timeout=30)
        try:
            conn.execute('PRAGMA synchronous=FULL')
            conn.execute('BEGIN IMMEDIATE')
            state = json.loads(conn.execute('SELECT body FROM state WHERE id=1').fetchone()[0])
            yield state
            conn.execute('UPDATE state SET body=? WHERE id=1', (json.dumps(state, ensure_ascii=False),))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


class Service:
    def __init__(self, engine, path=ROOT / 'records' / 'practice.sqlite3', background=True):
        self.engine = engine
        self.store = Store(path)
        self.gate = threading.RLock()
        self.background = background
        self.live = {}
        self.hidden = local_hidden_cases()
        self.all_cases = PUBLIC + self.hidden
        self.fingerprint = hashlib.sha256(json.dumps(
            {'engine': engine.fingerprint, 'cases': self.all_cases, 'rules_version': 1},
            ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        # Local conservative reservation for ANY future <=300-token system prompt,
        # either thinking mode. +64 covers tokenization at template boundaries.
        self.reserve = sum(3 * (PROMPT_LIMIT + 64 + max(
            engine.input_count('', c['input'], mode) for mode in (False, True)) + MAX_NEW)
                           for c in self.all_cases)
        with self.gate, self.store.edit() as state:
            for job in state['jobs'].values():
                if job['status'] == 'running':
                    session = state['sessions'][job['session_id']]
                    session['paused'] = True
                    session['usage_unknown'] = bool(job.get('pending'))
                    session['pause_reason'] = ('上次进程在评测期间中断。已完成调用与已知输入用量保留；'
                                               '在途生成用量未知，禁止重跑挑分。请保留记录并新建独立练习。'
                                               if job.get('pending') else
                                               '上次进程在批次期间中断，未完成批次已暂停；已知用量保留。请新建独立练习。')
                    job['status'] = 'paused'
                    job['error'] = session['pause_reason']
            if state['current'] is None:
                self._new(state)

    def _new(self, state):
        sid = uuid.uuid4().hex
        state['sessions'][sid] = {
            'id': sid, 'created_at': now(), 'prompt': '', 'thinking': False,
            'debug_used': 0, 'used_tokens': 0, 'locked': False, 'score_job': None,
            'paused': False, 'usage_unknown': False, 'pause_reason': '',
            'fingerprint': self.fingerprint, 'runtime': self.engine.identity,
            'reservation': self.reserve, 'final_result': None,
        }
        state['current'] = sid
        return sid

    def _get(self, state, sid):
        if sid not in state['sessions']:
            raise RuleError('会话不存在；请刷新。')
        return state['sessions'][sid]

    def _idle(self, state):
        if any(j['status'] == 'running' for j in state['jobs'].values()):
            raise RuleError('当前有评测进行中，请等待完成。')

    def _usable(self, session):
        if session['paused']:
            raise RuleError(session['pause_reason'])
        if session['fingerprint'] != self.fingerprint:
            raise RuleError('当前模型、分词器、测试或配置与会话创建时不同。旧会话保持原样；请恢复原配置或显式新建练习。')

    def _validate(self, prompt, thinking):
        if not isinstance(prompt, str) or not prompt.strip():
            raise RuleError('System Prompt 不能为空；未调用模型，未扣次数或 Token。')
        if type(thinking) is not bool:
            raise RuleError('thinking 必须为开或关。')
        count = self.engine.count_prompt(prompt)
        if count > PROMPT_LIMIT:
            raise RuleError(f'System Prompt 为 {count} Token，超过 300；未调用模型，未扣次数或 Token。')
        return count

    def count(self, prompt):
        if not isinstance(prompt, str) or len(prompt) > 100_000:
            raise RuleError('正文过长或类型错误。')
        count = self.engine.count_prompt(prompt)
        return {'tokens': count, 'valid': bool(prompt.strip()) and count <= PROMPT_LIMIT,
                'limit': PROMPT_LIMIT}

    def save(self, sid, prompt, thinking):
        if not isinstance(prompt, str) or len(prompt) > 100_000 or type(thinking) is not bool:
            raise RuleError('草稿格式或大小不正确。')
        with self.gate, self.store.edit() as state:
            self._idle(state)
            s = self._get(state, sid)
            self._usable(s)
            if s['locked']:
                raise RuleError('已经最终提交，Prompt 和 thinking 不可修改。')
            s.update(prompt=prompt, thinking=thinking, draft_saved_at=now())

    def new_session(self):
        with self.gate, self.store.edit() as state:
            self._idle(state)
            return self._new(state)

    def select(self, sid):
        with self.gate, self.store.edit() as state:
            self._idle(state)
            self._get(state, sid)
            state['current'] = sid

    def final_bound(self, prompt, thinking):
        return sum(3 * (self.engine.input_count(prompt, c['input'], thinking) + MAX_NEW)
                   for c in self.all_cases)

    def submit(self, sid, prompt, thinking):
        self._validate(prompt, thinking)
        with self.gate, self.store.edit() as state:
            self._idle(state)
            s = self._get(state, sid)
            self._usable(s)
            if s['locked']:
                raise RuleError('最终提交仅一次，已经锁定。')
            bound = self.final_bound(prompt, thinking)
            if s['used_tokens'] + bound > BUDGET:
                raise RuleError('余额不足以覆盖完整的 30 次最终评分调用，拒绝提交。')
            s.update(prompt=prompt, thinking=thinking, locked=True, submitted_at=now(),
                     prompt_tokens=self.engine.count_prompt(prompt), final_reservation=bound)

    def start(self, sid, kind, prompt=None, thinking=None):
        if kind not in ('debug', 'score'):
            raise RuleError('未知操作。')
        with self.gate, self.store.edit() as state:
            self._idle(state)
            s = self._get(state, sid)
            self._usable(s)
            if kind == 'debug':
                if s['locked']:
                    raise RuleError('已提交，不能继续调试。')
                self._validate(prompt, thinking)
                if s['debug_used'] >= DEBUG_LIMIT:
                    raise RuleError('公开调试已用完 20 次。')
                bound = sum(self.engine.input_count(prompt, c['input'], thinking) + MAX_NEW for c in PUBLIC)
                if s['used_tokens'] + bound + s['reservation'] > BUDGET:
                    raise RuleError('余额不足以完成整批 5 点并保留最终评分额度，未启动，未扣次数。')
                s.update(prompt=prompt, thinking=thinking)
                s['debug_used'] += 1
            else:
                if not s['locked']:
                    raise RuleError('请先最终提交以锁定作答。')
                if s['score_job']:
                    raise RuleError('该提交的模拟评分已经启动过，不能重复运行或挑最高分。')
                prompt, thinking = s['prompt'], s['thinking']
                bound = self.final_bound(prompt, thinking)
                if s['used_tokens'] + bound > BUDGET:
                    raise RuleError('余额不足以完整评分。')
            jid = uuid.uuid4().hex
            state['jobs'][jid] = {'id': jid, 'session_id': sid, 'kind': kind,
                                  'status': 'running', 'started_at': now(), 'prompt': prompt,
                                  'thinking': thinking, 'prompt_tokens': self.engine.count_prompt(prompt),
                                  'results': [], 'pending': None,
                                  'total': 5 if kind == 'debug' else 30, 'stage': '等待加载模型',
                                  'batch_upper_bound': bound}
            if kind == 'score':
                s['score_job'] = jid
        if self.background:
            threading.Thread(target=self.run_job, args=(jid,), daemon=True).start()
        return jid

    def _progress(self, jid, generated):
        with self.gate:
            self.live[jid] = generated

    def run_job(self, jid):
        try:
            with self.gate, self.store.edit() as state:
                job = copy.deepcopy(state['jobs'][jid])
                state['jobs'][jid]['stage'] = '加载模型（首次运行需要等待；后续复用）'
            self.engine.load()
            cases = PUBLIC if job['kind'] == 'debug' else self.all_cases
            repeat = 1 if job['kind'] == 'debug' else 3
            for case in cases:
                for attempt in range(1, repeat + 1):
                    count = self.engine.input_count(job['prompt'], case['input'], job['thinking'])
                    with self.gate, self.store.edit() as state:
                        current = state['jobs'][jid]
                        s = state['sessions'][job['session_id']]
                        if s['used_tokens'] + count + MAX_NEW > BUDGET:
                            raise RuntimeError('内部预算保护触发，暂停批次。')
                        # Input is known. Generation remains unknown until its record is committed.
                        s['used_tokens'] += count
                        current['pending'] = {'case_id': case['id'], 'attempt': attempt,
                                              'input_tokens': count, 'started_at': now()}
                        current['stage'] = f"正在运行 {case['id']}，第 {attempt}/{repeat} 次"
                        self.live[jid] = 0
                    result = self.engine.generate(job['prompt'], case['input'], job['thinking'],
                                                  lambda n: self._progress(jid, n))
                    if result['input_tokens'] != count or not 0 < result['generated_tokens'] <= MAX_NEW:
                        raise RuntimeError('模型返回的 Token 计数不符合记录，暂停核对。')
                    result.update(case=case, attempt=attempt,
                                  correct=strict_correct(result['final'], case['expected'], result['complete']))
                    with self.gate, self.store.edit() as state:
                        s = state['sessions'][job['session_id']]
                        s['used_tokens'] += result['generated_tokens']
                        current = state['jobs'][jid]
                        current['results'].append(result)
                        current['pending'] = None
                        current['stage'] = f"已完成 {len(current['results'])}/{current['total']} 次调用"
                        self.live.pop(jid, None)
            with self.gate, self.store.edit() as state:
                current = state['jobs'][jid]
                if job['kind'] == 'score':
                    points = []
                    for case in self.all_cases:
                        attempts = [r for r in current['results'] if r['case']['id'] == case['id']]
                        points.append({'case': case, **majority(attempts)})
                    public_score = sum(p['score'] for p in points[:5])
                    local_score = sum(p['score'] for p in points[5:])
                    summary = {'label': '本地模拟总分（非官方成绩）', 'public': public_score,
                               'self_built': local_score, 'total': public_score + local_score,
                               'points': points}
                    current['summary'] = summary
                    state['sessions'][job['session_id']]['final_result'] = summary
                else:
                    current['summary'] = {'label': '公开调试成绩（单次调用，不是最终成绩）',
                                          'total': 10 * sum(r['correct'] for r in current['results']), 'max': 50}
                current.update(status='completed', completed_at=now(), stage='全部调用完成')
        except BaseException as exc:
            with self.gate, self.store.edit() as state:
                job = state['jobs'][jid]
                s = state['sessions'][job['session_id']]
                s['paused'] = True
                s['usage_unknown'] = bool(job['pending'])
                reason = f'{type(exc).__name__}: {exc}'
                s['pause_reason'] = ('评测故障，当前会话已暂停。' +
                                     ('在途生成用量未知；余额仅是已知用量的上界。' if job['pending'] else '无在途调用，用量已知。') +
                                     '已完成调用保留，未完成调用不伪造答案、不重跑挑分。' + reason)
                job.update(status='paused', error=s['pause_reason'], stage='故障暂停')

    def view(self):
        with self.gate, self.store.edit() as state:
            s = copy.deepcopy(state['sessions'][state['current']])
            jobs = [copy.deepcopy(j) for j in state['jobs'].values() if j['session_id'] == s['id']]
            for job in jobs:
                job['live_generated_tokens'] = self.live.get(job['id'])
                # Exact input/output token IDs stay in SQLite evidence, not large polling responses.
                for row in job['results']:
                    row.pop('generated_ids', None)
                    row.pop('request_ids', None)
            s['remaining_tokens'] = BUDGET - s['used_tokens']
            s['debug_remaining'] = DEBUG_LIMIT - s['debug_used']
            s['prompt_tokens'] = self.engine.count_prompt(s['prompt'])
            s['config_matches'] = s['fingerprint'] == self.fingerprint
            sessions = [{'id': v['id'], 'created_at': v['created_at'], 'locked': v['locked'],
                         'paused': v['paused'], 'used_tokens': v['used_tokens']} for v in state['sessions'].values()]
            return {'session': s, 'sessions': sessions, 'jobs': jobs, 'public_cases': PUBLIC,
                    'running': any(j['status'] == 'running' for j in state['jobs'].values()),
                    'limits': {'budget': BUDGET, 'prompt': PROMPT_LIMIT, 'generation': MAX_NEW,
                               'debug': DEBUG_LIMIT},
                    'notice': '官方隐藏 5 点未公开，不能复现。自建模拟隐藏 5 点仅在提交后评分时展示；本地模拟总分不是官方成绩。'}
