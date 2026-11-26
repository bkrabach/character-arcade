"""Short-lived, local Character Arcade diagnostics. No audio or transport credentials."""
import argparse
import collections
from contextlib import contextmanager, ExitStack
import datetime as dt
import itertools
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import threading
import time
import uuid

RETENTION = 6 * 3600
SEGMENT_AGE = 15 * 60
SEGMENT_BYTES = 2 * 1024 * 1024
TOTAL_BYTES = 64 * 1024 * 1024
# Separate sweep budget: launcher bursts must not evict journal history.
LAUNCHER_TOTAL_BYTES = 16 * 1024 * 1024
RECORD_BYTES = 128 * 1024
NAME = re.compile(r'(\d{8}-\d{6})-([0-9a-f]{12})(?:-(\d{6,12}))?\.jsonl\Z')
LAUNCHER_NAME = re.compile(r'[0-9]{8}-[0-9]{6}-[0-9]+\.log\Z')
READY_HOME = re.compile(r'run-[0-9a-f]{32}\Z')
READY_AREA = 'launcher-ready-v1'
READY_MARKER = '.cabinet-ready-v1'
EXACT_LOGS = {
    'mame-isolated': ('mame-last.log', 'mame-previous.log'),
    'panel/LEDBlinky': ('LEDBlinky.log',),
}
LABEL = re.compile(r'[\w.-]{1,80}\Z', re.ASCII)
PRIVATE = re.compile(r'authorization|credential|password|passwd|secret|cookie|apikey|token$|privatekey|signingkey|headers?|icecandidate|iceufrag|icepwd|fingerprint|sdp$|^offer$|^answer$|^ice$|^candidate$')
BINARY = {'audio', 'inputaudio', 'outputaudio', 'audiochunk', 'audiodata', 'audiobuffer', 'pcm', 'base64', 'bytes', 'blob', 'image', 'imagedata', 'imageurl', 'b64json'}
SENSITIVE_TEXT = re.compile(r'(?im)(?:^|[\\\r\n ])(?:v=0\b|[am]=audio\b|a=(?:ice-|candidate:|fingerprint:)|candidate:\d)|data:[\w.+/-]+;base64,|-----BEGIN [\w ]*PRIVATE KEY|\b(?:authorization|proxy-authorization|cookie|set-cookie|password|passwd|(?:api|private)[_-]?key|(?:access|refresh|id)[_-]?token|client[_-]?secret)\s*[\"\']?\s*[:=]|\b(?:bearer|basic)\s+[\w+/=.-]+|\b(?:sk-|ek_|sess-|gh[pousr]_|AKIA)[A-Za-z0-9_-]{5,}|\beyJ[\w-]+\.[\w-]+\.[\w-]+|[A-Za-z0-9+/=_-]{160,}')


def data_root():
    return Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'AfterHoursArcade'


def _linked(s):
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, 'st_file_attributes', 0) & 0x400)


def _directory(path, create=False):
    # Reject redirects even in a parent of the configured data root.
    path = Path(path).absolute()
    if '..' in path.parts:
        raise OSError('Invalid diagnostic directory')
    for part in (*reversed(path.parents), path):
        try:
            s = part.lstat()
        except FileNotFoundError:
            if not create:
                return False
            part.mkdir(mode=0o700, exist_ok=True)
            s = part.lstat()
        if _linked(s) or not stat.S_ISDIR(s.st_mode):
            raise OSError('Refusing redirected diagnostic directory')
    return True


def _files(root):
    for directory in (Path(root)/'sessions', Path(root)/'details'):
        if not _directory(directory):
            continue
        for p in directory.iterdir():
            match = NAME.fullmatch(p.name)
            if not match:
                continue
            try:
                s = p.lstat()
                if _linked(s) or not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
                    continue
                born = time.mktime(time.strptime(match[1], '%Y%m%d-%H%M%S'))
            except (FileNotFoundError, ValueError, OverflowError):
                continue
            yield p, s, min(born, s.st_mtime), match[2]


def _auxiliary_files(root):
    # Never glob emulator/profile trees. Keep the ROM audit cache, preferences,
    # and shared installation out of the retention policy entirely.
    root = Path(root)
    for sub, names in [('launcher', None), *EXACT_LOGS.items()]:
        directory = root/sub
        if not _directory(directory):
            continue
        candidates = (p for p in directory.iterdir() if LAUNCHER_NAME.fullmatch(p.name)) if names is None else (directory/name for name in names)
        for path in candidates:
            try: s = path.lstat()
            except FileNotFoundError: continue
            if not _linked(s) and stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
                yield path, s, s.st_mtime, None


