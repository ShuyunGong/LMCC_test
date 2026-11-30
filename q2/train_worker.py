"""Trusted training worker; candidate code never executes in the training process."""
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import random
import sys
import time
import traceback
import weakref

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine import Engine
from q2.rules import LOCAL, MODEL_CASES, SYSTEM_PROMPT, encode_sample, parameters, strict_model_correct


def emit(kind,**values):
    print(json.dumps({'event':kind,'at':time.time(),**values},ensure_ascii=False,allow_nan=False),flush=True)


def memory_mib():
    try:
        import ctypes as c
        from ctypes import wintypes as w
        class Memory(c.Structure):
            _fields_=[('cb',w.DWORD),('PageFaultCount',w.DWORD)]+[(n,c.c_size_t) for n in
                ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage',
                 'QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage')]
        k=c.WinDLL('kernel32');k.GetCurrentProcess.restype=w.HANDLE
        lib=c.WinDLL('psapi');lib.GetProcessMemoryInfo.argtypes=[w.HANDLE,c.c_void_p,w.DWORD]
        info=Memory();info.cb=c.sizeof(info)
        if lib.GetProcessMemoryInfo(k.GetCurrentProcess(),c.byref(info),info.cb):
            return {'working_set':round(info.WorkingSetSize/1024**2,2),'peak_working_set':round(info.PeakWorkingSetSize/1024**2,2)}
    except Exception:pass
    return {'working_set':None,'peak_working_set':None}


def train(model,samples,params,directory,config):
    import torch
    from q2.lora import adapter_state, base_digest, collate, save_adapter, tensor_digest
    base_before=base_digest(model)
    adapter_before=tensor_digest(adapter_state(model).items())
    frozen=all(not p.requires_grad for n,p in model.named_parameters() if not n.endswith(('.lora_A','.lora_B')))
    if not frozen:raise RuntimeError('基座没有完全冻结，拒绝训练。')
    trainable=[p for p in model.parameters() if p.requires_grad]
    optimizer=torch.optim.AdamW(trainable,lr=params['learningRate'],betas=tuple(LOCAL['betas']),
                               eps=LOCAL['eps'],weight_decay=LOCAL['weight_decay'])
    model.config.use_cache=False
    model.train();rng=random.Random(LOCAL['seed']);steps=0;losses=[];start=time.perf_counter()
    total_updates=params['epochs']*math.ceil(len(samples)/params['gradAccum'])
    for epoch in range(1,params['epochs']+1):
        indices=list(range(len(samples)));rng.shuffle(indices)
        for offset in range(0,len(indices),params['gradAccum']):
            group=indices[offset:offset+params['gradAccum']]
            optimizer.zero_grad(set_to_none=True);group_loss=0.0;step_start=time.perf_counter()
            for index_in_group,index in enumerate(group):
                emit('progress',stage='training',epoch=epoch,epochs=params['epochs'],
                     completed_samples=(epoch-1)*len(samples)+offset+index_in_group,
                     total_samples=params['epochs']*len(samples),step=steps,total_updates=total_updates)
                batch=collate([samples[index]],config['pad_token_id'])
                output=model(**batch,use_cache=False)
                if not torch.isfinite(output.loss):raise RuntimeError('训练 loss 非有限数值；已停止，未伪造训练结果。')
                value=float(output.loss.detach());group_loss+=value/len(group)
                (output.loss/len(group)).backward()
                del output,batch
            norm=torch.nn.utils.clip_grad_norm_(trainable,LOCAL['max_grad_norm'],error_if_nonfinite=True)
            optimizer.step();steps+=1;losses.append(group_loss)
            checkpoint_hash=save_adapter(model,directory/'partial',config)
            progress={'epoch':epoch,'optimizer_step':steps,'total_updates':total_updates,'loss':group_loss,
                      'gradient_norm_before_clip':float(norm),'step_seconds':round(time.perf_counter()-step_start,3),
                      'partial_adapter_sha256':checkpoint_hash,'complete_training':False,'memory_mib':memory_mib()}
            (directory/'partial'/'progress.json').write_text(json.dumps(progress,ensure_ascii=False,indent=2),encoding='utf-8')
            emit('step',stage='training',**progress)
    after=base_digest(model);adapter_after=tensor_digest(adapter_state(model).items())
    if base_before!=after:raise RuntimeError('冻结基座权重发生变化，拒绝将其作为合法LoRA产物。')
    if adapter_before==adapter_after:raise RuntimeError('适配器参数未发生变化；没有确认真实训练成功。')
    return {'optimizer_steps':steps,'losses':losses,'base_frozen':frozen,'base_before_sha256':base_before,
            'base_after_sha256':after,'adapter_before_sha256':adapter_before,'adapter_after_sha256':adapter_after,
            'trainable_parameters':sum(p.numel() for p in trainable),
            'train_seconds':round(time.perf_counter()-start,3),'memory_mib':memory_mib()}


