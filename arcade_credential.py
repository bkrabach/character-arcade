"""Load the optional user-provisioned Character Arcade credential (Windows DPAPI)."""
import ctypes, os
from ctypes import wintypes as w
from pathlib import Path

def load():
    if os.name!='nt' or os.environ.get('OPENAI_API_KEY','').strip(): return
    path=Path(os.environ['LOCALAPPDATA'])/'AfterHoursArcade'/'openai.user.dpapi'
    if not path.is_file():return
    class Blob(ctypes.Structure): _fields_=[('size',w.DWORD),('ptr',ctypes.c_void_p)]
    try:
        blob=bytes.fromhex(path.read_text('ascii').strip()); data=ctypes.create_string_buffer(blob); src=Blob(len(blob),ctypes.addressof(data)); out=Blob()
        if ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src),None,None,None,None,1,ctypes.byref(out)):
            try:
                key=ctypes.string_at(out.ptr,out.size).decode('utf-16-le').strip()
                if key and key.isascii() and not any(c.isspace() for c in key): os.environ['OPENAI_API_KEY']=key
            finally:
                ctypes.memset(out.ptr,0,out.size); ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.ptr))
    except (OSError,ValueError,UnicodeError): pass
