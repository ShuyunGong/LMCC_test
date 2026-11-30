"""File/function checks without importing torch or requiring CUDA/model weights."""
import argparse
import json
from pathlib import Path
from q2.rules import NAMES,inspect_code,parameters,raw_records,validate_processed
from q2.runner import public_function_score,run_function


def main():
    parser=argparse.ArgumentParser(description='第二题独立文件/函数检查；不加载模型，不消耗第一题次数。')
    parser.add_argument('operation',choices=['check','function','preview'])
    parser.add_argument('directory',type=Path,help='存放三份考生文件的目录，只读')
    args=parser.parse_args()
    code=(args.directory/'submission.py').read_bytes().decode('utf-8');inspect_code(code)
    if args.operation=='function':result=public_function_score(code)
    else:
        raw=raw_records((args.directory/'train.jsonl').read_bytes().decode('utf-8'))
        params=parameters((args.directory/'training_params.json').read_bytes().decode('utf-8'))
        result={'raw_count':len(raw),'params':params,'note':'此CLI不加载模型；实际训练前另以Qwen tokenizer执行512Token检查。'}
        if args.operation=='preview':
            actual=run_function(code,raw)
            if not actual['ok']:raise ValueError(actual)
            result['processed']=validate_processed(actual['actual'],raw)
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))


if __name__=='__main__':main()
