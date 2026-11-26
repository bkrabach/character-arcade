import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from diagnostics import Journal, rows
from server import App, make_server

class Dummy:
    games=[dict(id='A',title='Asteroids',playable=True),dict(id='B',title='Missing',playable=False)]
    def __init__(self,p): self.p=p; self.playing=False; self.events=[]
    def status(self): return {'playing':self.playing}
    def media(self,id,kind): return self.p
    def select(self,id): self.events.append(id)
    def launch(self,id): self.playing=True

class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(); p=Path(self.tmp.name); self.j=Journal(p); v=p/'test.mp4'; v.write_bytes(b'0123456789'); self.c=Dummy(v)
        self.server=make_server(App(self.c,self.j)); threading.Thread(target=self.server.serve_forever,args=(.02,),daemon=True).start()
    def tearDown(self): self.server.shutdown(); self.server.server_close(); self.j.close(); self.tmp.cleanup()
    def req(self,method,path,b=None,h=None):
        c=http.client.HTTPConnection(self.server.addr,timeout=3); c.request(method,path,json.dumps(b) if b is not None else None,h or {}); r=c.getresponse(); result=(r.status,r.read()); c.close(); return result
    def test_lifecycle(self):
        h={'X-Cabinet':'1'}; self.assertEqual(self.req('POST','/api/select',{'id':'A'},h)[0],200); self.assertEqual(self.c.events,['A']); self.assertEqual(self.req('POST','/api/launch',{'id':'B'},h)[0],409); self.assertEqual(self.req('POST','/api/launch',{'id':'A'},h)[0],200); self.assertEqual(self.req('POST','/api/select',{'id':'A'},h)[0],409)
    def test_requests(self):
        self.assertEqual(self.req('POST','/api/launch',{'id':'A'})[0],403); self.assertEqual(self.req('GET','/api/state',h={'Host':'remote.invalid'})[0],403); self.assertEqual(self.req('POST','/api/quit',{}, {'X-Cabinet':'1','Origin':'http://other.invalid'})[0],403); self.assertEqual(self.req('GET','/media/video/A',h={'Range':'bytes=2-5'}),(206,b'2345')); self.assertEqual(self.req('GET','/media/video/A',h={'Range':'bytes=100-'})[0],416)
    def test_ask_privacy(self):
        self.assertEqual(self.req('POST','/api/ask',{'text':'secret sample text'}, {'X-Cabinet':'1'})[0],404); self.assertNotIn('secret sample text', self.j.path.read_text()); self.assertNotIn('agent.response',[r['event'] for r in rows(self.j.path)])

    def test_launch_rejects_changed_selection_without_effect(self):
        h={'X-Cabinet':'1'}
        self.req('POST','/api/select',{'id':'B'},h)
        self.assertEqual(self.req('POST','/api/launch',{'id':'A','expected_selected':'A'},h)[0],409)
        self.assertFalse(self.c.playing)
        self.assertEqual(self.c.events,['B'])
        self.req('POST','/api/select',{'id':'A'},h)
        self.assertEqual(self.req('POST','/api/launch',{'id':'A','expected_selected':'A'},h)[0],200)

    def test_master_volume_uses_same_endpoint_during_play(self):
        from unittest.mock import Mock
        from cabinet_audio import VolumeUnavailable
        h={'X-Cabinet':'1'}; path='/api/volume'
        self.c.master_volume=master=Mock(**{'read.return_value':32,'set.return_value':64,'adjust.return_value':59})
        self.c.playing=True
        for method,body,expected in [('GET',None,32),('POST',{'percent':64},64),('POST',{'delta':-5},59)]:
            code,raw=self.req(method,path,body,h)
            self.assertEqual((code,json.loads(raw)),(200,{'ok':True,'percent':expected}))
        master.set.assert_called_once_with(64)
        master.adjust.assert_called_once_with(-5)
        self.assertEqual(self.req('POST',path,{'delta':5})[0],403)
        self.assertEqual(self.req('POST',path,{'percent':64,'delta':5},h)[0],400)
        self.assertEqual(self.req('POST','/api/game/assist',{'action':'volume','run':'a'*32,'value':64},h)[0],400)
        master.read.side_effect=VolumeUnavailable()
        self.assertEqual(self.req('GET',path)[0],503)

    def test_logo_routing_is_separate_from_preview_and_marquee(self):
        from unittest.mock import patch
        with patch.object(self.c, 'media', return_value=None) as lookup:
            for kind in ('logo', 'art', 'marquee', 'video'):
                self.assertEqual(self.req('GET',f'/media/{kind}/A')[0],404)
                lookup.assert_called_with('A',kind)
            self.assertEqual(self.req('GET','/media/logo/unknown')[0],404)
            self.assertEqual(lookup.call_count,4)

    def test_preferences_survive_new_port_without_mic_or_cloud(self):
        h={'X-Cabinet':'1'}; path='/api/preferences'; patch=dict(voiceMode='diagnostic',keepInGame=True,shareHandoff=True,shareContinuity=True,startup='last',scope='last',attract='video',layout='wheel',lastGame='A',lastPlaylist='lb-local',volume=42)
        self.assertEqual(self.req('POST',path,patch)[0],403)
        self.assertEqual(self.req('POST',path,patch,h),(200,json.dumps(patch).encode()))
        for bad in ({'micPermission':True},{'volume':True},{'volume':101},{'lastGame':'a/b'},{'keepInGame':1},{'startup':'restore','volume':0}):
            self.assertEqual(self.req('POST',path,bad,h)[0],400)
        old=self.server; self.server=make_server(App(self.c,self.j)); threading.Thread(target=self.server.serve_forever,args=(.02,),daemon=True).start(); old.shutdown();old.server_close()
        status,raw=self.req('GET',path); self.assertEqual((status,json.loads(raw)),(200,patch)); self.assertNotIn('lb-local',str(self.server.app.voice_brief({})))
        self.assertNotIn('lb-local',self.j.path.read_text())
    def test_voice_opening_and_search(self):
        from unittest.mock import patch
        from realtime_host import _session
        headers={'X-Cabinet':'1'}
        with patch('realtime_host.connect', return_value={'sdp':'answer'}) as connect:
            view={'selected':'B','preview':'A','nearby':['A','private text'],'online':True,'private':'private text'}
            self.assertEqual(self.req('POST','/api/realtime/connect',{'view':view},headers)[0],200)
            brief=connect.call_args.args[1]; self.assertEqual(brief['library']['playable'],1)
            self.assertFalse(brief['panel']['highlight']['ready']); self.assertEqual(brief['panel']['preview']['title'],'Asteroids')
            opening=_session('bit',brief)['input']; self.assertEqual([m['role'] for m in opening],['user','developer'])
            self.assertNotIn('private text',str(opening)); self.assertIn('Missing',str(opening))
        for q,ready,n in [('Missing',False,1),('Missing',True,0),('Asteroids',True,1)]:
            code,data=self.req('POST','/api/voice/search',{'query':q,'playable_only':ready},headers)
            self.assertEqual((code,len(json.loads(data)['matches'])),(200,n))
        self.assertFalse(self.c.events); self.assertNotIn('private text',self.j.path.read_text())

    def test_voice_search_page_contract(self):
        from cabinet import CatalogGuide
        self.server.app.guide=CatalogGuide([
            dict(id=str(i), title=f'Run Game {i:02}', rom=f'run{i}', genre='Platform / Run, Jump & Scrolling',
                 playable=i<12, playMode='2-Player Simultaneous') for i in range(17)
        ] + [dict(id='A', title='Asteroids', rom='asteroid', genre='Shooter', playable=True)])
        def post(query='two-player simultaneous side-scrolling platformers', **options):
            code, raw=self.req('POST','/api/voice/search',dict(query=query, **options),{'X-Cabinet':'1'})
            return code, json.loads(raw)

        status, first=post()
        self.assertEqual(status,200)
        self.assertEqual((first['total'],first['playable_total'],first['catalog_only_total']), (17,12,5))
        self.assertEqual((first['offset'],first['next_offset']), (0,12))
        self.assertEqual([g['id'] for g in first['matches']], [str(i) for i in range(12)])
        status, second=post(offset=first['next_offset'])
        self.assertEqual(status,200)
        self.assertEqual((second['total'],second['next_offset'],second['suggestions']), (17,None,[]))
        self.assertEqual([(g['id'],g['playable']) for g in second['matches']], [(str(i),False) for i in range(12,17)])
        self.assertEqual(post(offset=17)[1]['matches'], [])
        self.assertEqual(post(playable_only=True)[1]['total'],12)
        self.assertEqual(post(limit=1,exclude=['0'])[1]['matches'][0]['id'],'1')

        for bad in (True, -1, '12', 0.5, None):
            self.assertEqual(post(offset=bad)[0],400)
        typo='Asteriods'
        absent=post(typo)[1]
        self.assertEqual((absent['matches'],absent['total'],absent['next_offset']), ([],0,None))
        self.assertIn('A',[g['id'] for g in absent['suggestions']])
        self.assertEqual(post(typo,offset=1)[1]['suggestions'],[])

    def test_voice_search_id_pages_cover_full_stable_result(self):
        from cabinet import CatalogGuide, SEARCH_ID_PAGE_LIMIT
        self.server.app.guide=CatalogGuide([
            dict(id=str(i), title=f'Platform Game {i:03}', rom=f'run{i}', genre='Platform',
                 playable=i<20, playMode='2-Player Simultaneous') for i in range(620)
        ] + [dict(id='turns', title='Taking Turns', rom='turns', genre='Platform',
                  playable=True, playMode='2-Player Alternating')])
        headers={'X-Cabinet':'1'}
        def post(**options):
            body=dict(query='show all two person simultaneous platformer games', selected='', **options)
            status, raw=self.req('POST','/api/voice/search',body,headers)
            return status, json.loads(raw)

        status, first=post(ids_only=True)
        self.assertEqual(status,200)
        self.assertEqual(set(first),{'ids','total','playable_total','catalog_only_total','offset','next_offset'})
        self.assertEqual((first['total'],first['playable_total'],first['catalog_only_total']), (620,20,600))
        self.assertEqual((first['offset'],first['next_offset']), (0,SEARCH_ID_PAGE_LIMIT))
        status, last=post(ids_only=True,offset=first['next_offset'])
        self.assertEqual(status,200)
        self.assertIsNone(last['next_offset'])
        self.assertEqual(first['ids']+last['ids'],[str(i) for i in range(620)])
        self.assertEqual(first['ids'][:12],[g['id'] for g in post()[1]['matches']])
        self.assertEqual(post(ids_only=True,playable_only=True)[1]['ids'],[str(i) for i in range(20)])
        self.assertEqual(post(ids_only=True,exclude=['0'],limit=1)[1]['ids'],['1'])
        for options in ({'ids_only':1},{'ids_only':True,'limit':SEARCH_ID_PAGE_LIMIT+1},
                        {'ids_only':True,'limit':None},{'limit':13}):
            self.assertEqual(post(**options)[0],400)

    def test_local_debug_transport(self):
        from unittest.mock import patch
        h={'X-Cabinet':'1'}; event={'call_id':'test-call-1','events':[{'seq':1,'text':'synthetic caption'}]}
        def signal(body,brief,capture):
            self.assertNotIn('debug_call',body); capture('model.request',{'prompt':'demo'}); return {'sdp':'never-persist-the-wire-answer'}
        with patch('realtime_host.connect',side_effect=signal):
            self.assertEqual(self.req('POST','/api/voice/trace',event,h)[0],403)
            self.assertEqual(self.req('POST','/api/realtime/connect',{'debug_call':'test-call-1','sdp':'never-persist-the-wire-offer'},h)[0],200)
            self.assertEqual(self.req('POST','/api/voice/trace',event,dict(h,Origin='https://other.invalid'))[0],403)
            self.assertEqual(self.req('POST','/api/voice/trace',event,h)[0],200)
        logs=''.join(p.read_text('utf8') for directory in (self.j.directory,self.j.detail_directory) for p in directory.glob('*.jsonl')); self.assertNotIn('never-persist-the-wire',logs)
        for text in ('synthetic caption','test-call-1'): self.assertIn(text,logs)

    def test_recorded_gpt_live_call_and_local_review(self):
        from unittest.mock import patch
        h={'X-Cabinet':'1'}; cid='recorded-call-001'
        def post(path,body,headers=h): return self.req('POST','/api/'+path,body,headers)
        with patch('realtime_host.connect',return_value={'sdp':'sensitive wire value'}) as connect:
            self.assertEqual(post('realtime/connect',{'character':'raster'})[0],200)
            status,raw=post('realtime/connect',{'character':'bit','record_call':cid})
            self.assertEqual((status,json.loads(raw)['record_call']),(200,cid))
            self.assertNotIn('record_call',connect.call_args.args[0])
        events=[dict(seq=1,role='user',at_ms=16,text=' File feedback, please! '),dict(seq=2,role='assistant',at_ms=110,text='Okay — which screen?')]
        body=dict(op='append',call_id=cid,events=events)
        self.assertEqual(post('voice/records',body)[0],200)
        self.assertEqual(post('voice/records',body)[0],200)
        self.assertNotEqual(post('voice/records',dict(body,call_id='private-call-001'))[0],200)
        review=dict(op='transcript',call_id=cid)
        self.assertEqual(post('voice/review',review,{})[0],403)
        self.assertEqual(post('voice/review',review,dict(h,Origin='https://other.invalid'))[0],403)
        result=post('voice/review',review)
        self.assertEqual(result[0],200)
        payload=json.loads(result[1]); rows=payload['events'] if isinstance(payload,dict) else payload
        self.assertEqual([(r['role'],r['text']) for r in rows],[(e['role'],e['text']) for e in events])
        from base64 import b64encode
        from test_voice_records import png
        feedback=dict(op='create',call_id=cid,seq=1,title='Synthetic issue',request_id='create-fixture-01')
        self.assertEqual(post('feedback',dict(feedback,seq=99))[0],404)
        code,raw=post('feedback',feedback); self.assertEqual(code,200)
        item=json.loads(raw); self.assertEqual(item['source']['call_id'],cid)
        code,raw=post('feedback',dict(op='attach',call_id=cid,id=item['id'],seq=1,
                                      png=b64encode(png()).decode(),request_id='attach-fixture-01'))
        self.assertEqual(code,200); self.assertEqual(json.loads(raw)['source']['seq'],1)
        image_id=json.loads(raw)['image_id']
        self.assertEqual(post('voice/review',dict(op='image',id=image_id)),(200,png()))
        code,raw=post('feedback',dict(op='update',call_id=cid,id=item['id'],seq=1,status='resolved'))
        self.assertEqual(code,200); self.assertEqual(json.loads(raw)['status'],'resolved')
        self.assertEqual(post('voice/records',dict(op='close',call_id=cid))[0],200)
        self.assertEqual(self.c.events,[])

    def test_private_scope_and_game_context_use_distinct_sources(self):
        self.c.status=lambda: dict(playing=True,game='A')
        view=dict(online=True,selected='B',nearby=['A'],count=2,position=1,filtered=True,privateScope=True,screen='game',layout='wheel',attract='off')
        panel=self.server.app.voice_brief(view)['panel']
        self.assertEqual(panel['highlight']['title'],'Missing')
        self.assertEqual(panel['runningGame']['title'],'Asteroids')
        self.assertEqual(panel['layout'],'wheel')
        self.assertFalse(set(panel)&{'nearby','count','position','filtered','privateScope'})

    def test_assistance_requires_local_origin_and_bound_game_run(self):
        from unittest.mock import Mock
        self.c.game_assist=Mock(return_value=dict(ok=False,status='stale_game'))
        path='/api/game/assist'; body=dict(action='pause',run='a'*32); h={'X-Cabinet':'1'}
        self.assertEqual(self.req('POST',path,body)[0],403)
        self.assertEqual(self.req('POST',path,body,dict(h,Origin='https://other.invalid'))[0],403)
        self.assertEqual(self.req('POST',path,dict(body,run='invalid'),h)[0],400)
        self.c.game_assist.assert_not_called()
        status,raw=self.req('POST',path,body,h)
        self.assertEqual((status,json.loads(raw)),(200,{'ok':False,'status':'stale_game'}))
        self.c.game_assist.assert_called_once_with('pause',None,player_requested=True,expected_run='a'*32)

if __name__=='__main__': unittest.main()
