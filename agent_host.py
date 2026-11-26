"""Cabinet character director. No executable scripts: only bounded declarative cues.

Live opt-in: set RELAY_AGENT_RUNTIME to the absolute agent-runtime executable and
RELAY_AGENT_HOME to a dedicated Runtime home. Initialize that home with the
chosen provider and a separate EMPTY workspace; set runtime.json mode=read_only,
limits.max_model_calls=1, provider.native.disable_function_tools=true. Leave
additional workspaces, MCP servers, model_options and hosted tools disabled.
The provider receives the player's message and a shortlist of public game data.
Official interface: github.com/microsoft/amplifier-constellation-runtime (ACP).
"""
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import unicodedata

REGISTRY = {'select':'id', 'preview':'id', 'speak':'text', 'effect':'name', 'compare':'ids', 'marquee':'text'}
EFFECTS = ('pulse', 'scan', 'spark')
PERSONAS = {
    'bit': ('Lead with YES or NO, then one short useful signal.', 'YES.'),
    'raster': ('A warm, curious arcade technician. Explain one concrete detail.', 'Tuned in.'),
    'party': ('A cooperative dungeon party: trade short remarks between Mage, Scout and Warden.', 'Mage: Gather round!'),
    'hal': ('Measured, considerate and quietly precise.', 'One moment.'),
    'glados': ('A dry laboratory curator, never insulting the player.', 'Trial prepared.'),
    't-800': ('Terse technical observations from a machine.', 'Scan complete.'),
}
_GATE = threading.BoundedSemaphore(1)


def _text(s, limit):
    if not isinstance(s, str) or not 0 < len(s.strip()) <= limit or len(s)>limit or any(unicodedata.category(c) in ('Cc','Cf','Cs') and c!='\n' for c in s):
        raise ValueError('invalid_text')
    return s.strip()


def validate_steps(steps, ids):
    """Reject the entire program, not just the bad cue. No loops or nesting."""
    if not isinstance(steps, list) or len(steps)>8:
        raise ValueError('invalid_step_count')
    out = []
    for step in steps:
        if not isinstance(step,dict) or not isinstance(step.get('op'),str): raise ValueError('invalid_step')
        op = step['op']; key = REGISTRY.get(op)
        if not key or set(step) != {'op', key}: raise ValueError('invalid_operation')
        v = step[key]
        if key=='id' and (not isinstance(v,str) or v not in ids): raise ValueError('unknown_game')
        if key=='text': v=_text(v, 96 if op=='marquee' else 360)
        if key=='name' and v not in EFFECTS: raise ValueError('unknown_effect')
        if key=='ids':
            if not isinstance(v,list) or not 2<=len(v)<=3 or any(not isinstance(i,str) or i not in ids for i in v) or len(set(v))!=len(v): raise ValueError('invalid_comparison')
            v=list(v)
        out.append({'op':op,key:v})
    return out


def _unique(pairs):
    d={}
    for k,v in pairs:
        if k in d: raise ValueError('duplicate_key')
        d[k]=v
    return d


def decode_plan(raw, ids):
    if len(raw)>12000: raise ValueError('oversize_plan')
    obj=json.loads(raw,object_pairs_hook=_unique)
    if not isinstance(obj,dict) or set(obj)!={'reply','steps'}: raise ValueError('invalid_plan')
    return {'reply':_text(obj['reply'],600),'steps':validate_steps(obj['steps'], ids)}


def _shortlist(text, selected, games):
    terms=set(re.findall(r'\w+',text.casefold()))-set('a an the me show game games recommend something please compare with my for preview play find and or'.split())
    if terms & {'fast','speed'}: terms.update(('racing','shooter','action'))
    if terms & {'quest','adventures'}: terms.update(('adventure','fantasy','role'))
    multiplayer=bool(re.search(r'\b(two|2|co-op|cooperative|multiplayer)\b',text,re.I))
    rows=[]
    for g in games:
        gid=str(g['id']); title=str(g.get('title') or g.get('name') or gid)[:140]
        if not gid or len(gid)>100: continue
        row={'id':gid,'title':title,'genre':str(g.get('genre') or '')[:100], 'year':str(g.get('year') or '')[:8], 'playable':bool(g.get('playable'))}
        row['players']=str(g.get('players') or '')[:80]
        words=set(re.findall(r'\w+', (title+' '+gid+' '+row['genre']+' '+str(g.get('rom',''))).casefold()))
        multi=multiplayer and bool(re.search(r'\b([2-9]|two|multiplayer|cooperative|co-op|simultaneous|alternating)\b',row['players'],re.I))
        score=(int(len(title)>2 and title.casefold() in text.casefold()),multi,len(terms & words), gid==selected,row['playable'])
        rows.append((score,row))
    rows.sort(key=lambda x:x[0],reverse=True)
    return [r for _,r in rows[:32]]


