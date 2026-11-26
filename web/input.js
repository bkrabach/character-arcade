/* Keyboard encoder plus browser Gamepad API, confined to the foreground playfield. */
(() => {
  'use strict';
  const repeatable = new Set(['up','down','left','right','pageup','pagedown']);
  const setupHoldMs=3000;
  function decodeKey(e) {
    if(e.shiftKey || e.ctrlKey || e.altKey || e.metaKey) return null;
    const editing=e.target?.matches?.('input:not([type=checkbox]),textarea');
    return ({ArrowUp:'up',ArrowDown:'down',ArrowLeft:'left',ArrowRight:'right',PageUp:'pageup',PageDown:'pagedown',Escape:'back',Enter:'select',F2:'desk',F3:'talk',...(!editing?{Space:'select',Digit1:'play',Equal:'volumeup',Minus:'volumedown'}:{})})[e.code]||null;
  }
  function padState(p,p1=false) {
    // Saved JOYCODE_5/6 are pointing devices, not navigation sticks. Absolute gun axes can idle at -1.
    if(/retro\s*shooter|0483.*575[01]/i.test(p.id))return [];
    const b=i=>!!p.buttons[i]?.pressed, x=p.axes[0]||0,y=p.axes[1]||0;
    const a=[]; const standard=p.mapping==='standard';
    if(standard&&b(12))a.push('up');else if(standard&&b(13))a.push('down');else if(standard&&b(14))a.push('left');else if(standard&&b(15))a.push('right');
    else if(Math.max(Math.abs(x),Math.abs(y))>.6)a.push(Math.abs(x)>Math.abs(y)?(x>0?'right':'left'):(y>0?'down':'up'));
    // P1B5 is a frontend-only shortcut. Process Menu before Play in the same frame.
    if(p1&&b(4))a.push('desk');
    // BigBox InputBindings.xml: Button1 Select, 2 Back, 4 PageDown, 8 PageUp (one-based).
    // Play has no newer override: BigBoxSettings.xml says Button3. Don't consume rotary axes.
    for(const [i,action] of [[0,'select'],[1,'back'],[2,'play'],[3,'pagedown'],[7,'pageup']])if(b(i))a.push(action);
    // MAME default.cfg START1 and LEDBlinky P1START both specify JOYCODE_1_BUTTON10.
    if(p1&&b(9)&&!a.includes('play'))a.push('play');
    return a;
  }
  function edge(prev, actions, now, fire) {
    const fresh=new Map();for(const a of actions){const held=prev?.get(a);let next=held??(now+380);
      if(prev && (held===undefined || (repeatable.has(a)&&now>=held))){fire(a);if(held!==undefined)next=now+95}fresh.set(a,next)}return fresh;
  }
  const by=k=>document.getElementById(k), menu=by('panelMenu');
  function topDialog(){return document.activeElement?.closest('dialog[open]') || Array.from(document.querySelectorAll('dialog[open]')).at(-1)}
  function open(d,initial){if(!d.open){d.showModal();initial?.focus()}}
  function openMenu(){open(menu,by('collectionButton'))}
  function keyEditor(field){
    const d=by('panelKeys');let draft=field.value, upper=true;
    function draw(){by('keyDraft').textContent=draft||'—';const chars=(upper?'ABCDEFGHIJKLMNOPQRSTUVWXYZ':'abcdefghijklmnopqrstuvwxyz')+'0123456789-.,?!';
      const keys=[...chars,'Space','Delete','Aa','Done'];by('keys').replaceChildren(...keys.map(k=>button(k,()=>{
        if(k==='Done'){field.value=draft;field.dispatchEvent(new Event('input',{bubbles:true}));d.close();field.focus();return}
        if(k==='Aa'){upper=!upper;draw();by('keys').children[keys.indexOf('Aa')].focus();return}
        draft=k==='Delete'?draft.slice(0,-1):(draft+(k==='Space'?' ':k)).slice(0,field.maxLength>=0?field.maxLength:500);by('keyDraft').textContent=draft||'—';})));}
    draw();open(d);by('keys').firstElementChild.focus();
  }
  by('hostMenu').onclick=()=>open(by('hostDesk'),by('host'));
  by('collectionButton').onclick=()=>window.ArcadeCollections?.open();
  // Navigate actual rendered rows/columns, including when disabled controls leave holes.
  function gridTarget(controls,from,a){
    if(a==='pageup'||a==='pagedown')return a==='pageup'?controls[0]:controls.at(-1);
    if(!from)return controls[0];
    const h=a==='left'||a==='right',sign=a==='left'||a==='up'?-1:1;
    const center=el=>{const r=el.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]};
    const [x,y]=center(from),candidates=[];
    for(const el of controls){if(el===from)continue;const [cx,cy]=center(el),dx=cx-x,dy=cy-y;
      if(h&&Math.abs(dy)>1)continue;
      const along=sign*(h?dx:dy),across=Math.abs(h?dy:dx);
      if(along>1)candidates.push({el,along,across});
    }
    return candidates.sort((a,b)=>a.along-b.along||a.across-b.across)[0]?.el;
  }
  const available=()=>!closed&&!playing&&!busy&&!document.hidden&&document.hasFocus();
  const interact=()=>!!window.ArcadeBrowse?.interact();
  function act(a){if(!available()||interact())return;route(a)}
  function route(a){if(a==='talk'){window.ArcadeLive?.toggle();return}
    if(a==='volumeup'||a==='volumedown'){window.ArcadeBrowse?.adjustVolume?.(a==='volumeup'?5:-5);return}
    if(a==='admin'){open(by('options'));window.ArcadeBrowse?.refreshVolume?.();return}
    if(a==='desk'){if(!topDialog())openMenu();return}
    const d=topDialog();if(d&&a==='play')return;
    if(d===by('collectionsDialog')&&window.ArcadeCollections?.input(a))return;
    if(!d){if(a==='back'&&window.ArcadeBrowse?.shelfActive)window.ArcadeBrowse.clearShelf();else if(a==='select')window.ArcadeBrowse?.openDetails();else if(a==='play')launch();else if(repeatable.has(a)&&!window.ArcadeBrowse?.axis(a))move(({left:-1,right:1,up:-1,down:1,pageup:-20,pagedown:20})[a]);return}
    if(a==='back'){d.close();return}
    const controls=[...d.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled)')].filter(el=>el.getClientRects().length);
    let i=controls.indexOf(document.activeElement),el=controls[i];if(a==='select'){
      if(!el){controls[0]?.focus();return}if(el.matches('input[type=range]'))return;if(el.matches('input:not([type=checkbox]),textarea'))keyEditor(el);else if(el.matches('select'))changeChoice(el,1);else el.click();return}
    if(!repeatable.has(a)||!controls.length)return;
    if(el?.matches('select')&&(a==='left'||a==='right')){changeChoice(el,a==='left'?-1:1);return}
    if(el?.matches('input[type=range]')&&(a==='left'||a==='right')){const was=el.value;if(a==='left')el.stepDown();else el.stepUp();if(el.value!==was)for(const n of ['input','change'])el.dispatchEvent(new Event(n,{bubbles:true}));return}
    const grid=el?.closest('.menu-grid,.grid-keys')||(d===menu?by('menuChoices'):d===by('gameInfo')?by('infoActions'):null);
    const step=({left:-1,right:1,up:-1,down:1,pageup:-10,pagedown:10})[a];
    const target=grid?gridTarget(controls.filter(b=>b.closest('.menu-grid,.grid-keys')===grid),el,a):controls[Math.min(controls.length-1,Math.max(0,i+step))];
    target?.focus();target?.scrollIntoView({block:'nearest'});
  }
  function changeChoice(el,d){el.selectedIndex=(el.selectedIndex+d+el.options.length)%el.options.length;el.dispatchEvent(new Event('change',{bubbles:true}))}
  // Left Ctrl and Alt are solo buttons in Big Box. Commit on release so Ctrl+F and other chords remain shortcuts.
  const stop=e=>{e.preventDefault();e.stopImmediatePropagation()};
  let modifier=null,held=new Map(),pads=new Map(),wakeKeys=new Set(),wakePads=new Set(),wakePointer=null;
  const solo={ControlLeft:'select',AltLeft:'back'};
  function reset(){modifier=null;held.clear();pads.clear();wakeKeys.clear();wakePads.clear();wakePointer=null}
  window.addEventListener('blur',reset);document.addEventListener('visibilitychange',reset);
  function begin(k,now){held.set(k,{dialog:topDialog(),since:now})}
  function release(k,now){const h=held.get(k);held.delete(k);if(h&&available()&&h.dialog===topDialog())route(now-h.since>=setupHoldMs?'admin':'back')}
  function tick(now){for(const [k,h] of held){if(h.dialog!==topDialog())held.delete(k);else if(now-h.since>=setupHoldMs){held.clear();route('admin');break}}}
  window.addEventListener('keydown',e=>{if(!available())return;
    const a=solo[e.code]||decodeKey(e);if(modifier&&modifier!==e.code){modifier=null;held.delete('key')}
    if(!a)return;
    if(solo[e.code]){e.stopImmediatePropagation();if(e.code==='AltLeft')e.preventDefault();if(e.repeat||e.shiftKey||e.metaKey||e.altKey&&e.ctrlKey)return;
      if(interact()){wakeKeys.add(e.code);return}modifier=e.code;if(a==='back')begin('key',performance.now());return}
    if(wakeKeys.has(e.code)||e.repeat&&!repeatable.has(a)){stop(e);return}if(interact()){stop(e);wakeKeys.add(e.code);return}
    // Let a keyboard user activate an actual focused button on the playfield.
    if(a==='select'&&!topDialog()&&e.target?.matches?.('button:not(:disabled)'))return;
    stop(e);route(a);
  },true);
  window.addEventListener('keyup',e=>{if(wakeKeys.delete(e.code)){stop(e);return}if(modifier!==e.code)return;modifier=null;if(!available()){held.delete('key');return}stop(e);if(solo[e.code]==='back')release('key',performance.now());else route('select')},true);
  // Hover and pad Select share DOM focus. A stationary cursor cannot reclaim focus after a stick move.
  const control='button:not(:disabled),select:not(:disabled),input:not(:disabled),textarea:not(:disabled)';
  let pointerX,pointerY,marked;
  window.addEventListener('focusin',e=>{marked?.classList.remove('panel-focused');marked=null;if(e.target.closest?.('dialog[open]')&&e.target.matches(control)){marked=e.target;marked.classList.add('panel-focused')}},true);
  window.addEventListener('pointermove',e=>{if(!available()||e.pointerType==='touch'||pointerX===e.clientX&&pointerY===e.clientY)return;pointerX=e.clientX;pointerY=e.clientY;
    const target=e.target.closest?.(control);if(target&&topDialog()&&target.closest('dialog[open]')===topDialog()&&document.activeElement!==target)target.focus({preventScroll:true});},true);
  window.addEventListener('pointerdown',e=>{if(!available())return;wakePointer=null;if(interact()){wakePointer=e.pointerId;stop(e)}},true);
  window.addEventListener('pointerup',e=>{if(wakePointer===e.pointerId)stop(e)},true);
  window.addEventListener('pointercancel',e=>{if(wakePointer===e.pointerId)wakePointer=null},true);
  window.addEventListener('click',e=>{if(!available())return;if(wakePointer!==null||interact()){wakePointer=null;stop(e)}},true);
  function poll(now){requestAnimationFrame(poll);if(!available()){reset();return}
    let readings;try{readings=Array.from(navigator.getGamepads?.()||[]).filter(Boolean)}catch{pads.clear();for(const k of held.keys())if(k!=='key')held.delete(k);return}
    const fresh=new Map(),hadDialog=!!topDialog();const first=readings.find(p=>/TS-RT-JK/i.test(p.id)&&!/TS-RT-JK\s+#\d+/i.test(p.id));
    for(const p of readings){const k=p.index+'|'+p.id,p1=p===first,old=pads.get(k),actions=padState(p,p1);
      if(!actions.length)wakePads.delete(k);
      fresh.set(k,edge(old,actions,now,a=>{if(wakePads.has(k)||!available())return;if(interact()){wakePads.add(k);return}if(a==='play'&&hadDialog)return;if(a==='back'&&p1)begin(k,now);else route(a)}));
      if(old?.has('back')&&!actions.includes('back'))release(k,now);
    }for(const k of pads.keys())if(!fresh.has(k)){held.delete(k);wakePads.delete(k)}pads=fresh;tick(now);}
  // Also invalidate holds if a layer was briefly opened and closed between animation frames.
  if(window.MutationObserver)new MutationObserver(records=>{if(records.some(r=>r.target.tagName==='DIALOG'))held.clear()}).observe(document.body,{subtree:true,attributes:true,attributeFilter:['open']});
  requestAnimationFrame(poll);
  window.ArcadePanel={act,decodeKey,padState,edge,gridTarget};
})();