import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import agent_host as a

GAMES=[{'id':'a','title':'Alpha','genre':'Shooter','playable':True,'secret':'never disclose'}, {'id':'b','title':'Beta','genre':'Puzzle','playable':True}]

class DirectorTests(unittest.TestCase):
    def test_all_cues(self):
        cues=[dict(op='select',id='a'),dict(op='preview',id='b'),dict(op='compare',ids=['a','b']),dict(op='speak',text='Yes'),dict(op='marquee',text='READY'),dict(op='effect',name='scan')]
        self.assertEqual(cues,a.validate_steps(cues,{'a','b'}))

    def test_fail_closed(self):
        for bad in [None,{'op':'launch','id':'a'},{'op':'select','id':'missing'},{'op':'select','id':'a','shell':'bad'}, {'op':'effect','name':'hardware'}, {'op':'compare','ids':['a','a']},{'op':'speak','text':'x'*361},{'op':'marquee','text':'\x00'},{'op':'compare','ids':[{},'b']}]:
            with self.subTest(bad=bad),self.assertRaises(ValueError): a.validate_steps([{'op':'select','id':'b'},bad],{'a','b'})
        with self.assertRaises(ValueError): a.validate_steps([{'op':'select','id':'a'}]*9,{'a'})
        for raw in ['[]','not a plan','{"reply":"A","reply":"B","steps":[]}','{"reply":"yes","steps":[],"cmd":"x"}']:
            with self.assertRaises(ValueError): a.decode_plan(raw,set())

    def test_offline_selection(self):
        with patch.dict(os.environ,{'RELAY_AGENT_RUNTIME':''}):
            r=a.ask('preview Beta','bit','a',GAMES);self.assertEqual('offline',r['backend']); self.assertIn({'op':'preview','id':'b'},r['steps']); self.assertTrue(r['reply'].startswith('YES.'))
            r=a.ask('compare','party','a',GAMES); self.assertIn({'op':'compare','ids':['a','b']},r['steps']);self.assertTrue(r['reply'].startswith('Mage:'))
            r=a.ask('Find a quest for two','party','a',[GAMES[0],dict(GAMES[1],players='Cooperative')]);self.assertEqual(r['steps'][0],{'op':'select','id':'b'})
            r=a.ask('launch Alpha','raster','b',GAMES); self.assertNotIn('launch',[s['op'] for s in r['steps']]);self.assertIn('Press Start',r['reply'])
            self.assertIn('No games',a.ask('recommend','bit',None,[])['reply'])

    def test_prompt_privacy_and_invalid_plan(self):
        with patch.dict(os.environ,{'RELAY_AGENT_RUNTIME':'test'}),patch.object(a,'_connection',return_value=([],None,'mock')),patch.object(a,'_acp',return_value='{"reply":"Ready","steps":[]}') as rpc:
            self.assertEqual('constellation-mock',a.ask('hello','party','a',GAMES)['backend']); prompt=rpc.call_args.args[2]; self.assertNotIn('never disclose',prompt);self.assertIn('Warden',prompt)
            rpc.return_value='{"reply":"Launched!","steps":[{"op":"launch","id":"a"}]}'; r=a.ask('hello','raster','a',GAMES);self.assertEqual('offline',r['backend']);self.assertNotIn('Launched!',r['reply'])

    def test_acp_refuses_client_requests(self):
        peer='''import json,sys
read=lambda:json.loads(sys.stdin.readline())
def write(**kw): print(json.dumps(dict(jsonrpc='2.0',**kw)),flush=True)
assert read()['method']=='initialize';write(id=1,result={'protocolVersion':1})
assert read()['params']['mcpServers']==[];write(id=2,result={'sessionId':'s'})
assert read()['method']=='session/prompt';write(id=72,method='session/request_permission',params={});assert read()['result']['outcome']['outcome']=='cancelled'
write(id=73,method='terminal/create',params={});assert read()['error']['code']==-32601
for sid,t in [('other','ignore'),('s','hello')]:write(method='session/update',params={'sessionId':sid,'update':{'sessionUpdate':'agent_message_chunk','content':{'type':'text','text':t}}})
write(id=3,result={'stopReason':'end_turn'})'''
        events=[]
        self.assertEqual('hello',a._acp([sys.executable,'-Bc',peer],Path.cwd(),'hi',4,lambda event,**p: events.append((event,p))))
        self.assertEqual([p['outcome'] for e,p in events if e=='acp.client_request'], ['cancelled','unavailable'])
        self.assertEqual([p['text'] for e,p in events if e=='acp.message_chunk'], ['hello'])
        self.assertEqual([p['rpc_id'] for e,p in events if e=='acp.response'], [1,2,3])

    def test_capture_invalid_model_reply_and_fallback(self):
        events=[]
        with patch.dict(os.environ,{'RELAY_AGENT_RUNTIME':'test'}),patch.object(a,'_connection',return_value=([],None,'mock')),patch.object(a,'_acp',return_value='invalid plan') as rpc:
            r=a.ask('hello','party','a',GAMES,capture=lambda e,p: events.append((e,p)))
        self.assertEqual([e for e,p in events],['agent.input','agent.prompt','agent.raw_response','agent.error','agent.fallback','agent.result'])
        self.assertEqual(events[1][1]['text'],rpc.call_args.args[2])
        self.assertEqual(events[2][1]['text'],'invalid plan')
        self.assertEqual(events[3][1]['phase'],'plan_validation')
        self.assertEqual(events[-1][1]['reply'],r['reply'])
        self.assertNotIn('never disclose',str(events))
        self.assertTrue(all(p['elapsed_ms']>=0 for e,p in events))

    def test_sink_failure_does_not_interrupt_fallback(self):
        def broken(event,payload): raise OSError('diagnostics unavailable')
        with patch.dict(os.environ,{'RELAY_AGENT_RUNTIME':''}):
            self.assertEqual(a.ask('hello','bit','a',GAMES,capture=broken),a.ask('hello','bit','a',GAMES))

    def test_timeout(self):
        with self.assertRaises((OSError,ValueError)): a._acp([sys.executable,'-Bc','import time;time.sleep(15)'],Path.cwd(),'hi',0.5)

    def test_default_runtime_configuration_refused(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as td:
            h=Path(td).resolve(); cwd=h/'workspace';cwd.mkdir();cfg={'workspace':str(cwd),'provider':{'kind':'mock'},'mode':'ask'}
            (h/'runtime.json').write_text(json.dumps(cfg))
            with patch.dict(os.environ,{'RELAY_AGENT_RUNTIME':str(h/'agent-runtime.exe'),'RELAY_AGENT_HOME':str(h)}),self.assertRaises(ValueError): a._connection()

    @unittest.skipUnless(os.name=='nt' and os.environ.get('RELAY_TEST_OBSERVATORY_ZIP'),'Optional Windows offline integration: set RELAY_TEST_OBSERVATORY_ZIP')
    def test_actual_windows_runtime(self):
        # Binary hash from Microsoft's v0.15.12 release metadata; never executes an unverified file.
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as td:
            base=Path(td).resolve();exe=base/'agent-runtime.exe';cwd=base/'workspace';cwd.mkdir();home=base/'home'
            with ZipFile(os.environ['RELAY_TEST_OBSERVATORY_ZIP']) as bundle: data=bundle.read('support/instance/engine/native/agent-runtime.exe')
            self.assertEqual(hashlib.sha256(data).hexdigest(),'4ffae29168a779fe0f0aa03516c67fa4266cdf37c67895d548371aa0a269fe2d');exe.write_bytes(data)
            def cli(*args): return subprocess.check_output([exe,'--home',home,*args],timeout=12,creationflags=subprocess.CREATE_NO_WINDOW)
            cli('init','--provider','mock','--workspace',cwd); inspected=json.loads(cli('config-inspect')); cfg=inspected['config']; cfg['mode']='read_only';cfg['limits']['max_model_calls']=1;cfg['provider']['native']={'disable_function_tools':True};cfg['provider']['mock_response']=json.dumps({'reply':'Session verified','steps':[{'op':'marquee','text':'READY'}]}); f=base/'candidate.json'; f.write_text(json.dumps(cfg));cli('configure',f,'--expected-revision',inspected['revision'])
            with patch.dict(os.environ,{'RELAY_AGENT_RUNTIME':str(exe),'RELAY_AGENT_HOME':str(home)}): r=a.ask('Check','bit','a',GAMES)
            self.assertEqual(r,{'reply':'Session verified','steps':[{'op':'marquee','text':'READY'}],'backend':'constellation-mock'})

if __name__=='__main__': unittest.main()
