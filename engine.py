"""Real Transformers CPU backend. Exactly one user system message and one test input."""
import hashlib
import json
import os
import platform
import threading
import time
from pathlib import Path

from grading import MAX_NEW, split_output
from settings import model_directory

MODEL_DIR = model_directory()
CONFIG = {
    'label': '本地模拟配置 v1（不是官方固定配置）',
    'device': 'cpu', 'dtype': 'float32', 'threads': 1, 'interop_threads': 1,
    'process_environment': {'ATEN_CPU_CAPABILITY': 'default', 'MKL_ENABLE_INSTRUCTIONS': 'SSE4_2',
                            'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1'},
    'cpu_reason': '此机器 torch2.4默认AVX2路径实测出现错误归约与生成；保守指令路径的数值检查与真实生成正常。仅作用于本进程。',
    'attention': 'eager', 'max_new_tokens': MAX_NEW, 'do_sample': True,
    'attention_reason': '实测此电脑 torch 2.4.0 CPU 的 sdpa 产生 NaN；eager 前向有限，保持原依赖版本',
    'thinking_on': {'temperature': 0.6, 'top_p': 0.95, 'top_k': 20, 'min_p': 0.0},
    'thinking_off': {'temperature': 0.7, 'top_p': 0.8, 'top_k': 20, 'min_p': 0.0},
    'repetition_penalty': 1.0, 'num_beams': 1,
    'seed': '不重置随机种子；每次真实独立采样',
    'prompt_count': 'Qwen tokenizer.encode(prompt, add_special_tokens=False)，保留原正文空白',
    'request_count': '完整 apply_chat_template(tokenize=True) 输入，包括角色、特殊 Token 和 thinking 模板',
    'generation_count': '全部新生成 Token，含思考、分隔符和终止 Token',
    'truncation': '未结束思考或长度截止未形成完整合法最终答案时判错；保留全部最终文本，不搜索或修复标签',
    'source': 'https://huggingface.co/Qwen/Qwen3-0.6B#best-practices',
}


class Engine:
    def __init__(self, model_dir=MODEL_DIR):
        # Must be set before importing torch. Never alter global/user environment or IDE.
        for name, value in CONFIG['process_environment'].items():
            os.environ[name] = value
        import torch
        import tokenizers
        import transformers
        from transformers import AutoTokenizer
        self.torch = torch
        self.directory = Path(model_dir)
        manifest_file = self.directory / 'download-manifest.json'
        if not manifest_file.exists():
            raise RuntimeError('未发现模型下载清单，请先运行 download-model.cmd。')
        manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
        required = ['config.json', 'generation_config.json', 'model.safetensors',
                    'tokenizer.json', 'tokenizer_config.json', 'vocab.json', 'merges.txt']
        for name in required:
            path = self.directory / name
            record = manifest.get('files', {}).get(name)
            if not path.is_file() or not record:
                raise RuntimeError(f'模型文件未下载完整：{name}；请运行 download-model.cmd。')
            with path.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            if digest != record['sha256']:
                raise RuntimeError(f'模型文件校验失败：{name}；未启动会话。')
        torch.set_num_threads(CONFIG['threads'])
        torch.set_num_interop_threads(CONFIG['interop_threads'])
        self.tokenizer = AutoTokenizer.from_pretrained(self.directory, local_files_only=True,
                                                     trust_remote_code=False)
        generation_metadata = json.loads((self.directory / 'generation_config.json').read_text(encoding='utf-8'))
        self.eos_ids = generation_metadata['eos_token_id']
        self.bos_id = generation_metadata.get('bos_token_id', self.tokenizer.bos_token_id)
        if isinstance(self.eos_ids, int):
            self.eos_ids = [self.eos_ids]
        self.model = None
        self.model_lock = threading.Lock()
        self.tokenizer_lock = threading.RLock()
        self.identity = {
            'model_repo': manifest['repo'], 'revision': manifest['revision'],
            'model_files': manifest['files'], 'config': CONFIG,
            'python': platform.python_version(), 'torch': torch.__version__,
            'transformers': transformers.__version__, 'tokenizers': tokenizers.__version__,
            'tokenizer_class': type(self.tokenizer).__name__,
            'aten_cpu_capability': torch.backends.cpu.get_cpu_capability(),
            'eos_token_ids': self.eos_ids,
            'bos_token_id': self.bos_id, 'pad_token_id': self.tokenizer.pad_token_id,
            'chat_template_sha256': hashlib.sha256(self.tokenizer.chat_template.encode()).hexdigest(),
        }
        self.fingerprint = hashlib.sha256(json.dumps(self.identity, sort_keys=True).encode()).hexdigest()

    def count_prompt(self, prompt):
        with self.tokenizer_lock:
            return len(self.tokenizer.encode(prompt, add_special_tokens=False))

    def prepare(self, prompt, text, thinking):
        with self.tokenizer_lock:
            return self.tokenizer.apply_chat_template(
                [{'role': 'system', 'content': prompt}, {'role': 'user', 'content': text}],
                tokenize=True, add_generation_prompt=True, enable_thinking=thinking)

    def input_count(self, prompt, text, thinking):
        return len(self.prepare(prompt, text, thinking))

    def load(self):
        from transformers import AutoModelForCausalLM
        with self.model_lock:
            if self.model is None:
                self.model = AutoModelForCausalLM.from_pretrained(
                    self.directory, local_files_only=True, trust_remote_code=False,
                    torch_dtype=self.torch.float32, attn_implementation=CONFIG['attention']).to('cpu').eval()

    def generate(self, prompt, text, thinking, progress):
        from transformers import GenerationConfig
        from transformers.generation.streamers import BaseStreamer
        self.load()
        ids = self.prepare(prompt, text, thinking)
        engine = self

        class Counter(BaseStreamer):
            def __init__(self):
                self.initial = True
                self.count = 0

            def put(self, value):
                if self.initial:
                    self.initial = False
                    return
                self.count += value.numel()
                progress(self.count)

            def end(self):
                pass

        settings = CONFIG['thinking_on' if thinking else 'thinking_off']
        generation = GenerationConfig(
            max_new_tokens=MAX_NEW, do_sample=True, **settings, num_beams=1,
            repetition_penalty=1.0, use_cache=True,
            eos_token_id=self.eos_ids, pad_token_id=self.tokenizer.pad_token_id,
            bos_token_id=self.bos_id)
        inputs = self.torch.tensor([ids], dtype=self.torch.long)
        start = time.perf_counter()
        with engine.torch.inference_mode():
            output = self.model.generate(input_ids=inputs, attention_mask=self.torch.ones_like(inputs),
                                         generation_config=generation, streamer=Counter())
        new_ids = output[0, len(ids):].tolist()
        elapsed = time.perf_counter() - start
        terminated = bool(new_ids and new_ids[-1] in self.eos_ids)
        with self.tokenizer_lock:
            parsed = split_output(new_ids, self.tokenizer, thinking, terminated, self.eos_ids)
        return {**parsed, 'input_tokens': len(ids), 'generated_tokens': len(new_ids),
                'prompt_tokens': self.count_prompt(prompt), 'elapsed_seconds': round(elapsed, 3),
                'finish_reason': 'eos' if terminated else 'length',
                'generated_ids': new_ids, 'request_ids': ids}
