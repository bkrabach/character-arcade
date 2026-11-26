"""Private Constellation install and one-use ACP homes. server.py: from configure_director import ask, recover; recover() on startup.
Install once on Windows: python configure_director.py --install <Observatory desktop zip>.
Never point agent_host directly at the template: Runtime persists its turn history in SQLite.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile
import agent_host as host

SHA = '4ffae29168a779fe0f0aa03516c67fa4266cdf37c67895d548371aa0a269fe2d'
BINARY = 'agent-runtime.exe'
MEMBER = 'support/instance/engine/native/agent-runtime.exe'


def root():
    return Path(os.environ['LOCALAPPDATA']) / 'AfterHoursArcade' / 'director'


def config(base):
    return dict(schema_version=1, name='Character Arcade', instructions='Return the requested short JSON plan only. No tools.',
                workspace=str(base / 'workspace'), mode='read_only', provider=dict(kind='openai', model='gpt-6-luna',
                endpoint='https://api.openai.com/v1/responses', api_key_env='OPENAI_API_KEY', auth='bearer',
                reasoning_effort='none', native=dict(disable_function_tools=True)), limits=dict(max_model_calls=1,
                max_tool_calls=1, max_output_tokens=512, max_context_bytes=65536, turn_seconds=18,
                provider_idle_seconds=12, command_seconds=1, tool_output_bytes=1024, max_parallel_turns=1))


def install(bundle):
    base = root(); exe = base / BINARY
    with ZipFile(bundle) as z:
        data = z.read(MEMBER)
    if hashlib.sha256(data).hexdigest() != SHA: raise ValueError('binary_digest_mismatch')
    base.mkdir(parents=True, exist_ok=True)
    # Preserve existing files, only accept an identical installation.
    if exe.exists():
        if hashlib.sha256(exe.read_bytes()).hexdigest() != SHA: raise ValueError('unexpected_installed_binary')
    else:
        with exe.open('xb') as f: f.write(data)
    for name in ('workspace','template','turns'): (base/name).mkdir(exist_ok=True)
    template = base/'template'/'runtime.json'
    if template.exists():
        if json.loads(template.read_text('utf8')) != config(base): raise ValueError('unexpected_template')
    else:
        with template.open('x', encoding='utf8') as f: json.dump(config(base), f)
    if any((base/'workspace').iterdir()): raise ValueError('workspace_not_empty')


@contextmanager
def exclusive(base):
    import msvcrt
    with (base/'director.lock').open('a+b') as lock:
        try: msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError: raise BlockingIOError('busy') from None
        try: yield
        finally: msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def purge(base):
    for folder in (base/'turns').iterdir():
        if not re.fullmatch(r'turn-[a-z0-9_]{8}',folder.name) or folder.is_symlink() or folder.resolve().parent != (base/'turns').resolve():
            raise ValueError('unexpected_turn_entry')
        shutil.rmtree(folder)


def recover():
    if os.name != 'nt' or not root().is_dir(): return 'not_installed'
    try:
        with exclusive(root()): purge(root())
    except BlockingIOError: return 'busy'
    except (OSError, ValueError): return 'cleanup_failed'
    return 'clean'


def fallback(args, reason):
    text, char, selected, games = args
    q=host._text(text,2000); selected=str(selected)
    return host._offline(q,char if char in host.PERSONAS else 'raster',selected,host._shortlist(q,selected,games),reason)


def refusal(home):
    # Only enum-like rejection status leaves the worker, never prompt/event text.
    db=home/'history.sqlite3'
    if not db.is_file(): return None
    try:
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as c:
            for (s,) in c.execute("SELECT data FROM events WHERE data LIKE '%request failed (HTTP %' ORDER BY seq DESC LIMIT 8"):
                m=re.search(r'openai request failed \(HTTP ([45]\d\d)(?:, (authentication_failed|model_not_found|insufficient_quota|rate_limited|invalid_request|unsupported_parameter|unsupported_value))?',s)
                if m: return 'http_'+m[1]+('_'+m[2] if m[2] else '')
    except sqlite3.Error: pass
    finally:
        if 'c' in locals(): c.close()


def worker(args,capture=None):
    base=root(); exe=base/BINARY
    with exclusive(base):
        purge(base)
        if hashlib.sha256(exe.read_bytes()).hexdigest()!=SHA: raise ValueError('runtime_digest')
        cfg=json.loads((base/'template'/'runtime.json').read_text('utf8'))
        if cfg!=config(base): raise ValueError('runtime_configuration')
        with tempfile.TemporaryDirectory(dir=base/'turns',prefix='turn-') as td:
            h=Path(td); (h/'runtime.json').write_text(json.dumps(cfg),'utf8')
            # This worker is a fresh child. Nothing in the server's environment changes.
            os.environ.update(RELAY_AGENT_HOME=td, RELAY_AGENT_RUNTIME=str(exe))
            if capture: capture('typed.runtime.config',{'model':cfg['provider']['model'],'kind':cfg['provider']['kind'],'limits':cfg['limits']})
            result=host.ask(*args,capture=capture) if capture else host.ask(*args)
            if result['backend']=='offline': result['reason']=refusal(h) or result['reason']
            return result


def ask(text, character, id, games, capture=None):
    args=(text,character,id,games)
    if os.name!='nt' or not (root()/BINARY).is_file(): return fallback(args,'not_configured')
    if 'OPENAI_API_KEY' not in os.environ or os.environ.get('AFTERHOURS_OFFLINE')=='1': return fallback(args,'offline_config')
    # Only shortlisted public data is needed. The inherited key is never read into Python strings or written.
    rows=host._shortlist(text,str(id),games)
    try:
        p=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'--turn']+(['--capture'] if capture else []), input=json.dumps([text,character,id,rows]),
                         text=True,encoding='utf8',stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=32,
                         creationflags=subprocess.CREATE_NO_WINDOW)
        if p.returncode==0:
            reply=json.loads(p.stdout)
            if capture:
                for name,payload in reply['trace']: capture(name,payload)
                return reply['result']
            return reply
    except (OSError,ValueError,subprocess.TimeoutExpired): pass
    return fallback(args,'director_unavailable')


if __name__=='__main__':
    p=argparse.ArgumentParser(); g=p.add_mutually_exclusive_group(required=True); g.add_argument('--install',type=Path); g.add_argument('--turn',action='store_true'); g.add_argument('--smoke',action='store_true'); p.add_argument('--capture',action='store_true'); a=p.parse_args()
    if a.install: install(a.install); print('Installed verified 0.15.12')
    elif a.turn:
        args=json.loads(sys.stdin.buffer.read(100000).decode('utf8'))
        trace=[]; budget=[0,0]; started=time.monotonic()
        def collect(name,payload):
            size=len(json.dumps(payload,ensure_ascii=True)); elapsed=round(1000*(time.monotonic()-started))
            if len(trace)>=512 or budget[0]+size>512000: budget[1]+=1; return
            budget[0]+=size; trace.append((name,{'worker_ms':elapsed,'data':payload}))
        try: result=worker(args,collect if a.capture else None)
        except BlockingIOError: result=fallback(args,'busy')
        if budget[1]: trace.append(('typed.trace.dropped',{'count':budget[1]}))
        print(json.dumps({'result':result,'trace':trace} if a.capture else result))
    else:
        r=ask('Say hello in one short sentence.', 'raster','demo',[{'id':'demo','title':'Demo'}]); print(json.dumps({k:r[k] for k in ('backend','reason') if k in r})); sys.exit(r['backend']!='constellation-acp')