def _same_snapshot(current, prior):
    return (os.path.samestat(current, prior) and not _linked(current)
            and stat.S_ISREG(current.st_mode) and current.st_nlink == 1
            and (current.st_size, current.st_mtime_ns) == (prior.st_size, prior.st_mtime_ns))


@contextmanager
def _windows_handles():
    import ctypes as c
    from ctypes import wintypes as w
    import msvcrt

    kernel = c.WinDLL('kernel32', use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    open_file.restype = w.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (w.HANDLE,)
    close.restype = w.BOOL
    info = kernel.GetFileInformationByHandleEx
    info.argtypes = (w.HANDLE, c.c_int, w.LPVOID, w.DWORD)
    info.restype = w.BOOL
    set_info = kernel.SetFileInformationByHandle
    set_info.argtypes = info.argtypes
    set_info.restype = w.BOOL
    # FILE_ATTRIBUTE_TAG_INFO: attributes and reparse tag.
    attrs = (w.DWORD * 2)()
    with ExitStack() as stack:
        def pin(item, access, share, directory):
            # OPEN_EXISTING | OPEN_REPARSE_POINT (do not follow the final component).
            flags = 0x00200000 | (0x02000000 if directory else 0)  # BACKUP_SEMANTICS for directories
            handle = open_file(str(item), access, share, None, 3, flags, None)
            if handle == c.c_void_p(-1).value:
                err = c.get_last_error()
                if err in (2, 3): raise FileNotFoundError(str(item))
                raise c.WinError(err)
            if directory:
                stack.callback(close, handle)
            else:
                try: fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
                except BaseException:
                    close(handle)
                    raise
                stack.callback(os.close, fd)
            if not info(handle, 9, c.byref(attrs), c.sizeof(attrs)):
                raise c.WinError(c.get_last_error())
            if attrs[0] & 0x400 or bool(attrs[0] & 0x10) != directory:
                raise OSError('Refusing redirected diagnostic path')
            return handle if directory else (handle, fd)

        def dispose(handle):
            delete = c.c_ubyte(1)  # FILE_DISPOSITION_INFO.DeleteFile (BOOLEAN)
            if not set_info(handle, 4, c.byref(delete), c.sizeof(delete)):
                raise c.WinError(c.get_last_error())

        yield pin, dispose


def _remove_windows_log(path, prior, preview):
    """Pin the plain directory chain and dispose of the opened log, not its name."""
    path = path.absolute()
    if '..' in path.parts:
        raise OSError('Invalid diagnostic directory')
    with _windows_handles() as (pin, dispose):
        for parent in reversed(path.parents):
            # FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES; deny write/delete opens on the
            # directory objects, including moves and conversion into reparses.
            pin(parent, 0x81, 1, True)
        # DELETE | FILE_READ_ATTRIBUTES, with no sharing: an active writer or
        # reader prevents both expiration and quota eviction. Keep the handle
        # through disposition so a writer cannot open or replace it mid-sweep.
        handle, fd = pin(path, 0x10080, 0, False)
        if not _same_snapshot(os.fstat(fd), prior):
            return False
        if not preview:
            dispose(handle)
        return True


def _recover_ready_homes(root, preview):
    """Recover only the backend's ready-file directories, never Edge profiles."""
    result = dict(ready_homes_expired=0, ready_homes_deferred=0)
    base = (Path(root)/READY_AREA).absolute()
    if os.name != 'nt':
        return result
    try:
        if not _directory(base):
            return result
        candidates = list(base.iterdir())
    except OSError:
        result['ready_homes_deferred'] += 1
        return result
    for home in candidates:
        if not READY_HOME.fullmatch(home.name):
            continue
        try:
            prior = home.lstat()
            if time.time()-prior.st_mtime < RETENTION:
                continue
            if _linked(prior) or not stat.S_ISDIR(prior.st_mode):
                raise OSError('Not a plain ready home')
            with _windows_handles() as (pin, dispose):
                for parent in reversed(home.parents):
                    pin(parent, 0x81, 1, True)
                # The launcher and server both deny DELETE for the whole
                # lifetime in which either may access this home.
                directory = pin(home, 0x10081, 1, True)
                current = home.lstat()
                if not os.path.samestat(prior, current) or time.time()-current.st_mtime < RETENTION:
                    raise OSError('Ready home replaced or refreshed')
                entries = {p.name: p.lstat() for p in home.iterdir()}
                marker = entries.get(READY_MARKER)
                if not marker or marker.st_size or entries.keys()-{READY_MARKER, 'ready', 'ready.tmp'}:
                    raise OSError('Unrecognized ready home')
                if any(_linked(s) or not stat.S_ISREG(s.st_mode) or s.st_nlink != 1
                       for s in entries.values()):
                    raise OSError('Unexpected ready home entry')
                # Dispose exact open file objects. Keep the marker until the
                # end so an interrupted sweep can retry remaining payloads.
                for name in ('ready', 'ready.tmp', READY_MARKER):
                    if name not in entries:
                        continue
                    with _windows_handles() as (pin_file, dispose_file):
                        handle, fd = pin_file(home/name, 0x10080, 0, False)
                        if not _same_snapshot(os.fstat(fd), entries[name]):
                            raise OSError('Ready home entry changed')
                        if not preview:
                            dispose_file(handle)
                if not preview:
                    dispose(directory)
            result['ready_homes_expired'] += 1
        except OSError:
            result['ready_homes_deferred'] += 1
    return result


def cleanup(root, reserve=0, keep=(), *, auxiliary=False, preview=False):
    """Prune owned journals and, for explicit sweeps, allowlisted logs."""
    files = sorted(_files(root), key=lambda x: (x[2], x[0].name))
    size = sum(s.st_size for _, s, _, _ in files)
    # Complete enumeration before the first removal; a redirected directory
    # causes the scheduled sweep to fail without a partial cleanup.
    extra = sorted(_auxiliary_files(root), key=lambda x: (x[2], x[0].name)) if auxiliary else []
    extra_size = sum(s.st_size for _, s, _, _ in extra)
    launcher_size = sum(s.st_size for path, s, _, _ in extra if path.parent.name == 'launcher')
    now = time.time()
    result = dict(expired=0, evicted=0, errors=0)
    deferred = 0
    for path, s, born, sid in [*files, *extra]:
        launcher = sid is None and path.parent.name == 'launcher'
        over_budget = size+reserve > TOTAL_BYTES if sid else launcher and launcher_size > LAUNCHER_TOTAL_BYTES
        reason = 'expired' if now-born >= RETENTION else 'evicted' if over_budget else None
        if not reason or path in keep:
            continue
        if sid is None and path.name in ('LEDBlinky.log', 'mame-last.log'):
            # Its external producer can reopen this fixed name between writes.
            # An exclusive file handle alone cannot exclude that session.
            deferred += 1
            continue
        try:
            if os.name == 'nt':
                if not _remove_windows_log(path, s, preview):
                    continue
            else:
                if not _directory(path.parent) or not _same_snapshot(path.lstat(), s):
                    continue
                if not preview: path.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            result['errors'] += 1
            continue
        result[reason] += 1
        if sid: size -= s.st_size
        else:
            extra_size -= s.st_size
            if launcher: launcher_size -= s.st_size
    result['bytes_remaining'] = size
    if auxiliary:
        result.update(auxiliary_bytes_remaining=extra_size, launcher_bytes_remaining=launcher_size,
                      deferred_auxiliary=deferred, preview=preview)
    return result


def rows(path):
    path = Path(path)
    if not _directory(path.parent): return
    try:
        s = path.lstat()
    except FileNotFoundError:
        return
    if _linked(s) or not stat.S_ISREG(s.st_mode) or s.st_nlink != 1: return
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0))
    except FileNotFoundError:
        return
    with os.fdopen(fd, 'rb') as f:
        if not os.path.samestat(s, os.fstat(fd)): return
        while line := f.readline(RECORD_BYTES+1):
            if len(line) > RECORD_BYTES:
                while line and not line.endswith(b'\n'): line = f.readline(RECORD_BYTES+1)
                continue
            try:
                v = json.loads(line)
                if isinstance(v, dict) and isinstance(v.get('event'), str): yield v
            except (ValueError, UnicodeError, RecursionError): pass


