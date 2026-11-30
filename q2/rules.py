"""Platform validation only. Never replaces a candidate's function or model."""
import ast
import hashlib
import json
import math
from pathlib import Path

OFFICIAL = json.loads(Path(__file__).with_name('official.json').read_text(encoding='utf-8'))
SYSTEM_PROMPT = OFFICIAL['system_prompt']
FUNCTION_CASES = OFFICIAL['function_cases']
MODEL_CASES = OFFICIAL['model_cases']
NAMES = ('train.jsonl', 'submission.py', 'training_params.json')
SUGGESTED = {'epochs': 8, 'learningRate': .0002, 'loraRank': 8, 'batchSize': 1, 'gradAccum': 8}
SIGNATURE = 'def process_data(records):\n    """请自行实现题面规定的数据清洗。"""\n    raise NotImplementedError("请自行完成 process_data")\n'
LOCAL = {
    'version': 1, 'device': 'cpu', 'dtype': 'float32', 'attention': 'eager',
    'threads': 1, 'seed': 20261017, 'target_modules': ['q_proj', 'v_proj'],
    'lora_alpha': '2 * rank', 'lora_dropout': 0.0,
    'optimizer': 'AdamW', 'betas': [.9, .999], 'eps': 1e-8, 'weight_decay': 0.0,
    'scheduler': 'constant', 'max_grad_norm': 1.0, 'shuffle_each_epoch': True,
    'training_thinking': False, 'generation': {'do_sample': False, 'num_beams': 1, 'max_new_tokens': 128},
    'loss': 'assistant answer and EOS only; system/user/template/padding masked -100',
    'function_timeout_seconds': 5, 'function_memory_mib': 512,
    'note': '上述配置为本地实现选择，不是官方固定训练配置。CPU内存不等同官方8GiB显存配额。',
}


class Q2Error(ValueError):
    pass


def strict_json(text):
    def invalid(value):
        raise Q2Error(f'JSON 不接受 {value}（NaN/Infinity）。')
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise Q2Error(f'JSON 字段重复：{k}')
            result[k] = v
        return result
    try:
        return json.loads(text, parse_constant=invalid, object_pairs_hook=pairs)
    except (ValueError, TypeError) as exc:
        raise Q2Error(str(exc)) from exc


def version(files):
    hashes = {name: hashlib.sha256(files[name].encode('utf-8')).hexdigest() for name in NAMES}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(), hashes


def parameters(text):
    obj = strict_json(text)
    if not isinstance(obj, dict):
        raise Q2Error('training_params.json 必须是 JSON 对象。')
    if set(obj) != set(SUGGESTED):
        raise Q2Error(f'参数须且仅须包含五项；缺少 {sorted(set(SUGGESTED)-set(obj))}，多余 {sorted(set(obj)-set(SUGGESTED))}。')
    ranges = {'epochs': range(1, 13), 'loraRank': (4, 8, 16), 'batchSize': (1,), 'gradAccum': (4, 8, 16)}
    for name, allowed in ranges.items():
        if type(obj[name]) is not int or obj[name] not in allowed:
            raise Q2Error(f'{name} 必须为整数，允许值：{list(allowed)}；布尔值不合法。')
    rate = obj['learningRate']
    if type(rate) not in (int, float) or not .00001 <= rate <= .0005 or not math.isfinite(rate):
        raise Q2Error('learningRate 必须为有限数值 0.00001—0.0005；布尔值、NaN、Infinity 不合法。')
    return obj


def raw_records(text):
    if len(text.encode('utf-8')) > 256 * 1024:
        raise Q2Error('train.jsonl 超过 256KiB。')
    lines = text.splitlines()
    if not 1 <= len(lines) <= 100:
        raise Q2Error(f'train.jsonl 必须有 1—100 条，目前 {len(lines)} 行。')
    records = []
    forbidden = {case['input'].removeprefix('序列：') for case in MODEL_CASES}
    for index, line in enumerate(lines, 1):
        try:
            row = strict_json(line)
        except Q2Error as exc:
            raise Q2Error(f'train.jsonl 第 {index} 行不是合法 JSON：{exc}') from exc
        if not isinstance(row, dict):
            raise Q2Error(f'train.jsonl 第 {index} 行必须为对象；函数测试可跳过非对象，不适用于正式训练文件。')
        if not isinstance(row.get('sequence'), str) or not isinstance(row.get('valid'), str):
            raise Q2Error(f'train.jsonl 第 {index} 行 sequence、valid 均须存在且为字符串。')
        seq = ''.join(row['sequence'].split())
        if seq in forbidden:
            raise Q2Error(f'train.jsonl 第 {index} 行含官方公开模型测试序列（忽略空白后命中），禁止加入训练。')
        records.append(row)
    return records