def main():
    directory=Path(sys.argv[1]).resolve();payload=json.loads((directory/'job.json').read_text(encoding='utf-8'))
    from q2.lifecycle import tie_to_parent
    tie_to_parent(payload.get('owner_pid'))
    if payload.get('local_config', LOCAL)!=LOCAL:
        raise RuntimeError('任务的本地训练配置与当前实现不一致。')
    if payload.get('implementation_sha256'):
        h=hashlib.sha256()
        for name in ('rules.py','runner.py','function_worker.py','lora.py','train_worker.py','lifecycle.py','official.json'):
            h.update(name.encode());h.update(Path(__file__).with_name(name).read_bytes())
        if h.hexdigest()!=payload['implementation_sha256']:
            raise RuntimeError('任务创建后本地训练实现发生变化，拒绝混用版本。')
    started=time.perf_counter();emit('stage',stage='loading',message='校验基座、加载分词器')
    engine=Engine();torch=engine.torch
    from q2.lora import adapter_state,inject,load_adapter,save_adapter,tensor_digest
    from transformers import GenerationConfig
    if payload['runtime_fingerprint']!=engine.fingerprint:
        raise RuntimeError('训练工作进程的模型/分词器/环境配置与任务快照不同。')
    params=parameters(json.dumps(payload['params'],allow_nan=False))
    torch.manual_seed(LOCAL['seed']);random.seed(LOCAL['seed'])
    samples=[encode_sample(engine.tokenizer,row) for row in payload['processed']]
    (directory/'encoded-samples.json').write_text(json.dumps(samples,ensure_ascii=False,indent=2),encoding='utf-8')
    emit('stage',stage='loading',message='加载真实Qwen基座，设备CPU',sample_tokens=[s['tokens'] for s in samples])
    engine.load();model=engine.model
    module_names=inject(model,params['loraRank'],LOCAL['target_modules'],2*params['loraRank'],LOCAL['lora_dropout'])
    config={'format':'lmcc-native-lora-v1','rank':params['loraRank'],'alpha':2*params['loraRank'],
            'dropout':LOCAL['lora_dropout'],'target_modules':LOCAL['target_modules'],'module_names':module_names,
            'base_repo':engine.identity['model_repo'],'base_revision':engine.identity['revision'],
            'base_weight_sha256':engine.identity['model_files']['model.safetensors']['sha256'],
            'pad_token_id':engine.tokenizer.pad_token_id,'runtime_fingerprint':engine.fingerprint,
            'candidate_version':payload['version'],'local_config':LOCAL,'system_prompt':SYSTEM_PROMPT}
    stats=train(model,samples,params,directory,config)
    emit('stage',stage='saving',message='训练完成，保存真实LoRA适配器')
    adapter_dir=directory/'adapter';adapter_hash=save_adapter(model,adapter_dir,config)
    before_reload=tensor_digest(adapter_state(model).items())
    old_model=weakref.ref(model)
    engine.model=None;del model;gc.collect()
    released=old_model() is None
    if not released:raise RuntimeError('训练模型未释放，拒绝跳过重载步骤。')
    emit('stage',stage='reloading',message='训练模型已释放，重新从磁盘加载基座和保存的适配器')
    engine.load();model=engine.model
    load_adapter(model,adapter_dir,engine.identity)
    reloaded=tensor_digest(adapter_state(model).items())
    if reloaded!=before_reload:raise RuntimeError('重载后的适配器与保存前权重不一致。')
    model.eval();model.config.use_cache=True
    # Disable model defaults explicitly: Qwen generation_config.json otherwise enables sampling.
    gen=GenerationConfig(max_new_tokens=128,do_sample=False,num_beams=1,temperature=None,top_p=None,top_k=None,
                         eos_token_id=engine.eos_ids,pad_token_id=engine.tokenizer.pad_token_id,
                         bos_token_id=engine.bos_id,use_cache=True)
    model.generation_config=gen
    results=[]
    for case in MODEL_CASES:
        emit('stage',stage='scoring',message=f"真实模型评分 {case['id']}，已完成 {len(results)}/4")
        ids=engine.prepare(SYSTEM_PROMPT,case['input'],False)
        x=torch.tensor([ids],dtype=torch.long);tick=time.perf_counter()
        with torch.inference_mode():
            out=model.generate(input_ids=x,attention_mask=torch.ones_like(x),generation_config=gen,
                               do_sample=False,num_beams=1,use_model_defaults=False)
        new=out[0,len(ids):].tolist();text_ids=new[:-1] if new and new[-1] in engine.eos_ids else new
        final=engine.tokenizer.decode(text_ids,skip_special_tokens=False,clean_up_tokenization_spaces=False)
        correct=strict_model_correct(final,case['expected'])
        row={'case':case,'final':final,'raw':engine.tokenizer.decode(new,skip_special_tokens=False,clean_up_tokenization_spaces=False),
             'correct':correct,'score':10 if correct else 0,'input_ids':ids,'generated_ids':new,
             'input_tokens':len(ids),'generated_tokens':len(new),'elapsed_seconds':round(time.perf_counter()-tick,3),
             'finish_reason':'eos' if new and new[-1] in engine.eos_ids else 'length'}
        results.append(row);emit('model_result',result=row)
    q2_runtime={**engine.identity,'config':LOCAL,'cpu_compatibility':engine.identity['config']['process_environment']}
    report={'status':'completed','sample_count':len(samples),'sample_tokens':[s['tokens'] for s in samples],
            'params':params,'local_config':LOCAL,'runtime':q2_runtime,'device':'cpu','cuda_available':torch.cuda.is_available(),
            'training':stats,'adapter_path':str(adapter_dir),'adapter_sha256':adapter_hash,
            'adapter_format':'lmcc-native-lora-v1','training_model_released':released,'reloaded_adapter_sha256':reloaded,
            'adapter_config_sha256':hashlib.sha256((adapter_dir/'adapter_config.json').read_bytes()).hexdigest(),
            'saved_adapter_tensor_sha256':before_reload,'model_results':results,'model_public_score':sum(r['score'] for r in results),
            'hidden_score':None,'total_seconds':round(time.perf_counter()-started,3),'memory_mib':memory_mib(),
            'candidate_version':payload['version'],'file_hashes':payload['file_hashes']}
    report['encoded_samples_sha256']=hashlib.sha256((directory/'encoded-samples.json').read_bytes()).hexdigest()
    (directory/'training-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    emit('completed',report=report)


if __name__=='__main__':
    try:main()
    except BaseException as exc:
        emit('failed',error_type=type(exc).__name__,error=str(exc),traceback=traceback.format_exc())
        sys.exit(1)
