"""Exercise the production fallback script with a QuickJS DOM/API fixture, no devices."""
import unittest
from pathlib import Path
try:
    import quickjs
except ImportError:
    quickjs = None

SOURCE = (Path(__file__).parent / 'web' / 'native-voice.js').read_text(encoding='utf8')
MOCK = '''
const window=globalThis, online=true, closed=false, playing=false, busy=false;
const events=[], calls=[], timers=[];
function target(tagName) { return {tagName, value:'',classList:{add(){},remove(){}},setPointerCapture(){},
 addEventListener(type,f,cap){events.push([this,type,f,cap])}} }
window.addEventListener=target().addEventListener;
const els=Object.fromEntries(['mic','question','ptt','notice'].map(k=>[k,target(k==='ptt'?'BUTTON':'INPUT')]));
const document=Object.assign(target(),{getElementById:k=>els[k],hasFocus:()=>true,querySelector:()=>null});
function fire(t,type,extra={}){let stopped=false; const e={target:t,isTrusted:true,isPrimary:true,button:0,pointerId:1,key:'v',
 preventDefault(){},stopImmediatePropagation(){stopped=true},...extra};
 for(const [owner,name,f] of events){if(t===owner&&name===type){f(e);if(stopped) break}}return stopped}
let state={available:true,listening:false,text:'stale draft'}, pauseStart=false, ack, ok=true;
const AbortSignal={timeout(){}}; const setTimeout=f=>timers.push(f);
async function fetch(url,opts){const op=url.split('/').pop(); calls.push([op,opts]);
 if(op==='start'){state={available:true,listening:true,ready:false};if(pauseStart)await new Promise(r=>ack=r)}
 if(op==='stop')state={available:true,listening:false,text:'test draft'};
 return {ok,json:()=>({...state})}}
function tick(){timers.splice(0).forEach(f=>f())}
'''

@unittest.skipUnless(quickjs, 'QuickJS test engine not installed')
class VoiceUI(unittest.TestCase):
    def boot(self, before=''):
        self.ctx = quickjs.Context()
        self.runjs(MOCK + before + '\n' + SOURCE)

    def runjs(self, script):
        value = self.ctx.eval(script)
        while self.ctx.execute_pending_job(): pass
        return value

    def test_start_requires_trusted_opt_in_and_hold(self):
        self.boot()
        self.runjs("fire(els.ptt,'pointerdown');els.mic.checked=true;fire(els.ptt,'pointerdown',{isTrusted:false});fire(window,'keydown',{repeat:true})")
        self.assertEqual(self.runjs('calls.length'), 0)
        self.runjs("fire(els.ptt,'pointerdown');fire(els.ptt,'pointerup')")
        self.assertEqual(self.runjs("calls.map(c=>c[0]).join()"), 'status')

    def test_release_review_and_send(self):
        self.boot('els.mic.checked=true;')
        self.assertTrue(self.runjs("fire(window,'keydown')"))
        self.assertNotIn('Speak now', self.runjs('els.notice.textContent'))
        self.runjs('state.ready=true;tick()')
        self.assertIn('Speak now', self.runjs('els.notice.textContent'))
        self.runjs("fire(window,'keyup');tick()")
        self.assertEqual(self.runjs('els.question.value'), 'test draft')
        self.assertTrue(self.runjs("calls.every(([op,o])=>o.cache==='no-store' && o.headers['X-Cabinet']==='1' && (op==='status'?o.method==='GET':o.method==='POST'&&o.body==='{}'))"))
        self.assertEqual(self.runjs("calls.map(c=>c[0]).join()"), 'status,start,status,stop,status')

    def test_cancel_while_start_reply_in_flight(self):
        self.boot('els.mic.checked=true;pauseStart=true;')
        self.runjs("fire(els.ptt,'pointerdown')")
        self.runjs("fire(window,'blur');els.mic.checked=false;fire(els.mic,'change');ack()")
        self.runjs('tick()')
        self.assertEqual(self.runjs("calls.map(c=>c[0]).join()"), 'status,start,stop,status')
        self.assertEqual(self.runjs('els.question.value'), '')

    def test_browser_local_keeps_ownership(self):
        self.boot("class R{}; R.prototype.processLocally=false;R.available=async()=> 'available';window.SpeechRecognition=R;els.mic.checked=true;")
        self.assertFalse(self.runjs("fire(els.ptt,'pointerdown')"))
        self.assertFalse(self.runjs("fire(window,'keydown')"))
        self.assertEqual(self.runjs('calls.length'), 0)

    def test_no_stealing_input_or_another_session(self):
        self.boot('els.mic.checked=true;state.listening=true;')
        self.assertFalse(self.runjs("fire(window,'keydown',{target:els.question})"))
        self.runjs("fire(els.ptt,'pointerdown');")
        self.assertEqual(self.runjs("calls.map(c=>c[0]).join()"), 'status')
        self.assertEqual(self.runjs('els.question.value'), '')

if __name__ == '__main__': unittest.main()
