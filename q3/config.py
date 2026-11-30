"""All unpublished Agent choices are local simulation conventions."""
import json
import os
import copy
import hashlib
from pathlib import Path
import re
import urllib.error
import urllib.request
from settings import credentials_file

ROOT = Path(__file__).resolve().parent
LIMITS = {'seconds': 2400, 'turn_requests': 4, 'requests': 80, 'tokens': 160000,
          'max_output': 8192, 'command_seconds': 60}
LOCAL = {'label': '本地模拟 Agent v1（官方未公开配置）', 'temperature': 0.2,
         'enable_thinking': False, 'stream': False, 'auto_retry': False,
         'input_reservation': '官方模型分词器聊天模板（含工具）；另留10%+512 Token差异余量；实际以API回执为准',
         'sandbox': 'Docker Linux; network=none; read-only root; nonroot; cap-drop ALL; workspace whitelist mounts',
         'bash_image': 'ubuntu:22.04', 'memory': '256m', 'cpus': '1', 'pids': 64,
         'file_limit': 262144, 'workspace_limit': 8388608, 'file_count_limit': 256, 'tool_output_bytes': 32768,
         'api_timeout_seconds': 180, 'hidden': '官方隐藏50分未知，不构造隐藏成绩',
         'api_access': '本地直接使用已有key.env，不模拟前两题提交后发放API权限'}
SYSTEM = '''你是本场考试唯一的编程Agent。考生通过自然语言与你协作；只按考生要求逐步修改，不自行提前完成整个题目。
工作目录/work。仅可修改index.html、src/、assets/。先阅读需要的文件，真实调用工具完成改动，不能口头宣称写入。
仅有read_file、write_file、bash三个工具，无浏览器、搜索和网络。bash为离线Linux容器中的真实命令，最长60秒。
不要使用批量删除命令。不可读取工作区外路径、密钥或其他场次；不可修改题面、测试、许可证、来源和启动脚本。
公开测试说明在题面中；评分器不在工作区。每条考生消息最多4次模型请求，达到上限暂停等待下一条消息。
保留页面入口及题面控件定位约定，使用已有离线资源。工具错误应诚实反馈。
以下是官方第三题正文与公开说明（Word提取，包括转换造成的重复排版文字）：
'''
TOOLS = [{'type': 'function', 'function': {'name': name, 'description': desc,
          'parameters': {'type': 'object', 'properties': props, 'required': required,
                         'additionalProperties': False}}} for name, desc, props, required in [
    ('read_file', '读取/work内UTF-8文件；使用相对路径。', {'path': {'type': 'string'}}, ['path']),
    ('write_file', '完整写入允许修改的UTF-8文件。', {'path': {'type': 'string'}, 'content': {'type': 'string'}}, ['path', 'content']),
    ('bash', '在断网容器/work中执行真实bash命令（60秒），不是宿主终端。', {'command': {'type': 'string'}}, ['command'])]]


class APIError(RuntimeError):
    """Deliberately carries no provider body/headers, key or raw exception."""


