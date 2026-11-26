"""Read-only cabinet integration exercise. Starts no games, lights, browser or microphone."""
import argparse, json, os, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from diagnostics import rows


def main():
    with tempfile.TemporaryDirectory(prefix='after-hours-smoke-') as d:
        root=Path(d); ready=root/'ready'; proc=subprocess.Popen([sys.executable,str(Path(__file__).with_name('server.py')),'--ready-file',str(ready),'--data-dir',str(root)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        try:
            for _ in range(600):
                if ready.exists() or proc.poll() is not None: break
                time.sleep(.2)
            if not ready.exists(): raise RuntimeError('not ready: '+str(proc.poll()))
            origin=ready.read_text().strip()
            def get(path):
                with urlopen(origin+path,timeout=30) as r: return r.read()
            def post(path,b):
                req=Request(origin+path,json.dumps(b).encode(),headers={'X-Cabinet':'1','Content-Type':'application/json'})
                with urlopen(req,timeout=90) as r: return json.load(r)
            games=json.loads(get('/api/games')); assert len(games)>0
            assert b'<html' in get('/').lower() and b'<html' in get('/marquee.html').lower()
            candidates=[g for g in games if g['playable']]; assert candidates
            selected=next((g for g in candidates if g['title'].lower()=='asteroids'),candidates[0]); ident=selected['id']
            state=post('/api/select',{'id':ident}); assert state['selected']==ident and not state['playing']
            post('/api/character',{'character':'bit'}); a=post('/api/voice/search',{'query':selected['title'],'playable_only':True}); assert any(g['id']==ident for g in a['matches'])
            post('/api/preferences',{'layout':'wheel','volume':60}); assert json.loads(get('/api/preferences'))['layout']=='wheel'
            try: post('/api/ask',{'text':'retired route'}); raise AssertionError('typed route still enabled')
            except HTTPError as e: assert e.code in (404,410)
            media={}
            for kind in ('art','video'):
                for game in [selected]+candidates[:30]:
                    try:
                        with urlopen(Request(origin+f'/media/{kind}/'+game['id'],headers={'Range':'bytes=0-31'}),timeout=10) as r:
                            assert r.status==206 and len(r.read())==32; media[kind]=game['title']; break
                    except HTTPError as e:
                        if e.code!=404: raise
                assert kind in media,kind
            post('/api/quit',{}); assert proc.wait(timeout=15)==0
            log=list(rows(next((root/'sessions').glob('*.jsonl')))); assert log[-1]['event']=='session.end'
            print(json.dumps(dict(catalog=len(games),available=len(candidates),game=selected['title'],search_results=len(a['matches']),preferences=True,media=media,ended=True),indent=2))
        finally:
            if proc.poll() is None: proc.terminate(); proc.wait(timeout=10)
            out,err=proc.communicate();
            if proc.returncode: print(err.decode(errors='replace'),file=sys.stderr)
if __name__=='__main__': main()
