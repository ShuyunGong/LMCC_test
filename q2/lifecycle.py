"""Keep trusted training workers tied to their owning backend process."""
import os
import threading
import time


def tie_to_parent(parent_pid):
    if not parent_pid or os.name!='nt':return
    import ctypes as c
    from ctypes import wintypes as w
    k=c.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD]
    handle=k.OpenProcess(0x00100000,False,parent_pid)  # SYNCHRONIZE only
    if not handle:
        raise RuntimeError('无法监视训练所属后端进程，拒绝留下无人管理的训练。')
    def watch():
        while True:
            status=k.WaitForSingleObject(handle,1000)
            if status==0:os._exit(23)
            if status==0xFFFFFFFF:os._exit(24)
            time.sleep(.1)
    threading.Thread(target=watch,daemon=True).start()