def _secret_values():
    return tuple(v for k, v in os.environ.items() if v and PRIVATE.search(re.sub(r'[^a-z0-9]', '', k.lower())))


def _clean(value, secrets):
    stats = collections.Counter()
    budget = [900, 64000]

    def omit(why):
        stats[why] += 1
        return '['+why+']'

    def visit(v, depth=0, key=''):
        budget[0] -= 1
        if depth > 14 or budget[0] < 0: return omit('truncated')
        if PRIVATE.search(key): return omit('redacted')
        if key in BINARY and not (key == 'audio' and isinstance(v, dict)): return omit('redacted')
        if key == 'audio' and isinstance(v, dict):
            dropped = len(v) - sum(k in v for k in ('input','output','voice','format','transcription','turn_detection'))
            if dropped: stats['redacted'] += dropped
            v = {k:v[k] for k in ('input','output','voice','format','transcription','turn_detection') if k in v}
        if isinstance(v, dict):
            output = {}
            typ = v.get('type', '')
            raw_delta = isinstance(typ,str) and re.search(r'(?:audio|arguments)\.delta$',typ) is not None
            media = isinstance(typ,str) and re.search(r'(?:input_audio|output_audio|image|audio_buffer\.append)$',typ) is not None
            for k, item in itertools.islice(v.items(), 128):
                if budget[0] <= 0: break
                if not isinstance(k,str) or len(k)>80 or not re.fullmatch(r'[\w. -]+',k) or any(s in k for s in secrets) or SENSITIVE_TEXT.search(k):
                    stats['redacted'] += 1
                    continue
                norm = re.sub('[^a-z0-9]', '', k.lower())
                sensitive = (k=='delta' and raw_delta) or (media and norm in {'data','content','buffer','samples','bytes'})
                output[k] = omit('redacted') if sensitive else visit(item, depth+1, norm)
            if len(v)>128 or budget[0]<=0: stats['truncated'] += 1
            return output
        if isinstance(v,(list,tuple)):
            out = []
            for item in v[:128]:
                if budget[0]<=0: break
                out.append(visit(item, depth+1))
            if len(out)<len(v): stats['truncated'] += 1
            return out
        if isinstance(v,str):
            if len(v)>64000 or len(v)>budget[1]: return omit('truncated')
            stripped = v.strip()
            if stripped.startswith(('{','[')):
                try: parsed = json.loads(stripped)
                except (ValueError, RecursionError): return omit('unparsed')
                return json.dumps(visit(parsed, depth+1),ensure_ascii=True,separators=(',',':'))
            if key in ('arguments','functionarguments') and stripped: return omit('unparsed')
            if any(s in v for s in secrets) or SENSITIVE_TEXT.search(v): return omit('redacted')
            if len(v)>24000:
                v = v[:24000]+'[truncated]'; stats['truncated'] += 1
            budget[1] -= len(v)
            return v
        if v is None or isinstance(v,bool): return v
        if isinstance(v,int) and v.bit_length()<128 or isinstance(v,float) and math.isfinite(v): return v
        return omit('omitted')

    return visit(value), dict(stats)


