/* OpenAI Live WebRTC. Local settings only on load; no mic, provider or audio context. */
(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const make = (tag, text) => Object.assign(document.createElement(tag), {textContent:text || ''});
  const panel = make('section'), controls = make('button'), keep = make('button');
  const status = make('p'), devices = make('p'), meter = make('meter'), audio = make('audio');
  panel.id = 'liveVoice'; controls.id = 'liveConnect'; keep.id = 'liveKeep';
  controls.type = keep.type = 'button'; status.setAttribute('role','status');
  meter.min = 0; meter.max = 1; meter.setAttribute('aria-label','Live microphone level');
  audio.autoplay = true; audio.hidden = true; audio.volume = .75;
  const note = make('p','Talk shares live microphone audio and menu information with OpenAI. Normal calls save machine captions on this cabinet, not audio. If gameplay image sharing is on, the host can share one emulator frame with OpenAI when you ask it to look at a running game; never the desktop. Local screenshots and feedback attachments are separate. Requested feedback summaries may be spoken through OpenAI. Optional technical diagnostics remain separate (up to six hours). Private and trial calls omit durable transcripts, diagnostic details, voice feedback, and image sharing; basic connection events remain. Your Talk mode is remembered. The mic disconnects after 90 idle seconds.');
  const privateStart = make('button','Connect privately · no saved transcript'); privateStart.type = 'button';
  const trialStart = make('button','Connect with trial captions'), review = make('section'), records = make('div');
  trialStart.type = 'button';
  review.append(make('h4','Trial caption review'), make('p','Trial captions stay in this page until you leave. Review after hangup; download only if you choose. Two trial slots; discard one to make room. Trial does not change your normal Talk mode.'), trialStart, records);
  panel.append(make('h3','Live host voice'), note, controls, keep, status, devices, meter, audio, review, privateStart);
  const setup = el('options'); if (setup) setup.append(panel);
  let call = null, keepInGame = false, optedIn = false, playing = false, voiceMode = 'recorded';
  const recordingNotice=make('p'); recordingNotice.setAttribute('role','status');
  const diagnosticStart=make('button','Connect with recording and technical diagnostics');
  diagnosticStart.type='button';
  let shareHandoff=false, toolsEnabled=true, prefWrites=Promise.resolve();
  const touched=new Set(), share=make('button'), toolsButton=make('button');
  share.type=toolsButton.type='button'; panel.append(share,toolsButton,recordingNotice,diagnosticStart);
  const visionButton=make('button');visionButton.type='button';panel.append(visionButton);
  const visionPreference='arcade.shareGameplayImage';
  let shareFrames=false;
  try{shareFrames=window.localStorage?.getItem(visionPreference)==='on';}catch{/* unavailable storage remains off */}
  visionButton.onclick=()=>{if(!call){shareFrames=!shareFrames;try{window.localStorage?.setItem(visionPreference,shareFrames?'on':'off');}catch{/* applies to this page only */}display();}};
  function remember(key,value){
    touched.add(key);
    prefWrites=prefWrites.then(()=>CabinetKit.api('preferences',{[key]:value})).catch(()=>{status.textContent='Voice choice applies here but could not be saved.';});
  }
  // Same-cabinet loopback preferences only. Not a mic grant. No provider connection.
  CabinetKit.api('preferences').then(p=>{
    if(!touched.has('voiceMode')&&['recorded','private','diagnostic'].includes(p.voiceMode)){voiceMode=p.voiceMode;optedIn=true;}
    if(!touched.has('keepInGame'))keepInGame=p.keepInGame===true;
    if(!touched.has('shareContinuity'))shareHandoff=p.shareContinuity===true;
    display();
  }).catch(()=>{});
  share.onclick=()=>{shareHandoff=!shareHandoff;if(call)call.handoffTurns=[];remember('shareContinuity',shareHandoff);display();};
  toolsButton.onclick=()=>{if(!call){toolsEnabled=!toolsEnabled;display();}};
  function activity(){
    const s=call;
    document.body.dataset.activity=!s?'idle':s.speaking?'speak':!s.ready||s.pending||s.batches.size?'working':'listen';
  }
  function duck(s){
    if(!keepInGame||!playing||!gameRun||s.duckBusy||now()-(s.duckAt??-1000)<850)return;
    s.duckAt=now();s.duckBusy=true;
    CabinetKit.api('game/assist',{action:'duck',run:gameRun,value:true},s.abort.signal).catch(()=>{}).finally(()=>{s.duckBusy=false;});
  }
  const trials = []; let trialNumber = 0;
  function captureCaption(t, role, delta) {
    if (!t || !delta) return;
    const room = 16000 - t.length, last = t.lines[t.lines.length-1];
    if (!room || (last?.role !== role && t.lines.length >= 100)) {t.full = true; return;}
    if (t.full) return;
    const text = delta.slice(0,room); t.length += text.length;
    if (last?.role === role) last.text += text;
    else t.lines.push({role,text});
    if (delta.length > room) t.full = true;
  }
  function renderTrials() {
    trialStart.disabled = !!call || trials.length >= 2;
    records.replaceChildren();
    for (const t of trials) {
      if (call?.trial === t) {records.append(make('p',t.title+' · collecting partial captions')); continue;}
      const card = make('section'), heading = make('button',t.title+' · review partial captions');
      const text = [t.title,'Partial machine captions; words or turns may be missing.', ...t.lines.map(l=>l.role+': '+l.text), ...(t.full?['[Caption limit reached; later words omitted.]']:[])].join('\n');
      const body = make('div',t.length ? text : 'No captions received.');
      body.style.whiteSpace = 'pre-wrap'; body.style.overflowWrap = 'anywhere';
      heading.type = 'button'; body.hidden = true; body.id = 'trialText'+t.id;
      heading.setAttribute('aria-controls',body.id); heading.setAttribute('aria-expanded','false');
      heading.onclick = () => {body.hidden = !body.hidden; heading.setAttribute('aria-expanded',String(!body.hidden));};
      const save = make('button','Download .txt'), discard = make('button','Discard trial');
      save.type = discard.type = 'button'; save.disabled = !t.length;
      save.onclick = () => {
        const link = make('a'), url = URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));
        link.href = url; link.download = 'arcade-trial-'+t.id+'.txt'; link.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
      };
      discard.onclick = () => {trials.splice(trials.indexOf(t),1); renderTrials(); trialStart.focus();};
      card.append(heading,body,save,discard); records.append(card);
    }
  }
  // Only literal stage names: never send SDP, device labels, transcripts or service messages.
  const trace = stage => CabinetKit.api('event',{event:'voice.'+stage}).catch(()=>{});
  const now = () => window.performance?.now() ?? Date.now();
  function newTrace(id) {
    return {id,start:now(),seq:0,lost:0,q:[],registered:false,busy:false};
  }
  // These are delivered GPT Live machine-caption deltas, not corrected prose or
  // delegated Response text. Keep exact text and ordering, independent of debug.
  function transcript(s,msg) {
    const r=s.rec, role=msg.type==='session.input_transcript.delta'?'user':msg.type==='session.output_transcript.delta'?'assistant':null;
    if(!r?.registered||r.failed||r.closing||!role||typeof msg.delta!=='string'||!msg.delta)return;
    const at_ms=r.at=Math.max(r.at||0,Date.now());
    // Split on code points; do not trim, redact, normalize, or split surrogate pairs.
    if(msg.delta.length>16384){recordingFailed(r);return;}
    const chars=Array.from(msg.delta);
    if(r.q.length+Math.ceil(chars.length/1024)>256){recordingFailed(r);return;}
    const first=r.seq+1;
    for(let i=0;i<chars.length;i+=1024)r.q.push({seq:++r.seq,role,text:chars.slice(i,i+1024).join(''),at_ms});
    if(!r.timer&&!r.busy)r.timer=setTimeout(()=>flushTranscript(r),150);
    return first;
  }
  function recordingFailed(r) {
    r.failed=true;
    recordingNotice.textContent='A call transcript is incomplete or could not be closed; some captions may not have been saved. See local call review.';
    if(call?.rec===r && el('notice'))el('notice').textContent='Voice transcript could not be saved completely.';
  }
  function flushTranscript(r) {
    if(!r?.registered||r.closed)return Promise.resolve();
    if(r.busy)return r.busy;
    clearTimeout(r.timer);r.timer=null;
    r.busy=Promise.resolve().then(async()=>{
      while(r.q.length){
        const events=r.q.splice(0,16);
        try {
          const result=await CabinetKit.api('voice/records',{op:'append',call_id:r.id,events});
          if(result.call_id!==r.id||result.inserted!==events.length||result.last_seq!==events.at(-1).seq)throw Error('Incomplete append');
          r.committed=events.at(-1).seq;
        } catch {recordingFailed(r); r.q.length=0;} // Don't replay an uncertain POST.
      }
      if(r.closing){
        r.closed=true;
        try {const result=await CabinetKit.api('voice/records',{op:'close',call_id:r.id,...(r.failed?{incomplete:true}:{})}); if(result.ok!==true)throw Error('Close unconfirmed');}
        catch {recordingFailed(r);}
      }
    }).finally(()=>{
      r.busy=null;
      if(r.q.length||(r.closing&&!r.closed))flushTranscript(r);
    });
    return r.busy;
  }
  // Diagnostic projections never copy a transport object, arbitrary provider field, or audio delta.
  const clean = str => String(str).replace(/(?:sk-|ek_)[\w-]+|Bearer\s+[^\s"']+|eyJ[\w-]+\.[\w-]+\.[\w-]+/gi,'[redacted]')
    .replace(/\b(?:api[_-]?key|password|authorization|access_token|client_secret)\s*["']?\s*[:=]\s*["']?[^\s,"'}]+/gi,'[redacted]')
    .replace(/(?:v=0(?:\r?\n|\\r|\\n)|a=(?:ice-|candidate:|fingerprint:)|m=audio\s|data:audio\/)[\s\S]*/i,'[transport omitted]')
    .replace(/[A-Za-z0-9+/=_-]{80,}/g,'[opaque data omitted]');
  function record(s,kind,fields={}) {
    const d=s.debug; if(!d)return;
    // Prefer recent evidence and always leave room for the terminal reason. Sequence gaps expose loss.
    if(d.q.length>=128){d.q.shift();d.lost++;}
    d.q.push({seq:++d.seq,elapsed_ms:Math.max(0,Math.round(now()-d.start)),kind,...fields});
    if(d.registered && !d.timer && !d.busy)d.timer=setTimeout(()=>flush(d),200);
  }
  async function flush(d) {
    if(!d || !d.registered || d.busy)return;
    clearTimeout(d.timer); d.timer=null; d.busy=true;
    try {
      while(d.q.length){
        const batch=d.q.splice(0,4), lost=d.lost; d.lost=0;
        if(lost)batch[0].lost_before=lost;
        try {await CabinetKit.api('voice/trace',{call_id:d.id,events:batch});}
        catch {d.lost+=lost+batch.length;} // Never replay a POST of unknown outcome.
      }
    } finally {d.busy=false;}
  }
  const label = v => typeof v==='string' && /^[\w.-]{1,96}$/.test(v) ? clean(v) : undefined;
  const actionSignal=s=>window.AbortSignal?.any&&window.AbortSignal?.timeout
    ? window.AbortSignal.any([s.abort.signal,window.AbortSignal.timeout(10000)]) : s.abort.signal;
  function observe(s,msg){
    if(!s.debug)return;
    const ev=msg.type==='response.event'?msg.event:msg;
    const fields={type:label(msg.type), delegation_id:label(msg.delegation_id),event_type:label(ev?.type),event_id:label(ev?.event_id),client_event_id:label(ev?.client_event_id||ev?.error?.event_id),response_id:label(ev?.response?.id||ev?.response_id),call_id:label(ev?.item?.call_id||ev?.call_id)};
    if(ev?.error)fields.error_code=label(ev.error.code||ev.error.type);
    if(ev?.response){
      fields.status=label(ev.response.status); fields.reason=label(ev.response.status_details?.reason||ev.response.status_details?.error?.code);
      for(const k of ['input_tokens','output_tokens','total_tokens'])if(Number.isSafeInteger(ev.response.usage?.[k]))fields[k]=ev.response.usage[k];
    }
    if(ev?.item){fields.item_type=label(ev.item.type);fields.item_id=label(ev.item.id);fields.tool_name=label(ev.item.name);
      if(ev.item.type==='message' && Array.isArray(ev.item.content)){
        fields.text=ev.item.content.slice(0,8).filter(p=>['text','input_text','output_text'].includes(p?.type)&&typeof p.text==='string').map(p=>clean(p.text.slice(0,2048))).join('\n').slice(0,2048);
      }
    }
    if(/^(?:session\.(?:input|output)_transcript|response\.(?:output_text|text|audio_transcript|output_audio_transcript))\.(?:delta|done)$/.test(ev?.type)){
      const text=ev.delta??ev.transcript??ev.text;
      if(typeof text==='string'){fields.text=clean(text.slice(0,2048));fields.omitted_chars=Math.max(0,text.length-2048);}
    }
    record(s,'receive',fields);
  }
  function display(message) {
    controls.textContent = call ? 'Disconnect live voice' : 'Connect and save local transcript'; privateStart.disabled=diagnosticStart.disabled=!!call;
    const talk = el('ptt');
    if (talk) { talk.textContent = call ? 'Hang up' : !optedIn?'Talk':voiceMode==='private'?'Talk · OpenAI · private':'Talk · OpenAI · local transcript'; talk.setAttribute('aria-pressed',String(!!call)); }
    keep.textContent = 'Keep voice during games: ' + (keepInGame ? 'on' : 'off');
    keep.setAttribute('aria-pressed',String(keepInGame));
    share.textContent='On host switch, share a short excerpt of this conversation with the next host: '+(shareHandoff?'on':'off');share.setAttribute('aria-pressed',String(shareHandoff));
    toolsButton.textContent='Host tools: '+(toolsEnabled?'on':'off · conversation only');toolsButton.setAttribute('aria-pressed',String(toolsEnabled));toolsButton.disabled=!!call;
    visionButton.textContent='Share requested gameplay images with OpenAI: '+(shareFrames?'on (not in private or trial calls)':'off');visionButton.setAttribute('aria-pressed',String(shareFrames));visionButton.disabled=!!call;
    if (message) { status.textContent = message; if (el('notice')) el('notice').textContent = message; }
  }
  function end(message = 'Voice disconnected · mic off', reason = 'hangup') {
    const s = call; call = null;activity();
    if (s) {
      window.ArcadeCollections?.cancelVoiceRequest?.();
      record(s,'end',{reason}); flush(s.debug);
      trace('end.'+reason); clearTimeout(s.activityTimer);clearTimeout(s.reconnect); clearTimeout(s.timeout); clearInterval(s.levelTimer); clearInterval(s.viewTimer); s.abort.abort();
      s.stream?.getTracks().forEach(t => t.stop());
      s.resolveReady(false);
      for(const batch of s.batches.values())clearTimeout(batch.timer);
      const release = () => {clearTimeout(s.drain); if(s.rec){s.rec.closing=true;flushTranscript(s.rec);} if(s.dc)s.dc.onclose=null; s.dc?.close(); s.pc?.close();};
      if (s.ready && s.dc.readyState === 'open' && reason !== 'service_closed' && reason !== 'pagehide') {
        // Release the microphone now; let finalization drain without touching a new call.
        s.dc.onmessage = e => {try {const m=JSON.parse(e.data);observe(s,m);transcript(s,m);if(m.type === 'session.closed'){release();flush(s.debug);}} catch {}};
        s.dc.onclose=release;
        s.drain = setTimeout(release,5000);
        try {s.dc.send(JSON.stringify({type:'session.close'}));record(s,'send',{type:'session.close'});} catch {release();}
      } else release();
      if (s.ctx) s.ctx.close().catch(()=>{});
      audio.pause(); audio.srcObject = null;
      if (el('reply')?.textContent === s.caption && s.caption) el('reply').textContent = '';
      s.caption = ''; s.batches.clear(); s.trial = null; renderTrials();
    }
    meter.value = 0; devices.textContent = 'Microphone off · output uses system default'; display(message);
  }
  function deadline(s, ms, reason) {
    clearTimeout(s.timeout); s.timeout = setTimeout(() => { if (call === s) end(reason,s.ready?'idle':'timeout'); },ms);
  }
  const idle = s => deadline(s,90000,'Idle timeout · mic off');
  let gameButton=null;
  let gameRun=null, gameEpoch=0;
  function onGameState(state) {
    const before=playing, run=gameRun;
    playing = !!state.playing;
    if(!playing)gameRun=null;
    else if(Object.hasOwn(state,'gameRun'))gameRun=state.gameAssistReady?state.gameRun:null;
    if(before!==playing||run!==gameRun)gameEpoch++;
    if(playing&&!before)window.ArcadeCollections?.cancelVoiceRequest?.();
    if(Number.isInteger(state.gameTalk)){const changed=gameButton!==null && state.gameTalk>gameButton;gameButton=state.gameTalk;if(changed && playing && optedIn && keepInGame)toggle();}
    if (call && playing && !keepInGame) end('Game started · mic off','game');
    else if (call && state.character && state.character !== call.character) end('Host changed · reconnect to speak','host');
  }
  keep.onclick = () => { keepInGame = !keepInGame; remember('keepInGame',keepInGame);onGameState({playing}); display(); };
  async function routes(s) {
    const list = await navigator.mediaDevices.enumerateDevices().catch(()=>[]);
    if (s !== call) return;
    const def = kind => list.find(d=>d.kind===kind && d.deviceId==='default')?.label;
    devices.textContent = 'Mic: ' + (s.stream.getAudioTracks()[0].label || def('audioinput') || 'default (name unavailable)') + ' · Speakers: ' + (def('audiooutput') || 'system default (name unavailable)');
  }
  function metering(s) {
    if (!s.ctx) return;
    const analyser = s.ctx.createAnalyser(); analyser.fftSize = 512;
    s.ctx.createMediaStreamSource(s.stream).connect(analyser); // never monitor mic through speakers
    const wave = new Uint8Array(analyser.fftSize);
    s.levelTimer = setInterval(() => { analyser.getByteTimeDomainData(wave); let sum=0;
      for (const v of wave) sum += ((v-128)/128)**2;
      meter.value = Math.min(1,4*Math.sqrt(sum/wave.length)); },150);
  }
  const clip = (v,n) => Array.from(String(v??'').replace(/[\p{C}]/gu,' ').trim()).slice(0,n).join('');
  const summary = g => g ? {id:clip(g.id,80),title:clip(g.title,96),genre:clip(g.genre,64),playMode:clip(g.playMode||g.players,64),maxPlayers:Number.isInteger(g.maxPlayers)?g.maxPlayers:null,year:clip(g.year,4),playable:!!g.playable,synopsis:clip(g.description,260)} : null;
  const snapshot = () => window.ArcadeView?.snapshot() || null;
  function describe(v){
    if(!v?.online)return {online:false,screen:'offline',selected:null,preview:null,running:null};
    const game = key => summary(window.ArcadeView.game(key));
    return {online:true,screen:clip(v.screen,32),media:clip(v.media,32),shelf:!!v.shelf,layout:clip(v.layout,12),attract:clip(v.attract,12),selected:game(v.selected),preview:game(v.preview)?.title||null,running:game(v.running)?.title||null,
      ...(!v.privateScope?{filtered:!!v.filtered,count:Number(v.count)||0,position:Number(v.position)||0,nearby:(v.nearby||[]).slice(0,4).map(key=>game(key)?.title).filter(Boolean)}:{})};
  }
  function pushView(s){
    if(call!==s||!s.ready||s.viewRejected||s.dc.readyState!=='open'||(s.dc.bufferedAmount||0)>4096)return;
    const v=snapshot(); if(!v)return;
    const brief=describe(v), key=JSON.stringify(brief);
    if(key===s.lastView)return;
    // Context-only transport: never create a message, request a response, or cancel speech for a UI change.
    const event_id='view_'+(++s.serial);
    const content='[Silent cabinet state; replaces previous cabinet state; never a player turn or a reason to speak] '+key;
    try{s.dc.send(JSON.stringify({type:'session.thinking.append',event_id,delegation_id:null,content}));s.lastView=key;
      if(s.debug)record(s,'context',{event_id,content:clean(content).slice(0,800)});
    }catch{/* A later tick sends the latest snapshot, never queued intermediates. */}
  }
  const commandText = text => String(text).toLowerCase().replace(/[^a-z0-9\s]/g,' ').replace(/\s+/g,' ').trim();
  const unquoted = text => !/["“”‘]|(?:^|\s)'[^']+'(?:\s|[.!?]|$)/.test(text);
  const gameSuccess={pause:'applied',resume:'applied',exit:'exited',settings:'applied',coin:'pulse_sent',snapshot:'download_requested'};
  const within=(n,min,max)=>Number.isInteger(n)&&n>=min&&n<=max;
  async function masterVolume(s,args,current){
    const {op,percent,delta}=args;
    const keys=Object.keys(args).length;
    let body;
    if(op==='set'&&keys===2&&within(percent,0,100))body={percent};
    else if(op==='adjust'&&keys===2&&within(delta,-100,100))body={delta};
    else if(op!=='read'||keys!==1)return {ok:false,status:'invalid'};
    const result=await CabinetKit.api('volume',body,actionSignal(s));
    if(!current())return {ok:false,status:'receipt_no_longer_current'};
    return result?.ok===true&&within(result.percent,0,100)?{ok:true,percent:result.percent}:{ok:false,status:'unconfirmed'};
  }
  async function gameTool(s,action,run,current,receiptCurrent,shareFrame){
    if(!playing||!run||!current())return {ok:false,status:'stale_game'};
    const body={action,run,...(action==='coin'?{value:1}:{})};
    const signal=actionSignal(s);
    if(action!=='snapshot'){
      const result=await CabinetKit.api('game/assist',body,signal);
      if(!receiptCurrent())return {ok:false,status:'receipt_no_longer_current'};
      return (result?.ok===true&&result.status===gameSuccess[action]||result?.ok===false&&typeof result.status==='string')
        ? {ok:result.ok,status:result.status} : {ok:false,status:'unconfirmed'};
    }
    const response=await fetch('/api/game/assist',{method:'POST',headers:{'X-Cabinet':'1','Content-Type':'application/json'},body:JSON.stringify(body),cache:'no-store',signal});
    if(!response.ok)return {ok:false,status:'capture_unavailable'};
    if(response.headers.get('Content-Type')!=='image/png'){
      const failure=await response.json().catch(()=>null);
      return {ok:false,status:failure?.ok===false&&typeof failure.status==='string'?failure.status:'capture_unavailable'};
    }
    if(!current())return {ok:false,status:'stale_game'};
    const blob=await response.blob();if(!current())return {ok:false,status:'stale_game'};
    if(shareFrame)return shareFrame(blob,current);
    const link=make('a'),url=URL.createObjectURL(blob);link.href=url;link.download='arcade-gameplay.png';link.click();setTimeout(()=>URL.revokeObjectURL(url),5000);
    return {ok:true,status:'download_requested'};
  }
  async function queueFrame(s,blob,current,send){
    const configured=s.pc.sctp?.maxMessageSize;
    const limit=Math.min(65536,configured>0?configured:65536);
    if(!current())return {ok:false,status:'stale_game'};
    if(!blob.size||4*Math.ceil(blob.size/3)+256>limit)return {ok:false,status:'image_too_large'};
    const bytes=new Uint8Array(await blob.arrayBuffer());
    if(!current())return {ok:false,status:'stale_game'};
    if(bytes.length!==blob.size||![137,80,78,71,13,10,26,10].every((v,i)=>bytes[i]===v))return {ok:false,status:'capture_unavailable'};
    const image_url='data:image/png;base64,'+btoa(String.fromCharCode(...bytes));
    const obj={type:'response.item.create',event_id:'image_'+(++s.serial),item:{type:'message',role:'user',content:[{type:'input_image',image_url,detail:'auto'}]}};
    if(!current())return {ok:false,status:'stale_game'};
    if(JSON.stringify(obj).length>limit||(s.dc.bufferedAmount||0)>4096)return {ok:false,status:'image_transport_unavailable'};
    // Live does not acknowledge item creation separately. A successful send only queues it.
    return send(obj)?{ok:true,status:'queued_for_analysis'}:{ok:false,status:'image_transport_unconfirmed'};
  }
  function continuity(s,role,delta){
    if(!shareHandoff||s.trial||!delta)return;
    const turns=s.handoffTurns, last=turns.at(-1);
    if(last?.role===role)last.text=(last.text+delta).slice(-480);
    else {turns.push({role,text:delta.slice(-480)});if(turns.length>6)turns.shift();}
  }
  const disconnectCommand = /^(?:(?:ok(?:ay)?|please|go ahead and) )*(?:(?:go and )?hang up|disconnect(?: (?:the |this )?(?:voice|call|chat))?|end (?:the |this )?(?:voice|call|chat)|bye|goodbye)(?: please| now| thanks)*$/;
  function disconnectRequest(raw){
    if(!unquoted(raw)||String(raw).trim().endsWith('?'))return false;
    const text=commandText(raw);
    if(disconnectCommand.test(text))return true;
    // Accept a final imperative after feedback/conversation. Require either a
    // clause boundary or explicit sequencing, never an arbitrary sentence suffix.
    const tail=String(raw).match(/(?:[.!;,]\s*(?:(?:and|then|so|now)[,\s]+)*|\s+(?:and then|then|and)\s+)((?:please\s+)?go ahead and (?:hang up|disconnect|end\b)[^.!?]*[.!]?)\s*$/i);
    if(!tail||!disconnectCommand.test(commandText(tail[1])))return false;
    const prefix=commandText(raw.slice(0,tail.index));
    return !!prefix&&!/\b(?:not|don t|never|without|what if|said|say|phrase|quote[ds]?|example|cancel|instead of|should i|can i|if you)\b/.test(prefix);
  }
  const feedbackOps=['create','list','get','update','attach'];
  const feedbackStatuses=['open','in_progress','resolved','closed'];
  // Legacy combined voice hangups keep feedback ahead of disconnect. This only
  // controls ordering; it is not an authorization gate on the feedback tool.
  const feedbackBeforeHangup=(s,request)=>s.rec&&!disconnectCommand.test(commandText(request.raw))&&/\b(?:save|file|log|record|create|add|update|attach|list|show|mark)\b[^.!?;]*\b(?:feedback|bug report|feature request)\b/i.test(request.raw);
  // Pixels leave the cabinet, unlike ordinary arcade actions. Require an
  // affirmative current request to look, in addition to the saved opt-in.
  function visionRequest(raw){
    const text=commandText(raw);
    return unquoted(raw)&&!/\b(?:not|don t|never|cancel|instead of|what if|how (?:do|can|would)|said|say|quote[ds]?|example)\b/.test(text)&&
      /\b(?:look at|take a look|check (?:out )?|inspect|examine|analy[sz]e|see|read|what(?: s| is| do you see)|where (?:am i|is)|how (?:many|much))\b/.test(text)&&
      /\b(?:game(?:play)?|screen|frame|image|screenshot|score|level|lives|on screen|this|it)\b/.test(text);
  }
  async function feedbackTool(s,args,request,stillCurrent){
    const r=s.rec, {op,id}=args;
    if(!r?.registered)return {error:'Voice feedback is available only on calls with a local transcript.'};
    if(!feedbackOps.includes(op)||args.source!==undefined&&(op!=='create'||!['current','previous'].includes(args.source)))return {error:'Invalid feedback operation.'};
    const source=args.source==='previous'&&op==='create'?request.priorSeq:request.seq;
    if(!source||!request.seq||!request.through||r.failed)return {error:'The player caption is unavailable; feedback was not saved.'};
    if((op==='list'||op==='update')&&args.status!==undefined&&!feedbackStatuses.includes(args.status))return {error:'Invalid feedback status.'};
    if(['get','update','attach'].includes(op)&&(typeof id!=='string'||!/^[\w.:-]{1,128}$/.test(id)))return {error:'A valid feedback item ID is required.'};
    if(op==='attach'&&(request.sourceGameEpoch!==request.gameEpoch||playing&&(!request.run||request.run!==gameRun)))return {error:'The current game capture is unavailable.'};
    const entries=op==='create'?(Object.hasOwn(args,'entries')?args.entries:[{title:args.title,body:args.body}]):null;
    if(op==='create'&&(!Array.isArray(entries)||!entries.length||entries.length>8||entries.some(entry=>typeof entry?.title!=='string'||!entry.title.trim()||entry.title.length>512||entry.body!==undefined&&(typeof entry.body!=='string'||entry.body.length>32768))||new Set(entries.map(entry=>entry.title.trim().toLowerCase())).size!==entries.length))
      return {error:'Provide one distinct title and short summary per requested issue (up to eight).'};
    await flushTranscript(r);
    if(r.failed||r.committed<request.through)return {error:'The player caption could not be confirmed; feedback was not saved.'};
    const current=()=>stillCurrent()&&(op!=='attach'||(request.gameEpoch===gameEpoch&&(playing?!!request.run&&gameRun===request.run:!request.run)));
    if(!current())return {error:'The feedback request is no longer current.'};
    const body={op,call_id:r.id,seq:source};
    if(['update','attach'].includes(op))body.request_id=window.crypto.randomUUID();
    for(const key of ({create:[],list:['status'],get:['id'],update:['id','title','body','status'],attach:['id']}[op])){
      if(typeof args[key]==='string')body[key]=args[key];
    }
    // Each entry is its own normal durable ticket with the same confirmed
    // caption anchor. Stop at the first uncertain receipt; never replay it.
    const valid=item=>typeof item?.id==='string'&&!!item.id&&typeof item.title==='string'&&feedbackStatuses.includes(item.status)&&Number.isSafeInteger(item.revision)&&item.revision>0;
    const brief=item=>({id:item.id,title:clip(item.title,180),status:item.status,revision:item.revision});
    if(entries){
      const saved=[];
      for(const entry of entries){
        if(!current())return {items:saved,error:'Feedback request expired before all items were saved.',not_attempted:entries.length-saved.length};
        try{
          const result=await CabinetKit.api('feedback',{...body,title:entry.title.trim(),...(entry.body===undefined?{}:{body:entry.body}),request_id:window.crypto.randomUUID()},actionSignal(s));
          if(!valid(result)||saved.some(item=>item.id===result.id))throw Error('Unconfirmed feedback receipt');
          saved.push(brief(result));
        }catch{return {items:saved,error:'A local feedback save was not confirmed. Check local review before trying again.',not_attempted:entries.length-saved.length-1};}
      }
      if(!current())return {items:saved,error:'Feedback receipt is no longer current.'};
      if(saved.length===1)return saved[0];
      return {items:saved,created:saved.length};
    }
    if(op==='list')body.limit=12;
    if(op==='attach'&&!playing){
      // The cabinet UI owns the chooser and user gesture. No automatic desktop
      // capture and no image sent back to the voice model.
      if(typeof window.ArcadeFeedbackCapture?.request!=='function')return {error:'Cabinet screen capture is unavailable.'};
      try{return await window.ArcadeFeedbackCapture.request(body,current);}
      catch{return {error:'Screen capture was not confirmed. Check local feedback before trying again.'};}
    }
    if(op==='attach')Object.assign(body,{capture:true,run:request.run});
    try{
      const result=await CabinetKit.api('feedback',body,actionSignal(s));
      if(!current())return {error:'Feedback receipt is no longer current.'};
      // Do not return verbatim source transcripts, attached pixels, or unbounded history to the model.
      if(op==='list'&&Array.isArray(result?.items)&&result.items.length<=12&&result.items.every(valid))return {items:result.items.map(brief),has_more:result.next_offset!=null};
      if(!valid(result)||(id&&id!==result.id)||(op==='attach'&&(typeof result.image_id!=='string'||!result.image_id)))return {error:'Local feedback action was not confirmed. Check local review before trying again.'};
      return {...brief(result),...(op==='attach'?{attached:true}:{})};
    }catch{return {error:'Local feedback action was not confirmed. Check local review before trying again.'};}
  }
  const confirmedShelf=(result,ids)=>result?.count===ids.length&&Array.isArray(result.ids)&&result.ids.length===ids.length&&ids.every((id,i)=>result.ids[i]===id);
  const liveTools=s=>call===s&&s.ready&&s.tools&&!s.blockTools&&s.dc?.readyState==='open';
  async function tool(s, item, request, shareFrame) {
    const args = JSON.parse(item.arguments || '{}');
    if(!liveTools(s))return {error:'Unavailable tool'};
    if(!args||typeof args!=='object'||Array.isArray(args))return {error:'Invalid arguments'};
    const live=()=>liveTools(s)&&request.revision===s.playerRevision&&now()-request.started<10000&&(!request.turn||now()-request.at<10000);
    const fresh=request.turn>0&&request.turn===s.playerTurn&&request.revision===s.playerRevision&&now()-request.at<10000;
    const current=()=>live()&&!playing&&request.gameEpoch===gameEpoch;
    if(!live())return {error:'Request no longer active'};
    // A greeting or context update alone may read, but cannot change the cabinet.
    if(!fresh&&(['game_assist','launch_game','saved_collection','show_game','show_collection','show_all_games','switch_host','find_and_show','browse_cabinet'].includes(item.name)
      ||item.name==='master_volume'&&args.op!=='read'))return {error:'A current player turn is required'};
    if(item.name==='feedback'){
      if(!fresh)return {error:'A current player caption is required.'};
      if(s.feedbackPending)return {error:'Another feedback request is still in progress.'};
      s.feedbackPending=true;
      try {
        const result=await feedbackTool(s,args,request,()=>live()&&now()-request.at<10000);
        if(s.playerTurn===request.turn&&s.playerRevision===request.revision)s.finishedFeedback={turn:request.turn,revision:request.revision,result};
        return result;
      } finally {s.feedbackPending=false;}
    }
    if(item.name==='master_volume')return masterVolume(s,args,live);
    if(item.name==='browse_cabinet'){
      if(!current()||!window.ArcadeShow?.browse)return {status:'unavailable'};
      const result=await window.ArcadeShow.browse(args,current);
      if(result?.status==='woke_only')s.wokeTurn=request.turn;
      return {status:current()&&['shown','woke_only','boundary','no_match','unavailable','invalid_request'].includes(result?.status)?result.status:'not_confirmed'};
    }
    if(item.name==='game_assist'||item.name==='look_at_game'){
      const vision=item.name==='look_at_game', action=vision?'snapshot':args.action;
      if(vision&&(!s.vision||s.visionRejected||!fresh||!visionRequest(request.raw)||s.visionTurn===request.turn))return {ok:false,status:'vision_unavailable'};
      if(!Object.hasOwn(gameSuccess,action)||Object.keys(args).length!==(vision?0:1))return {ok:false,status:'invalid'};
      const sameRun=()=>live()&&request.gameEpoch===gameEpoch&&request.run===gameRun&&request.sourceGameEpoch===gameEpoch;
      const receipt=()=>sameRun()||(action==='exit'&&live()&&!playing&&gameEpoch===request.gameEpoch+1);
      if(!playing||!request.run||!sameRun())return {ok:false,status:'stale_game'};
      if(vision)s.visionTurn=request.turn;
      return gameTool(s,action,request.run,sameRun,receipt,vision?shareFrame:null);
    }
    if(item.name==='launch_game'){
      const {id}=args;
      if(s.wokeTurn===request.turn)return {ok:false,status:'launch_unavailable'};
      const selection=()=>current()&&snapshot()?.online===true&&snapshot()?.selected===id;
      if(typeof id!=='string'||!id||Object.keys(args).length!==1||!selection()||window.ArcadeView?.game(id)?.playable!==true||typeof window.ArcadeBrowse?.startSelected!=='function')return {ok:false,status:'selection_unavailable'};
      const result=await window.ArcadeBrowse.startSelected(id,selection);
      if(!live())return {ok:false,status:'receipt_no_longer_current'};
      if(result?.ok===true&&result.game===id&&(result.gameRun===null||typeof result.gameRun==='string'&&/^[a-f0-9]{32}$/.test(result.gameRun)))return {ok:true,game:id,gameRun:result.gameRun};
      return {ok:false,status:result?.ok===false&&typeof result.status==='string'?result.status:'unconfirmed'};
    }
    if(item.name==='saved_collection'){
      if(!current()||!window.ArcadeCollections?.voiceRequest)return {status:'unavailable'};
      // The panel owns the actual confirmation, with its own review deadline.
      const result=await window.ArcadeCollections.voiceRequest(args,()=>liveTools(s)&&request.gameEpoch===gameEpoch&&!playing&&request.revision===s.playerRevision);
      return {status:['check_panel','invalid_request','unavailable'].includes(result?.status)?result.status:'unavailable'};
    }
    if (['show_game','show_collection','show_all_games','switch_host'].includes(item.name)) {
      if(!current()||!window.ArcadeShow)return {error:'Display action unavailable'};
      if(item.name==='show_all_games'){
        const result=await window.ArcadeShow.all?.(current);
        return current()&&result?.filtered===false&&Number.isSafeInteger(result.count)&&result.count>=0
          ? {shown:true,filtered:false,count:result.count,...(Number.isSafeInteger(result.visibleCount)?{visibleCount:result.visibleCount}:{})}
          : {shown:false,error:'Full library display was not confirmed'};
      }
      if(item.name==='switch_host'){
        if(!['bit','party','raster'].includes(args.key)||args.key===s.character||s.trial)return {error:'Host switch unavailable'};
        await window.ArcadeShow.switchHost(args.key,current);
        // The panel mutation may commit even if voice setup fails. Only a new
        // call spawned from this one, to this host, can confirm a handoff.
        const next=s.successor;
        return next?.character===args.key&&await next.whenReady&&call===next
          ? {host:args.key,status:'ready'}:{error:'Host voice switch not confirmed'};
      }
      const ids=item.name==='show_game'?[args.id]:args.ids;
      if(!Array.isArray(ids)||!ids.length||ids.length>12||new Set(ids).size!==ids.length||!ids.every(id=>typeof id==='string'&&window.ArcadeView?.game(id)?.playable===true))return {error:'Requires known ready catalog IDs'};
      const result=item.name==='show_game'?await window.ArcadeShow.focus(ids[0],current):await window.ArcadeShow.shelf(ids,current);
      return current()&&(item.name==='show_game'?result?.selected===ids[0]:confirmedShelf(result,ids))?result:{error:'No display confirmation'};
    }
    if (item.name === 'end_chat') {
      if (!fresh||!disconnectRequest(request.raw)) return {error:'No explicit voice hangup request'};
      const feedback=s.finishedFeedback?.turn===request.turn&&s.finishedFeedback?.revision===request.revision?s.finishedFeedback?.result:null;
      if(s.feedbackPending||!feedback&&feedbackBeforeHangup(s,request))
        return {status:'feedback_first'};
      const outcome=feedback?.error||feedback?.ok===false?'Feedback not confirmed · mic off':feedback?.status==='awaiting_user'?'Screenshot canceled by hangup · mic off':feedback?.id?'Local feedback '+feedback.id+' · mic off':undefined;
      const savedCount=feedback?.items?.length;
      end(savedCount&&(feedback.created||feedback.error)?`${savedCount} feedback items saved${feedback.error?'; remaining not confirmed':''} · mic off`:outcome,'player_request');
      return {status:'mic_off'};
    }
    if (item.name==='cabinet_context') {
      const v=snapshot(); return {playing:v?.screen==='game',view:describe(v)};
    }
    if (item.name === 'search_games' || item.name==='find_and_show') {
      const displayPicks=item.name==='find_and_show';
      const cursorKey=displayPicks?'shelfPage':'searchPage', serialKey=displayPicks?'shelfSearchSerial':'searchSerial';
      const all=displayPicks&&args.all===true;
      if(displayPicks&&(!current()||!window.ArcadeShow))return {error:'Display action unavailable'};
      const query = clip(args.query,180);if(!query)return {error:'Missing search query'};
      // A follow-up page uses the original anchor, not the first result just highlighted by the shelf.
      const activeSelection=snapshot()?.selected||'';
      const playable_only=(displayPicks&&!all)||args.playable_only===true, pageKey=query.toLowerCase()+'\n'+playable_only;
      const displayIntent=window.ArcadeShow?.intent;
      if(all){
        const saved=[s.shelfPage,s.searchPage].find(page=>page?.key===pageKey);
        if(args.more===true)return {shown:false,error:'All matches and next page are mutually exclusive'};
        const seq=s[serialKey]=(s[serialKey]||0)+1;
        const active=()=>current()&&seq===s[serialKey];
        const stillBrowsing=()=>active()&&window.ArcadeShow?.intent===displayIntent&&(snapshot()?.selected||'')===activeSelection;
        const limit=512;
        const search={query:saved?.query??query,selected:saved?.selected??activeSelection,exclude:[],playable_only,ids_only:true,limit};
        const ids=[],seen=new Set();let offset=0,counts,ready=0;
        const countKeys=['total','playable_total','catalog_only_total'];
        const invalid={shown:false,error:'Full match results could not be confirmed; shelf unchanged'};
        do{
          if(!stillBrowsing())return {shown:false,error:'Display request superseded'};
          let page;
          try{page=await CabinetKit.api('voice/search',{...search,offset},actionSignal(s));}catch{return invalid;}
          if(!stillBrowsing())return {shown:false,error:'Display request superseded'};
          if(!Array.isArray(page?.ids)||page.offset!==offset||countKeys.some(k=>!Number.isSafeInteger(page[k])||page[k]<0||(counts&&page[k]!==counts[k]))||
             page.playable_total+page.catalog_only_total!==page.total||(playable_only&&page.catalog_only_total!==0))return invalid;
          const end=offset+page.ids.length;
          if(page.ids.length>limit||end>page.total||(!page.ids.length&&end!==page.total)||
             page.next_offset!==(end<page.total?end:null))return invalid;
          counts??=Object.fromEntries(countKeys.map(k=>[k,page[k]]));
          for(const key of page.ids){
            const game=typeof key==='string'&&key&&window.ArcadeView?.game(key);
            if(!game||seen.has(key))return invalid;
            seen.add(key);ids.push(key);ready+=Number(game.playable===true);
          }
          offset=page.next_offset;
        }while(offset!==null);
        if(ids.length!==counts.total||ready!==counts.playable_total)return invalid;
        if(!ids.length)return {...counts,shown:false,error:'No matching games; shelf unchanged'};
        // Once the commit starts, ArcadeShow.shelf owns selection-intent checks.
        const display=await window.ArcadeShow.shelf(ids,active,{all:true,...counts});
        const shown=active()&&display?.filtered===true&&display.count===counts.total&&countKeys.slice(1).every(k=>display[k]===counts[k]);
        if(shown)s.shelfPage=null;
        return {...counts,shown,has_more:false,...(shown?{display:{filtered:true,count:display.count}}:{error:'Full match shelf display was not confirmed'})};
      }
      const isNext=args.more===true;
      const previous=isNext&&s[cursorKey]?.key===pageKey?s[cursorKey]:null;
      if(isNext&&(!previous||displayPicks&&previous.shelfToken!==window.ArcadeShow?.shelfToken))return {error:'No current page for this query and playable filter',shown:false};
      const anchor=previous??(!isNext&&displayPicks&&s.searchPage?.key===pageKey?s.searchPage:null);
      const selected=anchor?.selected??activeSelection, exclude=isNext?previous.exclude:[], offset=isNext?previous.offset:0;
      const priorTotal=previous?.total==null?{}:{total:previous.total};
      if(isNext&&previous.exhausted)return {status:'no_more_matches',matches:[],shown:false,...priorTotal,has_more:false};
      if(exclude.length>=96&&!previous?.offsetSupported)return {status:'pagination_limit',matches:[],shown:false,...priorTotal};
      const seq=s[serialKey]=(s[serialKey]||0)+1;
      const limit=exclude.length===96?12:Math.min(12,96-exclude.length);
      const fixedQuery=anchor?.query??query;
      const result=await CabinetKit.api('voice/search',{query:fixedQuery,selected,exclude,limit,playable_only,...(offset?{offset}:{})},actionSignal(s));
      if(!live()||seq!==s[serialKey])return {error:'Request no longer active'};
      if(!Array.isArray(result?.matches))return {error:'No confirmed search result'};
      const idsSeen=new Set(exclude);
      const matches=result.matches.filter(g=>typeof g?.id==='string'&&g.id&&!idsSeen.has(g.id)&&idsSeen.add(g.id));
      const validTotal=Number.isSafeInteger(result.total)&&result.total>=offset+matches.length;
      const offsetSupported=result.offset===offset&&(result.next_offset===null||result.next_offset===offset+result.matches.length);
      const total=validTotal?result.total+exclude.length:null;
      // A short page alone does not establish exhaustion.
      const exhausted=!result.matches.length||(validTotal&&result.total===offset+matches.length)||(offsetSupported&&result.next_offset===null);
      if(result.matches.length&&!matches.length)return {error:'Search returned no new confirmed matches',shown:false};
      const receipt={matches,...(Array.isArray(result.suggestions)?{suggestions:result.suggestions}:{}),returned:matches.length,
        ...(total==null?{}:{total}),has_more:exhausted?false:(validTotal||offsetSupported)?true:null};
      if(!exclude.length&&validTotal)for(const k of ['playable_total','catalog_only_total'])if(Number.isSafeInteger(result[k])&&result[k]>=0&&result[k]<=total)receipt[k]=result[k];
      const savePage=()=>{s[cursorKey]={key:pageKey,query:fixedQuery,selected,
        exclude:offsetSupported||exclude.length===96?exclude:[...idsSeen].slice(0,96),offset:offsetSupported||exclude.length===96?offset+result.matches.length:0,
        exhausted,total,offsetSupported,...(displayPicks?{shelfToken:window.ArcadeShow.shelfToken}:{})};};
      if(!displayPicks){savePage();return receipt;}
      if(!current()||window.ArcadeShow.intent!==displayIntent||(snapshot()?.selected||'')!==activeSelection)return {error:'Display request superseded'};
      const ids=matches.map(g=>g.id).filter(id=>window.ArcadeView?.game(id)?.playable===true).slice(0,12);
      if(!ids.length||ids.length!==matches.length){if(!matches.length&&exhausted&&isNext)savePage();return {...receipt,shown:false,error:'Playable result page not confirmed; shelf unchanged'};}
      const displayResult=await window.ArcadeShow.shelf(ids,()=>current()&&seq===s[serialKey]);
      const shown=current()&&seq===s[serialKey]&&confirmedShelf(displayResult,ids);
      if(shown)savePage();
      return {...receipt,shown,display:shown?displayResult:null};
    }
    return {error:'Unavailable tool'};
  }
  async function message(s, raw) {
    if (call !== s) return;
    const msg = JSON.parse(raw);
    observe(s,msg);
    const transcriptSeq=transcript(s,msg);
    const send = obj => {if(call !== s || s.dc.readyState !== 'open')return false;try{s.dc.send(JSON.stringify(obj));}catch{return false;}record(s,'send',{type:obj.type,event_id:obj.event_id});return true;};
    if (msg.type === 'session.started' && !s.ready) {
      s.ready = true;s.resolveReady(true);activity(); trace('ready'); idle(s);
      display((s.fromSwitch?({bit:'Bit',party:'Scout',raster:'Raster'}[s.character]+' connected'):'Voice connected')+' · mic live · '+(s.rec?'saving local captions':'no saved transcript')+(s.fromSwitch?(s.sharedHandoff?' · short handoff shared':' · no previous topic shared'):''));
      pushView(s);s.viewTimer=setInterval(()=>pushView(s),500);
      // The server seeds the in-character greeting in session.input. No response.create here.
    } else if (msg.type === 'session.closed') end('Voice session ended · mic off','service_closed');
    else if (msg.type === 'error' && /^view_\d+$/.test(msg.error?.event_id||msg.client_event_id||'')) {s.viewRejected=true;clearInterval(s.viewTimer);display('Voice connected · automatic cabinet context unavailable');}
    else if (msg.type === 'error' && /^image_\d+$/.test(msg.error?.event_id||msg.error?.client_event_id||msg.client_event_id||'')) {s.visionRejected=true;display('Voice connected · gameplay image was not confirmed');}
    else if (msg.type === 'error') end('Voice service reported an error · mic off','service');
    else if (s.ready && msg.type === 'session.input_transcript.delta' && typeof msg.delta === 'string') {
      captureCaption(s.trial,'Player',msg.delta);
      if (msg.delta.trim()) {s.heardPlayer = true; idle(s);}
      if(!s.turnText.trim()&&msg.delta.trim()){
        s.priorSeq=s.playerAt!=null&&now()-s.playerAt<45000?s.playerSeq:undefined;
        s.playerGameRun=gameRun;s.playerGameEpoch=gameEpoch;s.playerTurn=(s.playerTurn||0)+1;s.playerSeq=transcriptSeq;s.playerThrough=undefined;
      }
      if(transcriptSeq)s.playerThrough=s.rec.seq;
      s.turnText=(s.turnText+msg.delta).slice(-480);s.lastPlayerTurn=s.turnText;
      s.playerRevision=(s.playerRevision||0)+1;s.playerAt=now();
      const last=pattern=>Array.from(s.turnText.matchAll(pattern)).at(-1)?.index??-1;
      const stop=last(/\b(?:no tools|without (?:searching|checking|tools)|(?:do not|don't|don’t|never) (?:check|search|look|(?:use|call) (?:any )?tools(?: again)?))\b/gi);
      const resume=last(/\b(?:go ahead and (?:search|check|look)|(?:please|you can) (?:search|look it up)|use tools again)\b/gi);
      const negatedResume=stop>=0&&resume>stop&&/^(?:do not|don't|don’t|never) $/i.test(s.turnText.slice(stop,resume));
      if(resume>stop&&!negatedResume)s.blockTools=false;else if(stop>=0)s.blockTools=true;
      continuity(s,'Player',msg.delta);
    } else if (s.ready && msg.type === 'session.output_transcript.delta' && typeof msg.delta === 'string') {
      captureCaption(s.trial,'Host',msg.delta);
      continuity(s,'Host',msg.delta);
      s.caption = (s.caption + msg.delta).slice(-1800); idle(s);
      if(s.turnText.trim())s.turnText='';
      if(msg.delta.trim()){
        s.speaking=true;activity();duck(s);clearTimeout(s.activityTimer);
        s.activityTimer=setTimeout(()=>{s.speaking=false;if(call===s)activity();},1600);
      }
      const reply=el('reply');if(reply){reply.textContent=s.caption;reply.scrollTop=reply.scrollHeight;}
    } else if (s.ready && msg.type === 'response.event') {
      const ev = msg.event, id = msg.delegation_id;
      if (!id || !ev) return;
      if (ev.type === 'response.created') {
        const responseId=ev.response?.id;
        if(typeof responseId!=='string'||s.batches.has(id)||s.seenResponses.has(responseId)||s.seenResponses.size>=2048)return;
        s.seenResponses.add(responseId);
        const batch={responseId,calls:new Map(),request:{turn:s.playerTurn,revision:s.playerRevision,at:s.playerAt,started:now(),run:s.playerGameRun,gameEpoch,sourceGameEpoch:s.playerGameEpoch,priorSeq:s.priorSeq,seq:s.playerSeq,through:s.playerThrough,raw:s.lastPlayerTurn}};
        batch.timer=setTimeout(()=>{if(s.batches.get(id)===batch){s.batches.delete(id);if(call===s)activity();}},30000);
        s.batches.set(id,batch);activity();return;
      }
      const batch = s.batches.get(id);
      if (!batch) return;
      if (ev.type === 'response.output_item.done' && ev.item?.type === 'function_call' && ev.item.call_id) {
        if((!ev.response_id||ev.response_id===batch.responseId)&&typeof ev.item.call_id==='string'&&batch.calls.size<16&&!batch.calls.has(ev.item.call_id))batch.calls.set(ev.item.call_id,ev.item); return;
      }
      if (!['response.completed','response.failed','response.incomplete'].includes(ev.type) || ev.response?.id !== batch.responseId) return;
      clearTimeout(batch.timer);s.batches.delete(id);
      if (ev.type !== 'response.completed'){activity();return;}
      // The completed response can carry final calls even when the individual
      // item-done event is missing. Never execute incomplete response output.
      if(Array.isArray(ev.response.output))for(const item of ev.response.output.slice(0,16)){
        if(item?.type==='function_call'&&typeof item.call_id==='string'&&item.call_id&&batch.calls.size<16&&!batch.calls.has(item.call_id))batch.calls.set(item.call_id,item);
      }
      s.pending++;
      activity();
      try {
        let returned=0;
        const items=[...batch.calls.values()];
        if(items.some(item=>item.name==='feedback'))items.sort((a,b)=>Number(a.name==='end_chat')-Number(b.name==='end_chat'));
        for (const item of items) {
          if (call !== s) return;
          if(s.seenCalls.has(item.call_id)||s.seenCalls.size>=2048)continue;
          s.seenCalls.add(item.call_id);
          if(s.debug){let args={};try{const a=JSON.parse(item.arguments);if(['search_games','find_and_show'].includes(item.name))args={query:clean(clip(a.query,180)),playable_only:item.name==='find_and_show'||a.playable_only===true};}catch{args={invalid:true};}
            record(s,'tool.call',{name:label(item.name),delegation_id:label(id),call_id:label(item.call_id),args});}
          let result; try {result = await tool(s,item,batch.request,(blob,current)=>queueFrame(s,blob,current,send));} catch {result = ['game_assist','master_volume','launch_game','look_at_game'].includes(item.name)?{ok:false,status:'unconfirmed'}:{error:'Cabinet action not confirmed; do not retry automatically'};}
          if(s.debug){const text=JSON.stringify(result,(k,v)=>!k||/^\d+$/.test(k)||['matches','title','genre','players','playMode','year','playable','description','synopsis','error','playing','view','selected','screen','preview','nearby','online','count','filtered','position','media','shown','display','host','ok','status','total','returned','has_more'].includes(k)?v:undefined);
            record(s,'tool.result',{call_id:label(item.call_id),output:clean(text.slice(0,2048)),omitted_chars:Math.max(0,text.length-2048)});}
          if(!send({type:'response.item.create',event_id:'tool_'+(++s.serial),item:{type:'function_call_output',call_id:item.call_id,output:JSON.stringify(result)}}))return;
          returned++;
        }
        // The API may delegate only the feedback step. Honor the same verified
        // trailing hangup locally once that receipt has been produced, rather
        // than forcing a second spoken turn or relying on another delegation.
        if(call===s&&items.some(item=>item.name==='feedback')&&disconnectRequest(batch.request.raw)
          &&s.finishedFeedback?.turn===batch.request.turn&&s.finishedFeedback.revision===batch.request.revision){
          await tool(s,{name:'end_chat'},batch.request);
        }
        if (returned && !s.blockTools) send({type:'response.create',event_id:'continue_'+(++s.serial)});
      } finally {s.pending--;if(call===s)activity();}
    }
  }
  async function connect(withTrial = false, handoff = '', blockTools = false, mode = voiceMode, previous = null) {
    if (call) return end();
    if (playing && !keepInGame) return display('Enable voice during games in Setup first');
    if (!navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection) return display('Browser live audio unavailable');
    if (withTrial && trials.length >= 2) return display('Discard a trial in Setup to make room');
    const callMode=withTrial?'trial':mode;
    const recorded=callMode==='recorded'||callMode==='diagnostic', id=recorded?window.crypto?.randomUUID?.():null;
    if(recorded&&!id)return display('Secure call IDs unavailable; use Private if you still want to talk.');
    const tools=toolsEnabled&&!blockTools;
    const vision=tools&&shareFrames&&(callMode==='recorded'||callMode==='diagnostic');
    const s = call = {abort:new AbortController(),character:document.body.dataset.host || 'bit',tools,vision,blockTools,turnText:'',lastPlayerTurn:'',handoffTurns:[],caption:'',batches:new Map(),seenResponses:new Set(),seenCalls:new Set(),serial:0,pending:0,mode,fromSwitch:!!previous,debug:recorded&&mode==='diagnostic'?newTrace(id):null,rec:recorded?{id,seq:0,committed:0,q:[]}:null};
    s.whenReady=new Promise(resolve=>{s.resolveReady=resolve;});
    if(previous){previous.successor=s;s.sharedHandoff=!!handoff;}
    activity();
    record(s,'mic.request',{character:label(s.character)});
    if (withTrial) {
      const id = ++trialNumber;
      s.trial = {id,title:'Trial '+id+' · '+(clip(el('identity')?.textContent,64)||s.character),lines:[],length:0,full:false};
      trials.push(s.trial);
    }
    renderTrials();
    let stage = 'mic'; trace(stage);
    display('Connecting · allow microphone access'); deadline(s,30000,'Voice connection timed out · mic off');
    try {
      if (window.AudioContext) { try { s.ctx = new AudioContext(); s.ctx.resume().catch(()=>{}); } catch { /* optional meter */ } }
      const stream = await navigator.mediaDevices.getUserMedia({audio:{deviceId:{ideal:'default'},echoCancellation:true,noiseSuppression:true},video:false});
      if (call !== s) {stream.getTracks().forEach(t=>t.stop()); return;}
      s.stream = stream; const track = stream.getAudioTracks()[0]; track.onended = () => {if(call === s) end('Microphone disconnected','mic_lost');};
      routes(s).catch(()=>{}); try { metering(s); } catch { /* don't disconnect if only the level meter failed */ }
      stage = 'offer'; trace(stage);
      record(s,'mic.granted');
      const pc = s.pc = new RTCPeerConnection(); pc.addTrack(track,stream);
      pc.onconnectionstatechange = () => {
        if(call !== s) return;
        record(s,'peer',{state:label(pc.connectionState)});
        clearTimeout(s.reconnect);
        if (pc.connectionState === 'disconnected') s.reconnect = setTimeout(()=>{
          if (call===s && pc.connectionState==='disconnected') end('Voice connection lost · mic off','peer_lost');
        },5000);
        else if (['closed','failed'].includes(pc.connectionState)) end('Voice connection lost · mic off','peer_lost');
      };
      pc.ontrack = e => {
        if(call !== s || e.track?.kind!=='audio')return;
        // Use Edge's native WebRTC playback path. A running AudioContext and a
        // successful play() on a synthetic stream do not prove it carries speech.
        // Web Audio is still used for the local mic meter, never for output.
        const remote=e.streams?.[0] || new MediaStream([e.track]);
        const current=()=>call===s && audio.srcObject===remote;
        trace('output.track');
        audio.srcObject=remote;
        const blocked=()=>{if(current())end('Audio playback blocked · reconnect using Setup','playback');};
        try {
          audio.play().then(()=>{if(current())trace('output.started');},blocked);
        } catch {blocked();}
      };
      s.dc = pc.createDataChannel('oai-events'); s.dc.onmessage = e => message(s,e.data).catch(()=>{if(call===s)end('Invalid voice response · mic off','invalid_response');});
      s.dc.onclose = () => {if(call === s) end('Voice channel closed · mic off','channel_closed');};
      const offer = await pc.createOffer(); if(call !== s)return; await pc.setLocalDescription(offer); if(call !== s)return;
      stage = 'signaling'; trace(stage);
      const current=snapshot();
      const view=current&&{online:current.online,selected:current.selected,preview:current.preview,screen:current.screen,media:current.media,layout:current.layout,attract:current.attract,shelf:current.shelf,
        ...(current.privateScope?{privateScope:true}:{count:current.count,position:current.position,nearby:current.nearby,filtered:current.filtered})};
      if(current)s.lastView=JSON.stringify(describe(current));
      if(s.debug&&current)record(s,'context.initial',{content:clean(s.lastView).slice(0,2048)});
      // If local hangup races signaling, still consume its registration receipt and finish the record.
      const answer = await CabinetKit.api('realtime/connect',{sdp:pc.localDescription.sdp,character:s.character,view,call_mode:callMode,tools_enabled:s.tools,...(s.vision?{vision_enabled:true}:{}),...(s.rec?{record_call:s.rec.id}:{}),...(s.debug?{debug_call:s.debug.id}:{}),...(handoff?{continuity:handoff}:{})},recorded?window.AbortSignal?.timeout?.(25000):s.abort.signal);
      if(s.debug){s.debug.registered=true;record(s,'signaling.return');flush(s.debug);}
      if(s.rec&&answer.record_call===s.rec.id){s.rec.registered=true; if(s.rec.closing)flushTranscript(s.rec);}
      if (call !== s) return;
      if (answer.error) throw Error(answer.error);
      if(s.rec&&!s.rec.registered)throw Error('Local transcript registration was not confirmed.');
      stage = 'answer'; trace(stage);
      await pc.setRemoteDescription({type:'answer',sdp:answer.sdp});
    } catch(e) { if(call === s) end(stage==='mic' && e.name === 'NotAllowedError' ? 'Mic permission denied · allow it in browser settings' :
      stage==='signaling' ? 'Voice setup failed: '+String(e.message).slice(0,240)+' · mic off' : 'Voice setup failed ('+stage+') · mic off',stage); }
  }
  function toggle() {
    if (!optedIn && !call) { if (setup && !setup.open) setup.showModal(); controls.focus(); display('Select Connect to share microphone audio with OpenAI'); return; }
    return connect();
  }
  function selectMode(mode){if(!call){optedIn=true;voiceMode=mode;remember('voiceMode',mode);return connect();}}
  controls.onclick = () => call?end():selectMode('recorded');
  diagnosticStart.onclick=()=>selectMode('diagnostic');
  privateStart.onclick = () => selectMode('private');
  trialStart.onclick = () => {if (!call) return connect(true);};
  // Capture the active call *before* a deliberate selection; polling is never permission.
  function prepareHostSwitch(){const original=call;return key=>{
    if(!original||original!==call||key===original.character||document.body.dataset.host!==key||playing)return;
    const resume=original.ready&&!original.trial;
    const turns=original.handoffTurns.filter(t=>t.text.trim());
    // A bare switch command is not the topic. Preserve space for prior turns.
    const last=turns.at(-1);
    if(last?.role==='Player'&&/\b(?:switch|connect|talk|speak|bring)\b/i.test(last.text)&&new RegExp('\\b'+(key==='party'?'scout':key)+'\\b','i').test(last.text))turns.pop();
    const note=resume&&shareHandoff?turns.slice(-4).map(t=>t.role+': '+clip(clean(t.text),480)).join(' | '):'';
    end('Host changed · mic off','host');if(resume)connect(false,note,original.blockTools,original.mode,original);
    return resume;
  };}
  window.addEventListener('pagehide',()=>{trials.length = 0; end(undefined,'pagehide'); renderTrials();});
  navigator.mediaDevices?.addEventListener?.('devicechange',()=>{if(call?.stream)routes(call).catch(()=>{});});
  window.ArcadeLive = {toggle,hangup:()=>end(),onGameState,prepareHostSwitch,get active(){return !!call;}};activity();
  devices.textContent = 'Microphone off · output uses system default'; status.textContent = 'Not connected'; display();
})();
