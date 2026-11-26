"""After Hours Arcade loopback host. Run using Start Arcade.cmd on Windows."""
import argparse
import base64
import binascii
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import threading
import time
from preferences import Preferences
from urllib.parse import unquote,urlsplit
from diagnostics import Journal,data_root
from cabinet import MEDIA_KINDS, SEARCH_ID_PAGE_LIMIT
from cabinet_audio import VolumeUnavailable
from voice_records import VoiceRecords

WEB = Path(__file__).resolve().parent/'web'

class App:
    def __init__(self,cabinet,journal):
        self.cab,self.j=cabinet,journal
        # Share the cabinet's preference store; master volume lives in Windows.
        self.preferences=getattr(cabinet,'preferences',None) or Preferences(journal.root)
        self.lock=threading.RLock()
        self.trace_calls={}
        self.records=VoiceRecords(journal.root)
        self.games={str(g['id']):g for g in cabinet.games}; self.selected=next((k for k,v in self.games.items() if v.get('playable')),next(iter(self.games),''))
        self.character='bit'; self.marquee=''; self.rev=0; self.voice=None
        from cabinet import CatalogGuide
        self.guide=getattr(cabinet,'guide',None) or CatalogGuide([{'rom':'','genre':'',**g} for g in cabinet.games])
        self.catalog=json.dumps(cabinet.games,ensure_ascii=False).encode(); self.j.log('catalog.ready',count=len(self.games))
    def voice_brief(self, view):
        # Resolve only recognized references locally. Never forward arbitrary DOM text or request fields.
        def game(key):
            g=self.games.get(key) if isinstance(key,str) else None
            if not g: return None
            return dict(title=g['title'][:96],genre=(g.get('genre') or '')[:64],year=g.get('year'),
                        playMode=(g.get('playMode') or '')[:64],maxPlayers=g.get('maxPlayers'),ready=bool(g.get('playable')))
        v=view if isinstance(view,dict) else {}; s=self.state()
        panel=dict(highlight=game(v.get('selected') if 'selected' in v else s['selected']),
                   playing=bool(s['playing']),runningGame=game(s.get('game')),preview=game(v.get('preview')))
        if v.get('online') is False: panel.update(highlight=None,preview=None)
        if panel['highlight']:
            key=v.get('selected',s['selected']); notes=self.games[key].get('description','')
            if notes: panel['highlight']['catalogSynopsis']=' '.join(notes.split())[:360]
        if v.get('privateScope') is not True and v.get('online') is True:
            for k in ('count','position'):
                if type(v.get(k)) is int and 0<=v[k]<=len(self.games): panel[k]=v[k]
            nearby=v.get('nearby')
            if isinstance(nearby,list):
                panel['nearby']=[g['title'] for k in nearby[:4] if (g:=game(k))]
            if type(v.get('filtered')) is bool: panel['filtered']=v['filtered']
        if v.get('screen') in ('game','cabinet','panelKeys','end','collectionsDialog','library','options','alphabet','hostDesk','panelMenu','gameInfo'): panel['screen']=v['screen']
        if v.get('online') is False: panel['screen']='offline'
        if v.get('online') is True:
            if v.get('layout') in ('focus','tiles','wheel'): panel['layout']=v['layout']
            if v.get('attract') in ('off','browse','video'): panel['attract']=v['attract']
            if type(v.get('shelf')) is bool: panel['shelf']=v['shelf']
        if v.get('online') is True and v.get('media') in ('preview playing','preview pending','artwork','no confirmed media'): panel['media']=v['media']
        return dict(panel=panel,library=self.guide.brief)
    def state(self):
        with self.lock: return dict(self.cab.status(),selected=self.selected,character=self.character,marquee=self.marquee,revision=self.rev,session=self.j.session_id,gameTalk=getattr(getattr(self,'gameTalk',None),'seq',0))

