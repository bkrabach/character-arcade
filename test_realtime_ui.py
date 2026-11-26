"""Run production JS against a simulated WebRTC peer; no native audio or network."""
import json
import unittest
from pathlib import Path
try:
    import quickjs
except ImportError:
    quickjs=None

MOCK = '''
const window=globalThis, els={}, timers={}, sent=[], ops=[], events=[], listeners={}; let seq=0,stops=0, captures=0, dc, pc, pending=false,resolveMic,signalError='';
const downloads=[], urls=[], revoked=[], requests=[], traces=[],prefs={},prefCalls=[];let holdTrace=false,resumeTrace,failTrace=false;
const saved=[], feedback=[];let holdAppend=false,resumeAppend,failAppend=false,uuid=0;
const crypto={randomUUID:()=>`00000000-0000-4000-8000-${String(++uuid).padStart(12,'0')}`};window.crypto=crypto;
const URL={createObjectURL:b=>{urls.push(b);return 'blob:trial'},revokeObjectURL:u=>revoked.push(u)};
class Blob{constructor(parts,opts){this.text=parts.join('');this.type=opts.type}}
function node(){return {children:[],style:{},append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes},click(){downloads.push([this.download,this.href])},setAttribute(){},showModal(){this.open=true},focus(){},pause(){}}}
['options','notice','reply'].forEach(k=>els[k]=node());
const document={body:{dataset:{host:'bit'}},getElementById:k=>els[k],createElement:()=>node()};
const append=els.options.append;els.options.append=p=>panel=p;let panel;
function trialControl(){return panel.children[8].children[2]}
function cards(){return panel.children[8].children[3].children}
function delta(role,delta){msg({type:'session.'+role+'_transcript.delta',delta})}
window.addEventListener=(k,f)=>listeners[k]=f;
const setTimeout=(f,ms)=>(timers[++seq]={f,ms},seq),clearTimeout=k=>delete timers[k],clearInterval=clearTimeout;
const setInterval=setTimeout;const view={selected:'asteroid',preview:null,nearby:[],position:1,count:1,screen:'cabinet',filtered:false,online:true};let seed;
const ArcadeView={snapshot:()=>({...view}),game:k=>k?{title:k==='asteroid'?'Asteroids':k,genre:'Space',playable:true}:null};window.ArcadeView=ArcadeView;
const track={stop(){stops++},label:'Default - USB mic'}, stream={getAudioTracks:()=>[track],getTracks:()=>[track]};
const navigator={mediaDevices:{getUserMedia:async opts=>{captures++;if(opts.audio.deviceId.ideal!=='default')throw Error();if(pending)await new Promise(r=>resolveMic=r);return stream},enumerateDevices:async()=>[{kind:'audiooutput',deviceId:'default',label:'TV HDMI'}]}};
class AbortController{constructor(){this.signal={}}abort(){}}
window.RTCPeerConnection=class {constructor(){pc=this}addTrack(){} createDataChannel(){return dc={readyState:'open',send:x=>sent.push(JSON.parse(x)),close(){}}}async createOffer(){return {sdp:'offer'}}async setLocalDescription(o){this.localDescription=o}async setRemoteDescription(o){if(o.sdp!=='answer')throw Error()}close(){}};
const CabinetKit={api:async (op,body)=>{if(op==='preferences'){prefCalls.push(body||'read');return {...Object.assign(prefs,body||{})}}requests.push(body);if(op==='voice/trace'){traces.push(body);if(holdTrace)await new Promise(r=>resumeTrace=r);if(failTrace){failTrace=false;throw Error('offline')}return {accepted:body.events.length}}if(op==='event'){events.push(body);return {}}
 if(op==='voice/records'){saved.push(body);if(body.op==='close')return {ok:true};if(holdAppend)await new Promise(r=>resumeAppend=r);if(failAppend)throw Error('offline');return {call_id:body.call_id,inserted:body.events.length,last_seq:body.events.at(-1).seq}}
 if(op==='feedback'){feedback.push(body);const item={id:body.id||'fb-1',status:body.status||'open',title:body.title||'Menu lag',revision:1,...(body.capture?{image_id:'image-1'}:{}),revisions:[{body:'Private history'}]};return body.op==='list'?{items:[item]}:item}
 ops.push(op);if(op==='voice/search'&&body.query==='aster')return {matches:[{id:'asteroid',title:'Asteroids'}]};if(signalError)throw Error(signalError);seed=body.view;return {sdp:'answer',record_call:body.record_call}}};
const traced=()=>traces.flatMap(t=>t.events);
function peerState(value){pc.connectionState=value;pc.onconnectionstatechange()}
function msg(m){dc.onmessage({data:JSON.stringify(m)})}
function backend(names,id='r1',args={query:'aster'}){
 const emit=event=>msg({type:'response.event',delegation_id:'d1',event});
 emit({type:'response.created',response:{id}});
 names.forEach((name,i)=>{const item={type:'function_call',name,call_id:id+i,arguments:JSON.stringify(args)};
   emit({type:'response.output_item.done',item});emit({type:'response.output_item.done',item});});
 emit({type:'response.completed',response:{id,output:[]}});
}
'''

