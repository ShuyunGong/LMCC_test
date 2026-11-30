'use strict';
let state, csrf, busy = false, initialized = false, dirty = false, counting, countSeq = 0;
let countValid = false, pollBusy = false, lastJobs = '';
const $ = id => document.getElementById(id);
const node = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
function message(text, error=false) { $('message').textContent = text; $('message').className = error ? 'error' : 'good'; }
async function post(path, data={}) {
  const r = await fetch('/api/' + path, {method:'POST',headers:{'Content-Type':'application/json','X-Session-Token':csrf},body:JSON.stringify(data)});
  const result = await r.json(); if (!r.ok) throw new Error(result.error || '请求失败'); return result;
}
function form() { return {session_id:state.session.id,prompt:$('prompt').value,thinking:$('thinking').checked}; }
function controls() {
  if (!state) return;
  const s=state.session, disabled=busy || state.running, frozen=s.locked || s.paused || !s.config_matches;
  $('prompt').disabled=disabled || frozen; $('thinking').disabled=disabled || frozen;
  $('save').disabled=disabled || frozen;
  $('debug').disabled=disabled || frozen || !countValid || !s.debug_remaining;
  $('submit').disabled=disabled || frozen || !countValid;
  $('score').disabled=disabled || !s.locked || s.paused || !s.config_matches || !!s.score_job;
  $('new').disabled=disabled;
  for (const b of $('sessions').querySelectorAll('button')) b.disabled=disabled;
}
async function checkCount() {
  const seq=++countSeq, prompt=$('prompt').value;
  try {
    const result=await post('count',{prompt}); if (seq!==countSeq) return;
    countValid=result.valid; $('count').textContent=`Prompt 正文：${result.tokens} / 300 Token` + (!prompt.trim() ? ' · 不能为空' : result.tokens>300 ? ' · 已超限' : ' · 长度合法');
    $('count').className=result.valid ? 'good' : 'error'; controls();
  } catch(e) { countValid=false; $('count').textContent=e.message; controls(); }
}
function table(headers, rows) {
  const wrap=node('div',undefined,'tablewrap'), t=node('table'), head=node('tr');
  headers.forEach(h=>head.append(node('th',h))); const thead=node('thead'); thead.append(head); t.append(thead);
  const body=node('tbody'); for (const row of rows) {const tr=node('tr'); row.forEach(v=>tr.append(node('td',String(v)))); body.append(tr);} t.append(body);wrap.append(t);return wrap;
}
function renderJobs(jobs) {
  const signature=JSON.stringify(jobs.map(j=>[j.id,j.status,j.results.length]));
  if (signature===lastJobs) return; lastJobs=signature; $('jobs').replaceChildren();
  if (!jobs.length) {$('jobs').append(node('p','暂无评测记录。保存草稿和检查长度不会调用模型。','muted'));return;}
  for (const j of [...jobs].reverse()) {
    const box=node('div',undefined,'job');
    box.append(node('h3',`${j.kind==='debug'?'公开调试':'模拟考后评分'} · ${new Date(j.started_at).toLocaleString('zh-CN')} · ${j.status==='completed'?'已完成':j.status==='paused'?'已暂停':'进行中'}`));
    box.append(node('p',`正文 ${j.prompt_tokens} Token；thinking ${j.thinking?'开':'关'}；已完成 ${j.results.length}/${j.total} 次调用。`,'muted'));
    if(j.error) box.append(node('p',j.error,'error'));
    if(j.summary) { const q=j.summary;box.append(node('p',j.kind==='debug'?`${q.label}：${q.total}/50`:`${q.label}：${q.total}/100（公开 ${q.public}/50，自建加测 ${q.self_built}/50）`));
      if(q.points) box.append(table(['测试点','来源','正确次数','该点计分依据'],q.points.map(p=>[p.case.id,p.case.source,`${p.correct_count}/3`,p.basis])));
    }
    const prompt=node('details');prompt.append(node('summary','本轮作答快照'),node('pre',j.prompt));box.append(prompt);
    if(j.results.length) {
      box.append(table(['点 / 次数','来源及完整输入','最终答案（原样）','标准答案','结果','Token / 耗时'],j.results.map(r=>[`${r.case.id} / ${r.attempt}`,`${r.case.source}\n${r.case.input}`,r.final || '（未形成最终答案）',r.case.expected,r.correct?'正确':r.complete?'错误':'错误：未完整结束',`输入 ${r.input_tokens}\n生成 ${r.generated_tokens}\n合计 ${r.input_tokens+r.generated_tokens}\n${r.elapsed_seconds} 秒`])));
      const details=node('details');details.append(node('summary','查看思考、原始输出与结束原因'));
      for(const r of j.results) {details.append(node('p',`${r.case.id} / 第 ${r.attempt} 次 · ${r.finish_reason}`),node('pre',`思考：\n${r.thinking || '（无）'}\n\n原始生成：\n${r.raw}`));} box.append(details);
    }
    $('jobs').append(box);
  }
}
function render(next) {
  const changed=state && state.session.id!==next.session.id;
  state=next;csrf=next.csrf;const s=next.session;
  if(!initialized || changed) { initialized=true;dirty=false;$('prompt').value=s.prompt;$('thinking').checked=s.thinking;checkCount(); }
  else if(s.locked && !dirty) {$('prompt').value=s.prompt;$('thinking').checked=s.thinking;}
  $('stats').replaceChildren();
  for(const [value,label] of [[s.debug_remaining+' / 20','剩余公开调试次数'],[s.usage_unknown?'用量待核对':s.remaining_tokens.toLocaleString(),'Token 余额'],[s.locked?'已锁定':'未提交','最终提交状态'],[s.reservation.toLocaleString(),'本地评分预留 Token']]) {const box=node('div',undefined,'stat');box.append(node('b',value),node('span',label));$('stats').append(box);}
  $('sessionLabel').textContent=`会话 ${s.id.slice(0,12)} · ${new Date(s.created_at).toLocaleString('zh-CN')} · 已知累计用量 ${s.used_tokens.toLocaleString()} Token`+(s.usage_unknown?'（下界，存在未知生成用量）':'');
  $('pause').hidden=!s.paused && s.config_matches;
  $('pause').textContent=s.paused?s.pause_reason:!s.config_matches?'会话配置与当前程序不同，已禁止修改或评测。请恢复原配置或新建独立练习。':'';
  const running=next.jobs.find(j=>j.status==='running');
  $('progress').textContent=running?`${running.stage} · 已完成 ${running.results.length}/${running.total}`+(running.live_generated_tokens!==null?` · 当前调用已生成 ${running.live_generated_tokens} Token`:''):'';
  renderJobs(next.jobs);
  if(!$('public').childNodes.length) $('public').append(table(['测试点','官方完整输入','官方标准答案'],next.public_cases.map(c=>[c.id,c.input,c.expected])));
  $('sessions').replaceChildren();
  for(const item of [...next.sessions].reverse()) {const row=node('div',undefined,'session');row.append(node('span',`${item.id.slice(0,12)} · ${new Date(item.created_at).toLocaleString('zh-CN')} · ${item.paused?'已暂停':item.locked?'已锁定':'可练习'} · ${item.used_tokens} Token`));
    if(item.id===s.id) row.append(node('span','当前会话','muted')); else {const b=node('button','查看','secondary');b.onclick=()=>action('select',{session_id:item.id},true);row.append(b);} $('sessions').append(row);}
  $('runtime').textContent=JSON.stringify(s.runtime,null,2);controls();
}
async function refresh() {if(pollBusy)return;pollBusy=true;try {const r=await fetch('/api/state');if(!r.ok)throw new Error('状态读取失败');render(await r.json());}catch(e){message(`连接后端失败：${e.message}。请保持后端运行；刷新不会清空额度。`,true);}finally{pollBusy=false;}}
async function action(name,data,discard=false) {
  if(busy)return;
  if(discard && dirty && !confirm('有尚未保存的编辑。切换后将丢弃这些编辑，是否继续？'))return;
  busy=true;controls();
  try { const r=await post(name,data);if(['save','debug','submit'].includes(name))dirty=false;message(r.message || (name==='new'?'已创建独立练习，旧记录仍保留。':'操作已接受。'));await refresh(); }
  catch(e) {message(e.message,true);} finally {busy=false;controls();}
}
$('prompt').addEventListener('input',()=>{dirty=true;countValid=false;controls();clearTimeout(counting);counting=setTimeout(checkCount,250);});
$('thinking').addEventListener('change',()=>{dirty=true;});
$('save').onclick=()=>action('save',form());$('debug').onclick=()=>action('debug',form());
$('submit').onclick=()=>{if(confirm('最终提交仅一次，将锁定当前 Prompt 和 thinking，之后不能修改。本操作不调用模型。确认提交？'))action('submit',form());};
$('score').onclick=()=>{if(confirm('将按锁定作答运行 10 点×3 次真实模型调用，消耗预算。该提交不能重复评分。确认开始？'))action('score',{session_id:state.session.id});};
$('new').onclick=()=>{if(confirm('新建独立练习将保留旧会话，额度只在新会话重新计算。确认新建？'))action('new',{},true);};
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
refresh();setInterval(refresh,1200);
