"""Exercise the production screenshot flow with mock browser sources only."""
import json
import unittest
from pathlib import Path

try:
    import quickjs
except ImportError:
    quickjs = None

MOCK = '''
const window = globalThis;
window.top = window;
window.isSecureContext = true;
window.addEventListener = () => {};
window.crypto = {randomUUID: () => 'mock-doc-only'};
const location = {origin: 'http://127.0.0.1:8011'};
const els = {}, events = [], requests = [];
for (const name of ['feedbackCapture', 'feedbackCaptureAllow', 'feedbackCaptureCancel', 'notice']) {
  els[name] = {open: false, listeners: {}, addEventListener(k, fn) {this.listeners[k] = fn;},
    showModal() {this.open = true;}, close() {this.open = false; this.listeners.close();}};
}
const document = {body: {}, getElementById: k => els[k], createElement: k => ({
  getContext: () => ({drawImage() {events.push('draw');}}),
  toDataURL: () => 'data:image/png;base64,cG5n'
})};
let config, options, stops = 0, apiResult = {
  id: 'item-1', op: 'attach', image_id: 'image-1', source: {call_id: 'call-1', seq: 42}
};
let surface = 'browser', origin = location.origin, handle = 'arcade-feedback-mock-doc-only', mode;
let current = true, resumePicker;
const activeListeners = {};
const track = {
  kind: 'video', readyState: 'live',
  getSettings: () => ({displaySurface: surface}),
  getCaptureHandle: () => handle ? {handle, origin} : null,
  addEventListener(k, fn) {activeListeners[k] = fn;},
  removeEventListener(k) {delete activeListeners[k];},
  async restrictTo(target) {events.push('restrict'); if (target !== document.body || mode === 'restrictFailure') throw Error();},
  stop() {events.push('stop'); stops++; this.readyState = 'ended';}
};
const extra = {kind: 'audio', stop() {stops++;}};
const navigator = {userActivation: {isActive: true}, mediaDevices: {
  setCaptureHandleConfig(c) {config = c;},
  async getDisplayMedia(o) {
    options = o; events.push('picker');
    if (mode === 'denied') throw {name: 'NotAllowedError'};
    if (mode === 'holdPicker') await new Promise(resolve => {resumePicker = resolve;});
    return {getTracks: () => mode === 'audio' ? [track, extra] : [track]};
  }
}};
let frameTimer;
const setTimeout = cb => (frameTimer = cb, 1), clearTimeout = () => {frameTimer = null;};
window.RestrictionTarget = {fromElement: async e => e};
let resumeFrame;
window.ImageCapture = class {
  async grabFrame() {
    events.push('frame');
    if (mode === 'hold') await new Promise(resolve => {resumeFrame = resolve;});
    return {width: 800, height: 600, close() {events.push('close');}};
  }
};
const CabinetKit = {async api(path, body) {events.push('post'); requests.push({path, body}); return apiResult;}};
const fields = {id: 'item-1', call_id: 'call-1', seq: 42, request_id: 'tool-1'};
const offer = () => ArcadeFeedbackCapture.request(fields, () => current).status;
const click = (trusted = true) => els.feedbackCaptureAllow.listeners.click({isTrusted: trusted});
'''