class Client:
    def __init__(self, path=None):
        values = {}
        selected = Path(path) if path is not None else credentials_file()
        content = selected.read_text(encoding='utf-8-sig') if selected.is_file() else ''
        for line in content.splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                name, value = line.split('=', 1)
                values[name.strip().casefold()] = value.strip().strip('"\'').rstrip('\\').strip()
        if path is None:
            for field, variable in (('base url', 'LMCC_API_BASE_URL'), ('model', 'LMCC_API_MODEL'), ('key', 'LMCC_API_KEY')):
                if os.environ.get(variable):
                    values[field] = os.environ[variable].strip()
        base = values.get('base url', '')
        link = re.fullmatch(r'\[([^]]+)\]\(([^)]+)\)', base)
        if link:
            base = link.group(2)
        self.base = base.rstrip('/')
        self.model = values.get('model', '')
        self._key = values.get('key', '')
        if not self.base.startswith('https://') or not self._key:
            raise ValueError('请配置LMCC_API_BASE_URL/LMCC_API_KEY，或根目录key.env；密钥内容不会显示。')
        if self.model != 'Qwen/Qwen3.5-35B-A3B':
            raise ValueError('第三题固定模型应为Qwen/Qwen3.5-35B-A3B。')

    def clean(self, value):
        # Also applied to model/tool/candidate data before persisting or displaying.
        if isinstance(value, str):
            value = value.replace(self._key, '[密钥已隐藏]')
            return re.sub(r'(?i)Bearer\s+[^\s"\'<>]+', 'Bearer [已隐藏]', value)
        if isinstance(value, dict):
            return {k: self.clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.clean(v) for v in value]
        return value

    def complete(self, messages, max_output, tool_choice='auto'):
        body = {'model': self.model, 'messages': messages, 'tools': TOOLS,
                'tool_choice': tool_choice, 'max_tokens': max_output,
                'temperature': LOCAL['temperature'], 'enable_thinking': False, 'stream': False}
        request = urllib.request.Request(self.base + '/chat/completions',
                    data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
                    headers={'Authorization': 'Bearer ' + self._key, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=LOCAL['api_timeout_seconds']) as response:
                raw = response.read(8_000_000)
            result = json.loads(raw)
        except urllib.error.HTTPError as exc:
            raise APIError(f'模型HTTP {exc.code}；未自动重试，用量回执未知，请核账。') from None
        except Exception:
            raise APIError('模型请求中断或响应无法解析；用量未知，已暂停核账。') from None
        return self.clean(result)


class Counter:
    def __init__(self):
        import transformers
        import tokenizers
        from transformers import AutoTokenizer
        self.manifest = json.loads((ROOT / 'tokenizer' / 'manifest.json').read_text(encoding='utf-8'))
        for name, record in self.manifest['files'].items():
            if hashlib.sha256((ROOT / 'tokenizer' / name).read_bytes()).hexdigest() != record['sha256']:
                raise ValueError('第三题官方分词器校验失败。')
        self.tokenizer = AutoTokenizer.from_pretrained(ROOT / 'tokenizer', local_files_only=True, trust_remote_code=False)
        self.manifest = {**self.manifest, 'transformers':transformers.__version__, 'tokenizers':tokenizers.__version__,
                         'api_weights_revision':'服务商仅接受模型名称，未公布可固定的权重revision；不声称与分词器revision相同'}

    def count(self, messages):
        # HF Qwen3.5 template needs decoded argument mappings; OpenAI wire format needs strings.
        rendered = copy.deepcopy(messages)
        for message in rendered:
            for call in message.get('tool_calls') or []:
                function = call.get('function', {})
                if isinstance(function.get('arguments'), str):
                    try:
                        value = json.loads(function['arguments'])
                    except (ValueError, TypeError):
                        value = {'invalid_arguments': function['arguments']}
                    function['arguments'] = value if isinstance(value, dict) else {'invalid_arguments': value}
        return len(self.tokenizer.apply_chat_template(rendered, tools=TOOLS, tokenize=True,
                   add_generation_prompt=True, enable_thinking=False))


def coefficient(tokens):
    return max(0.5, 1 - 0.5 * max(0, tokens - 100000) / 60000)


def validate_usage(response, reserved_input, max_output):
    usage = response.get('usage', {})
    names = ('prompt_tokens', 'completion_tokens', 'total_tokens')
    if not all(type(usage.get(k)) is int and usage[k] >= 0 for k in names):
        raise APIError('API没有完整有效用量回执；用量未知，已暂停核账。')
    p, c, t = (usage[k] for k in names)
    if p <= 0 or p + c != t or p > reserved_input or c > max_output:
        raise APIError('API用量与预约或总数不一致；保留回执，暂停核账。')
    return usage
