'use strict';
let state,csrf,posting=false,first=true,loadedVersion='',loadedSession='',review=null,lastJobs='';
const dirty=new Set(),editors={},uploads={};
const names=['train.jsonl','submission.py','training_params.json'];
const $=id=>document.getElementById(id);
const el=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;};
const pretty=x=>JSON.stringify(x,null,2);
const stages={checking:'检查中',loading:'加载模型中',training:'训练中',saving:'保存中',reloading:'重载中',scoring:'模型评分中',success:'成功',failed:'失败',interrupted:'中断'};
function msg(text,error=false){$('message').textContent=text;$('message').className=error?'error':'good';}
async function post(op,data={}){const r=await fetch('/api/q2/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Session-Token':csrf},body:JSON.stringify(data)});const d=await r.json();if(!r.ok)throw new Error(d.error||'请求失败');return d;}
function invalidate(){review=null;$('reviewText').hidden=true;$('submit').disabled=true;}
function controls(){if(!state)return;const blocked=posting||state.running,locked=state.session.locked;
  for(const n of names){editors[n].disabled=blocked||locked;uploads[n].disabled=blocked||locked;}
  $('save').disabled=blocked||locked||!dirty.size;
  for(const id of ['check','function','preview','train'])$(id).disabled=blocked||locked||!!dirty.size;
  $('new').disabled=blocked;$('artifact').disabled=blocked||locked;
  $('review').disabled=blocked||locked||!!dirty.size||!$('artifact').value;
  $('submit').disabled=blocked||locked||!!dirty.size||!review;
  for(const b of $('sessions').querySelectorAll('button'))b.disabled=blocked;
}
function table(headers,rows){const wrap=el('div',undefined,'tablewrap'),t=el('table'),head=el('thead'),tr=el('tr');headers.forEach(x=>tr.append(el('th',x)));head.append(tr);t.append(head);const body=el('tbody');for(const row of rows){const r=el('tr');row.forEach(x=>r.append(el('td',String(x))));body.append(r);}t.append(body);wrap.append(t);return wrap;}
for(const name of names){const box=el('div',undefined,'file-editor'),row=el('div',undefined,'row');row.append(el('h3',name));const upload=el('input');upload.type='file';upload.accept=name.endsWith('.py')?'.py':name.endsWith('.jsonl')?'.jsonl':'.json';upload.setAttribute('aria-label','上传 '+name);uploads[name]=upload;row.append(upload);box.append(row);const text=el('textarea');text.rows=name==='submission.py'?10:name==='train.jsonl'?8:7;text.spellcheck=false;text.setAttribute('aria-label',name);editors[name]=text;
  text.addEventListener('input',()=>{dirty.add(name);invalidate();controls();msg('有未保存的编辑；保存后才能开始新任务。');});box.append(text);$('editors').append(box);
  upload.addEventListener('change',async()=>{const f=upload.files[0];if(!f)return;posting=true;controls();try{const a=new Uint8Array(await f.arrayBuffer());let binary='';for(let i=0;i<a.length;i+=32768)binary+=String.fromCharCode(...a.subarray(i,i+32768));await post('upload',{session_id:state.session.id,name,base64:btoa(binary)});dirty.delete(name);invalidate();await refresh();editors[name].value=state.session.files[name];msg(name+' 已上传并保存；请执行文件检查。');}catch(e){msg(e.message,true);}finally{upload.value='';posting=false;controls();}});
}
function functionResult(container,score){container.append(el('p',`函数公开分：${score.score}/20`));for(const r of score.results){const d=el('details');d.append(el('summary',`${r.case.id} · ${r.correct?'正确，10分':'错误，0分'}`),el('pre','完整输入：\n'+pretty(r.case.input)+'\n\n期望：\n'+pretty(r.case.expected)+'\n\n实际：\n'+(r.ok?pretty(r.actual):r.error_type+'：'+r.error)+'\n\n运行限制：'+(r.runtime_limit||'详见错误')+'；耗时 '+r.elapsed_seconds+' 秒'));container.append(d);}}
function jobs(list){const signature=JSON.stringify(list.map(j=>[j.id,j.status,j.logs.length,j.progress,j.outdated]));if(signature===lastJobs)return;lastJobs=signature;$('jobs').replaceChildren();
  if(!list.length){$('jobs').append(el('p','暂无任务。你可以先编辑或上传文件。','muted'));return;}
  for(const j of [...list].reverse()){const box=el('div',undefined,'job');box.append(el('h3',`${{check:'文件检查',function:'清洗函数公开测试',preview:'实际清洗预览',train:'真实LoRA训练与公开评分'}[j.kind]} · ${stages[j.stage]||j.status}`));box.append(el('p',`${new Date(j.started_at).toLocaleString('zh-CN')} · 版本 ${j.version.slice(0,12)}${j.outdated?' · 旧版本（不属于当前文件）':''}`,'muted'));
    if(j.error)box.append(el('p',j.error,'error'));
    if(j.function_score)functionResult(box,j.function_score);
    if(j.report){const r=j.report;box.append(el('p',`模型公开分 ${r.model_public_score}/40；同轮公开合计 ${j.public_total}/60；官方隐藏40分未知。`));box.append(table(['点','完整输入','实际最终回答','标准答案','得分','用量 / 耗时'],r.model_results.map(x=>[x.case.id,x.case.input,x.final,x.case.expected,x.score,`输入 ${x.input_tokens} / 生成 ${x.generated_tokens} Token\n${x.elapsed_seconds} 秒`])));
      const raw=el('details');raw.append(el('summary','原始模型生成记录'),el('pre',pretty(r.model_results)));box.append(raw);
      const meta=el('details');meta.append(el('summary','训练、保存与重载证据'),el('pre',pretty({adapter_path:r.adapter_path,adapter_sha256:r.adapter_sha256,training_model_released:r.training_model_released,training:r.training,params:r.params,sample_count:r.sample_count,sample_tokens:r.sample_tokens,memory_mib:r.memory_mib,total_seconds:r.total_seconds})));box.append(meta);
    }
    if(!j.report && j.model_results?.length){box.append(el('p','以下为故障前已完成的模型调用记录；本轮未成功完成，不形成模型总分。','error'));box.append(table(['点','实际最终回答','标准答案','该次实际结果'],j.model_results.map(x=>[x.case.id,x.final,x.case.expected,x.correct?'正确':'错误'])));}
    const logs=el('details');logs.open=j.status==='running';logs.append(el('summary','实际进度与日志'),el('pre',j.logs.map(x=>{if(x.event==='completed')return '完成：训练报告已保存';if(x.event==='model_result')return x.result.case.id+' 已生成并评分';return JSON.stringify(x);}).join('\n')||'尚无工作进程事件','logs'));box.append(logs);
    const path=el('p',j.folder,'file-hash');box.append(path);$('jobs').append(box);
  }
}
function render(next){state=next;csrf=next.csrf;const s=next.session;
  if(first||loadedSession!==s.id||(!dirty.size&&loadedVersion!==s.version)){for(const n of names)editors[n].value=s.files[n];dirty.clear();loadedVersion=s.version;loadedSession=s.id;invalidate();first=false;}
  $('stats').replaceChildren();for(const [value,label] of [[next.scores.function===null?'未测试':next.scores.function+'/20','函数公开分'],[next.scores.model===null?'未训练评分':next.scores.model+'/40','模型公开分'],[next.scores.public_total===null?'尚未形成':next.scores.public_total+'/60','同版本公开合计'],['未知 / 40','官方隐藏部分']]){const a=el('div',undefined,'stat');a.append(el('b',value),el('span',label));$('stats').append(a);}
  $('session').textContent=`练习 ${s.id.slice(0,12)} · 文件版本 ${s.version.slice(0,12)} · 实际设备 ${next.device.toUpperCase()} · CUDA ${next.cuda_available?'可用':'不可用'} · ${s.locked?'已锁定':'可编辑'}`;
  $('lock').hidden=!s.locked;$('lock').textContent=s.locked?`最终提交已锁定：训练版本 ${s.submission.job_id.slice(0,12)}，公开 ${s.submission.public_total}/60；官方隐藏40分未知。`:'';
  const active=next.jobs.find(j=>j.status==='running');if(active){const p=active.progress||{};$('progress').textContent=`${stages[active.stage]||active.stage} · ${p.message||''}`+(p.total_samples!==undefined?`\n已完成训练样本 ${p.completed_samples??''}/${p.total_samples}；epoch ${p.epoch}/${p.epochs}；优化器更新 ${p.step??p.optimizer_step??0}/${p.total_updates}`:'')+(p.event==='step'?`\n实际loss ${p.loss.toFixed(6)}；本步 ${p.step_seconds} 秒`:'');}else $('progress').textContent=s.locked?'空闲 · 当前练习已锁定，结果可查看。':'空闲 · 保存文件后可检查、测试或训练。';
  const preview=[...next.jobs].reverse().find(j=>!j.outdated&&(j.processed||j.checks));$('previewResult').replaceChildren();if(preview){$('previewResult').append(el('p',`已保存版本 ${preview.version.slice(0,12)} · ${stages[preview.stage]||preview.status}`));if(preview.checks){$('previewResult').append(el('p',`原始记录 ${preview.checks.raw_count} 条；train.jsonl ${preview.checks.raw_bytes} 字节；清洗代码 ${preview.checks.code_bytes} 字节。`));const d=el('details');d.append(el('summary','原始数据预览'),el('pre',pretty(preview.checks.raw_preview)));$('previewResult').append(d);}if(preview.processed){$('previewResult').append(el('p',`考生函数实际返回 ${preview.processed.length} 条，未替换、未补标签。每条实际训练Token：${preview.sample_tokens.join(', ')}`));$('previewResult').append(table(['input','output（已有标签）'],preview.processed.map(x=>[x.input,x.output])));}}
  const selected=$('artifact').value;$('artifact').replaceChildren();const options=next.jobs.filter(j=>j.kind==='train'&&j.status==='completed'&&!j.outdated);for(const j of [...options].reverse()){const o=el('option',`${j.id.slice(0,12)} · ${new Date(j.started_at).toLocaleString('zh-CN')} · 本轮公开${j.public_total}/60`);o.value=j.id;$('artifact').append(o);}if(options.some(j=>j.id===selected))$('artifact').value=selected;
  if(!$('official').childNodes.length){for(const c of next.official_function_cases){const d=el('details');d.append(el('summary',c.id+' · 10分'),el('pre','输入：\n'+pretty(c.input)+'\n期望：\n'+pretty(c.expected)));$('official').append(d);}$('official').append(table(['模型点','官方完整输入','官方标准答案'],next.official_model_cases.map(c=>[c.id,c.input,c.expected])));}
  $('system').textContent=next.system_prompt;$('runtime').textContent=pretty({runtime:next.runtime,local:next.local_config});jobs(next.jobs);
  $('sessions').replaceChildren();for(const x of [...next.sessions].reverse()){const row=el('div',undefined,'session');row.append(el('span',`${x.id.slice(0,12)} · ${new Date(x.created_at).toLocaleString('zh-CN')} · ${x.locked?'已锁定':'可练习'}`));if(x.id===s.id)row.append(el('span','当前','muted'));else{const b=el('button','查看','secondary');b.onclick=()=>action('select',{session_id:x.id},true);row.append(b);}$('sessions').append(row);}controls();
}
let refreshing=false;
async function refresh(){if(refreshing)return;refreshing=true;try{const r=await fetch('/api/q2/state');if(!r.ok)throw new Error('状态请求失败');render(await r.json());}catch(e){msg('后端连接失败：'+e.message+'。请保持启动窗口运行。',true);}finally{refreshing=false;}}
async function action(op,data={},discard=false){if(posting)return;if(discard&&dirty.size&&!confirm('有未保存编辑，切换后会丢弃这些编辑。是否继续？'))return;posting=true;controls();try{const d=await post(op,data);if(op==='save')dirty.clear();if(discard){dirty.clear();invalidate();}msg(d.message||(op==='new'?'已新建第二题练习，旧记录保留。':'任务已启动，请查看实际进度。'));await refresh();}catch(e){msg(e.message,true);}finally{posting=false;controls();}}
$('save').onclick=()=>action('save',{session_id:state.session.id,files:Object.fromEntries([...dirty].map(n=>[n,editors[n].value]))});
for(const op of ['check','function','preview'])$(op).onclick=()=>action(op,{session_id:state.session.id});
$('train').onclick=()=>{if(confirm('将使用已保存三文件的快照进行真实CPU LoRA训练，完成后保存、释放、重载并评测四个公开模型点。耗时取决于数据与参数。确认开始？'))action('train',{session_id:state.session.id});};
$('artifact').onchange=()=>{invalidate();controls();};
$('review').onclick=async()=>{posting=true;controls();try{review=await post('submission-preview',{session_id:state.session.id,job_id:$('artifact').value});$('reviewText').textContent=pretty(review);$('reviewText').hidden=false;msg('请核对三文件哈希、参数、清洗数据量和适配器版本后确认提交。');}catch(e){msg(e.message,true);invalidate();}finally{posting=false;controls();}};
$('submit').onclick=()=>{if(review&&confirm('确认锁定预览中的三份文件和这个LoRA版本？之后本次练习不可编辑或更换训练版本。'))action('submit',{session_id:state.session.id,job_id:review.job_id,review_token:review.review_token});};
$('new').onclick=()=>{if(confirm('新建第二题练习会保留旧文件、训练和提交记录。确认新建？'))action('new',{},true);};
window.addEventListener('beforeunload',e=>{if(dirty.size){e.preventDefault();e.returnValue='';}});
refresh();setInterval(refresh,1400);
