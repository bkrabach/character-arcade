'use strict';
const $=id=>document.getElementById(id), api=CabinetKit.api, scene=mountScene($('scene'));
let view=null,privateScope=false;const visible=()=>view??games;
let games=[],byId=new Map(),id='',host='bit',playing=false,running='',busy=false,mutating=0,ver=0,selectionVer=0,pendingKey='',previewId='',closed=false,online=false,queue=Promise.resolve(),polling=false;
// Menu observations only; never scrape text fields, host replies or custom playlist names.
const screens=['panelKeys','end','collectionsDialog','gamePlaylists','library','options','hostDesk','gameInfo','panelMenu'];
window.ArcadeView={snapshot(){
 const rows=visible(), at=rows.indexOf(byId.get(id)), video=$('clip'),art=$('art');
 const active=previewId&&!video.hidden&&!video.paused&&!video.ended&&video.readyState>=2;
 const media=active?'preview playing':previewId?'preview pending':art&&!art.hidden&&art.complete&&art.naturalWidth>0?'artwork':'no confirmed media';
 return {selected:id||null,preview:active?previewId:null,media,nearby:at<0||privateScope?[]:rows.slice(Math.max(0,at-1),at+3).filter(g=>g.id!==id).map(g=>g.id),
   ...(!privateScope?{count:rows.length,position:at+1,filtered:view!==null}:{}),privateScope,screen:playing?'game':screens.find(key=>$(key)?.open)||'cabinet',online,
   running,layout:document.body.dataset.layout,attract:document.body.dataset.attract,shelf:!!shelfIDs.length,selectionPending:!!(pendingKey||pendingPick||mutating)};
},game:key=>byId.get(key)};
function txt(key,s){$(key).textContent=s??''}function notice(s){txt('notice',s)}function event(name){api('event',{event:name}).catch(()=>{})}function fail(e){notice(e?.message||'Cabinet unavailable.');event('action.error')}
window.addEventListener('error',()=>event('browser.error'));window.addEventListener('unhandledrejection',()=>event('browser.rejection'));
function button(s,fn){let b=document.createElement('button');b.textContent=s;b.onclick=fn;return b}
function playLabel(g){const mode=String(g.playMode||g.players||'').trim();return /^\d+$/.test(mode)?`${mode}P`:mode}
const flagsKey='character-arcade.game-flags.v1';
function readFlags(){try{const value=JSON.parse(window.localStorage.getItem(flagsKey));return Object.fromEntries(Object.entries(value||{}).filter(([,v])=>Number.isInteger(v)&&v>=1&&v<=3))}catch{return {}}}
let gameFlags=readFlags();
const flags=key=>Object.hasOwn(gameFlags,key)?gameFlags[key]:0;
const broken=key=>!!(flags(key)&2);
function paintGameInfo(){
 const g=byId.get(id),isFavorite=!!(flags(id)&1),isBroken=broken(id);
 txt('infoTitle',g?.title||'No game selected');txt('infoMeta',g?[g.genre,playLabel(g),isBroken?'Marked broken on this cabinet':g.playable?'Ready to play':'Catalog only'].filter(Boolean).join(' · '):'');
 $('meta').replaceChildren(...(g?[g.year,g.rom]:[]).filter(Boolean).map(s=>{const n=document.createElement('span');n.textContent=s;return n}));
 txt('infoDescription',g?.description||(g?'No description available.':''));
 for(const [key,on,add,remove] of [['favoriteToggle',isFavorite,'Add to favorites','Remove from favorites'],['brokenToggle',isBroken,'Mark broken','Clear broken mark']]){
   $(key).disabled=!g;$(key).setAttribute?.('aria-pressed',String(on));txt(key,on?remove:add);
 }
 $('playlistDetails').disabled=!g;
 $('detailsStart').disabled=!canShow()||!!pendingKey||!g?.playable||isBroken;
}
let favoritesScope=false;
function toggleFlag(bit){
 if(!$('gameInfo').open||!byId.has(id))return;
 const next={...gameFlags,[id]:flags(id)^bit};if(!next[id])delete next[id];
 try{window.localStorage.setItem(flagsKey,JSON.stringify(next));gameFlags=next;
   const on=!!(flags(id)&bit);paintGameInfo();updateButtons();
   const status=bit===1?(on?'Added to favorites.':'Removed from favorites.'):(on?'Marked broken locally. Start is disabled until you clear this mark.':'Broken mark cleared.');
   if(bit===1&&favoritesScope&&!on){$('gameInfo').close();applyFavorites();notice(status)}else txt('infoStatus',status);
 }catch{txt('infoStatus','Could not save this change to the cabinet browser.')}
}
function openDetails(){if(!canShow()||!byId.has(id)||$('gameInfo').open)return;paintGameInfo();txt('infoStatus','');$('gameInfo').showModal();($('detailsStart').disabled?$('favoriteToggle'):$('detailsStart')).focus()}
$('detailsButton').onclick=openDetails;
$('detailsStart').onclick=()=>{if(!$('gameInfo').open||$('detailsStart').disabled||pendingKey||pendingPick)return;$('gameInfo').close();launch()};
$('favoriteToggle').onclick=()=>toggleFlag(1);$('brokenToggle').onclick=()=>toggleFlag(2);
let playlistDraft=null,playlistBusy=false;
async function openGamePlaylists(){
 const game=byId.get(id),dialog=$('gamePlaylists'),save=$('saveGamePlaylists');
 if(!game||!$('gameInfo').open||dialog.open||playlistBusy)return;
 const draft={game:game.id};playlistDraft=draft;save.disabled=true;$('gamePlaylistChoices').replaceChildren();
 txt('gamePlaylistsTitle',game.title);txt('gamePlaylistsStatus','Loading playlists…');dialog.showModal();
 try{
   const data=await api('playlists');if(playlistDraft!==draft||!dialog.open)return;
   const lists=data.lists.filter(list=>list.kind==='manual');draft.revision=data.revision;
   draft.wanted=new Set(lists.filter(list=>list.games.includes(draft.game)).map(list=>list.id));
   $('gamePlaylistChoices').replaceChildren(...lists.map(list=>{
     const selected=()=>draft.wanted.has(list.id);
     const row=button('',()=>{if(playlistBusy||playlistDraft!==draft)return;if(selected())draft.wanted.delete(list.id);else draft.wanted.add(list.id);paint()});
     const paint=()=>{row.textContent=`${selected()?'✓':'○'} ${list.name}`;row.setAttribute?.('aria-pressed',String(selected()))};paint();return row;
   }));
   txt('gamePlaylistsStatus',lists.length?'Choose collections, then save.':'No editable collections yet. Create a manual collection in Collections.');save.disabled=!lists.length;
 }catch{if(playlistDraft===draft&&dialog.open)txt('gamePlaylistsStatus','Could not load playlists.')}
}
$('playlistDetails').onclick=openGamePlaylists;
$('saveGamePlaylists').onclick=async()=>{
 const d=playlistDraft,dialog=$('gamePlaylists'),save=$('saveGamePlaylists');
 if(!dialog.open||!d?.wanted||save.disabled||playlistBusy)return;
 playlistBusy=true;save.disabled=true;txt('gamePlaylistsStatus','Saving memberships…');
 try{
   const saved=await api('playlists',{op:'memberships',game:d.game,lists:[...d.wanted],revision:d.revision});
   const actual=saved.lists.filter(list=>list.kind==='manual'&&list.games.includes(d.game)).map(list=>list.id);
   if(actual.length!==d.wanted.size||actual.some(k=>!d.wanted.has(k)))throw Error('Membership not confirmed');
   if(dialog.open&&playlistDraft===d){dialog.close();if(id===d.game)txt('infoStatus','Playlist memberships saved. Reopen a playlist to refresh its shelf.')}
 }catch{if(dialog.open&&playlistDraft===d)txt('gamePlaylistsStatus','Memberships could not be confirmed. Reopen to reload before trying again.')}
 finally{playlistBusy=false}
};
function serial(fn){mutating++;ver++;const task=queue.then(fn);queue=task.catch(()=>{});return task.finally(()=>{mutating--;ver++})}
let previewSerial=0;
function stopVideo(){previewSerial++;let v=$('clip');v.hidden=true;previewId='';v.pause();v.removeAttribute('src');v.load();txt('preview','Preview')}
function cancel(){stopVideo();scene.reset(host)}
function renderHost(key){host=Object.hasOwn(Hosts,key)?key:'bit';const h=Hosts[host];document.body.dataset.host=host;$('host').value=host;scene.reset(host);txt('identity',h.name);txt('location',h.location);txt('intro',h.intro);txt('channel',h.channel);txt('medium',h.medium);txt('resident','');txt('reply',h.intro);paintBrowse()}
function updateButtons(){const key=pendingKey||id,g=byId.get(key);$('launch').disabled=!online||closed||busy||playing||!!queuedStart||!g?.playable||broken(key);txt('launch',playing?'Game running':busy?'Starting…':broken(key)?'Marked broken':pendingKey?'Selecting…':'Start game');$('preview').disabled=!canShow()||!byId.has(id);$('detailsButton').disabled=!canShow()||!byId.has(id);for(const n of ['browse','favoritesButton'])$(n).disabled=!canShow();if($('gameInfo').open)paintGameInfo();txt('signal',!online?'OFFLINE':playing?'IN GAME':'LINK ACTIVE')}
function renderGame(key){const changed=id!==key;id=key;document.body.dataset.game=key;const g=byId.get(id);stopVideo();const status=g?`${g.title} · ${visible().indexOf(g)+1} of ${visible().length}`:'No games available';if($('selectionStatus').textContent!==status)txt('selectionStatus',status);if(changed)txt('infoStatus','');$('art').hidden=true;$('placeholder').hidden=false;if(g)$('art').src='/media/art/'+encodeURIComponent(id);else $('art').removeAttribute('src');updateButtons();paintBrowse();if($('library').open)search()}
$('art').onload=()=>{$('art').hidden=false;$('placeholder').hidden=true};$('art').onerror=()=>{$('art').hidden=true;$('placeholder').hidden=false};
function sync(s){
 const resumed=(!online||playing)&&!s.playing, entering=!playing&&!!s.playing, returning=playing&&!s.playing;
 online=true;playing=!!s.playing;running=playing&&byId.has(s.game)?s.game:'';
 if(entering){selectionIntent();cancel()}
 if(returning)syncVolume();
 if(host!==s.character&&Object.hasOwn(Hosts,s.character)){cancel();renderHost(s.character)}
 const next=(!view||view.some(g=>g.id===s.selected))&&byId.has(s.selected)?s.selected:id;
 if(next!==id){cancel();renderGame(next)}
 updateButtons();window.ArcadeLive?.onGameState(s);
 if(resumed)window.dispatchEvent?.(new Event('arcade:browse-resumed'));
}
async function refresh(){if(polling||mutating||closed)return;polling=true;const v=ver;try{if(!games.length){const a=await api('games');if(!Array.isArray(a))throw Error('Invalid game catalog');games=a.filter(g=>g&&typeof g.id==='string').sort((a,b)=>a.title.localeCompare(b.title, 'en', {numeric:true}));byId=new Map(games.map(g=>[g.id,g]));}const s=await api('state');if(v===ver&&!mutating){if(!online)notice('Cabinet connected');sync(s);if(!started&&!playing){started=true;await startup()}if(!games.length)renderGame('')}}catch(e){if(v===ver){online=false;updateButtons();notice('Cabinet offline · retrying')}}finally{polling=false}}
let deferredSelect='', pendingPick=null, queuedStart=null; // Separate confirmed server writes from player intent.
function selectionIntent(key=''){pendingKey=key;pendingPick=null;ver++;updateButtons();return ++selectionVer}
async function restoreSelection(n){
 if(!deferredSelect||n!==selectionVer||!canShow()||!byId.has(id))return;
 const previous=id;
 if(previous===deferredSelect){deferredSelect='';return}
 try{
   const back=await api('select',{id:previous});
   if(back?.ok!==true||back.selected!==previous||back.playing!==false)throw Error('Previous selection could not be confirmed');
   deferredSelect='';
 }catch(e){deferredSelect='';if(n===selectionVer)fail(e);}
}
async function choose(key,{commit=()=>{},player=false,isCurrent=()=>true,receipt=()=>({selected:key})}={}){
 const n=selectionIntent(player?key:'');
 const current=()=>n===selectionVer&&canShow()&&isCurrent();
 const superseded={error:'Display request superseded or unavailable'};
 try{
   const result=await serial(async()=>{
     if(!current()){await restoreSelection(n);return superseded;}
     try{
       // Even a locally highlighted ID needs a fresh authoritative acknowledgement.
       const s=await api('select',{id:key});
       if(s?.ok!==true||s.selected!==key||s.playing!==false)throw Error('Selection not acknowledged');
       deferredSelect=key;
       if(!current()){await restoreSelection(n);return superseded;}
       cancel();commit();renderGame(key);deferredSelect='';
       if(!attracting&&started)remember(key);
       return receipt();
     }catch(e){await restoreSelection(n);throw e;}
   });
   return (result.error||(current()&&id===key))?result:superseded;
 }catch(e){if(current())fail(e);return {error:'Selection not confirmed'};}
 finally{if(n===selectionVer){pendingKey='';pendingPick=null;updateButtons();}}
}
function select(key){if(!canShow()||!visible().some(g=>g.id===key))return Promise.resolve({error:'Game unavailable'});const done=choose(key,{player:true});pendingPick={key,revision:selectionVer,done};return done}
function cursor(){return pendingKey||id}
function move(d){const list=visible();if(!list.length||!canShow())return;const pos=list.indexOf(byId.get(cursor()));const i=pos<0?(d<0?list.length-1:0):Math.abs(d)>1?Math.max(0,Math.min(list.length-1,pos+d)):(pos+d+list.length)%list.length;select(list[i].id)}
function applyScope(scope){
 const wasMutating=mutating;selectionIntent();shelfIDs=[];priorScope=null;view=scope.view;privateScope=scope.privateScope;favoritesScope=scope.favoritesScope===true;
 const rows=visible(), retained=rows.some(g=>g.id===id);
 renderGame(retained?id:'');
 // A superseded POST may still have reached the server. Make the new scope's
 // selection the last intent even when its target was already highlighted.
 if(!retained||wasMutating){const next=rows.find(g=>g.id===(retained?id:scope.selected))||rows[0];if(next)select(next.id);}
}
function applyFavorites(){applyScope({view:games.filter(g=>flags(g.id)&1),privateScope:true,favoritesScope:true})}
window.ArcadeLibrary={games:()=>games,current:()=>id,select:key=>visible().some(g=>g.id===key)?select(key):window.ArcadeShow.focus(key),filter:(ids,listId,scope)=>{
 const allowed=new Set(ids),rows=games.filter(g=>allowed.has(g.id));applyScope({view:scope?.unfiltered===true&&rows.length===games.length?null:rows,privateScope:scope?.privateScope===true});if(typeof listId==='string')savePref({lastPlaylist:listId});
}};
let hostIntent=0;
async function setHost(key,isCurrent=null){
 if(!Object.hasOwn(Hosts,key)||!canShow()||(isCurrent&&!isCurrent()))return false;
 const n=++hostIntent, current=()=>n===hostIntent&&canShow()&&(!isCurrent||isCurrent());
 if(key===host&&!mutating)return !isCurrent;
 const finish=window.ArcadeLive?.prepareHostSwitch?.();
 try{return await serial(async()=>{
   if(!current())return false;
   const s=await api('character',{character:key});
   if(s?.ok!==true||s.character!==key)throw Error('Host switch not acknowledged');
   const deliberate=current()&&s.playing===false&&key!==host;
   if(deliberate){cancel();renderHost(key);const resumed=finish?.(key);sync(s);return !isCurrent||resumed===true}
   // The server may already have committed. Reconcile UI state, but do not restart audio.
   sync(s);return false;
 });}catch(e){fail(e);await refresh();return false}
}
function cycleHost(){let keys=Object.keys(Hosts);return setHost(keys[(keys.indexOf(host)+1)%keys.length])}
async function launch(expected=null,isCurrent=()=>true){
 const denied=status=>({ok:false,status});
 if(expected!==null&&(expected!==id||pendingPick||pendingKey||mutating||!isCurrent()))return denied('selection_changed');
 if($('launch').disabled||!canShow()||document.hidden||attracting||document.querySelector('dialog[open]'))return denied('launch_unavailable');
 const pick=pendingPick, key=pick?.key||id;
 if(!byId.get(key)?.playable)return;
 if(pick){
   queuedStart=pick;updateButtons();
   const result=await pick.done;
   queuedStart=null;updateButtons();
   if(result.selected!==key||selectionVer!==pick.revision||id!==key||!canShow()||broken(key)||document.hidden||document.querySelector('dialog[open]'))return;
 }
 const revision=selectionIntent();cancel();busy=true;updateButtons();
 try{
   await writes;
   const s=await serial(()=>isCurrent()&&selectionVer===revision&&id===key&&online&&!playing&&!closed&&!broken(key)&&!document.hidden&&!attracting&&!document.querySelector('dialog[open]')?api('launch',{id:key,expected_selected:key}):null);
   if(!s)return denied('launch_superseded');
   if(s.ok!==true||s.selected!==key||s.game!==key||s.playing!==true)throw Error('Launch not confirmed');
   sync(s);notice('Launch acknowledged · '+byId.get(key).title);
   return {ok:true,game:s.game,gameRun:s.gameRun??null};
 }catch(e){fail(e);return denied('launch_unconfirmed')}finally{busy=false;updateButtons()}
}
async function preview(key,{automatic=false,isCurrent=()=>true}={}){
 if(playing||busy||closed||document.hidden||!online||key!==id||!byId.has(key)||!isCurrent())return;
 stopVideo();const ticket=previewSerial,v=$('clip');previewId=key;
 v.src='/media/video/'+encodeURIComponent(key);txt('preview','Stop preview');
 const current=()=>ticket===previewSerial&&previewId===key;
 try{
   if(!isCurrent()){stopVideo();return}
   await v.play();
   if(current()){if(!isCurrent()){stopVideo();return}v.hidden=false;event('preview.play')}
 }catch{if(current()){const stale=!isCurrent();stopVideo();if(!stale){if(!automatic)notice('No playable video for '+byId.get(key).title);event('preview.unavailable')}}}
}
$('clip').onended=()=>{if($('clip').ended)stopVideo()};function togglePreview(){if(previewId)stopVideo();else preview(id)}
$('host').onchange=e=>setHost(e.target.value);$('launch').onclick=()=>launch();$('preview').onclick=togglePreview;
const searchPageSize=30;let searchPage=0;
function search(){
 const normalize=s=>String(s??'').normalize('NFKD').toLowerCase().replace(/\p{M}/gu,'').replace(/[^\p{L}\p{N}]+/gu,' ').trim();
 const q=normalize($('search').value.slice(0,180)),tokens=q.split(' ');
 const rows=q?visible().map(g=>{
   const title=normalize(g.title),rom=normalize(g.rom),genre=normalize(g.genre);
   const score=title===q||rom===q?0:title.startsWith(q)?1:title.includes(q)?2:tokens.every(t=>title.includes(t)||rom.includes(t)||genre.includes(t))?3:Infinity;
   return {g,score};
 }).filter(r=>Number.isFinite(r.score)).sort((a,b)=>a.score-b.score).map(r=>r.g):visible();
 searchPage=Math.max(0,Math.min(searchPage,Math.ceil(rows.length/searchPageSize)-1));
 const start=searchPage*searchPageSize,end=Math.min(start+searchPageSize,rows.length);
 $('results').replaceChildren(...rows.slice(start,end).map(g=>button(g.title,()=>{$('library').close();if($('panelMenu').open)$('panelMenu').close();select(g.id).catch(fail)})));
 txt('searchCount',rows.length?`${rows.length} ${rows.length===1?'match':'matches'} · ${start+1}–${end} shown`:'No matching games');
 $('resultsPrev').disabled=start===0;$('resultsNext').disabled=end===rows.length;
}
function pageSearch(delta){searchPage+=delta;search();$('results').children[0]?.focus?.()}
$('resultsPrev').onclick=()=>pageSearch(-1);$('resultsNext').onclick=()=>pageSearch(1);
$('browse').onclick=()=>{searchPage=0;search();$('library').showModal();$('search').focus()};$('search').oninput=()=>{searchPage=0;search()};document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());$('quit').onclick=()=>{$('options').close();$('end').showModal()};$('confirmQuit').onclick=async()=>{try{await api('quit',{});closed=true;online=false;cancel();window.ArcadeLive?.hangup();updateButtons();$('end').close();notice('Session ended · close this window')}catch(e){fail(e)}};
$('favoritesButton').onclick=()=>{if(!canShow())return;$('panelMenu').close();applyFavorites()};
$('ptt').onclick=()=>window.ArcadeLive?.toggle();
document.addEventListener('visibilitychange',()=>{if(document.hidden)cancel()});
let prefs={startup:'first',scope:'all',attract:'off',layout:'auto'},started=false,shelfIDs=[],priorScope=null,attracting=false,idleAt=Date.now(),lastCycle=0,awake=0,cycling=false;
const prefKeys=['startup','scope','attract','layout'];
let fullShelf=false,paintedFullShelf;
let writes=Promise.resolve(),rememberTimer;
function savePref(change){Object.assign(prefs,change);writes=writes.catch(()=>{}).then(()=>api('preferences',change)).catch(()=>notice('Preference could not be saved'));return writes}
function remember(key){clearTimeout(rememberTimer);rememberTimer=setTimeout(()=>savePref({lastGame:key}),400)}
function paintPrefs(){for(const key of prefKeys){const e=$(key+'Pref');if(e)e.value=String(prefs[key]);}paintBrowse()}
let volumeQueue=Promise.resolve();
function systemVolume(body){
 const next=volumeQueue.then(async()=>{
   const slider=$('volumePref');
   try{
     const s=await api('volume',body);
     if(s?.ok!==true||!Number.isInteger(s.percent)||s.percent<0||s.percent>100)throw Error('No volume receipt');
     slider.value=String(s.percent);slider.disabled=false;slider.title=`Windows master volume ${s.percent}%`;
     if(body)notice(slider.title);
     return s;
   }catch{slider.disabled=true;slider.title='Windows master volume not confirmed';if(body)notice(slider.title);return {ok:false,status:'volume_unconfirmed'}}
 });
 volumeQueue=next.catch(()=>{});return next;
}
function adjustVolume(delta){return systemVolume({delta})}
function syncVolume(){return systemVolume()}
$('volumePref').onchange=e=>systemVolume({percent:Number(e.target.value)});
for(const key of prefKeys){const e=$(key+'Pref');if(e)e.onchange=()=>{savePref({[key]:e.value});paintPrefs();wake()}}
async function startup(){try{const p=await api('preferences');for(const k of [...prefKeys,'lastGame','lastPlaylist'])if(p&&p[k]!==undefined)prefs[k]=p[k];paintPrefs();if(prefs.scope==='last'&&prefs.lastPlaylist)await window.ArcadeCollections?.restore(prefs.lastPlaylist);const rows=visible();const target=prefs.startup==='last'?rows.find(g=>g.id===prefs.lastGame):prefs.startup==='random'?rows[Math.floor(Math.random()*rows.length)]:rows[0];if(target)await select(target.id)}catch{notice('Browsing with session defaults')}}
const letterKeys=[...'#ABCDEFGHIJKLMNOPQRSTUVWXYZ'];
let indexedRows,letterIndex;
function letterKey(game){return game?.title.trim().normalize('NFKD').charAt(0).toUpperCase().match(/^[A-Z]$/)?.[0]??'#'}
function letterTargets(){const rows=visible();if(rows!==indexedRows){indexedRows=rows;letterIndex=new Map();for(const g of rows){const key=letterKey(g);if(!letterIndex.has(key))letterIndex.set(key,g.id)}}return letterIndex}
function paintLetterRail(wheel,game){
 const targets=letterTargets(),keys=letterKeys.filter(k=>targets.has(k)),at=game?keys.indexOf(letterKey(game)):-1,radius=wheel?3:2;
 txt('browseAxis',wheel?'↑ ↓ Games · ← → Letters':document.body.dataset.layout==='tiles'?'Stick: games':'← → Games · ↑ ↓ Letters');
 // Center the current letter and preview wrapped neighbors on the stick's letter axis.
 $('letterRail').replaceChildren(...Array.from({length:2*radius+1},(_,i)=>{const n=document.createElement('span'),offset=i-radius;
   const k=at<0||Math.abs(offset)>=keys.length?'':keys[(at+offset+keys.length)%keys.length];
   n.textContent=k||(offset===0?'—':'');if(offset===0){n.dataset.current='true';if(k)n.setAttribute?.('aria-current','true')}return n}));
}
// Fixed-width cards virtualize the horizontal shelf without changing browse order.
function paintFullShelf(shelf,card,at){
 const pitch=152, ids=shelfIDs;
 let p=paintedFullShelf;
 if(p?.ids!==ids){
   const scroller=document.createElement('div'),track=document.createElement('div');
   scroller.setAttribute('role','region');scroller.setAttribute('aria-label','All matching games');scroller.tabIndex=0;
   Object.assign(scroller.style,{overflowX:'auto',overflowY:'hidden',scrollbarWidth:'thin',flex:'1 1 0',minWidth:'0'});
   Object.assign(track.style,{position:'relative',width:`${ids.length*pitch}px`,height:'2.8em'});
   scroller.append(track);
   const count=document.createElement('span');count.textContent=`${ids.length} ${ids.length===1?'match':'matches'}`;
   shelf.replaceChildren(count,scroller,button('Leave shelf',clearShelf));
   paintedFullShelf=p={ids,scroller,track};
   scroller.onscroll=()=>{if(paintedFullShelf===p)p.paint()};
 }
 const {scroller,track}=p;
 p.paint=()=>{
   const first=Math.floor((scroller.scrollLeft||0)/pitch),width=scroller.clientWidth||pitch;
   const start=Math.max(0,first-2),end=Math.min(ids.length,first+Math.ceil(width/pitch)+3);
   if(p.start===start&&p.end===end&&p.selected===at)return;
   const focused=track.contains?.(document.activeElement);
   const focusedRank=focused?document.activeElement.dataset.rank:null;
   const cards=ids.slice(start,end).map((key,i)=>{
     const b=card(byId.get(key),true);b.dataset.rank=String(start+i);
     Object.assign(b.style,{position:'absolute',left:`${(start+i)*pitch}px`,width:`${pitch-4}px`,maxWidth:'none',height:'100%'});
     return b;
   });
   track.replaceChildren(...cards);
   if(focused)(cards.find(b=>b.dataset.rank===focusedRank)||scroller).focus({preventScroll:true});
   Object.assign(p,{start,end,selected:at});
 };
 if(p.selected!==at&&at>=0){
   const left=at*pitch, windowLeft=scroller.scrollLeft||0,width=scroller.clientWidth||pitch;
   if(left<windowLeft||left+pitch>windowLeft+width)scroller.scrollLeft=left;
 }
 p.paint();
}
window.addEventListener('resize',()=>paintedFullShelf?.paint());
function paintBrowse(){const layout=prefs.layout==='auto'?({bit:'focus',party:'tiles',raster:'wheel'}[host]):prefs.layout;document.body.dataset.layout=layout;
 const rows=visible(),at=rows.findIndex(g=>g.id===id),near=$('neighbors'),shelf=$('hostShelf');
 paintGameInfo();paintLetterRail(layout==='wheel',rows[at]);
 const card=(g,onShelf=false,offset=0)=>{const b=button(g.title,()=>select(g.id).catch(fail));b.dataset.current=String(g.id===id);b.setAttribute?.('aria-current',String(g.id===id));const status=!g.playable?'Catalog only':broken(g.id)?'Marked broken':null;b.title=[g.title,status].filter(Boolean).join(' · ');if(onShelf&&(status||playLabel(g))){const mode=document.createElement('small');mode.textContent=[status,playLabel(g)].filter(Boolean).join(' · ');b.append(mode)}
   if(!onShelf){
     b.dataset.decorated='1';b.dataset.distance=String(Math.min(3,Math.abs(offset)));
     b.setAttribute?.('aria-label',g.title);
     const name=document.createElement('span'),img=document.createElement('img');name.className='cardName';name.textContent=g.title;
     img.alt='';img.hidden=true;img.decoding='async';img.onload=()=>{img.hidden=false;name.hidden=true};img.onerror=()=>{img.hidden=true;name.hidden=false};
     b.replaceChildren(img,name);img.src='/media/logo/'+encodeURIComponent(g.id);
   }return b};
 if(near){
   const hadFocus=near.contains?.(document.activeElement);
   let cards=[];
   if(layout==='wheel'&&at>=0)cards=Array.from({length:7},(_,i)=>{
     const offset=i-3,g=rows[at+offset];if(g)return card(g,false,offset);
     const gap=document.createElement('span');gap.className='wheel-gap';gap.dataset.distance=String(Math.abs(offset));gap.setAttribute('aria-hidden','true');return gap;
   });
   else if(layout==='tiles'){const start=Math.max(0,Math.floor(at/9)*9);cards=rows.slice(start,start+9).map(g=>card(g));}
   else {const start=Math.max(0,Math.min(rows.length-3,at-1));cards=rows.slice(start,start+3).map(g=>card(g));}
   near.replaceChildren(...cards);
   if(hadFocus)near.querySelector('[data-current=true]')?.focus({preventScroll:true});
 }
 if(shelf){shelf.hidden=!shelfIDs.length;
   if(fullShelf&&shelfIDs.length){shelf.setAttribute('aria-label','Filtered matches');paintFullShelf(shelf,card,at);}
   else{paintedFullShelf=undefined;shelf.setAttribute('aria-label','Host recommendations');shelf.replaceChildren(...shelfIDs.map(k=>card(byId.get(k),true)),...(shelfIDs.length?[button('Leave shelf',clearShelf)]:[]));}
 }}
