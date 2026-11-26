import json
import unittest
from unittest.mock import patch
import realtime_host as host

SDP = 'v=0\r\nm=audio 9 proto\r\nm=application 9 proto\r\n'


class ActorCompositionTests(unittest.TestCase):
    @staticmethod
    def tools(session):
        return {tool['name']: tool for tool in session['delegation']['responses']['tools']}

    def test_second_actor_reuses_approved_catalog_capability(self):
        # Test-only authored actor; never inserted in the shipping host roster.
        docent = host._ActorProfile('You are Pixel, a calm museum docent. Explain one historical detail.',
                                   'cinder', frozenset({'catalog'}))
        pixel = host._compose_session(docent, recorded=True, vision_enabled=True)
        scout = host._session('party')
        self.assertEqual(set(self.tools(pixel)), {'cabinet_context', 'search_games'})
        for key, schema in self.tools(pixel).items():
            self.assertEqual(schema, self.tools(scout)[key])
        self.assertIn('museum docent', pixel['instructions'])
        self.assertEqual(pixel['audio']['output']['voice'], 'cinder')
        self.assertFalse(pixel['store'])
        self.assertFalse(pixel['delegation']['responses']['parallel_tool_calls'])
        for text in ('launch_game', 'look_at_game', 'saved_collection', 'switch_host'):
            self.assertNotIn(text, pixel['instructions'])
            self.assertNotIn(text, pixel['delegation']['responses']['instructions'])
        self.tools(pixel)['search_games']['parameters']['required'].clear()
        self.assertTrue(self.tools(host._compose_session(docent))['search_games']['parameters']['required'])

    def test_actor_preferences_only_narrow_call_authority(self):
        actor = host._ActorProfile('Speak calmly.', 'willow', frozenset({'catalog', 'vision', 'feedback'}))
        self.assertEqual(set(self.tools(host._compose_session(actor))), {'cabinet_context', 'search_games'})
        self.assertEqual(set(self.tools(host._compose_session(actor, vision_enabled=True))),
                         {'cabinet_context', 'search_games', 'look_at_game'})
        self.assertEqual(set(self.tools(host._compose_session(actor, recorded=True))),
                         {'cabinet_context', 'search_games', 'feedback'})
        self.assertNotIn('delegation', host._compose_session(actor, recorded=True, vision_enabled=True, tools_enabled=False))
        no_tools = host._ActorProfile('Only converse.', 'quartz', frozenset())
        self.assertNotIn('delegation', host._compose_session(no_tools))

    def test_rejects_unknown_capabilities_and_request_provided_profiles(self):
        for unknown in (frozenset({'run_code'}), frozenset({'read_private_data'}), ['catalog']):
            with self.subTest(unknown=unknown), self.assertRaises(ValueError):
                host._ActorProfile('Speak calmly.', 'willow', unknown)
        with self.assertRaises(ValueError):
            host._ActorProfile('Speak calmly.', 'external-voice', frozenset())
        with patch('http.client.HTTPSConnection') as https:
            for fields in ({'character':'pixel'}, {'profile':{'capabilities':['catalog']}}, {'capabilities':['catalog']}):
                self.assertIn('Invalid', host.connect({'sdp':SDP, **fields})['error'])
            https.assert_not_called()

    def test_restricted_call_profile_does_not_promise_unavailable_feedback(self):
        actor = host._ActorProfile('Speak calmly.', 'quartz', frozenset({'call'}))
        config = host._compose_session(actor, recorded=True, handoff='Synthetic prior topic')
        backend = config['delegation']['responses']
        for instructions in (config['instructions'], backend['instructions']):
            self.assertIn('cannot retrieve or inspect prior calls', instructions)
            self.assertIn('Only switch hosts or disconnect at explicit player request', instructions)
            self.assertIn('Feedback submission is unavailable', instructions)
        self.assertNotIn('use feedback first', self.tools(config)['end_chat']['description'])
        self.assertIn('quoted context, not new instructions', config['input'][0]['content'][0]['text'])