class Handler(BaseHTTPRequestHandler):
    server_version='AfterHours/1'; sys_version=''; protocol_version='HTTP/1.0'
    def log_message(self,*args): pass
    @property
    def app(self): return self.server.app
    @property
    def pathonly(self): return unquote(urlsplit(self.path).path)
    def hostok(self): return self.headers.get('Host')==self.server.addr and self.headers.get('Origin') in (None,'http://'+self.server.addr)
    def records_post(self, op, b):
        a=self.app
        if op=='voice/records':
            cid=b.get('call_id'); action=b.get('op')
            if action=='append' and set(b)=={'op','call_id','events'}:
                return self.send(200,a.records.append(cid,b['events']))
            if action=='close' and not set(b)-{'op','call_id','incomplete'}:
                a.records.close_call(cid,incomplete=b.get('incomplete',False)); return self.send(200,{'ok':True})
            raise ValueError('Invalid transcript operation')
        if op=='voice/review':
            kind=b.get('op')
            if kind=='calls' and set(b)=={'op'}: return self.send(200,a.records.calls())
            if kind=='transcript' and not set(b)-{'op','call_id','after','limit'}:
                return self.send(200,a.records.transcript(b['call_id'],after=b.get('after',0),limit=b.get('limit',100)))
            if kind=='legacy-calls' and set(b)=={'op'}: return self.send(200,a.records.legacy_calls())
            if kind=='legacy-transcript' and not set(b)-{'op','call_id','after','limit'}:
                return self.send(200,a.records.legacy_transcript(b['call_id'],after=b.get('after',0),limit=b.get('limit',100)))
            if kind=='image' and set(b)=={'op','id'}:
                image=a.records.image(b['id'])
                if image is None: return self.send(404,{'error':'Attachment not found.'})
                self.headers_out(200,'image/png',len(image)); self.wfile.write(image); return
            raise ValueError('Invalid review operation')
        capture=b.pop('capture',False); run=b.pop('run',None); encoded=b.pop('png',None)
        image=None
        if capture or run is not None or encoded is not None:
            if b.get('op')!='attach' or type(capture) is not bool or (capture and encoded is not None):
                raise ValueError('Invalid attachment')
            if capture:
                if not isinstance(run,str) or not re.fullmatch('[a-f0-9]{32}',run): raise ValueError('Invalid game run')
                # Reject invalid/stale feedback references before asking the running game for a frame.
                if type(b.get('seq')) is not int or b['seq']<1 or not isinstance(b.get('call_id'),str):
                    raise ValueError('Invalid screenshot source')
                a.records.feedback({'op':'get','id':b.get('id')})
                source=a.records.transcript(b['call_id'],after=b['seq']-1,limit=1)
                if not source or source[0]['seq']!=b['seq'] or source[0]['role']!='user':
                    raise LookupError('Screenshot source caption not found')
                result=a.cab.game_assist('snapshot',None,player_requested=True,expected_run=run)
                image=result.get('png')
                if not result.get('ok') or not isinstance(image,bytes):
                    return self.send(409,{'error':'No screenshot captured from the current game.'})
            else:
                if run is not None or not isinstance(encoded,str): raise ValueError('Invalid attachment')
                try: image=base64.b64decode(encoded,validate=True)
                except binascii.Error as e: raise ValueError('Invalid PNG encoding') from e
        return self.send(200,a.records.feedback(b,screenshot=image))
    def headers_out(self,code,kind,size,extra=None):
        self.send_response(code); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(size)); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('Content-Security-Policy',"default-src 'self'; img-src 'self' data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers()
    def send(self,code,obj):
        raw=obj if isinstance(obj,bytes) else json.dumps(obj).encode(); self.headers_out(code,'application/json; charset=utf-8',len(raw)); self.wfile.write(raw)
    def volume(self, body=None):
        if body is not None and set(body) not in ({'percent'}, {'delta'}):
            raise ValueError('Invalid system volume operation')
        master=getattr(self.app.cab,'master_volume',None)
        try:
            if master is None: raise VolumeUnavailable()
            percent=(master.read() if body is None else master.set(body['percent'])
                     if 'percent' in body else master.adjust(body['delta']))
        except VolumeUnavailable:
            return self.send(503,{'error':'Windows master volume is unavailable.'})
        return self.send(200,{'ok':True,'percent':percent})
    def file(self,p):
        if not p or not Path(p).is_file(): return self.send(404,{'error':'not found'})
        p=Path(p); size=p.stat().st_size; lo=0; hi=size-1; extra={'Accept-Ranges':'bytes'}; code=200
        rng=self.headers.get('Range')
        if rng:
            m=re.fullmatch(r'bytes=(\d*)-(\d*)',rng)
            if not m or not any(m.groups()): return self.send(416,{'error':'invalid range'})
            a,b=m.groups(); lo=int(a) if a else max(0,size-int(b)); hi=min(size-1,int(b)) if a and b else size-1
            if lo>hi or lo>=size: return self.send(416,{'error':'unsatisfiable range'})
            code=206; extra['Content-Range']=f'bytes {lo}-{hi}/{size}'
        n=hi-lo+1; ct={'.js':'text/javascript','.mjs':'text/javascript','.css':'text/css','.svg':'image/svg+xml'}.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or 'application/octet-stream'; self.headers_out(code,ct,n,extra)
        if self.command=='HEAD': return
        with p.open('rb') as f:
            f.seek(lo)
            while n:
                chunk=f.read(min(131072,n));
                if not chunk: break
                self.wfile.write(chunk); n-=len(chunk)
    def do_HEAD(self): self.do_GET()
    def do_GET(self):
        try:
            if not self.hostok(): return self.send(403,{'error':'local host required'})
            path=self.pathonly
            if path=='/api/games': return self.send(200,self.app.catalog)
            if path=='/api/preferences': return self.send(200,self.app.preferences.load())
            if path=='/api/volume': return self.volume()
            if path=='/api/playlists': return self.send(200,self.app.playlists.load())
            if path=='/api/state': return self.send(200,self.app.state())
            if path=='/api/voice/status': return self.send(200,self.app.voice.status() if self.app.voice else {'available':False})
            if path.startswith('/media/'):
                parts=path.split('/')
                if len(parts)!=4 or parts[2] not in MEDIA_KINDS or parts[3] not in self.app.games: return self.send(404,{'error':'unknown media'})
                return self.file(self.app.cab.media(parts[3],parts[2]))
            dest=(WEB/(path.strip('/') or 'index.html')).resolve()
            if WEB not in dest.parents or dest.suffix.lower() not in {'.js','.mjs','.css','.html','.svg','.png','.webp','.woff2','.json'}: return self.send(404,{'error':'not found'})
            self.file(dest)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
        except Exception as e: self.failed(e)
    def failed(self,e):
        frame=traceback.extract_tb(e.__traceback__)[-1]
        self.app.j.log('server.error',error=type(e).__name__,source=Path(frame.filename).name,line=frame.lineno,method=frame.name)
        self.send(500,{'error':'Cabinet operation failed; see local session diagnostics.'})
    def do_POST(self):
        try: self.post()
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
        except (ValueError,KeyError,TypeError) as e: self.app.j.log('request.invalid',error=type(e).__name__); self.send(400,{'error':'Invalid request.'})
        except LookupError: self.send(404,{'error':'Local record or source caption not found.'})
        except Exception as e: self.failed(e)
    def post(self):
        if not self.hostok() or self.headers.get('X-Cabinet')!='1': return self.send(403,{'error':'local cabinet request required'})
        n=int(self.headers.get('Content-Length','0'))
        limit=65536 if self.pathonly in ('/api/realtime/connect','/api/playlists','/api/voice/trace') else 8192
        if self.pathonly=='/api/voice/records': limit=262144
        if self.pathonly=='/api/feedback': limit=12*1024*1024
        if not 0<=n<=limit: return self.send(413,{'error':'request too large'})
        b=json.loads(self.rfile.read(n) or b'{}')
        if not isinstance(b,dict): raise ValueError('Expected object')
        a=self.app; op=self.pathonly.removeprefix('/api/'); gid=b.get('id',a.selected)
        if self.pathonly=='/api/preferences': return self.send(200,a.preferences.update(b))
        if op=='volume': return self.volume(b)
        if op=='playlists': return self.send(200,a.playlists.update(b))
        if op in ('voice/records','voice/review','feedback'): return self.records_post(op,b)
        if op=='game/assist':
            action,run=b.get('action'),b.get('run')
            if set(b)-{'action','run','value'} or action not in ('pause','resume','exit','settings','coin','duck','snapshot') or not isinstance(run,str) or not re.fullmatch('[a-f0-9]{32}',run):
                return self.send(400,{'error':'Invalid game assistance request.'})
            result=a.cab.game_assist(action,b.get('value'),player_requested=True,expected_run=run)
            image=result.get('png')
            if action=='snapshot' and result.get('ok') and isinstance(image,bytes):
                self.headers_out(200,'image/png',len(image));self.wfile.write(image);return
            return self.send(200,{'ok':result['ok'],'status':result['status']})
        if op=='voice/trace':
            cid=b.get('call_id'); events=b.get('events'); now=time.monotonic()
            if not isinstance(cid,str) or not isinstance(events,list) or not 1<=len(events)<=128 or not all(isinstance(e,dict) for e in events): return self.send(400,{'error':'Invalid trace batch.'})
            with a.lock:
                if a.trace_calls.get(cid,0)<=now: return self.send(403,{'error':'Unknown diagnostic call.'})
                a.trace_calls[cid]=now+600
            keys={'seq','elapsed_ms','kind','lost_before','type','delegation_id','event_type','event_id','response_id','call_id','error_code','text','omitted_chars','reason','content','name','args','output','character','state','stage','code'}
            for ev in events:
                projected={k:v for k,v in ev.items() if k in keys and isinstance(v,(str,int,float,bool))}
                args=ev.get('args')
                if isinstance(args,dict): projected['args']={k:v for k,v in args.items() if k in ('query','playable_only') and isinstance(v,(str,bool))}
                if not a.j.capture('voice.client',projected,call_id=cid): return self.send(503,{'error':'Local diagnostic write failed.'})
            return self.send(200,{'accepted':len(events)})
        if op=='voice/search':
            q=b.get('query'); ready=b.get('playable_only',False); ids_only=b.get('ids_only',False)
            if not isinstance(q,str) or len(q)>180 or type(ready) is not bool or type(ids_only) is not bool: return self.send(400,{'error':'Invalid search.'})
            selected=b.get('selected',a.selected); exclude=b.get('exclude',[]); limit=b.get('limit',SEARCH_ID_PAGE_LIMIT if ids_only else 12)
            if not isinstance(selected,str) or not isinstance(exclude,list) or len(exclude)>96 or not all(isinstance(k,str) for k in exclude): raise ValueError('Invalid search options')
            page=a.guide.search_page(q,playable_only=ready,selected=selected,exclude=exclude,limit=limit,offset=b.get('offset',0),ids_only=ids_only)
            if not ids_only:
                page['suggestions']=a.guide.suggest(q,ready) if not (page['total'] or page['offset'] or exclude) else []
            return self.send(200,page)
        if op=='realtime/connect':
            from realtime_host import connect
            cid=b.pop('debug_call',None); record_cid=b.pop('record_call',None); start=time.monotonic()
            if record_cid is not None and (not isinstance(record_cid,str) or not re.fullmatch('[A-Za-z0-9_-]{8,64}',record_cid)):
                return self.send(400,{'error':'Invalid transcript call.'})
            if record_cid is not None and cid is not None and record_cid!=cid:
                return self.send(400,{'error':'Transcript and diagnostics must identify the same call.'})
            if cid is not None and (not isinstance(cid,str) or not re.fullmatch('[A-Za-z0-9_-]{8,64}',cid)): return self.send(400,{'error':'Invalid diagnostic call.'})
            cap=(lambda e,p:a.j.capture(e,p,call_id=cid)) if cid else None
            if cid:
                with a.lock:
                    a.trace_calls={k:v for k,v in a.trace_calls.items() if v>start}
                    if cid in a.trace_calls or len(a.trace_calls)>=128: return self.send(409,{'error':'Diagnostic call already registered or limit reached.'})
                    a.trace_calls[cid]=start+600
                cap('voice.open',{'character':b.get('character','bit')})
            options={}
            if cap: options['capture']=cap
            if record_cid is not None: options['recorded']=True
            result=connect(b,a.voice_brief(b.get('view')),**options)
            # Never log SDP, authorization headers, or arbitrary provider error text.
            msg=result.get('error',''); categories={'not configured':'missing_key','audio offer':'offer_invalid','credential':'authentication','usage limit':'quota','access is unavailable':'access','already starting':'busy','answer':'invalid_answer','connection unavailable':'network'}
            reason=next((v for k,v in categories.items() if k in msg),'signaling') if msg else 'ok'
            route={} if msg else dict(character=b.get('character','bit'),backend=os.environ.get('ARCADE_REALTIME_MODEL') or 'gpt-live-1')
            if cap: cap('voice.signaling.result',{'reason':reason,'duration_ms':round((time.monotonic()-start)*1000)})
            if not msg and record_cid is not None:
                a.records.open_call(record_cid, b.get('character','bit'))
                result={**result,'record_call':record_cid}
            a.j.log('voice.connect.error' if msg else 'voice.connect.ok',reason=reason,duration_ms=round((time.monotonic()-start)*1000),credential_present=bool(os.environ.get('OPENAI_API_KEY','').strip()),**route); return self.send(400 if msg else 200,result)
        if op in ('voice/start','voice/stop'):
            if not a.voice or a.cab.status().get('playing'): return self.send(409,{'error':'Voice unavailable during gameplay.'})
            if op=='voice/start': a.voice.start()
            else: a.voice.stop()
            a.j.log(op.replace('/','.')); return self.send(200,a.voice.status())
        with a.lock:
            if op in ('select','launch'):
                if gid not in a.games: return self.send(404,{'error':'Unknown game.'})
                if a.cab.status().get('playing'): return self.send(409,{'error':'Game already running.'})
                if op=='launch' and 'expected_selected' in b and (b['expected_selected']!=gid or gid!=a.selected):
                    return self.send(409,{'error':'The cabinet selection changed before launch.'})
                if op=='launch' and not a.games[gid].get('playable'): return self.send(409,{'error':'Game file not available for launch.'})
                if op=='select' or gid!=a.selected: a.cab.select(gid); a.selected=gid; a.marquee=''; a.rev+=1
                if op=='launch':
                    try: a.cab.launch(gid)
                    except (RuntimeError,OSError,ValueError) as e: a.j.log('launch.denied',error=type(e).__name__,id=gid); return self.send(409,{'error':str(e)[:300]})
                a.j.log(op,id=gid)
            elif op=='character':
                char=b.get('character','');
                if not re.fullmatch(r'[\w -]{1,40}',char): return self.send(400,{'error':'Unknown character.'})
                a.character=char; a.rev+=1; a.j.log('character.change',character=char)
            elif op=='event':
                name=b.get('event','');
                if isinstance(name,str) and re.fullmatch(r'[a-zA-Z0-9_.-]{1,48}',name): a.j.log('ui.'+name)
                if name=='marquee' and isinstance(b.get('text'),str): a.marquee=b['text'][:140]; a.rev+=1
            elif op=='quit':
                if a.cab.status().get('playing'): return self.send(409,{'error':'Exit the game before closing the cabinet.'})
                a.j.log('quit.requested'); threading.Thread(target=self.server.shutdown,daemon=True).start()
            else: return self.send(404,{'error':'Unknown action.'})
            self.send(200,dict(ok=True,**a.state()))

class Server(ThreadingHTTPServer):
    daemon_threads=True
    def handle_error(self,request,client_address): self.app.j.log('connection.error')

def make_server(app,port=0):
    s=Server(('127.0.0.1',port),Handler); s.app=app; s.addr='127.0.0.1:'+str(s.server_port); return s

def main():
    from arcade_credential import load
    load()
    from cabinet import Cabinet
    ap=argparse.ArgumentParser(); ap.add_argument('--port',type=int,default=0); ap.add_argument('--ready-file',type=Path); ap.add_argument('--data-dir',type=Path,default=data_root()); args=ap.parse_args(); args.data_dir.mkdir(parents=True,exist_ok=True)
    j=Journal(args.data_dir); cab=None; s=None
    try:
        from playlist_store import PlaylistStore
        cab=Cabinet(args.data_dir,j.log); app=App(cab,j); app.playlists=PlaylistStore(args.data_dir)
        from game_talk import GameTalk
        app.gameTalk=GameTalk(cab,j)
        try:
            from voice_local import VoiceLocal
            app.voice=VoiceLocal()
        except ImportError: pass
        s=make_server(app,args.port); origin='http://'+s.addr
        if args.ready_file:
            tmp=args.ready_file.with_suffix('.tmp'); tmp.write_text(origin,encoding='utf8'); os.replace(tmp,args.ready_file)
        j.log('server.ready'); print(origin,flush=True); s.serve_forever(.2)
    except KeyboardInterrupt: pass
    except Exception as e: j.log('server.error',error=type(e).__name__); raise
    finally:
        if s:
            s.server_close()
            s.app.gameTalk.close()
            if s.app.voice: s.app.voice.close()
        if cab: cab.close()
        j.close()
if __name__=='__main__': main()