class Journal:
    def __init__(self, root):
        self.root = Path(root)
        self.directory = self.root/'sessions'
        self.detail_directory = self.root/'details'
        for p in (self.directory,self.detail_directory): _directory(p, create=True)
        result = cleanup(root)
        self.session_id = uuid.uuid4().hex[:12]
        self.start = time.monotonic(); self.seq = 0; self.lock = threading.RLock(); self.stop = threading.Event()
        self.parts = {}; self.pins = {}; self.closed = False; self.dropped = 0; self.maintenance = collections.Counter()
        self._report_cleanup(result)
        self.log('session.start', pid=os.getpid())
        self.worker = threading.Thread(target=self._pulse, daemon=True); self.worker.start()

    def _report_cleanup(self, result):
        self.maintenance.update({k:v for k,v in result.items() if k!='bytes_remaining' and v})

    def _current_paths(self):
        return {part[0] for part in self.parts.values()}

    def _pulse(self):
        while not self.stop.wait(15):
            with self.lock:
                if self.closed: return
                try: self._report_cleanup(cleanup(self.root, keep=self._current_paths()))
                except OSError: self.maintenance['errors'] += 1
                self.log('heartbeat')

    def _append(self, event, body, detail=False):
        with self.lock:
            if self.closed: return False
            self.seq += 1
            record = dict(ts=dt.datetime.now(dt.timezone.utc).isoformat(), session=self.session_id, seq=self.seq, elapsed_ms=round(1000*(time.monotonic()-self.start)), event=event, **body)
            if self.dropped: record['dropped_before'] = self.dropped
            if self.maintenance: record['cleanup'] = dict(self.maintenance)
            line = json.dumps(record,separators=(',',':')).encode('ascii')+b'\n'
            if len(line)>RECORD_BYTES:
                record['payload']='[truncated]'; record['limits']={'truncated_record_bytes':len(line)}
                line=json.dumps(record,separators=(',',':')).encode('ascii')+b'\n'
            directory = self.detail_directory if detail else self.directory
            try:
                _directory(directory, create=True)
                now=time.time()
                part=self.parts.get(detail)
                new = not part or not 0<=now-part[1]<SEGMENT_AGE or part[2]+len(line)>SEGMENT_BYTES
                if not new:
                    try: s=part[0].lstat()
                    except FileNotFoundError: new=True
                    else:
                        if _linked(s) or s.st_nlink!=1 or not os.path.samestat(s,part[3]): raise OSError('Changed segment')
                if new:
                    if detail in self.pins:
                        os.close(self.pins.pop(detail))
                    result=cleanup(self.root, reserve=SEGMENT_BYTES*2,
                                   keep={p[0] for stream,p in self.parts.items() if stream != detail})
                    self._report_cleanup(result)
                    if result['bytes_remaining']+len(line)>TOTAL_BYTES: raise OSError('Diagnostic quota exceeded')
                    suffix = '-%09d'%self.seq if part else ''
                    path=directory/(time.strftime('%Y%m%d-%H%M%S-')+self.session_id+suffix+'.jsonl')
                    flags=os.O_CREAT|os.O_EXCL
                else: path=part[0]; flags=os.O_APPEND
                fd=os.open(path,os.O_WRONLY|flags|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0),0o600)
                with os.fdopen(fd,'ab',buffering=0) as f:
                    s=os.fstat(fd)
                    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or (not new and not os.path.samestat(s,part[3])): raise OSError('Changed segment')
                    if f.write(line)!=len(line): raise OSError('Short diagnostic write')
                    if event in ('launch','session.end','server.error'): os.fsync(fd)
                    # The scheduled sweep runs in another process. Keep the
                    # current append target open between writes, including sleep.
                    if os.name == 'nt' and detail not in self.pins:
                        self.pins[detail] = os.dup(fd)
                self.parts[detail]=(path, now if new else part[1], s.st_size+len(line), s)
                if not detail: self.path=path
                self.dropped=0
                self.maintenance.subtract(record.get('cleanup',{})); self.maintenance += collections.Counter()
                return True
            except OSError:
                self.dropped+=1
                if self.dropped==1: print('Character Arcade: diagnostic write failed; capture is incomplete.',file=sys.stderr)
                return False

    def capture(self,event,payload,*,call_id=None):
        """Capture a caller-selected JSON payload, never raw transport frames."""
        secrets=_secret_values()
        def label(x): return isinstance(x,str) and LABEL.fullmatch(x) and not SENSITIVE_TEXT.search(x) and not any(s in x for s in secrets)
        if isinstance(event,str) and re.search(r'(?:audio|arguments)\.delta$|audio_buffer\.append$|(?:^|[.])(?:sdp|headers)$',event,re.I):
            clean,stats='[redacted]',{'redacted':1}
        else:
            clean,stats=_clean(payload,secrets)
        body={'payload':clean}
        if stats: body['limits']=stats
        if label(call_id): body['call_id']=call_id
        return self._append(event if label(event) else 'adapter.event',body,True)

    def log(self,event,**fields):
        allowed={'id','rom','character','op','phase','mode','error','code','source','kind','method','route','adapter','reason','prior','event_id','backend','call_id'}
        secrets=_secret_values()
        safe={k:v for k,v in fields.items() if not PRIVATE.search(k.lower()) and ((k in allowed and isinstance(v,str) and LABEL.fullmatch(v)) or (isinstance(v,(float,int,bool)) and re.fullmatch(r'[a-z_]{1,32}',k)))}
        safe,_=_clean(safe,secrets)
        if not isinstance(event,str) or not LABEL.fullmatch(event) or SENSITIVE_TEXT.search(event) or any(s in event for s in secrets): event='adapter.event'
        return self._append(event,{'fields':safe})

    def close(self):
        self.stop.set()
        with self.lock:
            if not self.closed:
                try:
                    self.log('session.end')
                finally:
                    self.closed=True
                    for fd in self.pins.values(): os.close(fd)
                    self.pins.clear()


