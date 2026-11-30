"""Native PyTorch LoRA: W frozen; trainable update (alpha/r) B A.

No PEFT dependency is required. Artifacts explicitly use lmcc-native-lora-v1,
not PEFT format. All base weights stay frozen, including embeddings and head.
"""
import hashlib
import json
import math

import torch
from torch import nn
from safetensors.torch import load_file, save_file


class LoRALinear(nn.Module):
    def __init__(self, base, rank, alpha, dropout=0.0):
        super().__init__()
        self.base = base
        self.rank = rank
        self.scale = alpha / rank
        self.dropout = nn.Dropout(dropout)
        self.lora_A = nn.Parameter(torch.empty(rank, base.in_features, device=base.weight.device, dtype=base.weight.dtype))
        self.lora_B = nn.Parameter(torch.zeros(base.out_features, rank, device=base.weight.device, dtype=base.weight.dtype))
        nn.init.kaiming_uniform_(self.lora_A, a=math.sqrt(5))
        self.base.requires_grad_(False)

    def forward(self, x):
        return self.base(x) + ((self.dropout(x) @ self.lora_A.t()) @ self.lora_B.t()) * self.scale


def inject(model, rank, targets=('q_proj', 'v_proj'), alpha=None, dropout=0.0):
    model.requires_grad_(False)
    names = []
    for name, module in list(model.named_modules()):
        if name.rsplit('.', 1)[-1] in targets and isinstance(module, nn.Linear):
            parent_name, leaf = name.rsplit('.', 1)
            parent = model.get_submodule(parent_name)
            setattr(parent, leaf, LoRALinear(module, rank, alpha if alpha is not None else 2*rank, dropout))
            names.append(name)
    if not names:
        raise RuntimeError('没有找到 LoRA 目标层，未开始训练。')
    return names


def adapter_state(model):
    return {name: p.detach().cpu().contiguous() for name,p in model.named_parameters()
            if name.endswith(('.lora_A', '.lora_B'))}


def tensor_digest(items):
    h = hashlib.sha256()
    for name, tensor in sorted(items):
        h.update(name.encode())
        h.update(memoryview(tensor.detach().cpu().contiguous().numpy()))
    return h.hexdigest()


def base_digest(model):
    return tensor_digest((n,p) for n,p in model.named_parameters() if not n.endswith(('.lora_A', '.lora_B')))


def save_adapter(model, directory, config):
    directory.mkdir(parents=True,exist_ok=True)
    part = directory / 'adapter_model.safetensors.pending'
    save_file(adapter_state(model), str(part), metadata={'format':'lmcc-native-lora-v1'})
    part.replace(directory/'adapter_model.safetensors')
    (directory/'adapter_config.json').write_text(json.dumps(config,ensure_ascii=False,indent=2),encoding='utf-8')
    return hashlib.sha256((directory/'adapter_model.safetensors').read_bytes()).hexdigest()


def load_adapter(model, directory, base_identity):
    config=json.loads((directory/'adapter_config.json').read_text(encoding='utf-8'))
    if config['format']!='lmcc-native-lora-v1' or config['base_revision']!=base_identity['revision']:
        raise RuntimeError('适配器格式或基座 revision 不一致。')
    if config['base_weight_sha256']!=base_identity['model_files']['model.safetensors']['sha256']:
        raise RuntimeError('适配器绑定的基座权重哈希不一致。')
    names=inject(model,config['rank'],config['target_modules'],config['alpha'],config['dropout'])
    if names!=config['module_names']:
        raise RuntimeError('适配器层映射与保存时不同。')
    values=load_file(str(directory/'adapter_model.safetensors'),device='cpu')
    expected=adapter_state(model)
    if set(values)!=set(expected):raise RuntimeError('适配器参数缺失或多余。')
    with torch.no_grad():
        for name,param in model.named_parameters():
            if name in values:
                if param.shape!=values[name].shape:raise RuntimeError('适配器参数形状错误：'+name)
                param.copy_(values[name])
    model.requires_grad_(False)
    return config


def collate(samples,pad_id):
    width=max(len(s['input_ids']) for s in samples)
    return {
        'input_ids':torch.tensor([s['input_ids']+[pad_id]*(width-len(s['input_ids'])) for s in samples],dtype=torch.long),
        'attention_mask':torch.tensor([s['attention_mask']+[0]*(width-len(s['input_ids'])) for s in samples],dtype=torch.long),
        'labels':torch.tensor([s['labels']+[-100]*(width-len(s['input_ids'])) for s in samples],dtype=torch.long),
    }