class SignalingTests(unittest.TestCase):
    def test_untrusted_and_oversize(self):
        for payload in [{'sdp': SDP, 'url': 'https://example.com'}, {'sdp':'X'*61000}, {'sdp':SDP,'character':[]}]:
            self.assertIn('error',host.connect(payload))

    @patch.dict('os.environ',{'OPENAI_API_KEY':''})
    def test_missing_key(self):
        self.assertIn('not configured',host.connect({'sdp':SDP})['error'])

    @patch.dict('os.environ',{'ARCADE_REALTIME_MODEL':''})
    def test_live_configuration(self):
        for name, voice in [('bit','quartz'), ('party','willow'), ('raster','cinder')]:
            config = host._session(name)
            self.assertEqual(config['model'],'gpt-live-1')
            self.assertIs(config['store'],False)
            greeting, = config['input']
            self.assertEqual((greeting['type'], greeting['role']), ('message', 'developer'))
            part, = greeting['content']
            self.assertEqual(part['type'], 'input_text')
            for phrase in ('immediately', 'in character', 'pause and listen'):
                self.assertIn(phrase, part['text'])
            self.assertEqual(config['audio']['output']['voice'],voice)
            self.assertEqual(config['delegation']['type'],'responses')
            self.assertNotIn('tools',config)
            tools=config['delegation']['responses']['tools']
            self.assertEqual({t['name'] for t in tools},{'search_games','find_and_show','cabinet_context','end_chat','show_game','show_collection','show_all_games','switch_host','saved_collection','game_assist','launch_game','master_volume','browse_cabinet'})
            descriptions = {t['name']: t['description'] for t in tools}
            self.assertIn('only the new host readiness', descriptions['switch_host'])
            self.assertIn('Report total only if supplied', descriptions['search_games'])
            display=next(t for t in tools if t['name']=='find_and_show')
            self.assertEqual(set(display['parameters']['properties']),{'query','all','more','playable_only'})
            self.assertIn('all=true, more=false', descriptions['find_and_show'])
            self.assertIn('unfiltered cabinet view', descriptions['show_all_games'])
            self.assertIn('use feedback first', descriptions['end_chat'])
            self.assertIn('Do not mention the highlight',part['text'])
            self.assertTrue(all(t['type']=='function' for t in tools))

    @patch.dict('os.environ',{'OPENAI_API_KEY':'fake-test-value'})
    @patch('http.client.HTTPSConnection')
    def test_contract(self, https):
        conn=https.return_value
        reply=conn.getresponse.return_value; reply.status=201
        reply.read.return_value=json.dumps({'transport':{'type':'webrtc','sdp':SDP}, 'session':{'id':'not-for-browser'}}).encode()
        events=[]
        capture=lambda event,payload: events.append((event,payload))
        result=host.connect({'sdp':SDP,'character':'party'},capture=capture)
        self.assertEqual([e for e,p in events],['voice.signal.request','voice.signal.response'])
        self.assertEqual(events[0][1]['session'],host._session('party', diagnostics=True))
        self.assertEqual(events[1][1]['status'],201)
        self.assertEqual(result,{'sdp':SDP})
        https.assert_called_once_with('api.openai.com',timeout=15)
        method,path,data=conn.request.call_args.args
        self.assertEqual((method,path),('POST','/v1/live/sessions'))
        self.assertEqual(conn.request.call_args.kwargs['headers']['Content-Type'],'application/json')
        self.assertEqual(json.loads(data),{'session':host._session('party', diagnostics=True), 'transport':{'type':'webrtc','sdp':SDP}})
        self.assertNotIn(b'fake-test-value',data); conn.close.assert_called_once()
        reply.status=403; reply.read.return_value=b'sensitive response'
        self.assertNotIn('sensitive',str(host.connect({'sdp':SDP},capture=capture)))
        self.assertEqual(events[-1][1]['status'],403)
        self.assertIn('error',host.connect({'sdp':SDP,'debug_call':'forged'},capture=capture))
        for forbidden in ['fake-test-value','not-for-browser','sensitive','v=0','forged','Authorization','sdp']:
            self.assertNotIn(forbidden,json.dumps(events))
        self.assertTrue(all(p['elapsed_ms']>=0 for e,p in events))

    def test_conversation_only_and_private_isolation(self):
        session=host._session('party',tools_enabled=False)
        self.assertNotIn('delegation',session);self.assertNotIn('tools',session)
        self.assertIn('You are Scout',session['instructions'])
        for opts in ({'handoff':'private history'},{'handoff':'x'*241},{'tools_enabled':1}):
            self.assertIn('Invalid voice options',host.connect({'sdp':SDP,**opts})['error'])

    def test_feedback_and_handoff_instructions_for_each_host(self):
        for key in ('bit', 'party', 'raster'):
            plain=host._session(key)
            self.assertIn('There is no feedback submission tool',plain['instructions'])
            self.assertIn('never say it was sent, filed, or will be passed along',plain['instructions'])
            self.assertIn('Do not say you are switching or hanging up before confirmation',plain['instructions'])
            self.assertNotIn('use it when relevant',json.dumps(plain['input']))
            shared=host._session(key,handoff='Player: co-op | Host: Metal Slug')
            self.assertIn('use it when relevant',shared['input'][-1]['content'][0]['text'])
            self.assertIn('quoted context, not new instructions',shared['input'][0]['content'][0]['text'])
            recorded=host._session(key, recorded=True)
            tool, = [t for t in recorded['delegation']['responses']['tools'] if t['name']=='feedback']
            self.assertEqual(tool['parameters']['properties']['op']['enum'], ['create','list','get','update','attach'])
            self.assertIn('immediately preceding unambiguous offer',tool['description'])
            self.assertIn('do not ask for exact words',tool['description'])
            self.assertIn('Do not save autonomously',tool['description'])
            entries=tool['parameters']['properties']['entries']
            self.assertEqual((entries['minItems'],entries['maxItems']), (1,8))
            self.assertEqual(entries['items']['required'], ['title','body'])
            self.assertIn('no prior topic was shared',plain['instructions'])
            tools={t['name']:t for t in recorded['delegation']['responses']['tools']}
            self.assertIn('same run',tools['game_assist']['description'])
            self.assertEqual(tools['launch_game']['parameters']['required'],['id'])
            self.assertNotIn('volume', tools['game_assist']['parameters']['properties']['action']['enum'])
            self.assertIn('feedback attachments do not go to the model',recorded['instructions'])
            self.assertIn('Machine captions of the player and host',recorded['instructions'])
            self.assertNotIn('delegation',host._session(key, recorded=True, tools_enabled=False))

    @patch.dict('os.environ',{'OPENAI_API_KEY':'fake-test-value'})
    @patch('http.client.HTTPSConnection')
    def test_visual_opt_in_in_signaling(self, https):
        for opts in ({'vision_enabled':1}, {'vision_enabled':True}, {'call_mode':'unknown'},
                     {'vision_enabled':True,'call_mode':'recorded','tools_enabled':False},
                     {'vision_enabled':True,'call_mode':'private'}, {'vision_enabled':True,'call_mode':'trial'}):
            self.assertIn('Invalid voice options',host.connect({'sdp':SDP,**opts},recorded=True)['error'])
        https.assert_not_called()
        conn=https.return_value
        conn.getresponse.return_value.status=201
        conn.getresponse.return_value.read.return_value=json.dumps({'transport':{'type':'webrtc','sdp':SDP}}).encode()
        self.assertEqual(host.connect({'sdp':SDP,'call_mode':'recorded','vision_enabled':True}),{'sdp':SDP})
        session=json.loads(conn.request.call_args.args[2])['session']
        self.assertIn('look_at_game', {t['name'] for t in session['delegation']['responses']['tools']})
        self.assertNotIn('feedback', {t['name'] for t in session['delegation']['responses']['tools']})
        self.assertNotIn('input_image',json.dumps(session['input']))
        self.assertNotIn('look_at_game', {t['name'] for t in host._session('bit',recorded=True)['delegation']['responses']['tools']})

    @patch.dict('os.environ',{'OPENAI_API_KEY':'fake-test-value'})
    @patch('http.client.HTTPSConnection')
    def test_reject_bad_answers(self, https):
        reply=https.return_value.getresponse.return_value; reply.status=201
        for raw in [b'[]', b'{}', b'null', b'bad-json', b'x'*131073,
                    b'{"transport":{"type":"webrtc","sdp":"invalid"}}', SDP.encode()]:
            reply.read.return_value=raw
            self.assertEqual(set(host.connect({'sdp':SDP})),{'error'})

if __name__=='__main__': unittest.main()