def _read_sessions(root,last,hours):
    now=time.time(); cutoff=now-hours*3600
    groups=collections.defaultdict(list)
    for path,s,born,sid in _files(root):
        if born>now-RETENTION and s.st_mtime>=cutoff: groups[sid].append((s.st_mtime,path))
    for sid in sorted(groups,key=lambda sid:max(groups[sid]),reverse=True)[:last]:
        records=[]
        for _,p in groups[sid]:
            for row in rows(p):
                try: t=dt.datetime.fromisoformat(row['ts']).timestamp()
                except (KeyError,ValueError,TypeError,OverflowError,OSError): continue
                if t>=cutoff and isinstance(row.get('seq'),int): records.append(row)
        if records: yield sid,sorted(records,key=lambda r:r['seq'])


@contextmanager
def _sweep_slot(root):
    """Skip overlapping explicit sweeps without leaving an on-disk lock."""
    if os.name != 'nt':
        yield True
        return
    import ctypes as c
    from ctypes import wintypes as w
    import hashlib

    kernel = c.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (w.LPVOID, w.BOOL, w.LPCWSTR)
    create.restype = w.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (w.HANDLE,)
    close.restype = w.BOOL
    # Use the directory identity, not path spelling (e.g. an 8.3 alias).
    if not _directory(root):
        yield True
        return
    identity = Path(root).stat()
    if not identity.st_ino:
        raise OSError('Cannot identify diagnostics root')
    key = hashlib.sha256(f'{identity.st_dev}:{identity.st_ino}'.encode('ascii')).hexdigest()
    handle = create(None, False, 'Global\\AfterHoursArcade.Diagnostics.'+key)
    error = c.get_last_error()
    if not handle:
        raise c.WinError(error)
    try:
        yield error != 183  # ERROR_ALREADY_EXISTS; existence reserves the slot.
    finally:
        close(handle)


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir',type=Path,default=data_root()); ap.add_argument('--last',type=int,default=10,help='most recent N cabinet sessions')
    ap.add_argument('--hours',type=float,default=6,help='lookback in hours (default 6)')
    ap.add_argument('--timeline',action='store_true',help='print merged metadata and sanitized detail as JSON Lines')
    ap.add_argument('--live',action='store_true',help='follow the latest session, including rotated segments')
    sweep = ap.add_mutually_exclusive_group()
    sweep.add_argument('--cleanup-only',action='store_true',help='prune owned diagnostic logs and exit')
    sweep.add_argument('--cleanup-preview',action='store_true',help='report proposed diagnostic cleanup without writing')
    args=ap.parse_args(argv)
    if args.last<1 or not 0<args.hours<=24: ap.error('require --last >=1 and 0 < --hours <=24')
    if args.cleanup_only or args.cleanup_preview:
        try:
            with _sweep_slot(args.data_dir) as acquired:
                if not acquired:
                    print(json.dumps(dict(status='busy', preview=args.cleanup_preview)))
                    return 0
                result = cleanup(args.data_dir, auxiliary=True, preview=args.cleanup_preview)
                result.update(_recover_ready_homes(args.data_dir, args.cleanup_preview))
        except OSError as e:
            print(f'Character Arcade: cleanup refused: {e}', file=sys.stderr)
            return 1
        print(json.dumps(result)); return int(bool(result['errors']))
    current=None; seq=0
    for sid,records in _read_sessions(args.data_dir,args.last,args.hours):
        if current is None: current=sid; seq=records[-1]['seq']
        if args.timeline:
            for r in records: print(json.dumps(r,ensure_ascii=True))
        else: print(sid,'last:',records[-1]['event'],dict(collections.Counter(r['event'] for r in records)))
    if current is None:
        if not args.timeline: print('No sessions recorded in this window.')
    elif args.live:
        try:
            while True:
                time.sleep(1)
                for sid,records in _read_sessions(args.data_dir,args.last,args.hours):
                    if sid!=current: continue
                    for r in records:
                        if r['seq']>seq: print(json.dumps(r),flush=True); seq=r['seq']
        except KeyboardInterrupt: pass
    return 0


if __name__=='__main__': raise SystemExit(main())