def inspect_code(code):
    if len(code.encode('utf-8')) > 16 * 1024:
        raise Q2Error('submission.py 超过 16KiB。')
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise Q2Error(f'submission.py 第 {exc.lineno} 行语法错误：{exc.msg}') from exc
    allowed_modules = ('json', 're', 'collections')
    blocked = {'open', 'exec', 'eval', 'input', 'breakpoint', '__import__',
               'globals', 'locals', 'vars', 'help', 'exit', 'quit'}
    for top in tree.body:
        if not (isinstance(top, (ast.FunctionDef, ast.Import, ast.ImportFrom)) or
                isinstance(top, ast.Expr) and isinstance(top.value, ast.Constant) and isinstance(top.value.value, str)):
            raise Q2Error('模块顶层只能有纯函数定义、文档字符串和 json/re/collections 导入；常量请放在函数内。')
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'process_data']
    if len(functions) != 1:
        raise Q2Error('必须定义且仅定义一个顶层 process_data(records)。')
    f = functions[0]
    if len(f.args.posonlyargs + f.args.args) != 1 or f.args.vararg or f.args.kwarg or f.args.kwonlyargs:
        raise Q2Error('函数签名必须接收一个 records 参数。')
    for node in ast.walk(tree):
        line = getattr(node, 'lineno', '?')
        if isinstance(node, (ast.Global, ast.Nonlocal, ast.ClassDef, ast.AsyncFunctionDef)):
            raise Q2Error(f'第 {line} 行：本地纯函数检查不允许 {type(node).__name__}。')
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or '']
            if isinstance(node, ast.ImportFrom) and node.level or any(n.split('.')[0] not in allowed_modules for n in names):
                raise Q2Error(f'第 {line} 行：只允许 json、re、collections 标准库。')
            if any(a.name.startswith('_') or a.asname and a.asname.startswith('_') for a in node.names):
                raise Q2Error(f'第 {line} 行：本地运行限制禁止访问模块内部成员。')
        if isinstance(node, ast.Name) and (node.id in blocked or node.id.startswith('__')):
            raise Q2Error(f'第 {line} 行：本地运行限制禁止 {node.id}。')
        if isinstance(node, ast.Attribute) and node.attr.startswith('_'):
            raise Q2Error(f'第 {line} 行：本地运行限制禁止内部/双下划线属性。')
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list:
                raise Q2Error(f'第 {line} 行：本地运行限制不允许装饰器。')
            for value in node.args.defaults + [v for v in node.args.kw_defaults if v is not None]:
                try: ast.literal_eval(value)
                except (ValueError, TypeError): raise Q2Error(f'第 {line} 行：默认参数须为字面常量。')
            annotations = [a.annotation for a in node.args.args + node.args.posonlyargs + node.args.kwonlyargs if a.annotation]
            if node.returns: annotations.append(node.returns)
            if any(any(isinstance(n, (ast.Call, ast.Attribute)) for n in ast.walk(a)) for a in annotations):
                raise Q2Error(f'第 {line} 行：类型注解不允许执行调用或访问属性。')
    return {'bytes': len(code.encode('utf-8')), 'restriction': '本地AST检查、超时和进程限制不是完整安全沙箱。'}


def reference_format_only(records):
    """Private rule oracle, no balance algorithm and no label correction. Never used as training data."""
    if not isinstance(records, list):
        raise ValueError('records must be a list')
    result, seen = [], {}
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get('sequence'), str) or not isinstance(row.get('valid'), str):
            continue
        seq = ''.join(row['sequence'].split())
        label = row['valid'].strip().upper()
        if not 2 <= len(seq) <= 12 or any(c not in '()' for c in seq) or label not in ('YES', 'NO'):
            continue
        key, value = '序列：' + seq, '[Valid]: ' + label
        if key in seen:
            if seen[key] != value:
                raise ValueError('同一规范化 input 标签冲突')
            continue
        seen[key] = value
        result.append({'input': key, 'output': value})
    return result


def validate_processed(actual, original):
    if not isinstance(actual, list) or not 1 <= len(actual) <= 100:
        raise Q2Error('实际训练的清洗结果必须为含 1—100 条记录的列表（公开函数测试允许空列表）。')
    try:
        expected = reference_format_only(original)
    except ValueError as exc:
        raise Q2Error(f'原始数据规范化后标签冲突：{exc}') from exc
    if actual != expected:
        raise Q2Error('考生函数的实际返回值不符合格式清洗/已有标签保留/稳定去重规则；平台不会用参考清洗结果替换它。')
    if any(not isinstance(row, dict) or set(row) != {'input', 'output'} for row in actual):
        raise Q2Error('清洗结果每条只能有 input、output 两项。')
    return actual


def encode_sample(tokenizer, row):
    prefix = tokenizer.apply_chat_template(
        [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': row['input']}],
        tokenize=True, add_generation_prompt=True, enable_thinking=False)
    full = tokenizer.apply_chat_template(
        [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': row['input']},
         {'role': 'assistant', 'content': row['output']}],
        tokenize=True, add_generation_prompt=False, enable_thinking=False)
    # Some template versions omit an empty thinking block when rendering an assistant answer.
    # Construct the learning suffix from exact answer IDs + EOS, using the same inference prefix.
    answer = tokenizer.encode(row['output'], add_special_tokens=False) + [tokenizer.eos_token_id]
    ids = list(prefix) + answer
    # Count every token of the actual training sequence, including its EOS.
    if len(ids) > 512 or len(full) > 512:
        raise Q2Error(f'样本连同固定提示词/聊天模板/答案超过 512 Token（实际 {max(len(ids),len(full))}），未截断。')
    return {'input_ids': ids, 'labels': [-100] * len(prefix) + answer,
            'attention_mask': [1] * len(ids), 'tokens': len(ids), 'answer_tokens': len(answer)}


def strict_model_correct(final, expected):
    return final.strip() == expected
