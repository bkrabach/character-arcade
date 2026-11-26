// Native fallback for the playfield only. Browser dictation stays in main.js.
(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const mic = el('mic'), hold = el('ptt'), draft = el('question');
  const tell = message => { el('notice').textContent = message; };
  let browserLocal = false, session = null;
  // Capability discovery neither opens a microphone nor downloads a language pack.
  const R = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (R && 'processLocally' in R.prototype && typeof R.available === 'function') {
    Promise.resolve().then(() => R.available({langs:['en-US'], processLocally:true}))
      .then(result => { browserLocal = result === 'available'; }).catch(() => {});
  }
  async function request(op) {
    const post = op !== 'status';
    const res = await fetch('/api/voice/' + op, {
      method: post ? 'POST' : 'GET', cache:'no-store', credentials:'same-origin',
      headers:{'X-Cabinet':'1', ...(post ? {'Content-Type':'application/json'} : {})},
      ...(post ? {body:'{}', keepalive:op === 'stop'} : {}), signal:AbortSignal.timeout(4000)
    });
    if (!res.ok) throw Error('Voice unavailable');
    return res.json();
  }
  const allowed = () => mic.checked && !document.hidden && document.hasFocus() &&
    !document.querySelector('dialog[open]') && online && !closed && !busy && !playing;
  function release(discard = false) {
    const s = session;
    if (!s) return;
    s.discard ||= discard;
    s.released = true;
    hold.classList.remove('active');
    if (!s.sent || s.stop) return;
    s.stop = request('stop').catch(() => null);
    tell(discard ? 'Dictation cancelled' : 'Finishing local dictation…');
  }
  async function begin(source) {
    if (session) return;
    if (!mic.checked) { tell('Enable push-to-talk in Setup first'); return; }
    if (!allowed()) return;
    const s = session = {source, original:draft.value};
    tell('Preparing local microphone · keep holding');
    try {
      let state = await request('status');
      if (s.released || !allowed()) { tell('Dictation cancelled'); return; }
      if (!state.available || state.listening) { tell('Local microphone unavailable or busy · type instead'); return; }
      s.submitted = true;
      state = await request('start');
      s.sent = true;
      if (s.released) release(s.discard);
      const deadline = Date.now() + 24000;
      while (state.listening) {
        if (!allowed()) release(true);
        if (!s.released && state.ready) {
          hold.classList.add('active'); tell('Speak now · release to finish');
        }
        if (Date.now() >= deadline) throw Error('Voice timeout');
        await new Promise(resolve => setTimeout(resolve, 150));
        state = await request('status');
      }
      if (s.stop) await s.stop;
      if (s.discard || !allowed() || draft.value !== s.original) return;
      if (state.text) {
        draft.value = String(state.text).slice(0, 500); tell('Draft only · review and Send');
      } else tell(state.error || 'No speech recognized · hold and try again');
    } catch {
      // Start may have reached the server even if its reply was lost. Never replay it.
      if (s.submitted && !s.stop) await request('stop').catch(() => {});
      tell('Local dictation unavailable · type instead');
    } finally { hold.classList.remove('active'); session = null; }
  }
  const suppress = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  const native = () => session || !browserLocal;
  hold.addEventListener('pointerdown', e => {
    if (!native()) return;
    suppress(e);
    if (!e.isTrusted || !e.isPrimary || e.button !== 0) return;
    hold.setPointerCapture(e.pointerId); begin(e.pointerId);
  }, true);
  for (const type of ['pointerup','pointercancel','lostpointercapture']) {
    hold.addEventListener(type, e => {
      if (!native()) return;
      suppress(e);
      if (session?.source === e.pointerId && !session.released) release(type !== 'pointerup');
    }, true);
  }
  window.addEventListener('keydown', e => {
    if (!native() || e.ctrlKey || e.metaKey || e.altKey || document.querySelector('dialog[open]')) return;
    const key = e.key.toLowerCase();
    if (!(key === 'v' || (e.target === hold && [' ', 'enter'].includes(key))) ||
        e.target.isContentEditable || ['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName)) return;
    suppress(e); if (e.isTrusted && !e.repeat) begin(key);
  }, true);
  window.addEventListener('keyup', e => {
    const key = e.key.toLowerCase();
    if (session?.source === key) { suppress(e); release(); }
  }, true);
  mic.addEventListener('change', () => { if (!mic.checked) release(true); });
  window.addEventListener('blur', () => release(true));
  window.addEventListener('pagehide', () => release(true));
  document.addEventListener('visibilitychange', () => { if (document.hidden) release(true); });
})();