@unittest.skipUnless(quickjs, 'QuickJS required for browser mocks')
class FeedbackCaptureUI(unittest.TestCase):
    def setUp(self):
        self.reset()

    def reset(self, before_script=''):
        self.js = quickjs.Context()
        self.js.eval(MOCK)
        self.js.eval(before_script)
        self.js.eval((Path(__file__).parent / 'web' / 'feedback_capture.js').read_text(encoding='utf-8'))

    def run_js(self, code):
        result = self.js.eval(code)
        while self.js.execute_pending_job():
            pass
        return result

    def test_one_verified_frame_and_provenance(self):
        self.assertEqual(self.run_js('offer()'), 'awaiting_user')
        self.assertEqual(self.run_js('offer()'), 'busy')
        self.run_js('click(false); navigator.userActivation.isActive = false; click();')
        self.assertEqual(self.run_js('events.length'), 0)
        self.run_js('navigator.userActivation.isActive = true; click();')
        self.assertEqual(self.run_js('events.join()'), 'picker,restrict,frame,stop,draw,close,post')
        self.assertIn('attached to feedback', self.run_js('els.notice.textContent'))
        self.assertTrue(self.run_js('options.audio === false && options.surfaceSwitching === "exclude"'))
        self.assertTrue(self.run_js('config.exposeOrigin && config.permittedOrigins.join() === location.origin'))
        self.assertEqual(json.loads(self.run_js('JSON.stringify(requests[0])')), {
            'path': 'feedback', 'body': {'op': 'attach', 'id': 'item-1', 'call_id': 'call-1',
                                         'seq': 42, 'request_id': 'tool-1', 'png': 'cG5n'},
        })

    def test_unverified_sources_are_stopped_without_reading_pixels(self):
        for source in ["surface = 'monitor'", "surface = 'window'", "origin = 'https://other.test'",
                       "handle = 'different-document'", 'handle = null', "mode = 'audio'"]:
            with self.subTest(source=source):
                self.reset()
                self.run_js(f'{source}; offer(); click();')
                self.assertEqual(self.run_js('stops'), 2 if "'audio'" in source else 1)
                self.assertEqual(self.run_js('requests.length'), 0)
                self.assertFalse(self.run_js("events.includes('frame')"))

    def test_fails_closed_if_capture_proof_or_restriction_unavailable(self):
        self.reset('delete navigator.mediaDevices.setCaptureHandleConfig;')
        self.assertEqual(self.run_js('offer()'), 'unavailable')
        self.assertEqual(self.run_js('events.length'), 0)
        self.reset()
        self.run_js("mode = 'restrictFailure'; offer(); click();")
        self.assertEqual(self.run_js('events.join()'), 'picker,restrict,stop')

    def test_source_change_or_timeout_discard_late_frame(self):
        for invalidate in ['activeListeners.capturehandlechange()', 'frameTimer()']:
            with self.subTest(invalidate=invalidate):
                self.reset()
                self.run_js("mode = 'hold'; offer(); click();")
                self.assertEqual(self.run_js('events.join()'), 'picker,restrict,frame')
                self.run_js(invalidate)
                self.assertEqual(self.run_js('stops'), 1)
                self.run_js('resumeFrame()')
                self.assertEqual(self.run_js('events.join()'), 'picker,restrict,frame,stop,close')

    def test_cancel_never_opens_picker(self):
        self.run_js('offer(); els.feedbackCaptureCancel.listeners.click(); click();')
        self.assertEqual(self.run_js('events.length'), 0)
        self.assertIn('cancelled', self.run_js('els.notice.textContent'))
        self.assertEqual(self.run_js('offer()'), 'awaiting_user')

    def test_picker_refusal_never_uploads_and_releases_prompt(self):
        self.assertEqual(self.run_js('offer()'), 'awaiting_user')
        self.run_js("mode = 'denied'; click();")
        self.assertEqual(self.run_js('events.join()'), 'picker')
        self.assertEqual(self.run_js('requests.length'), 0)
        self.assertIn('not shared', self.run_js('els.notice.textContent'))
        self.assertEqual(self.run_js('offer()'), 'awaiting_user')

    def test_requires_synchronous_boolean_freshness_guard(self):
        for guard, status in [('undefined', 'invalid_request'), ('true', 'invalid_request'),
                              ('() => false', 'stale_request'), ('() => 1', 'stale_request'),
                              ('async () => true', 'stale_request'),
                              ('() => {throw Error();}', 'stale_request')]:
            with self.subTest(guard=guard):
                self.assertEqual(self.run_js(f'ArcadeFeedbackCapture.request(fields, {guard}).status'), status)
                self.assertFalse(self.run_js('els.feedbackCapture.open'))
        self.assertEqual(self.run_js('events.length'), 0)

    def test_expired_prompt_does_not_open_picker(self):
        self.run_js('offer(); current = false; click();')
        self.assertEqual(self.run_js('events.length'), 0)
        self.assertFalse(self.run_js('els.feedbackCapture.open'))
        self.assertIn('expired', self.run_js('els.notice.textContent'))
        self.assertEqual(self.run_js('current = true; offer()'), 'awaiting_user')

    def test_expired_picker_result_stops_all_tracks_without_reading_pixels(self):
        self.run_js("mode = 'holdPicker'; offer(); click();")
        self.assertEqual(self.run_js('events.join()'), 'picker')
        self.run_js("current = false; mode = 'audio'; resumePicker();")
        self.assertEqual(self.run_js('events.join()'), 'picker,stop')
        self.assertEqual(self.run_js('stops'), 2)
        self.assertEqual(self.run_js('requests.length'), 0)
        self.assertIn('expired', self.run_js('els.notice.textContent'))

    def test_expired_frame_is_closed_not_drawn_or_uploaded(self):
        self.run_js("mode = 'hold'; offer(); click();")
        self.assertEqual(self.run_js('events.join()'), 'picker,restrict,frame')
        self.run_js('current = false; resumeFrame();')
        self.assertEqual(self.run_js('events.join()'), 'picker,restrict,frame,close,stop')
        self.assertEqual(self.run_js('requests.length'), 0)
        self.assertIn('expired', self.run_js('els.notice.textContent'))

    def test_expiry_during_encoding_prevents_upload(self):
        self.run_js("""const makeCanvas = document.createElement;
            document.createElement = (...args) => {
              const canvas = makeCanvas(...args), toDataURL = canvas.toDataURL;
              canvas.toDataURL = () => {current = false; return toDataURL();};
              return canvas;
            };
            offer(); click();""")
        self.assertEqual(self.run_js('events.join()'), 'picker,restrict,frame,stop,draw,close')
        self.assertEqual(self.run_js('requests.length'), 0)
        self.assertIn('expired', self.run_js('els.notice.textContent'))

    def test_unconfirmed_upload_does_not_retry(self):
        self.run_js('apiResult = {ok: false}; offer(); click();')
        self.assertEqual(self.run_js('requests.length'), 1)
        self.assertIn('not confirmed', self.run_js('els.notice.textContent'))