def _offline(q,char,selected,rows,why):
    q=q.casefold(); steps=[]; lead=PERSONAS[char][1]
    if not rows: message='No games in the catalog yet.'
    else:
        target=rows[0]; gid=target['id']; title=target['title']; compare='compar' in q
        if compare and len(rows)>1:
            a,b=rows[:2]; steps=[{'op':'compare','ids':[a['id'],b['id']]}]; message=f"{a['title']} ({a['genre'] or 'genre unlisted'}) or {b['title']} ({b['genre'] or 'genre unlisted'})?"
        elif re.search(r'\b(launch|start|play)\b',q):
            steps=[{'op':'select','id':gid}]; message=f'{title} is selected. Press Start yourself to launch.' if target['playable'] else f'{title} is in the index but not marked playable.'
        elif re.search(r'\b(preview|clip|watch|video)\b',q):
            steps=[{'op':'select','id':gid},{'op':'preview','id':gid}]; message=f'Checking for a preview of {title}.'
        elif re.search(r'\b(recommend|another|next|suggest|surprise|pick)\b',q) and gid==selected and len(rows)>1:
            target=next((r for r in rows[1:] if r['playable']),rows[1]); steps=[{'op':'select','id':target['id']}]; message=f"Try {target['title']}. Want a preview?"
        else:
            steps=[{'op':'select','id':gid}]; message=f"{title}{' · '+target['genre'] if target['genre'] else ''}. Ask for a preview, comparison, or another game."
    reply=f'{lead} {message}'[:520]; steps.append({'op':'speak','text':reply[:360]})
    return {'reply':reply,'steps':validate_steps(steps,{r['id'] for r in rows}), 'backend':'offline','reason':why}


def _recorder(capture):
    started=time.monotonic()
    def record(event, **fields):
        if capture is not None:
            try:
                capture(event, dict(fields, elapsed_ms=round((time.monotonic()-started)*1000)))
            except Exception:
                pass
    return record