function clearShelf(){if(shelfIDs.length)applyScope(priorScope);else if(mutating&&id&&canShow())return select(id);else selectionIntent()}
function canShow(){return online&&!playing&&!busy&&!closed}
const publicFacetChecks={
 players:(g,v)=>{const mode=String(g.playMode||g.players||'').toLowerCase();const numbers=Array.from(mode.matchAll(/\b(\d+)[\s-]+players?\b/g),m=>Number(m[1]));return (numbers.length?Math.max(...numbers):mode.includes('single player')?1:g.maxPlayers)===v},
 mode:(g,v)=>{const mode=String(g.playMode||g.players||'').toLowerCase();return v==='solo'?/\bsingle[\s-]+player\b/.test(mode)||g.maxPlayers===1&&!/alternating|simultaneous/.test(mode):new RegExp('\\b'+v+'\\b').test(mode)},
 decade:(g,v)=>Number.isInteger(g.year)&&g.year>=v&&g.year<v+10,
 genre:(g,v)=>String(g.genre||'').split(';').some(s=>[s,s.split('/')[0]].some(x=>x.trim().toLowerCase()===v.toLowerCase())),
 availability:(g,v)=>(g.playable===true)===(v==='ready')
};
function validPublicRules(rules){
 if(!rules||typeof rules!=='object'||Array.isArray(rules))return false;
 const entries=Object.entries(rules);
 return entries.length>0&&entries.every(([k,v])=>Object.hasOwn(publicFacetChecks,k)&&({
   players:()=>Number.isInteger(v)&&v>=1&&v<=99, mode:()=>['solo','simultaneous','alternating'].includes(v),
   decade:()=>Number.isInteger(v)&&v>=1900&&v<=2090&&v%10===0,
   genre:()=>typeof v==='string'&&!!v.trim()&&v===v.trim()&&v.length<=64&&!/[\p{C}]/u.test(v),
   availability:()=>['ready','catalog_only'].includes(v)
 })[k]());
}
async function voiceBrowse(args,isCurrent){
 const unavailable={status:'unavailable'}, invalid={status:'invalid_request'}, superseded={status:'not_confirmed'};
 if(!args||typeof args!=='object'||Array.isArray(args))return invalid;
 const {op,letter,direction,target,rules}=args, fields=Object.keys(args).length;
 if(op==='page'?fields!==3||!['library','shelf'].includes(target)||!['previous','next'].includes(direction):
    op==='letter'?fields!==2||typeof letter!=='string'||!letterKeys.includes(letter):
    op==='filter'?fields!==2||!validPublicRules(rules):!['favorites','leave_shelf'].includes(op)||fields!==1)return invalid;
 const allowed=()=>{
   const dialog=document.querySelector('dialog[open]');
   return canShow()&&!document.hidden&&isCurrent()&&(!dialog||op==='page'&&target==='library'&&dialog===$('library'));
 };
 if(!allowed())return unavailable;
 if(wake())return {status:'woke_only'};
 // Do not turn private membership into a letter or page-boundary oracle.
 if(privateScope&&(op==='letter'||op==='page'))return unavailable;
 if(op==='page'&&target==='library'){
   if(!$('library').open)return unavailable;
   if($(direction==='next'?'resultsNext':'resultsPrev').disabled)return {status:'boundary'};
   const previous=searchPage;
   pageSearch(direction==='next'?1:-1);
   return allowed()&&$('library').open&&searchPage!==previous?{status:'shown'}:superseded;
 }
 if(op==='page'||op==='letter'){
   const rows=visible();let key;
   if(op==='letter')key=letterTargets().get(letter);
   else {
     if(!shelfIDs.length)return unavailable;
     const at=rows.findIndex(g=>g.id===id), size=12;
     const next=(Math.floor(at/size)+(direction==='next'?1:-1))*size;
     if(at<0||next<0||next>=rows.length)return {status:'boundary'};
     key=rows[next].id;
   }
   if(!key)return {status:'no_match'};
   const result=await choose(key,{isCurrent:allowed});
   return allowed()&&result.selected===key?{status:'shown'}:superseded;
 }
 const restore=op==='leave_shelf'?priorScope:null;
 if(op==='leave_shelf'&&(!shelfIDs.length||!restore))return unavailable;
 const scope=restore||(op==='favorites'?{view:games.filter(g=>flags(g.id)&1),privateScope:true,favoritesScope:true}:
   {view:games.filter(g=>Object.entries(rules).every(([k,v])=>publicFacetChecks[k](g,v))),privateScope:false});
 const rows=scope.view??games;
 if(op==='filter'&&!rows.length)return {status:'no_match'};
 const key=[scope.selected,id].find(gid=>rows.some(g=>g.id===gid))??rows[0]?.id;
 const commit=()=>{shelfIDs=[];priorScope=null;view=scope.view;privateScope=scope.privateScope;favoritesScope=scope.favoritesScope===true;searchPage=0};
 if(key){const result=await choose(key,{commit,isCurrent:allowed});return allowed()&&result.selected===key?{status:'shown'}:superseded;}
 const n=selectionIntent();
 return serial(()=>{
   if(n!==selectionVer||!allowed())return superseded;
   commit();cancel();renderGame('');return {status:'shown'};
 });
}
window.ArcadeShow={
 get intent(){return selectionVer},
 get shelfToken(){return shelfIDs},
 browse:voiceBrowse,
 async all(isCurrent=()=>true){
   if(!canShow()||!isCurrent())return {error:'Full library display unavailable'};
   wake();const key=byId.has(id)?id:games[0]?.id;
   const commit=()=>{view=null;privateScope=false;favoritesScope=false;shelfIDs=[];priorScope=null;searchPage=0;$('search').value='';window.ArcadeCollections?.resetScope?.();savePref({lastPlaylist:''})};
   const receipt=()=>({filtered:false,count:visible().length,selected:id||null});
   const emptyIntent=key?null:selectionIntent();
   const result=key?await choose(key,{commit,isCurrent,receipt}):await serial(async()=>{
     if(emptyIntent!==selectionVer||!canShow()||!isCurrent())return {error:'Display request superseded'};
     commit();renderGame('');return receipt();
   });
   if(result.error||view!==null||privateScope||!canShow()||!isCurrent())return {error:result.error||'Display request superseded'};
   return result;
 },
 async focus(key,isCurrent=()=>true){
   if(!canShow()||!isCurrent()||!byId.has(key))return {error:'Game unavailable'};
   wake();
   const commit=()=>{if(!visible().some(g=>g.id===key)){
     const restore=priorScope?.view?.some(g=>g.id===key)?priorScope:null;
     shelfIDs=[];priorScope=null;view=restore?.view??null;privateScope=restore?.privateScope??false;favoritesScope=restore?.favoritesScope===true;
   }};
   return choose(key,{commit,isCurrent,receipt:()=>({selected:key,title:byId.get(key).title})});
 },
 async shelf(keys,isCurrent=()=>true,options={}){
   const all=options.all===true;
   if(!canShow()||!isCurrent()||!Array.isArray(keys)||!keys.length||keys.length>(all?byId.size:12)||new Set(keys).size!==keys.length)return {error:'Shelf requires distinct catalog IDs'};
   const ids=keys.slice(),rows=Array.from(ids,k=>byId.get(k));
   if(rows.some(g=>!g||(!all&&!g.playable)))return {error:'Shelf requires known catalog IDs (ready only for recommendations)'};
   const playable=rows.reduce((n,g)=>n+Number(g.playable===true),0);
   if(all&&(options.playable_total!==playable||options.catalog_only_total!==ids.length-playable||!$('hostShelf')))return {error:'Full match shelf does not agree with the cabinet catalog'};
   wake();
   const commit=()=>{
     if(!shelfIDs.length)priorScope={view,privateScope,favoritesScope,selected:id};
     shelfIDs=ids;fullShelf=all;view=rows;privateScope=false;favoritesScope=false;
   };
   return choose(ids[0],{commit,isCurrent,receipt:()=>{
     if(all&&(visible()!==rows||$('hostShelf').hidden||paintedFullShelf?.ids!==ids))return {error:'Full match shelf was not confirmed'};
     event('shelf.show');
     return all?{filtered:true,count:ids.length,playable_total:playable,catalog_only_total:ids.length-playable}:{ids:ids.slice(),count:ids.length};
   }});
 },switchHost:setHost
};
function wake(){const was=attracting;awake++;idleAt=Date.now();attracting=false;delete document.body.dataset.attract;if(was){stopVideo();remember(id);event('attract.wake')}return was}
function axis(a){
 if(!['up','down','left','right'].includes(a))return false;
 const layout=document.body.dataset.layout,vertical=layout==='wheel',step=a==='up'||a==='left'?-1:1;
 if(layout==='tiles'){
   const rows=visible(),at=rows.indexOf(byId.get(cursor())),delta={left:-1,right:1,up:-3,down:3}[a];
   if(at>=0&&rows[at+delta]&&!(a==='left'&&at%3===0)&&!(a==='right'&&at%3===2))select(rows[at+delta].id);
   return true;
 }
 if((a==='up'||a==='down')===vertical){move(step);return true}
 const starts=letterTargets(),keys=letterKeys.filter(k=>starts.has(k)),i=keys.indexOf(letterKey(byId.get(cursor())));if(keys.length>1&&canShow())select(starts.get(keys[i<0?(step<0?keys.length-1:0):(i+step+keys.length)%keys.length]));return true
}
window.ArcadeBrowse={axis,interact:wake,clearShelf,letterTargets,openDetails,adjustVolume,refreshVolume:syncVolume,startSelected:(key,isCurrent)=>typeof key==='string'&&key?launch(key,isCurrent):Promise.resolve({ok:false,status:'selection_changed'}),get shelfActive(){return !!shelfIDs.length}};
async function attractTick(){if(cycling||!started||!canShow()||document.hidden||document.querySelector('dialog[open]')||window.ArcadeLive?.active||prefs.attract==='off'){if(attracting&&!cycling)wake();return}if(Date.now()-idleAt<60000||Date.now()-lastCycle<15000)return;const rev=awake,intent=selectionVer;const current=()=>rev===awake&&!document.hidden&&!window.ArcadeLive?.active&&!document.querySelector('dialog[open]');lastCycle=Date.now();cycling=true;try{const rows=visible();if(!rows.length)return;const start=Math.floor(Math.random()*rows.length);for(let i=0;i<Math.min(12,rows.length);i++){let g=rows[(i+start)%rows.length];if(g.id===id&&rows.length>1)continue;if(prefs.attract==='video'){const r=await fetch('/media/video/'+encodeURIComponent(g.id),{method:'HEAD',signal:AbortSignal.timeout(1500)});if(!r.ok)continue}if(intent!==selectionVer||!canShow()||!current())return;attracting=true;document.body.dataset.attract=prefs.attract;const result=await choose(g.id,{isCurrent:current});if(result.selected===g.id&&current()&&prefs.attract==='video')await preview(g.id);return}}catch{/* idle discovery never interrupts a player */}finally{cycling=false}}
renderHost('bit');updateButtons();refresh();setInterval(refresh,1250);setInterval(attractTick,2500);
