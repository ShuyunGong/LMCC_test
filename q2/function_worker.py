"""Runs candidate code in a fresh isolated process; not a complete security sandbox."""
import builtins
import collections
import collections.abc
import contextlib
import io
import heapq
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from q2.rules import inspect_code


def memory_limit():
    if os.name != 'nt':
        try:
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (512*1024*1024, 512*1024*1024))
            return 'RLIMIT_AS 512MiB', None
        except Exception as exc:
            return f'内存限制未启用：{exc}', None
    try:
        import ctypes as c
        from ctypes import wintypes as w
        class Basic(c.Structure):
            _fields_ = [('PerProcessUserTimeLimit',c.c_int64),('PerJobUserTimeLimit',c.c_int64),
                        ('LimitFlags',w.DWORD),('MinimumWorkingSetSize',c.c_size_t),
                        ('MaximumWorkingSetSize',c.c_size_t),('ActiveProcessLimit',w.DWORD),
                        ('Affinity',c.c_size_t),('PriorityClass',w.DWORD),('SchedulingClass',w.DWORD)]
        class IO(c.Structure):
            _fields_ = [(n,c.c_uint64) for n in ('ReadOperationCount','WriteOperationCount','OtherOperationCount',
                                              'ReadTransferCount','WriteTransferCount','OtherTransferCount')]
        class Extended(c.Structure):
            _fields_ = [('BasicLimitInformation',Basic),('IoInfo',IO),('ProcessMemoryLimit',c.c_size_t),
                        ('JobMemoryLimit',c.c_size_t),('PeakProcessMemoryUsed',c.c_size_t),('PeakJobMemoryUsed',c.c_size_t)]
        k=c.WinDLL('kernel32',use_last_error=True)
        k.CreateJobObjectW.restype=w.HANDLE
        k.GetCurrentProcess.restype=w.HANDLE
        k.SetInformationJobObject.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD]
        k.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE]
        handle=k.CreateJobObjectW(None,None)
        limits=Extended();limits.BasicLimitInformation.LimitFlags=0x100|0x8
        limits.BasicLimitInformation.ActiveProcessLimit=1;limits.ProcessMemoryLimit=512*1024*1024
        if not handle or not k.SetInformationJobObject(handle,9,c.byref(limits),c.sizeof(limits)) or not k.AssignProcessToJobObject(handle,k.GetCurrentProcess()):
            raise OSError(c.get_last_error(),'Windows Job Object 不可用')
        return 'Windows Job Object 512MiB / 单进程', handle
    except Exception as exc:
        return f'内存限制未启用：{exc}；仍有父进程5秒超时', None


def main():
    payload=json.loads(sys.stdin.buffer.read())
    code=payload['code'];inspect_code(code)
    compiled=compile(code,'candidate/submission.py','exec')
    limit, handle=memory_limit()
    trusted=[False]
    def audit(event,args):
        if trusted[0]:return
        if event=='compile' and sys._getframe(1).f_globals.get('__name__')!='collections':
            raise PermissionError('本地运行限制禁止动态编译')
        if event=='open' or event.startswith(('socket.','subprocess.','ctypes.','os.')) or event=='builtins.input':
            raise PermissionError('本地运行限制禁止操作：'+event)
    def importer(name,globals=None,locals=None,fromlist=(),level=0):
        fromlist=fromlist or ()
        if level or name.split('.')[0] not in ('json','re','collections'):
            raise ImportError('只允许 json、re、collections')
        if any(str(v).startswith('_') for v in fromlist):
            raise ImportError('禁止导入内部成员')
        return builtins.__import__(name,globals,locals,fromlist,0)
    def safe_getattr(obj,name,*default):
        if not isinstance(name,str) or name.startswith('_'):
            raise PermissionError('禁止读取内部属性')
        return getattr(obj,name,*default)
    banned={'open','exec','eval','compile','input','breakpoint','globals','locals','vars','help','exit','quit',
            '__import__'}
    safe={k:v for k,v in vars(builtins).items() if not k.startswith('_') and k not in banned}
    safe['__import__']=importer;safe['getattr']=safe_getattr
    namespace={'__builtins__':safe}
    class Output(io.StringIO):
        def write(self,value):
            if self.tell()+len(value)>65536:raise RuntimeError('本地输出限制：超过64KiB')
            return super().write(value)
    output=Output();result={}
    sys.addaudithook(audit)
    try:
        with contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
            exec(compiled,namespace)
            actual=namespace['process_data'](payload['records'])
        if output.getvalue():raise ValueError('函数打印了内容；应只返回列表。')
        if not isinstance(actual,list):raise TypeError('process_data 必须返回列表；不将tuple或字符串自动转换成列表。')
        trusted[0]=True
        # Reject non-JSON return objects without calling arbitrary repr/serialization hooks.
        encoded=json.dumps(actual,ensure_ascii=False,allow_nan=False)
        if len(encoded.encode('utf-8'))>2*1024*1024:raise ValueError('本地返回值限制：超过2MiB')
        result={'ok':True,'actual':actual}
    except BaseException as exc:
        trusted[0]=True
        result={'ok':False,'error_type':type(exc).__name__,'error':str(exc)[:2000]}
    result['runtime_limit']=limit
    sys.stdout.write(json.dumps(result,ensure_ascii=False,allow_nan=False))
    # Keep the Windows Job Object handle alive until this worker exits.
    _=handle


if __name__=='__main__':
    try:main()
    except BaseException as exc:
        sys.stdout.write(json.dumps({'ok':False,'error_type':type(exc).__name__,'error':str(exc)[:2000]},ensure_ascii=False))