def _acp(argv,cwd,prompt,timeout=22,record=None):
    """One isolated ACP v1 session per turn; no attachments, permission grants or client tools."""
    p=subprocess.Popen(argv,cwd=cwd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    timer=threading.Timer(timeout,p.kill); timer.daemon=True; timer.start()
    chunks=[]; total=0; frames=0; sid=None
    def send(msg):
        p.stdin.write((json.dumps(dict(jsonrpc='2.0',**msg))+'\n').encode()); p.stdin.flush()
    def rpc(i,method,params):
        nonlocal total,frames
        if record: record('acp.request', method=method, rpc_id=i)
        send(dict(id=i,method=method,params=params))
        while frames<512:
            line=p.stdout.readline(131073); frames+=1; total+=len(line)
            if not line or len(line)>131072 or total>1_000_000: raise ValueError('transport_limit')
            m=json.loads(line)
            if not isinstance(m,dict) or m.get('jsonrpc')!='2.0': raise ValueError('bad_frame')
            if 'method' in m and 'id' in m:
                if m['method']=='session/request_permission': send({'id':m['id'],'result':{'outcome':{'outcome':'cancelled'}}})
                else: send({'id':m['id'],'error':{'code':-32601,'message':'Client tool unavailable'}})
                if record:
                    record('acp.client_request', method=m['method'], outcome='cancelled' if m['method']=='session/request_permission' else 'unavailable')
            elif m.get('method')=='session/update':
                args=m.get('params',{}); u=args.get('update',{})
                if sid and args.get('sessionId')==sid and u.get('sessionUpdate')=='agent_message_chunk':
                    content=u.get('content',{})
                    if content.get('type')=='text':
                        chunks.append(content['text'])
                        if record: record('acp.message_chunk', text=content['text'])
                elif record and sid and args.get('sessionId')==sid and u.get('sessionUpdate') in ('tool_call','tool_call_update'):
                    record('acp.tool_update', **{k:u[k] for k in ('sessionUpdate','toolCallId','kind','status','title') if k in u})
            elif m.get('id')==i:
                if record: record('acp.response', method=method, rpc_id=i, ok=isinstance(m.get('result'),dict))
                if not isinstance(m.get('result'),dict): raise ValueError('runtime_error')
                return m['result']
        raise ValueError('frame_limit')
    try:
        if rpc(1,'initialize',{'protocolVersion':1,'clientCapabilities':{},'clientInfo':{'name':'relay-arcade','version':'1'}}).get('protocolVersion')!=1: raise ValueError('acp_version')
        sid=rpc(2,'session/new',{'cwd':str(cwd),'mcpServers':[]})['sessionId']; _text(sid,512)
        res=rpc(3,'session/prompt',{'sessionId':sid,'prompt':[{'type':'text','text':prompt}]})
        if res.get('stopReason')!='end_turn': raise ValueError('turn_incomplete')
        return ''.join(chunks)
    finally:
        timer.cancel(); p.kill(); p.wait(); p.stdin.close(); p.stdout.close()


def _connection():
    exe=Path(os.environ['RELAY_AGENT_RUNTIME']); home=Path(os.environ['RELAY_AGENT_HOME']);
    if not exe.is_absolute() or not home.is_absolute() or exe.name not in ('agent-runtime.exe','agent-runtime'): raise ValueError('runtime_path')
    cfg=json.loads((home/'runtime.json').read_text('utf-8')); cwd=Path(cfg['workspace']); provider=cfg['provider']; native=provider.get('native',{})
    if (not cwd.is_absolute() or not cwd.is_dir() or any(cwd.iterdir()) or cfg.get('mode')!='read_only' or cfg.get('limits',{}).get('max_model_calls')!=1 or not native.get('disable_function_tools') or native.get('tools') or native.get('computer') or provider.get('kind')=='github-copilot' or any(cfg.get(k) for k in ('model_options','additional_workspaces','allowed_mcp_mutations','trusted_mcp_readonly_urls','allow_client_stdio_mcp'))): raise ValueError('unsafe_configuration')
    return [str(exe),'--home',str(home),'acp'],cwd,provider['kind']


def ask(text,character,id,games,capture=None):
    """Return a complete validated reply and zero or more presentation cues."""
    record=_recorder(capture)
    q=_text(text,2000); char=character if character in PERSONAS else 'raster'; selected=str(id); rows=_shortlist(q,selected,games)
    record('agent.input', character=char, selected=selected, text=q)
    def fallback(reason):
        result=_offline(q,char,selected,rows,reason)
        record('agent.fallback', reason=reason)
        record('agent.result', **result)
        return result
    if not os.environ.get('RELAY_AGENT_RUNTIME'): return fallback('not_configured')
    if not _GATE.acquire(blocking=False): return fallback('busy')
    phase='configuration'
    try:
        argv,cwd,kind=_connection()
        guide='Act as an arcade curator. '+PERSONAS[char][0]+' No external tools. Output only a JSON object {"reply":"plain text","steps":[]}. Up to eight cue objects use op and exactly one argument per registry. Use only listed game IDs. Do not claim to launch games or operate hardware. Reply <= 600 characters; speak <= 360; marquee <= 96; compare 2-3 distinct IDs.'
        prompt=guide+'\n'+json.dumps({'registry':REGISTRY,'effects':EFFECTS,'selected':selected,'games':rows,'player':q},ensure_ascii=False)
        phase='acp'
        record('agent.prompt', text=prompt)
        raw=_acp(argv,cwd,prompt,record=record if capture is not None else None)
        record('agent.raw_response', text=raw)
        phase='plan_validation'
        result=dict(decode_plan(raw,{r['id'] for r in rows}), backend='constellation-mock' if kind=='mock' else 'constellation-acp')
        record('agent.result', **result)
        return result
    except (OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError,subprocess.SubprocessError) as exc:
        # No free-form exception messages: subprocess/JSON errors can contain paths or provider data.
        code = exc.args[0] if exc.args and isinstance(exc.args[0], str) else None
        known = ('runtime_path','unsafe_configuration','transport_limit','bad_frame','runtime_error','frame_limit',
                 'acp_version','turn_incomplete','invalid_text','oversize_plan','duplicate_key','invalid_plan',
                 'invalid_step_count','invalid_step','invalid_operation','unknown_game','unknown_effect','invalid_comparison')
        record('agent.error', phase=phase, error_type=type(exc).__name__, reason=code if code in known else 'unclassified')
        return fallback('acp_unavailable_or_invalid')
    finally: _GATE.release()