@unittest.skipUnless(quickjs,'QuickJS required for DOM mock')
class LiveUI(unittest.TestCase):
    def setUp(self):
        self.js=quickjs.Context(); self.js.eval(MOCK); self.js.eval((Path(__file__).parent/'web'/'realtime.js').read_text(encoding='utf8'))
    def runjs(self,code):
        result=self.js.eval(code)
        while self.js.execute_pending_job(): pass
        return result
    def start(self): self.runjs('panel.children[2].onclick()')
    def diagnostics(self): self.runjs('panel.children[13].onclick()')

    def test_remote_voice_uses_native_stream_and_releases_on_hangup(self):
        self.runjs("""const raw={}; let closed=0, processed=0;
          const audioNode=panel.children[7];audioNode.play=async()=>{};
          window.AudioContext=class {state='running'; async resume(){} async close(){closed++}
            createMediaStreamSource(){processed++; throw Error('do not process output')}};""")
        self.start()
        self.runjs("pc.ontrack({streams:[{}],track:{kind:'video'}});pc.ontrack({streams:[raw],track:{kind:'audio'}})")
        self.assertTrue(self.runjs("audioNode.srcObject===raw && processed===0"))
        self.assertEqual(self.runjs("events.filter(e=>e.event.startsWith('voice.output.')).map(e=>e.event).join()"),
                         'voice.output.track,voice.output.started')
        self.runjs("ArcadeLive.hangup()")
        self.assertTrue(self.runjs("audioNode.srcObject===null && closed===1"))

    def test_streamless_output_blocked_and_stale_play_rejection(self):
        self.runjs("""let rejectOld; const audioNode=panel.children[7], remote={kind:'audio'};
          window.MediaStream=class {constructor(tracks){this.tracks=tracks}};
          audioNode.play=()=>new Promise((_,reject)=>rejectOld=reject);""")
        self.start()
        self.runjs('pc.ontrack({streams:[],track:remote})')
        self.assertTrue(self.runjs('audioNode.srcObject.tracks[0]===remote'))
        self.runjs('ArcadeLive.hangup()'); self.start()
        self.runjs('rejectOld(Error());')
        self.assertTrue(self.runjs('ArcadeLive.active'))
        self.runjs("audioNode.play=async()=>{throw Error()};pc.ontrack({streams:[],track:remote})")
        self.assertTrue(self.runjs("!ArcadeLive.active && audioNode.srcObject===null && events.some(e=>e.event==='voice.end.playback')"))

    def test_recorded_call_appends_both_roles_and_final_drain_then_closes(self):
        self.start()
        self.runjs("msg({type:'session.started'});delta('output',' Hello ');delta('input',' Sure 😀 ');ArcadeLive.hangup();delta('output','last');msg({type:'session.closed'})")
        self.assertEqual(self.runjs('prefs.voiceMode'), 'recorded')
        self.assertEqual(self.runjs('traces.length'),0)
        self.assertTrue(self.runjs("saved.every(b=>b.call_id===requests.find(r=>r?.record_call).record_call)"))
        self.assertEqual(json.loads(self.runjs("JSON.stringify(saved[0].events.map(({seq,role,text})=>[seq,role,text]))")),
                         [[1,'assistant',' Hello '],[2,'user',' Sure 😀 '],[3,'assistant','last']])
        self.assertEqual(self.runjs("saved.map(b=>b.op).join()"),'append,close')

    def test_feedback_waits_for_exact_user_reference_and_late_correction_cancels(self):
        self.start()
        self.runjs("msg({type:'session.started'});delta('output','Hi');delta('input','Please file ');delta('input','feedback about menu lag');holdAppend=true;backend(['feedback'],'valid',{op:'create',title:'Menu lag'});")
        self.assertEqual(self.runjs('feedback.length'),0)
        self.runjs('holdAppend=false;resumeAppend()')
        self.assertEqual(self.runjs('feedback[0].seq'),2)
        self.assertEqual(self.runjs('saved[0].events.at(-1).seq'),3)
        self.assertNotIn('Private history',self.runjs('JSON.stringify(sent)'))
        self.runjs("delta('output','Done');delta('input','Please list feedback');holdAppend=true;backend(['feedback'],'cancel',{op:'list'});delta('input',' no, do not');")
        self.runjs('holdAppend=false;resumeAppend()')
        self.assertEqual(self.runjs('feedback.length'),1)

    def test_feedback_requires_caption_and_supports_game_and_screen_capture(self):
        self.runjs('panel.children[3].onclick()');self.start()
        self.runjs("msg({type:'session.started'});backend(['feedback'],'unsourced',{op:'create',title:'Menu lag'});delta('input','Please list feedback');backend(['feedback'],'list',{op:'list'})")
        self.assertEqual(self.runjs("feedback.map(b=>b.op).join()"),'list')
        self.runjs("delta('output','List');delta('input','Check the status of feedback fb-1');backend(['feedback'],'status',{op:'get',id:'fb-1'})")
        self.runjs("delta('output','Open');delta('input','Mark that feedback item resolved');backend(['feedback'],'update',{op:'update',id:'fb-1',status:'resolved'})")
        self.runjs("ArcadeLive.onGameState({playing:true,gameRun:'run1',gameAssistReady:true});delta('output','Resolved');delta('input','Attach a screenshot to that feedback');backend(['feedback'],'attach',{op:'attach',id:'fb-1'})")
        self.assertEqual(self.runjs('feedback.at(-1).run'),'run1')
        self.assertTrue(self.runjs('feedback.at(-1).capture'))
        self.runjs("ArcadeLive.onGameState({playing:false,gameRun:null});let chooser,freshCapture;window.ArcadeFeedbackCapture={request:(b,current)=>(chooser=b,freshCapture=current,{ok:true,status:'awaiting_user'})};delta('output','Attached');delta('input','Attach a screenshot to that feedback');backend(['feedback'],'chooser',{op:'attach',id:'fb-1'})")
        self.assertEqual(self.runjs('chooser.id'),'fb-1')
        self.assertIn('awaiting_user',self.runjs('sent.at(-2).item.output'))
        self.assertTrue(self.runjs('freshCapture()'))
        self.runjs('ArcadeLive.hangup()')
        self.assertFalse(self.runjs('freshCapture()'))

    def test_feedback_natural_language_and_anchored_batch(self):
        self.start()
        self.runjs("msg({type:'session.started'});const oldApi=CabinetKit.api;CabinetKit.api=(op,b)=>op==='feedback'?oldApi(op,b).then(r=>({...r,id:'fb-'+feedback.length})):oldApi(op,b);")
        phrases = [
            "Okay, so leave some feedback for the devs that the host lost the topic.",
            "Alright, add that as a third feedback item that I shouldn't have to say exact words.",
            "No, it's good. Just give feedback that we should remove those phrasing gates.",
            "Okay, also, the new voice is much louder. File feedback on that as well.",
        ]
        for i, phrase in enumerate(phrases):
            self.runjs(f"delta('output','Hello.');delta('input',{json.dumps(phrase)});backend(['feedback'],'natural{i}',{{op:'create',title:'Issue {i}'}})")
        self.assertEqual(self.runjs('feedback.length'), 4)
        self.runjs("delta('output','Noted.');delta('input','Please log two separate feedback items: menu lag and loud audio.');const batch={op:'create',entries:[{title:'Menu lag',body:'Slow menu'},{title:'Loud audio',body:'Host volume jump'}]};backend(['feedback'],'batch',batch)")
        self.assertEqual(self.runjs('feedback.length'), 6)
        self.assertTrue(self.runjs('feedback[4].seq===feedback[5].seq && feedback[4].request_id!==feedback[5].request_id'))
        self.assertEqual(self.runjs('JSON.parse(sent.at(-2).item.output).created'), 2)
        self.runjs("backend(['feedback'],'batch',batch)")
        self.assertEqual(self.runjs('feedback.length'), 6)

    def test_feedback_structured_previous_source_and_stop_partial_batch(self):
        self.start()
        self.runjs("msg({type:'session.started'});const draft={op:'create',source:'previous',title:'Menu lag'};delta('input','Go for it');backend(['feedback'],'no-previous',draft)")
        self.assertEqual(self.runjs('feedback.length'), 0)
        self.runjs("delta('output','Okay.');delta('input','The game browser feels slow.');delta('output','Want me to jot it down?');delta('input','Works for me');backend(['feedback'],'confirmed',draft)")
        self.assertEqual(self.runjs('feedback.length'), 1)
        self.assertEqual(self.runjs('saved[0].events.find(e=>e.seq===feedback[0].seq).text'), 'The game browser feels slow.')
        self.runjs("const oldApi=CabinetKit.api;CabinetKit.api=(op,b)=>op==='feedback'&&b.title==='Two'?(feedback.push(b),Promise.reject(Error('uncertain'))):oldApi(op,b);delta('input','Also those other issues');backend(['feedback'],'partial',{op:'create',entries:[{title:'One'},{title:'Two'},{title:'Three'}]});backend(['feedback'],'partial',{op:'create',entries:[{title:'One'},{title:'Two'},{title:'Three'}]})")
        self.assertEqual(self.runjs("feedback.map(b=>b.title).join()"), 'Menu lag,One,Two')
        self.assertEqual(self.runjs('JSON.parse(sent.at(-2).item.output).not_attempted'), 1)

    def test_feedback_confirmation_never_writes_on_private_or_trial_calls(self):
        for button in ('panel.children[9]', 'trialControl()'):
            self.runjs(f"{button}.onclick();")
            self.runjs("msg({type:'session.started'});delta('input','The menu is slow.');delta('output','Do you want me to save that feedback?');delta('input','Go for it.');backend(['feedback'],'confirmed',{op:'create',title:'Menu lag'})")
            self.assertIn('only on calls with a local transcript',self.runjs('sent.at(-2).item.output'))
            self.runjs('ArcadeLive.hangup()')
        self.assertEqual(self.runjs('feedback.length'), 0)

    def test_feedback_confirmation_can_include_another_requested_issue(self):
        self.start()
        self.runjs("msg({type:'session.started'});const oldApi=CabinetKit.api;CabinetKit.api=(op,b)=>op==='feedback'?oldApi(op,b).then(r=>({...r,id:'fb-'+feedback.length})):oldApi(op,b);delta('input','The tiles should use clearer labels.');delta('output','I can file that as a request for clearer labels. Do you want me to file that now?');delta('input','Yeah, and also, after you are done, I have another feedback: make Talk easier to find.');backend(['feedback'],'two',{op:'create',entries:[{title:'Clearer labels'},{title:'Find Talk'}]})")
        self.assertEqual(self.runjs('JSON.parse(sent.at(-2).item.output).created'), 2)
        self.assertEqual(self.runjs("feedback.map(b=>b.title).join()"), 'Clearer labels,Find Talk')

    def test_feedback_new_player_caption_stops_remaining_batch_items(self):
        self.start()
        self.runjs("msg({type:'session.started'});let finishFirst;const oldApi=CabinetKit.api;CabinetKit.api=(op,b)=>op==='feedback'?oldApi(op,b).then(r=>new Promise(resolve=>finishFirst=()=>resolve(r))):oldApi(op,b);delta('input','Save two feedback items: late menu and loud speakers.');backend(['feedback'],'batch',{op:'create',entries:[{title:'Late menu'},{title:'Loud speakers'}]})")
        self.assertEqual(self.runjs('feedback.length'),1)
        self.runjs("delta('input',' No, wait.');finishFirst()")
        self.assertEqual(self.runjs('feedback.length'),1)
        self.assertEqual(self.runjs('JSON.parse(sent.at(-2).item.output).not_attempted'),1)

    def test_unconfirmed_record_blocks_feedback_and_warns(self):
        self.start();self.runjs("msg({type:'session.started'});delta('input','Save feedback about menu lag');failAppend=true;backend(['feedback'],'fail',{op:'create',title:'Menu lag'})")
        self.assertEqual(self.runjs('feedback.length'),0)
        self.assertIn('incomplete',self.runjs('panel.children[12].textContent'))
        self.assertTrue(self.runjs('ArcadeLive.active'))
    def test_consent_and_greeting(self):
        self.assertEqual(self.runjs('captures'),0);self.runjs('ArcadeLive.toggle()');self.assertEqual(self.runjs('captures'),0)
        self.start();self.assertEqual(self.runjs('ops.join()'),'realtime/connect');self.assertIn('TV HDMI',self.runjs('panel.children[5].textContent'))
        self.runjs("msg({type:'session.started'});msg({type:'session.started'})");self.assertEqual(self.runjs('sent.length'),0)
        self.runjs("msg({type:'session.output_transcript.delta',delta:'Hello'});msg({type:'session.output_transcript.delta',delta:' player!'})")
        self.assertEqual(self.runjs('els.reply.textContent'),'Hello player!')
        self.runjs("Object.values(timers).find(t=>t.ms===90000).f()");self.assertEqual(self.runjs('stops'),1);self.assertFalse(self.runjs('ArcadeLive.active'))
    def test_cold_poll_and_passive_host_change_do_not_open_mic(self):
        self.runjs("ArcadeLive.onGameState({playing:true,gameTalk:77,character:'raster'});ArcadeLive.onGameState({playing:false,gameTalk:77,character:'bit'});ArcadeLive.onGameState({playing:true,gameTalk:77,character:'bit'})")
        self.assertEqual(self.runjs('captures'),0)
        self.runjs("ArcadeLive.onGameState({playing:false,gameTalk:77});panel.children[3].onclick()")
        self.start()
        self.runjs("msg({type:'session.started'});ArcadeLive.onGameState({playing:true,gameTalk:77,character:'bit'});ArcadeLive.onGameState({playing:false,gameTalk:77,character:'raster'});ArcadeLive.onGameState({playing:false,gameTalk:77,character:'raster'})")
        self.assertFalse(self.runjs('ArcadeLive.active'));self.assertEqual(self.runjs('captures'),1)
    def test_permission_race(self):
        self.runjs('pending=true');self.start();self.runjs('ArcadeLive.hangup(); resolveMic()');self.assertEqual(self.runjs('stops'),1);self.assertEqual(self.runjs('ops.length'),0)
    def test_browsing_pushes_latest_context_only_and_handles_rejection(self):
        self.start();self.assertEqual(self.runjs('seed.selected'),'asteroid')
        self.runjs("msg({type:'session.started'});delta('output','Speaking');view.selected='intermediate';view.selected='final'")
        self.assertEqual(self.runjs('sent.length'),0)
        self.runjs("const tick=Object.values(timers).find(t=>t.ms===500).f;tick();tick()")
        self.assertEqual(self.runjs('sent.map(e=>e.type).join()'),'session.thinking.append')
        self.assertIn('final',self.runjs('sent[0].content'));self.assertNotIn('intermediate',self.runjs('JSON.stringify(sent)'))
        self.assertEqual(self.runjs('document.body.dataset.activity'),'speak')
        self.runjs("msg({type:'error',client_event_id:sent[0].event_id});view.selected='new';tick();backend(['cabinet_context'])")
        self.assertTrue(self.runjs('ArcadeLive.active'));self.assertIn('new',self.runjs('sent[1].item.output'))
    def test_browse_voice_requires_current_turn_and_redacts_receipt(self):
        self.start()
        self.runjs("""msg({type:'session.started'});const opsSeen=[];let validBrowse;
          window.ArcadeShow={browse:async (args,current)=>{opsSeen.push(args.op);validBrowse=current;return {status:args.op==='favorites'?'woke_only':'shown',ids:['PRIVATE_MEMBER'],count:9}}};
          window.ArcadeBrowse={startSelected:async()=>{opsSeen.push('launch');return {ok:true,game:'asteroid',gameRun:null}}};
          backend(['browse_cabinet'],'silent',{op:'favorites'});delta('input','Pull up my favorites');backend(['browse_cabinet'],'wake',{op:'favorites'});""")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),{'status':'woke_only'})
        self.runjs("backend(['launch_game'],'same-turn',{id:'asteroid'});backend(['browse_cabinet'],'replay',{op:'favorites'});delta('input',' — no tools');")
        self.assertEqual(self.runjs('opsSeen.join()'),'favorites,favorites')
        self.assertFalse(self.runjs('validBrowse()'))
        self.assertNotIn('PRIVATE_MEMBER',self.runjs('JSON.stringify(sent)'))

    def test_spoken_search_and_shelf_pagination_are_independent(self):
        self.start()
        self.runjs("""msg({type:'session.started'});delta('input','Find Asteroids');
          const original=CabinetKit.api, offsets=[], results=[];
          let shelfToken={}, acknowledge=true;
          CabinetKit.api=(op,b)=>{if(op!=='voice/search')return original(op,b);
            const offset=b.offset??0;offsets.push(offset);return Promise.resolve({matches:[{id:'asteroid'}],total:3,offset,next_offset:offset+1})};
          window.ArcadeShow={get shelfToken(){return shelfToken},shelf:async ids=>{if(!acknowledge)return {};shelfToken={};results.push(ids);return {count:ids.length,ids}}};
          const page=(name,id,more=false)=>backend([name],id,{query:'Asteroids',playable_only:true,all:false,more});
          page('search_games','spoken');""")
        self.runjs("page('find_and_show','cannot-borrow',true)")
        self.assertEqual(self.runjs('offsets.join()'),'0')
        self.runjs("page('find_and_show','shelf')")
        self.runjs("page('search_games','spoken-more',true)")
        self.runjs("acknowledge=false;page('find_and_show','shelf-unconfirmed',true)")
        self.runjs("acknowledge=true;page('find_and_show','shelf-explicit-retry',true)")
        self.assertEqual(self.runjs('offsets.join()'),'0,0,1,1,1')
        self.runjs("shelfToken={};page('find_and_show','shelf-replaced',true)")
        self.assertEqual(self.runjs('results.length'),2)
        self.assertEqual(self.runjs('offsets.length'),5)

    def test_game_policy_and_hangup(self):
        self.start();self.runjs('ArcadeLive.onGameState({playing:true})');self.assertFalse(self.runjs('ArcadeLive.active'))
        self.runjs('panel.children[3].onclick()');self.start();self.runjs('ArcadeLive.onGameState({playing:true})');self.assertTrue(self.runjs('ArcadeLive.active'))
        self.runjs("msg({type:'session.started'});backend(['end_chat'])");self.assertTrue(self.runjs('ArcadeLive.active'))
        self.runjs("delta('input','Don’t hang up');backend(['end_chat'],'r2')");self.assertTrue(self.runjs('ArcadeLive.active'))
        self.runjs("delta('output','Sure');delta('input','Okay, go and hang up');backend(['end_chat'],'r3')");self.assertEqual(self.runjs('stops'),2)
        self.assertEqual(self.runjs('sent[sent.length-1].type'),'session.close')

    def test_trailing_hangup_waits_for_feedback_and_rejects_mentions(self):
        self.start()
        self.runjs("msg({type:'session.started'});delta('input','Save feedback about menu lag, then go ahead and hang up.');backend(['end_chat'],'early')")
        self.assertTrue(self.runjs('ArcadeLive.active'))
        self.assertIn('feedback_first', self.runjs('sent.at(-2).item.output'))
        self.runjs("holdAppend=true;backend(['feedback'],'save',{op:'create',title:'Menu lag'})")
        self.assertTrue(self.runjs('ArcadeLive.active'))
        self.assertEqual(self.runjs('feedback.length'),0)
        self.runjs('holdAppend=false;resumeAppend()')
        self.assertEqual(self.runjs('feedback.length'),1)
        self.assertFalse(self.runjs('ArcadeLive.active'))
        self.assertIn('fb-1',self.runjs('els.notice.textContent'))
        self.start();self.runjs("msg({type:'session.started'})")
        for i,text in enumerate(['I said, go ahead and hang up', 'Do not put that in feedback, then go ahead and hang up', 'I used an example. Go ahead and hang up.', 'My feedback was "go ahead and hang up"', 'Thanks, go ahead and hang up?']):
            self.runjs(f"delta('output','Okay');delta('input',{json.dumps(text)});backend(['end_chat'],'guard{i}')")
            self.assertTrue(self.runjs('ArcadeLive.active'),text)
        self.runjs("delta('output','Okay');delta('input','Thanks for hearing my feedback. Go ahead and hang up.');backend(['end_chat'],'valid')")
        self.assertFalse(self.runjs('ArcadeLive.active'))
    def test_automatic_state_tracks_game_and_attract_without_tools_or_interruptions(self):
        self.runjs('panel.children[3].onclick();panel.children[11].onclick()');self.start()
        self.runjs("msg({type:'session.started'});delta('output','Still speaking');const tick=Object.values(timers).find(t=>t.ms===500).f;view.screen='game';view.running='Gauntlet';ArcadeLive.onGameState({playing:true});tick();view.running='Ikari';tick();view.screen='cabinet';view.running=null;view.attract='on';ArcadeLive.onGameState({playing:false});tick();tick()")
        self.assertEqual(self.runjs('sent.map(e=>e.type).join()'),','.join(['session.thinking.append']*3))
        for index, text in enumerate(('Gauntlet','Ikari','"attract":"on"')):
            self.assertIn(text,self.runjs(f'sent[{index}].content'))
        self.assertEqual(self.runjs('document.body.dataset.activity'),'speak')
    def test_private_context_omits_names_neighbors_counts_in_all_projections(self):
        self.runjs("Object.assign(view,{privateScope:true,nearby:['UNIQUE_MEMBER'],count:19,position:4,filtered:true,collection:'UNIQUE_COLLECTION'});")
        self.diagnostics();self.runjs("msg({type:'session.started'});view.selected='new';Object.values(timers).find(t=>t.ms===500).f();backend(['cabinet_context']);ArcadeLive.hangup()")
        wire=self.runjs('JSON.stringify([seed,sent,traced()])')
        for text in ('UNIQUE_MEMBER','UNIQUE_COLLECTION','count','position','nearby','filtered'): self.assertNotIn(text,wire)
        self.assertIn('Asteroids',wire)
    def test_game_tool_rejects_changed_run_replays_and_transcript_revisions(self):
        self.runjs('panel.children[3].onclick()');self.start()
        self.runjs("msg({type:'session.started'});const setRun=gameRun=>ArcadeLive.onGameState({playing:true,gameRun,gameAssistReady:true});setRun('first');delta('input',' ');delta('input','Pause the game');setRun('second');backend(['game_assist'],'stale',{action:'pause'});")
        self.assertFalse(self.runjs("requests.some(b=>b?.action==='pause')"))
        self.runjs("delta('output','Okay');delta('input','Pause the game');const emit=event=>msg({type:'response.event',delegation_id:'d1',event});emit({type:'response.created',response:{id:'partial'}});delta('input',' — no, do not pause the game');emit({type:'response.output_item.done',item:{type:'function_call',name:'game_assist',call_id:'partial',arguments:'{\"action\":\"pause\"}'}});emit({type:'response.completed',response:{id:'partial'}});")
        self.assertFalse(self.runjs("requests.some(b=>b?.action==='pause')"))
        self.runjs("delta('output','Okay');delta('input','Pause the game');backend(['game_assist'],'valid',{action:'pause'});backend(['game_assist'],'valid',{action:'pause'});")
        self.assertEqual(self.runjs("requests.filter(b=>b?.action==='pause').length"),1)
        self.assertEqual(self.runjs("requests.find(b=>b?.action==='pause').run"),'second')

    def test_multiple_game_actions_without_phrase_gate(self):
        self.runjs('panel.children[3].onclick()');self.start()
        self.runjs("msg({type:'session.started'});ArcadeLive.onGameState({playing:true,gameRun:'one',gameAssistReady:true});delta('input','Give me a breather and get a credit ready');backend(['game_assist'],'pause',{action:'pause'})")
        self.runjs("backend(['game_assist'],'coin',{action:'coin'});backend(['game_assist'],'invalid',{action:'volume',value:12});backend(['game_assist'],'unsupported',{action:'keydown'})")
        self.assertEqual(self.runjs("requests.filter(b=>b?.run==='one').map(b=>b.action).join()"), 'pause,coin')
        self.assertEqual(self.runjs("requests.find(b=>b?.action==='coin').value"),1)

    def test_game_assist_reports_only_measured_status(self):
        self.runjs('panel.children[3].onclick()');self.start()
        self.runjs("msg({type:'session.started'});ArcadeLive.onGameState({playing:true,gameRun:'run1',gameAssistReady:true});const orig=CabinetKit.api;let response={ok:true,status:'pulse_sent',extraneous:'ignore'};CabinetKit.api=(op,b)=>op==='game/assist'?Promise.resolve(response):orig(op,b);delta('input','Insert a coin');backend(['game_assist'],'coin',{action:'coin'})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')), {'ok':True,'status':'pulse_sent'})
        self.runjs("delta('output','Coin pulse sent');delta('input','Pause the game');response={status:'applied'};backend(['game_assist'],'pause',{action:'pause'})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')), {'ok':False,'status':'unconfirmed'})
        self.runjs("delta('output','Unconfirmed');delta('input','Take a gameplay screenshot');globalThis.fetch=async()=>({ok:true,headers:{get:()=> 'application/json'},json:async()=>({ok:false,status:'busy'})});backend(['game_assist'],'capture',{action:'snapshot'})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')), {'ok':False,'status':'busy'})
        self.assertEqual(self.runjs('downloads.length'),0)
    def test_collection_hands_off_review_and_omits_private_data(self):
        self.start();self.runjs("msg({type:'session.started'});let review=[];window.ArcadeCollections={voiceRequest:async(args,current)=>(review.push(current),{status:'check_panel',name:'PRIVATE'})};delta('input','Get my usual list ready');backend(['saved_collection'],'review',{op:'browse'});backend(['saved_collection'],'review',{op:'browse'});")
        self.assertEqual(self.runjs('review.length'),1);self.assertTrue(self.runjs('review[0]()'))
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')), {'status':'check_panel'})
        self.runjs("delta('input',' no, cancel')");self.assertFalse(self.runjs('review[0]()'))

    def test_master_volume_uses_windows_receipt_in_browse_and_during_play(self):
        self.runjs('panel.children[3].onclick()');self.start()
        self.runjs("""msg({type:'session.started'});const orig=CabinetKit.api;const volume=[];let volumeReceipt={ok:true,percent:42};CabinetKit.api=(op,b)=>op==='volume'?(volume.push(b),Promise.resolve(volumeReceipt)):orig(op,b);
        backend(['master_volume'],'silent-set',{op:'set',percent:1});
        backend(['master_volume'],'get',{op:'read'});""")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),{'ok':True,'percent':42})
        self.runjs("ArcadeLive.onGameState({playing:true});delta('input','Dial it back a touch');volumeReceipt={ok:true,percent:37};backend(['master_volume'],'down',{op:'adjust',delta:-5})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),{'ok':True,'percent':37})
        self.runjs("volumeReceipt={ok:true,percent:'27'};backend(['master_volume'],'bad-receipt',{op:'set',percent:27})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),{'ok':False,'status':'unconfirmed'})
        self.runjs("backend(['master_volume'],'bad-args',{op:'set',percent:12,delta:2});backend(['master_volume'],'bad-receipt',{op:'set',percent:27})")
        self.assertEqual(json.loads(self.runjs('JSON.stringify(volume)')),[None,{'delta':-5},{'percent':27}])
        self.runjs("const savedApi=CabinetKit.api;CabinetKit.api=(op,b)=>op==='volume'?(volume.push(b),Promise.reject(Error('timeout'))):savedApi(op,b);backend(['master_volume'],'lost',{op:'adjust',delta:3})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),{'ok':False,'status':'unconfirmed'})
        self.runjs("backend(['master_volume'],'lost',{op:'adjust',delta:3});delta('output','Not confirmed');delta('input','No tools');backend(['master_volume'],'stop',{op:'set',percent:1})")
        self.assertEqual(self.runjs('volume.length'),4)

    def test_launch_binds_exact_selection_and_awaits_receipt(self):
        self.runjs('panel.children[3].onclick()');self.start()
        self.runjs("""msg({type:'session.started'});const attempts=[];let resolveLaunch,guard;window.ArcadeBrowse={startSelected:(id,current)=>{attempts.push(id);guard=current;return new Promise(r=>resolveLaunch=r)}};
        backend(['launch_game'],'silent',{id:'asteroid'});delta('input','Let’s try this one');
        backend(['launch_game'],'wrong',{id:'another'});backend(['launch_game'],'right',{id:'asteroid'});""")
        self.assertEqual(self.runjs('attempts.join()'),'asteroid')
        self.assertNotIn('right0',self.runjs('JSON.stringify(sent)'))
        self.assertTrue(self.runjs('guard()'))
        self.runjs("view.selected='another';")
        self.assertFalse(self.runjs('guard()'))
        self.runjs("resolveLaunch({ok:false,status:'launch_superseded'})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),{'ok':False,'status':'launch_superseded'})
        self.runjs("view.selected='asteroid';backend(['launch_game'],'ack',{id:'asteroid'});ArcadeLive.onGameState({playing:true});resolveLaunch({ok:true,game:'asteroid',gameRun:null})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),{'ok':True,'game':'asteroid','gameRun':None})
        self.runjs("backend(['launch_game'],'in-game',{id:'asteroid'})")
        self.assertEqual(self.runjs('attempts.length'),2)

    def vision_fixture(self):
        self.runjs("""panel.children[3].onclick();let frameRequests=[],holdFrame,resumeFrame,frameSize=8;
        const bytes=Uint8Array.of(137,80,78,71,13,10,26,10);window.btoa=()=> 'iVBORw0KGgo=';
        window.fetch=async(url,opts)=>{frameRequests.push({url,opts});return {ok:true,headers:{get:()=> 'image/png'},blob:async()=>({size:frameSize,arrayBuffer:async()=>{if(holdFrame)await new Promise(r=>resumeFrame=r);return bytes.buffer}})}};
        const setRun=gameRun=>ArcadeLive.onGameState({playing:true,gameRun,gameAssistReady:true});""")

    def test_vision_opt_in_current_intent_and_responses_item_order(self):
        self.vision_fixture();self.runjs('panel.children[14].onclick()');self.diagnostics()
        self.runjs("msg({type:'session.started'});setRun('run-a');backend(['look_at_game'],'no-turn',{});delta('input','I love this game');backend(['look_at_game'],'no-request',{});delta('output','Me too');delta('input','Look at the game screen');backend(['look_at_game','look_at_game'],'frame',{})")
        self.assertTrue(self.runjs("requests.some(r=>r?.call_mode==='diagnostic'&&r.vision_enabled===true)"))
        self.assertEqual(self.runjs('frameRequests.length'),1)
        self.assertEqual(json.loads(self.runjs('frameRequests[0].opts.body')),{'action':'snapshot','run':'run-a'})
        items=json.loads(self.runjs('JSON.stringify(sent.slice(-4))'))
        self.assertEqual(items[0]['item'],{'type':'message','role':'user','content':[{'type':'input_image','image_url':'data:image/png;base64,iVBORw0KGgo=','detail':'auto'}]})
        self.assertEqual(json.loads(items[1]['item']['output']),{'ok':True,'status':'queued_for_analysis'})
        self.assertEqual(json.loads(items[2]['item']['output']),{'ok':False,'status':'vision_unavailable'})
        self.assertEqual(items[3]['type'],'response.create')
        self.runjs("msg({type:'error',client_event_id:sent.at(-4).event_id});delta('output','No image');delta('input','Can you see the game now?');backend(['look_at_game'],'rejected',{})")
        self.assertTrue(self.runjs('ArcadeLive.active'))
        self.assertEqual(self.runjs('frameRequests.length'),1)
        self.runjs('ArcadeLive.hangup()')
        self.assertNotIn('iVBORw0KGgo',self.runjs('JSON.stringify([saved,traced(),requests,downloads])'))

    def test_vision_withholds_large_stale_private_or_trial_frames(self):
        self.vision_fixture();self.start()
        self.runjs("msg({type:'session.started'});setRun('run-a');delta('input','Look at the game');backend(['look_at_game'],'off',{});ArcadeLive.hangup();panel.children[14].onclick();panel.children[9].onclick()")
        self.runjs("msg({type:'session.started'});delta('input','Look at the game');backend(['look_at_game'],'private',{});ArcadeLive.hangup()")
        self.runjs("trialControl().onclick()")
        self.runjs("msg({type:'session.started'});delta('input','Look at the game');backend(['look_at_game'],'trial',{});ArcadeLive.hangup()")
        self.assertEqual(self.runjs('frameRequests.length'),0)
        self.assertTrue(self.runjs("requests.filter(r=>['private','trial'].includes(r?.call_mode)).length===2&&requests.every(r=>!r?.vision_enabled)"))
        self.start()
        self.runjs("msg({type:'session.started'});pc.sctp={maxMessageSize:1024};frameSize=2000;delta('input','Look at the game');backend(['look_at_game'],'oversize',{})")
        self.assertIn('image_too_large',self.runjs('sent.at(-2).item.output'))
        self.runjs("delta('output','Too big');frameSize=8;holdFrame=true;delta('input','Look at the screen');backend(['look_at_game'],'stale',{})")
        self.runjs("setRun('run-b');resumeFrame()")
        self.assertIn('stale_game',self.runjs('sent.at(-2).item.output'))
        self.assertFalse(self.runjs("sent.some(e=>e.item?.content?.some(p=>p.type==='input_image'))"))

    def test_vision_withholds_frame_after_same_turn_revision(self):
        self.vision_fixture();self.runjs('panel.children[14].onclick()');self.start()
        self.runjs("msg({type:'session.started'});setRun('run-a');holdFrame=true;delta('input','Look at the screen');backend(['look_at_game'],'pending',{})")
        self.assertTrue(self.runjs("typeof resumeFrame==='function' && frameRequests.length===1"))
        self.runjs("delta('input',' and tell me the score');resumeFrame()")
        self.assertFalse(self.runjs("sent.some(e=>e.item?.content?.some(p=>p.type==='input_image'))"))
        self.assertNotIn('queued_for_analysis',self.runjs('JSON.stringify(sent)'))

    def test_vision_withholds_pending_frame_after_stop(self):
        for stop in ("delta('input',' — no tools')", 'ArcadeLive.hangup()'):
            with self.subTest(stop=stop):
                self.setUp();self.vision_fixture();self.runjs('panel.children[14].onclick()');self.start()
                self.runjs("msg({type:'session.started'});setRun('run-a');holdFrame=true;delta('input','Look at the screen');backend(['look_at_game'],'pending',{})")
                self.assertTrue(self.runjs("typeof resumeFrame==='function' && frameRequests.length===1"))
                self.runjs(stop+";const stopBoundary=sent.length;resumeFrame()")
                self.assertFalse(self.runjs("sent.some(e=>e.item?.content?.some(p=>p.type==='input_image'))"))
                self.assertNotIn('queued_for_analysis',self.runjs('JSON.stringify(sent)'))
                if stop == 'ArcadeLive.hangup()':
                    self.assertFalse(self.runjs('ArcadeLive.active'))
                    self.assertTrue(self.runjs('sent.length===stopBoundary'))

    def test_vision_withholds_image_on_backpressure_or_send_error(self):
        for setup, status in (
            ('dc.bufferedAmount=4097', 'image_transport_unavailable'),
            ("const send=dc.send;dc.send=text=>{if(JSON.parse(text).item?.content?.some(p=>p.type==='input_image'))throw Error('channel full');send(text)}", 'image_transport_unconfirmed'),
        ):
            with self.subTest(status=status):
                self.setUp();self.vision_fixture();self.runjs('panel.children[14].onclick()');self.start()
                self.runjs("msg({type:'session.started'});setRun('run-a');holdFrame=true;delta('input','Look at the screen');backend(['look_at_game'],'pending',{})")
                self.assertTrue(self.runjs("typeof resumeFrame==='function' && frameRequests.length===1"))
                self.runjs(setup+';resumeFrame()')
                self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),{'ok':False,'status':status})
                self.assertEqual(self.runjs('sent.at(-1).type'),'response.create')
                self.assertFalse(self.runjs("sent.some(e=>e.item?.content?.some(p=>p.type==='input_image'))"))
                self.runjs("dc.bufferedAmount=0;backend(['look_at_game'],'no-retry',{})")
                self.assertEqual(self.runjs('frameRequests.length'),1)

    def test_service_close(self):
        self.start();self.runjs("msg({type:'session.started'});msg({type:'session.closed'})")
        self.assertEqual(self.runjs('sent.length'),0);self.assertEqual(self.runjs('stops'),1)
    def test_peer_recovery_and_failure(self):
        self.start();self.runjs("peerState('disconnected');peerState('connected')")
        self.assertTrue(self.runjs('ArcadeLive.active'));self.assertFalse(self.runjs('Object.values(timers).some(t=>t.ms===5000)'))
        self.runjs("peerState('disconnected');Object.values(timers).find(t=>t.ms===5000).f()")
        self.assertFalse(self.runjs('ArcadeLive.active'));self.assertEqual(self.runjs('stops'),1)
    def test_signaling_failure_reason_and_private_stages(self):
        self.runjs("signalError='Realtime voice access is unavailable.'");self.start()
        self.assertFalse(self.runjs('ArcadeLive.active'));self.assertEqual(self.runjs('stops'),1)
        self.assertIn('Realtime voice access is unavailable.',self.runjs('els.notice.textContent'))
        self.assertEqual(self.runjs('events.map(e=>e.event).join()'),'voice.mic,voice.offer,voice.signaling,voice.end.signaling')
        self.assertTrue(self.runjs("events.every(e=>Object.keys(e).join()==='event')"))
    def test_optional_meter_does_not_block_audio(self):
        self.runjs("window.AudioContext=class {constructor(){throw Error('optional meter unavailable')}}"); self.start()
        self.assertEqual(self.runjs('ops.join()'),'realtime/connect');self.assertTrue(self.runjs('ArcadeLive.active'))
    def test_trials_require_separate_consent_and_isolate_hosts(self):
        self.start();self.runjs("msg({type:'session.started'});delta('input','ordinary');delta('output','ordinary');ArcadeLive.hangup()")
        self.assertEqual(self.runjs('cards().length'),0);self.assertEqual(self.runjs('els.reply.textContent'),'')
        self.runjs('trialControl().onclick()');self.runjs("msg({type:'session.started'});delta('input','trialSecret');delta('input',' ');delta('input','one');delta('output','Hello!');const oldHandler=dc.onmessage;ArcadeLive.hangup()")
        self.runjs("document.body.dataset.host='party';trialControl().onclick()");self.runjs("msg({type:'session.started'});delta('input','Second');oldHandler({data:JSON.stringify({type:'session.output_transcript.delta',delta:'stale'})});msg({type:'session.closed'})")
        self.assertTrue(self.runjs('trialControl().disabled'));self.assertEqual(self.runjs('cards().length'),2)
        first=self.runjs('cards()[0].children[1].textContent');second=self.runjs('cards()[1].children[1].textContent')
        self.assertIn('bit',first);self.assertIn('Player: trialSecret one\nHost: Hello!',first);self.assertNotIn('Second',first)
        self.assertTrue(self.runjs('cards()[0].children[1].hidden'));self.runjs('cards()[0].children[0].onclick()');self.assertFalse(self.runjs('cards()[0].children[1].hidden'))
        self.assertIn('party',second);self.assertIn('Player: Second',second);self.assertNotIn('trialSecret',second);self.assertNotIn('stale',second)
        self.assertTrue(self.runjs("requests.filter(b=>b?.sdp).slice(1).every(b=>!b.record_call&&!b.debug_call)"))
        self.assertNotIn('trialSecret',self.runjs('JSON.stringify([requests,sent,events])'));self.assertEqual(self.runjs('urls.length'),0)
        self.runjs('cards()[0].children[2].onclick()');self.assertEqual(self.runjs('urls[0].text'),first);self.assertIn('Partial',first)
        self.assertEqual(self.runjs('downloads[0].join()'),'arcade-trial-1.txt,blob:trial');self.runjs('Object.values(timers).find(t=>t.ms===1000).f()');self.assertEqual(self.runjs('revoked.length'),1)
        self.runjs('cards()[0].children[3].onclick()');self.assertFalse(self.runjs('trialControl().disabled'));self.assertEqual(self.runjs('cards().length'),1)
        self.runjs('ArcadeLive.toggle()');self.runjs("msg({type:'session.started'});delta('input','ordinary again');listeners.pagehide()")
        self.assertEqual(self.runjs('cards().length'),0)
        self.assertEqual(self.runjs('requests.filter(b=>b?.record_call).length'),2)
    def test_trial_caps_and_failed_mic(self):
        self.runjs('pending=true;trialControl().onclick();ArcadeLive.hangup();resolveMic()');self.assertTrue(self.runjs('cards()[0].children[2].disabled'))
        self.runjs('pending=false;trialControl().onclick()');self.runjs("msg({type:'session.started'});delta('input','x'.repeat(18000));delta('output','later');ArcadeLive.hangup()")
        body=self.runjs('cards()[1].children[1].textContent');self.assertEqual(body.count('x'),16000);self.assertIn('limit reached',body);self.assertNotIn('Host: later',body)
        self.runjs('cards()[0].children[3].onclick();trialControl().onclick()');self.runjs("msg({type:'session.started'});for(let i=0;i<124;i++)delta(i%2?'output':'input','word');ArcadeLive.hangup()")
        body=self.runjs('cards()[1].children[1].textContent');self.assertEqual(body.count(': word'),100);self.assertIn('limit reached',body);self.runjs('listeners.pagehide()')
        self.assertEqual(self.runjs('cards().length'),0);self.assertEqual(self.runjs('downloads.length'),0)
    def test_tools(self):
        self.start();self.runjs("msg({type:'session.started'});backend(['cabinet_context','search_games','pause'])")
        self.assertEqual(self.runjs('sent.map(e=>e.type).join()'),'response.item.create,response.item.create,response.item.create,response.create')
        self.assertEqual(self.runjs('ops.join()'),'realtime/connect,voice/search'); self.assertIn('Asteroids',self.runjs('sent[0].item.output'));self.assertIn('Asteroids',self.runjs('sent[1].item.output'));self.assertIn('Unavailable',self.runjs('sent[2].item.output'))

    def test_shelf_ready_ids_and_more_results(self):
        self.start();self.runjs("msg({type:'session.started'});delta('input','Show me games');const shown=[];window.ArcadeShow={shelf:async ids=>(shown.push(ids),{ids}),focus:async id=>(shown.push(id),{selected:id})}; ArcadeView.game=id=>id==='missing'?null:{id,playable:id!=='catalog'}")
        for ids in ('[]',"['missing']","['a','a']","['a','catalog']",'Array(13).fill(0)'):
            self.runjs("backend(['show_collection'],'bad',{ids:"+ids+"})")
        self.assertEqual(self.runjs('shown.length'),0)
        self.runjs("backend(['show_collection'],'ok',{ids:['a','b']})");self.runjs("backend(['show_game'],'ok2',{id:'b'})")
        self.assertEqual(self.runjs('JSON.stringify(shown)'), '[["a","b"],"b"]')
        self.runjs("backend(['search_games']);");self.runjs("view.selected='new';backend(['search_games'],'next',{query:'aster',more:true})")
        self.assertTrue(self.runjs("requests.some(r=>r?.limit===12&&r.exclude[0]==='asteroid'&&r.selected==='asteroid')"))

    def test_find_and_show_binds_results_to_confirmed_shelf(self):
        self.start();self.runjs("msg({type:'session.started'});delta('input','Show me those');const shown=[];window.ArcadeShow={shelf:async ids=>(shown.push(ids),{ids,count:ids.length})};")
        self.runjs("backend(['find_and_show'],'ok',{query:'aster'})")
        self.assertEqual(self.runjs('shown.join()'),'asteroid');self.assertTrue(self.runjs('JSON.parse(sent.at(-2).item.output).shown'))
        self.runjs("backend(['find_and_show'],'empty',{query:'no match'})")
        self.assertEqual(self.runjs('shown.length'),1);self.assertFalse(self.runjs('JSON.parse(sent.at(-2).item.output).shown'))

    def test_show_all_requires_confirmed_receipt_not_specific_phrasing(self):
        self.start()
        self.runjs("msg({type:'session.started'});let allCalls=0, receipt={filtered:true,count:12};window.ArcadeShow={all:async current=>{if(current())allCalls++;return receipt}};delta('input','I want the whole thing back');backend(['show_all_games'],'no',{})")
        self.assertEqual(self.runjs('allCalls'),1)
        self.runjs("delta('output','Okay');delta('input','Show all games');backend(['show_all_games'],'yes',{})")
        self.assertFalse(self.runjs('JSON.parse(sent.at(-2).item.output).shown'))
        self.runjs("receipt={filtered:false,count:409,visibleCount:7};backend(['show_all_games'],'all',{})")
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')), {'shown':True,'filtered':False,'count':409,'visibleCount':7})

    def all_match_fixture(self):
        self.start()
        self.runjs('''msg({type:'session.started'});
          const query='two person platformer games', args={query,all:true,more:false,playable_only:false};
          const oldApi=CabinetKit.api, pages=[], displays=[], ids=Array.from({length:600},(_,i)=>'match-'+i);
          let hold=false, release, mutate=page=>page;
          ArcadeView.game=id=>({id,playable:id!=='match-599'});
          window.ArcadeShow={intent:0,shelf:async(keys,current,{playable_total,catalog_only_total})=>{
            if(current())displays.push(keys);
            return {filtered:true,count:keys.length,playable_total,catalog_only_total,ids:keys};
          }};
          CabinetKit.api=async(op,b)=>{
            if(op!=='voice/search')return oldApi(op,b);
            pages.push(b);if(!b.ids_only)return {matches:[{id:'match-0'}]};
            if(hold&&b.offset)await new Promise(r=>release=r);
            const end=b.offset+b.limit;
            return mutate({ids:ids.slice(b.offset,end),offset:b.offset,next_offset:end<ids.length?end:null,
              total:ids.length,playable_total:599,catalog_only_total:1});
          };''')

    def test_all_filtered_matches_follow_cursor_and_return_only_counts(self):
        self.all_match_fixture()
        self.runjs("hold=true;delta('input','Could you show me all the two person platformer games please?');backend(['find_and_show'],'all',args)")
        self.assertEqual(self.runjs('displays.length'),0)
        pages=json.loads(self.runjs('JSON.stringify(pages)'))
        request=dict(query='two person platformer games',selected='asteroid',exclude=[],playable_only=False,ids_only=True,limit=512)
        self.assertEqual(pages,[dict(request,offset=0),dict(request,offset=512)])
        self.runjs('release()')
        self.assertTrue(self.runjs("displays.length===1&&displays[0].every((id,i)=>id===ids[i])&&displays[0].length===600"))
        self.assertEqual(json.loads(self.runjs('sent.at(-2).item.output')),dict(total=600,playable_total=599,catalog_only_total=1,shown=True,has_more=False,display=dict(filtered=True,count=600)))

    def test_failed_or_superseded_full_match_load_never_replaces_shelf(self):
        self.all_match_fixture()
        self.runjs("delta('input','Show all two-person platformers');mutate=p=>p.offset?{...p,ids:[ids[0],...p.ids.slice(1)]}:p;backend(['find_and_show'],'duplicate',args)")
        self.assertFalse(json.loads(self.runjs('sent.at(-2).item.output'))['shown'])
        self.runjs("mutate=p=>p;hold=true;backend(['find_and_show'],'stale',args)")
        self.runjs('ArcadeShow.intent++;release()')
        self.assertEqual(self.runjs('displays.length'),0)
        self.assertIn('superseded',self.runjs('sent.at(-2).item.output'))

    def test_full_match_request_rejects_conflicting_pagination_and_reuses_prior_query_anchor(self):
        self.all_match_fixture()
        self.runjs("delta('input','Show all games');backend(['find_and_show'],'library',{...args,more:true})")
        self.assertEqual(self.runjs('pages.length'),0)
        self.runjs("backend(['search_games'],'catalog',{query})")
        self.runjs("view.selected='match-0';delta('output','Here are a few');delta('input','Show them all');backend(['find_and_show'],'followup',{...args,query:query.toUpperCase()})")
        self.assertTrue(self.runjs("pages.slice(1).every(p=>p.query===query&&p.selected==='asteroid')&&displays.length===1"))

    def test_search_totals_keep_a_stable_backend_offset(self):
        self.start()
        self.runjs("msg({type:'session.started'});const originalApi=CabinetKit.api, searchRequests=[];CabinetKit.api=(op,b)=>{if(op!=='voice/search')return originalApi(op,b);searchRequests.push(b);const games=Array.from({length:121},(_,i)=>({id:'g'+i})).filter(g=>!b.exclude.includes(g.id));const offset=b.offset||0,end=offset+b.limit;return {matches:games.slice(offset,end),total:games.length,offset,next_offset:end<games.length?end:null}};")
        ids=[]
        for page in range(11):
            self.runjs(f"backend(['search_games'],'page{page}',{{query:'space',more:{str(page>0).lower()}}})")
            receipt=json.loads(self.runjs('sent.at(-2).item.output'))
            self.assertEqual(receipt['total'],121)
            self.assertEqual(receipt['has_more'],page<10)
            ids.extend(g['id'] for g in receipt['matches'])
        self.assertEqual(ids,[f'g{i}' for i in range(121)])
        self.assertEqual(self.runjs('searchRequests[9].offset'),108)
        self.assertTrue(self.runjs('searchRequests.every(p=>p.exclude.length===0)'))
        self.runjs("backend(['search_games'],'done',{query:'space',more:true})")
        self.assertEqual(self.runjs('searchRequests.length'),11)

    def test_activity_tracks_overlapping_pending_work_and_speech(self):
        self.start();self.assertEqual(self.runjs('document.body.dataset.activity'),'working')
        self.runjs("msg({type:'session.started'});const oldApi=CabinetKit.api, resolveSearch=[];CabinetKit.api=(op,b)=>op==='voice/search'?new Promise(r=>resolveSearch.push(r)):oldApi(op,b);backend(['search_games'],'one');backend(['search_games'],'two')")
        self.assertEqual(self.runjs('document.body.dataset.activity'),'working')
        self.runjs("delta('output','Speaking');resolveSearch[1]({matches:[{id:'second'}]})")
        self.assertEqual(self.runjs('document.body.dataset.activity'),'speak')
        self.runjs("Object.values(timers).find(t=>t.ms===1600).f()")
        self.assertEqual(self.runjs('document.body.dataset.activity'),'working')
        self.runjs("resolveSearch[0]({matches:[{id:'first'}]})")
        self.assertEqual(self.runjs('document.body.dataset.activity'),'listen')

    def test_late_search_cannot_take_over_manual_navigation(self):
        self.start();self.runjs("msg({type:'session.started'});delta('input','Show me games');const originalApi=CabinetKit.api;let resolveSearch,shown=0;window.ArcadeShow={intent:5,shelf:async()=>{shown++}};CabinetKit.api=(op,b)=>op==='voice/search'?new Promise(r=>resolveSearch=r):originalApi(op,b);backend(['find_and_show'],'late',{query:'aster'});")
        self.runjs("ArcadeShow.intent++;resolveSearch({matches:[{id:'asteroid',title:'Asteroids'}]});")
        self.assertEqual(self.runjs('shown'),0)
        self.assertIn('superseded',self.runjs('sent.at(-2).item.output'))

    def test_expired_voice_action_request_does_not_dispatch(self):
        self.runjs('let clock=0;window.performance={now:()=>clock};panel.children[3].onclick()');self.start()
        self.runjs("msg({type:'session.started'});ArcadeLive.onGameState({playing:true,gameRun:'one',gameAssistReady:true});delta('input','Pause the game');clock=10001;backend(['game_assist'],'late',{action:'pause'});")
        self.assertFalse(self.runjs("requests.some(b=>b?.action==='pause')"))

    def test_voice_switch_requires_known_different_host_and_readiness(self):
        self.start();self.runjs("msg({type:'session.started'});const switched=[];window.ArcadeShow={switchHost:async key=>(switched.push(key),true)};backend(['switch_host'],'unknown',{key:'desktop'});backend(['switch_host'],'same',{key:'bit'})")
        self.assertEqual(self.runjs('switched.length'),0)
        self.runjs("delta('input','How about the trail guide instead?');backend(['switch_host'],'switch',{key:'party'})")
        self.assertEqual(self.runjs('switched.join()'),'party')
        self.assertIn('not confirmed',self.runjs('sent.at(-2).item.output'))

    def test_voice_switch_stops_old_mic_before_opening_successor_and_waits_for_ready(self):
        self.start()
        self.runjs("msg({type:'session.started'});const oldMic=navigator.mediaDevices.getUserMedia;let stoppedAtCapture; navigator.mediaDevices.getUserMedia=opts=>{stoppedAtCapture=stops;return oldMic(opts)};window.ArcadeShow={switchHost:async(key,current)=>{if(!current())return false;const commit=ArcadeLive.prepareHostSwitch();document.body.dataset.host=key;commit(key);ArcadeLive.onGameState({character:key,playing:false});return true}};delta('input','Can you switch me over to Raster?');backend(['switch_host'],'switch',{key:'raster'})")
        self.assertEqual(self.runjs('stoppedAtCapture'),1)
        self.assertEqual(self.runjs('captures'),2)
        self.assertTrue(self.runjs("requests.filter(r=>r?.sdp).at(-1).character==='raster' && !requests.some(r=>r?.continuity)"))
        self.assertIn('Connecting',self.runjs('els.notice.textContent'))
        self.assertEqual(self.runjs('sent.at(-1).type'),'session.close')
        self.runjs("msg({type:'session.started'})")
        self.assertIn('Raster connected',self.runjs('els.notice.textContent'))
        self.assertEqual(self.runjs('sent.at(-1).type'),'session.close')

    def test_failed_successor_keeps_the_new_panel_host_but_mic_off(self):
        self.start()
        self.runjs("msg({type:'session.started'});const commit=ArcadeLive.prepareHostSwitch();document.body.dataset.host='party';signalError='Fixture denied';commit('party');ArcadeLive.onGameState({character:'party',playing:false})")
        self.assertFalse(self.runjs('ArcadeLive.active'))
        self.assertEqual(self.runjs('stops'),2)
        self.assertEqual(self.runjs('document.body.dataset.host'),'party')
        self.assertIn('Fixture denied',self.runjs('els.notice.textContent'))
        self.assertNotIn('connected',self.runjs('els.notice.textContent'))

    def test_switch_uses_structured_target_deduplicates_and_guards_late_dispatch(self):
        self.start();self.runjs("msg({type:'session.started'});const switched=[];window.ArcadeShow={switchHost:async (key,current)=>(switched.push([key,current]),true)};delta('input','Give me the late-night presenter instead');backend(['switch_host'],'case',{key:'raster'});backend(['switch_host'],'case',{key:'raster'})")
        self.assertEqual(self.runjs('switched.map(x=>x[0]).join()'),'raster')
        self.assertTrue(self.runjs('switched[0][1]()'))
        self.runjs("delta('input','Wait');")
        self.assertFalse(self.runjs('switched[0][1]()'))

    def test_completed_tool_batch_is_not_replayed(self):
        self.start();self.runjs("msg({type:'session.started'});backend(['search_games'],'same');backend(['search_games'],'same')")
        self.assertEqual(self.runjs("ops.filter(op=>op==='voice/search').length"),1)
        self.assertEqual(self.runjs("sent.filter(e=>e.type==='response.create').length"),1)

    def test_tool_opt_out_and_activity(self):
        self.runjs('panel.children[11].onclick()');self.start()
        self.assertTrue(self.runjs('requests.some(b=>b?.tools_enabled===false)'))
        self.runjs("msg({type:'session.started'});backend(['search_games'])");self.runjs("els.reply.scrollHeight=500;delta('output','OK')")
        self.assertEqual(self.runjs('document.body.dataset.activity'),'speak');self.assertEqual(self.runjs('els.reply.scrollTop'),500)
        self.runjs('ArcadeLive.hangup();panel.children[11].onclick()');self.start();self.runjs("msg({type:'session.started'});delta('input','no ');delta('input','tools');backend(['search_games'])")
        self.assertNotIn('voice/search',self.runjs('ops.join()'));self.runjs('ArcadeLive.hangup()');self.assertEqual(self.runjs('document.body.dataset.activity'),'idle')

    def test_deliberate_switch_and_private_boundary(self):
        self.runjs("panel.children[10].onclick();ArcadeLive.prepareHostSwitch()('party')");self.assertEqual(self.runjs('captures'),0)
        self.start();self.runjs("msg({type:'session.started'});delta('input','trail '.repeat(60));const commit=ArcadeLive.prepareHostSwitch();document.body.dataset.host='party';commit('party')")
        self.assertEqual(self.runjs('captures'),2);self.assertTrue(self.runjs("requests.some(r=>r?.character==='party'&&r?.continuity==='Player: '+'trail '.repeat(60).trim())"))
        self.runjs("ArcadeLive.hangup(); panel.children[10].onclick(); panel.children[9].onclick()");self.runjs("msg({type:'session.started'});delta('input','privateHistory');const next=ArcadeLive.prepareHostSwitch();document.body.dataset.host='bit';next('bit')")
        self.assertEqual(self.runjs('captures'),4);self.assertNotIn('privateHistory',self.runjs('JSON.stringify(requests)'))
        self.runjs("msg({type:'session.started'});const stale=ArcadeLive.prepareHostSwitch(); ArcadeLive.hangup(); document.body.dataset.host='raster';stale('raster')")
        self.assertEqual(self.runjs('captures'),4);self.assertEqual(self.runjs('prefs.voiceMode'),'private')

    def test_private_continuity_shares_both_roles_only_when_enabled(self):
        self.runjs("panel.children[9].onclick()");self.runjs("msg({type:'session.started'});delta('input','before consent');panel.children[10].onclick();delta('input','same quest');delta('output','Try Gauntlet');const finish=ArcadeLive.prepareHostSwitch();document.body.dataset.host='party';finish('party')")
        self.assertEqual(self.runjs("requests.find(r=>r?.continuity).continuity"),'Player: same quest | Host: Try Gauntlet')

    def test_opted_in_switch_drops_bare_routing_turn_and_reports_handoff(self):
        self.runjs('panel.children[10].onclick()');self.start()
        self.runjs("msg({type:'session.started'});delta('input','Can we keep talking about Gauntlet?');delta('output','Of course.');delta('input','Switch to Scout');const finish=ArcadeLive.prepareHostSwitch();document.body.dataset.host='party';finish('party')")
        self.assertEqual(self.runjs("requests.find(r=>r?.continuity).continuity"),'Player: Can we keep talking about Gauntlet? | Host: Of course.')
        self.runjs("msg({type:'session.started'})")
        self.assertIn('short handoff shared',self.runjs('panel.children[4].textContent'))
        self.assertFalse(self.runjs('requests.some(r=>r?.debug_call)||!!traces.length'))

    def test_manual_switch_does_not_reenable_opted_out_tools(self):
        self.start();self.runjs("msg({type:'session.started'});delta('input','no tools');const finish=ArcadeLive.prepareHostSwitch();document.body.dataset.host='party';finish('party')")
        self.assertTrue(self.runjs("requests.some(r=>r?.character==='party'&&r.tools_enabled===false)"))
        self.runjs("msg({type:'session.started'});backend(['search_games']);ArcadeLive.hangup();ArcadeLive.toggle()")
        self.assertNotIn('voice/search',self.runjs('ops.join()'))
        self.assertTrue(self.runjs("requests.filter(r=>r?.character==='party').at(-1).tools_enabled"))

    def test_debug_trace_roundtrip(self):
        self.assertIn('six hours',self.runjs('panel.children[1].textContent'))
        self.diagnostics();self.runjs("view.selected='other';msg({type:'session.started',session:{client_secret:'HIDDEN'}});delta('input','hi');delta('output','welcome');msg({type:'response.audio.delta',delta:'SECRET_AUDIO'});backend(['search_games'])")
        self.runjs("delta('input','token: sk-test-123456');ArcadeLive.hangup()")
        payload=self.runjs('JSON.stringify(traced())')
        for value in ('welcome','"hi"','context.initial','other','tool.call','aster','tool.result','Asteroids','hangup','elapsed_ms'):
            self.assertIn(value,payload)
        for value in ('HIDDEN','SECRET_AUDIO','sk-test','offer','USB mic','"sdp"'): self.assertNotIn(value,payload)
        self.assertTrue(self.runjs('const cid=requests.find(b=>b?.debug_call).debug_call; /^[a-zA-Z0-9_-]{8,64}$/.test(cid)&&traces.every(t=>t.call_id===cid)&&traced().every((e,i)=>e.seq===i+1)'))

    def test_private_mode_survives_shortcut_reconnect(self):
        self.runjs('panel.children[9].onclick()'); self.runjs("msg({type:'session.started'});delta('input','private words');ArcadeLive.hangup();ArcadeLive.toggle()")
        self.runjs("msg({type:'session.started'});delta('output','private reply');ArcadeLive.hangup()")
        self.assertFalse(self.runjs('requests.some(b=>b?.debug_call||b?.record_call)||!!traces.length||!!saved.length||!!cards().length'))
        self.assertEqual(self.runjs("requests.filter(b=>b?.sdp).map(b=>b.call_mode).join()"),'private,private')
        for caption in ('private words','private reply'):
            self.assertNotIn(caption,self.runjs('JSON.stringify(requests)'))
        self.assertEqual(self.runjs('els.reply.textContent'),'')

    def test_trace_backpressure_does_not_block_voice(self):
        self.runjs('holdTrace=true;failTrace=true');self.diagnostics();self.runjs("msg({type:'session.started'});for(let i=0;i<300;i++)delta('output','words ');ArcadeLive.hangup()")
        self.assertFalse(self.runjs('ArcadeLive.active'));self.assertEqual(self.runjs('traces.length'),1)
        self.runjs('holdTrace=false;resumeTrace()'); self.assertTrue(self.runjs('traces[1].events[0].lost_before>170 && traced().some(e=>e.reason===\'hangup\')'))
        self.assertTrue(self.runjs('traces.every(t=>t.events.length<=4)&&traced().every((e,i,a)=>!i||e.seq>a[i-1].seq)'))

if __name__=='__main__': unittest.main()
