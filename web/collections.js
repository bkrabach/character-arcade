'use strict';
// All navigation is also available to a mapped controller via .input(action).
window.ArcadeCollections = (() => {
  const lib=()=>window.ArcadeLibrary, all=()=>lib().games(), labels={players:'Maximum players',mode:'Play style',decade:'Decade',genre:'Genre',availability:'Launch availability'};
  let data, dialog, heading, sub, body, note, back, columns=1, pending=false, origin, epoch=0, pageId=0;
  let activeRules={}, activeList='', sessionGame='';
  let voiceTicket=null, restoreId=0;
  const buttonActions=new WeakMap();
  const anotherDialog=()=>Array.from(document.querySelectorAll('dialog[open]')).some(el=>el!==dialog);
  const lists=()=>[...data.lists,...data.curated], getList=id=>lists().find(p=>p.id===id);
  function facets(g){const f=data.facts[g.id]||{};return {players:[f.players||'Unknown'],mode:(f.mode||'Unknown').split(' / '),decade:[f.decade||'Unknown'],genre:(g.genre||'Unknown').split(';').flatMap(s=>[s.trim(),s.split('/')[0].trim()]).filter(Boolean),availability:[g.playable?'Ready':'Catalog only']}}
  const matches=(g,r)=>{const f=facets(g);return Object.entries(r).every(([k,v])=>f[k]?.includes(v))};
  function results(r=activeRules,p=getList(activeList)){const ids=p&&p.kind!=='smart'?new Set(p.games):null;return all().filter(g=>(!ids||ids.has(g.id))&&(!p||p.kind!=='smart'||matches(g,p.rules))&&matches(g,r))}
  const privateList=id=>!!id&&data.lists.some(p=>p.id===id);
  function apply(){const rows=results();lib().filter(rows.map(g=>g.id),activeList,{privateScope:privateList(activeList)});return rows}
  function close(){
    epoch++;pageId++;
    if(voiceTicket){clearInterval(voiceTicket.watch);voiceTicket=null}
    const previous=origin;origin=null;
    if(!dialog)return;
    heading.textContent=sub.textContent=note.textContent='';body.replaceChildren();back=close;
    if(dialog.open)dialog.close();
    if(!anotherDialog())previous?.focus?.();
  }
  const saving='Saving… Closing this panel does not undo the confirmed change.';
  const elem=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el};
  function build(){if(dialog)return;dialog=elem('dialog');dialog.id='collectionsDialog';dialog.setAttribute('aria-labelledby','collectionTitle');dialog.style.cssText='width:min(600px,94vw);max-height:88vh;background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:10px;padding:1.2rem';heading=elem('h2');heading.id='collectionTitle';sub=elem('p');body=elem('div');note=elem('p');note.setAttribute('role','status');dialog.append(heading,sub,body,note);document.body.append(dialog);dialog.addEventListener('cancel',e=>{e.preventDefault();input('back')});
    // Native/programmatic close events are queued. Ignore an old event if reopened.
    dialog.addEventListener('close',()=>{if(!dialog.open&&body.children.length)close()});
    document.addEventListener('visibilitychange',()=>{if(voiceTicket)keepVoice(voiceTicket)});
  }
  function page(title,caption,rows,up=close,cols=1,focus=0){const id=++pageId,ticket=voiceTicket;heading.textContent=title;sub.textContent=caption;note.textContent='';back=up;columns=cols;
    body.style.cssText=`display:grid;gap:.4rem;grid-template-columns:repeat(${cols},minmax(0,1fr));max-height:52vh;overflow-y:auto;padding:.35rem`;
    body.replaceChildren(...rows.map(([label,fn,pressed])=>{const b=elem('button',label);b.type='button';if(pressed!==undefined)b.setAttribute('aria-pressed',String(pressed));
      const activate=()=>{if(id===pageId&&dialog.open&&(!ticket||keepVoice(ticket))&&(!pending||fn===close))fn()};
      buttonActions.set(b,activate);b.onclick=e=>{if(!ticket||e?.isTrusted)activate()};return b}));
    body.children[Math.min(focus,rows.length-1)]?.focus();}
  async function save(change,done){
    if(pending)return;
    const revision=data.revision,ticket=epoch;
    pending=true;page('Collections',saving,[['Close',close]]);
    try{
      const d=await CabinetKit.api('playlists',{...change,revision});
      if(epoch!==ticket||!dialog.open)return;
      data=d;if(activeList&&!getList(activeList))activeList='';if(activeList)apply();
      done();
    }catch(e){
      if(epoch!==ticket||!dialog.open)return;
      // Stale revisions and unacknowledged writes both require a fresh read.
      page('Collections','Save not confirmed. Reopen Collections to verify before trying again.',[['Close',close]]);
    }finally{pending=false}
  }
  // Reads are not mutations, but don't apply a collection different from the
  // version the player just selected. A dismissed panel cannot apply its result.
  async function browseCollection(row,revision,isCurrent=()=>true){
    page('Collections','Checking saved collection…',[['Cancel',close]]);
    const id=pageId;
    const current=()=>id===pageId&&dialog.open&&isCurrent();
    const error=message=>page('Collections',message,[['Close',close]]);
    let latest;
    try{latest=await CabinetKit.api('playlists')}
    catch(e){if(current())error('Could not verify the saved collection. The view was not changed.');return}
    if(!current())return;
    const rows=row.kind==='curated'?latest.curated:latest.lists;
    if(latest.revision!==revision||!rows.some(p=>p.id===row.id)){
      error('Collections changed. Reopen Collections to review the latest version.');return;
    }
    data=latest;activeRules={};activeList=row.id;apply();if(current())close();
  }
  function menu(){const p=getList(activeList);page('Browse library',`${results().length} games · ${p?.name||'All collections'}`, [
    ['Filter games',()=>filters({...activeRules})],['Collections',shelf],['Add game to collections',multi],['Jump to letter',alpha],['Show entire library',async()=>{const ticket=epoch;const current=()=>epoch===ticket&&dialog.open;const result=await window.ArcadeShow?.all(current);if(!current())return;if(result?.error)note.textContent=result.error;else close()}],['Return to library',close]])}
  function filters(draft,smart=null,focus=0){const p=smart?null:getList(activeList);const rows=Object.entries(labels).map(([k,label],index)=>[`${label}: ${draft[k]||'Any'}`,()=>{
    const rest={...draft};delete rest[k];const opts=[...new Set(results(rest,p).flatMap(g=>facets(g)[k]))].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true}));if(draft[k]&&!opts.includes(draft[k]))opts.push(draft[k]);
    const choose=v=>{if(v)draft[k]=v;else delete draft[k];filters(draft,smart,index)};page(label,'Choose a value.',[['Any',()=>choose(null)],...opts.map(v=>[v,()=>choose(v)])],()=>filters(draft,smart,index),1,Math.max(0,opts.indexOf(draft[k])+1))}]);
    const count=results(draft,p).length,up=smart?()=>detail(smart):menu;
    rows.push([smart?`Save rules · ${count} games`:`Show ${count} games`,()=>{if(smart)save({op:'rules',list:smart,rules:draft},up);else{activeRules={...draft};apply();close()}}]);
    if(!smart)rows.push(['Save rules as smart collection',()=>naming('New smart collection','',name=>save({op:'create',kind:'smart',name,rules:draft},()=>detail(data.lists.at(-1).id)),()=>filters(draft))]);
    rows.push(['Clear these rules',()=>filters({},smart)],['Back',up]);page(smart?'Edit smart rules':'Filter games',`${count} matches${p?' in '+p.name:''} · Rules combine. Smart collections evaluate the entire library.`,rows,up,1,focus)}
  function shelf(){page('Collections','Your lists are editable. LaunchBox originals are read-only.',[['New manual collection',()=>create(shelf)],...lists().map(p=>[`${p.name} · ${p.kind==='curated'?'LaunchBox':p.kind}`,()=>detail(p.id)]),['Back',menu]],menu)}
  function create(done){naming('New manual collection','',name=>save({op:'create',kind:'manual',name},done),done)}
  function detail(id){const p=getList(id);if(!p)return shelf();const n=results({},p).length,revision=data.revision,rows=[[`Browse ${n} games`,()=>browseCollection(p,revision)],['Make private copy',()=>naming('Name your copy','',name=>save({op:'copy',source:id,name},()=>detail(data.lists.at(-1).id)),()=>detail(id))]];
    if(p.kind!=='curated'){rows.push(['Rename',()=>naming('Rename collection',p.name,name=>save({op:'rename',list:id,name},()=>detail(id)),()=>detail(id))]);if(p.kind==='smart')rows.push(['Edit rules',()=>filters({...p.rules},id)]);rows.push(['Delete collection',()=>page('Delete '+p.name+'?','Only your private collection will be deleted.',[['Keep collection',()=>detail(id)],['Delete',()=>save({op:'delete',list:id},()=>{apply();shelf()})]],()=>detail(id))])}
    page(p.name,p.kind==='smart'?'Matches update with the catalog.':p.kind==='curated'?'LaunchBox original · copy to edit.':'Change membership with “Add game to collections”.',[...rows,['Back',shelf]],shelf)}
  function multi(){const g=all().find(g=>g.id===sessionGame);if(!g)return page('Add to collections','No game selected.',[['Back',menu]],menu);const selected=new Set(data.lists.filter(p=>p.kind==='manual'&&p.games.includes(g.id)).map(p=>p.id));
    function draw(i=0){const ps=data.lists.filter(p=>p.kind==='manual');page('Add to collections',g.title+' · Toggle any number, then save.',[...ps.map((p,j)=>[`${selected.has(p.id)?'[x]':'[ ]'} ${p.name}`,()=>{if(selected.has(p.id))selected.delete(p.id);else selected.add(p.id);draw(j)},selected.has(p.id)]),['Create collection',()=>naming('New collection','',name=>save({op:'create',kind:'manual',name},()=>{selected.add(data.lists.at(-1).id);draw()}),draw)],['Save memberships',()=>save({op:'memberships',game:g.id,lists:[...selected]},menu)],['Cancel',menu]],menu,1,i)}draw()}
  function naming(title,start,submit,cancel){let value=start;const keys='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'.split('');function draw(i=0){const change=(v,j)=>{value=v.slice(0,40);draw(j)};page(title,`Name: ${value||'—'}`, [...keys.map((c,j)=>[c,()=>change(value+c,j)]),['Space',()=>change(value+' ',36)],['Erase',()=>change(value.slice(0,-1),37)],['Save',()=>{if(value.trim())submit(value.trim());else note.textContent='Enter a name first.'}],['Cancel',cancel]],cancel,6,i)}draw()}
  function alpha(){const rows=results().slice().sort((a,b)=>a.title.localeCompare(b.title));const starts=new Map();for(const g of rows){const c=g.title.trim().charAt(0).toUpperCase();const key=/^[A-Z]$/.test(c)?c:'#';if(!starts.has(key))starts.set(key,g.id)}page('Jump to letter','First title in the current view.',[...Array.from(starts).sort(([a],[b])=>a.localeCompare(b)).map(([k,id])=>[k,()=>{close();lib().select(id)}]),['Back',menu]],menu,6)}
  function input(action){if(!dialog?.open)return false;const a=String(action).toLowerCase();
    if(voiceTicket){if(a==='back'||a==='cancel'){close();return true}if(!keepVoice(voiceTicket))return true}
    const bs=Array.from(body.children),focused=bs.indexOf(document.activeElement),i=Math.max(0,focused);
    if(a==='back'||a==='cancel')back();else if(a==='select'||a==='accept'){if(voiceTicket&&focused<0)bs[0]?.focus();else buttonActions.get(bs[i])?.()}
    else if(columns>1&&['up','down','left','right'].includes(a)){
      const j=i+({up:-columns,down:columns,left:-1,right:1})[a];
      if(focused<0)bs[0]?.focus();else if(!(a==='left'&&i%columns===0)&&!(a==='right'&&i%columns===columns-1))bs[j]?.focus();
    }else{const d={up:-1,down:1,left:-1,right:1,pageup:-10,pagedown:10}[a];if(d!==undefined)bs[Math.max(0,Math.min(bs.length-1,i+d))]?.focus()}return true}
  async function open(){if(dialog?.open||pending)return;if(voiceTicket)close();origin=document.activeElement;build();const ticket=++epoch;sessionGame=lib().current();dialog.showModal();page('Browse library','Loading collections…',[['Back',close]]);try{const d=await CabinetKit.api('playlists');if(ticket!==epoch||!dialog.open)return;data=d;menu()}catch(e){if(ticket===epoch&&dialog.open)page('Collections unavailable','Could not read private collections. Your saved file has not been changed.',[['Close',close]])}}
  // Explicit player requests only. isCurrent guards the live session and UI
  // availability, excluding this dialog itself from the modal conflict check.
  const voiceFields={browse:['collection'],create:['name','kind','rules'],rename:['collection','name'],
    add:['collection','game'],remove:['collection','game'],delete:['collection'],rules:['collection','rules']};
  const voiceName=v=>typeof v==='string'&&v.trim().length>0&&v.trim().length<=40&&!/[\p{C}\p{Zl}\p{Zp}]/u.test(v);
  const ruleObject=v=>!!v&&typeof v==='object'&&!Array.isArray(v)&&Object.keys(v).every(k=>Object.hasOwn(labels,k)&&typeof v[k]==='string'&&v[k].length>0&&v[k].length<=120);
  function cancelVoiceRequest(){if(voiceTicket)close()}
  function usable(guard){try{return !document.hidden&&!anotherDialog()&&guard()===true}catch(e){return false}}
  function keepVoice(ticket){
    if(voiceTicket!==ticket)return false;
    if(dialog.open&&performance.now()<ticket.expires&&usable(ticket.guard))return true;
    close();return false;
  }
  async function voiceRequest(args,isCurrent){
    const out=status=>({status});
    if(!args||typeof args.op!=='string'||!Object.hasOwn(voiceFields,args.op)||Object.keys(args).some(k=>k!=='op'&&!voiceFields[args.op].includes(k)))return out('invalid_request');
    const {op,collection,name,kind,rules:rawRules,game}=args;
    if((op!=='create'&&(op!=='browse'||collection!==undefined)&&!voiceName(collection))||
       (['create','rename'].includes(op)&&!voiceName(name))||
       (op==='create'&&((kind!==undefined&&!['manual','smart'].includes(kind))||(kind!=='smart'&&rawRules!==undefined)))||
       ((op==='rules'||kind==='smart')&&!ruleObject(rawRules))||
       (game!==undefined&&(typeof game!=='string'||!game||game.length>80)))return out('invalid_request');
    if(typeof isCurrent!=='function'||pending||dialog?.open||!usable(isCurrent))return out('unavailable');
    const rules=rawRules===undefined?undefined:{...rawRules}; // Freeze the reviewed intent before awaiting I/O.
    if(voiceTicket)close();
    build();origin=document.activeElement;const selected=lib().current(),ticket={expires:performance.now()+120000,guard:isCurrent};
    ++epoch;voiceTicket=ticket;
    const current=()=>keepVoice(ticket);
    const localError=message=>page('Collections',message,[['Close',close]]);
    const checkPanel=()=>out('check_panel'); // Never return private data or action success.
    dialog.showModal();page('Private collections','Loading…',[['Cancel',close]]);
    // Also dismiss without an input event (expiry, revoked session, covered/hidden playfield).
    ticket.watch=setInterval(current,250);
    let d;
    try{d=await CabinetKit.api('playlists')}catch(e){
      if(!current())return out('unavailable');
      localError('Could not read private collections. Nothing was changed.');return checkPanel();
    }
    if(!current())return out('unavailable');
    data=d;
    const byName=n=>{
      const found=data.lists.filter(p=>p.name.toLowerCase()===n.trim().toLowerCase());
      return found.length===1?found[0]:null;
    };
    const p=collection===undefined?null:byName(collection);
    if(collection!==undefined&&!p){localError('No unambiguous private collection with that exact name.');return checkPanel()}
    if(op==='browse'){
      function index(){page('Private collections','Pick a saved collection to browse.',[...data.lists.map(row=>[row.name,()=>show(row)]),['Close',close]],close)}
      function show(row){
        const rows=results({},row);
        page(row.name,`${rows.length} games · ${row.kind==='smart'?'Smart collection':'Manual collection'}`,[[`Browse ${rows.length} games`,()=>browseCollection(row,d.revision,current)],['All private collections',index],['Close',close]],close,1,2);
      }
      if(p)show(p);else index();return checkPanel();
    }
    if(name!==undefined){const existing=byName(name);if(existing&&existing!==p){localError('That name is already used.');return checkPanel()}}
    if(rules&&!Object.entries(rules).every(([k,v])=>all().some(g=>facets(g)[k].includes(v)))){
      localError('The requested collection filters are not available in the catalog.');return checkPanel();
    }
    const change={op};let caption;
    if(p)change.list=p.id;
    if(name!==undefined)change.name=name.trim();
    if(op==='create'){
      change.kind=kind||'manual';caption=`Create ${change.name} as a private ${change.kind} collection?`;
      if(rules)change.rules={...rules};
    }else if(op==='rename')caption=`Rename ${p.name} to ${change.name}?`;
    else if(op==='delete')caption=`Delete the private collection ${p.name}? No games or LaunchBox originals will be deleted.`;
    else if(op==='rules'){
      if(p.kind!=='smart'){localError('Only smart collections have rules.');return checkPanel()}
      change.rules={...rules};caption=`Replace the saved rules for ${p.name}?`;
    }else{
      const g=all().find(row=>row.id===(game??selected));
      if(!g||!Object.hasOwn(data.facts,g.id)||p.kind!=='manual'){localError('Select a known game and a private manual collection.');return checkPanel()}
      change.game=g.id;
      caption=op==='add'?`Add ${g.title} to ${p.name}?`:`Remove ${g.title} from ${p.name}? The game stays in the library.`;
    }
    if(rules)caption+=' '+(Object.entries(rules).map(([k,v])=>`${labels[k]}: ${v}`).join(' · ')||'No filters (matches the entire catalog).');
    const revision=d.revision;
    page('Review voice request',caption,[['Cancel',close],['Confirm change',async()=>{
      pending=true;
      // A submitted write may already be committed; closing only dismisses the review.
      page('Collections',saving,[['Close',close]]);
      try{
        const saved=await CabinetKit.api('playlists',{...change,revision});
        if(!current())return;
        data=saved;
        page('Collections','Saved on this cabinet.',[['Close',close]]);
      }catch(e){if(current())localError('Save not confirmed. Reopen Collections to verify before trying again.')}
      finally{pending=false}
    }]],close);
    return checkPanel();
  }
  // input.js owns keyboard modifier chords and controller polling; do not consume
  // ControlLeft here (it can be the first half of the panel's Find chord).
  async function restore(id){
    if(!id||dialog?.open||pending||voiceTicket)return false;
    const ticket=++restoreId,panelEpoch=epoch;
    const d=await CabinetKit.api('playlists');
    if(ticket!==restoreId||epoch!==panelEpoch||dialog?.open||pending||voiceTicket)return false;
    if(![...d.lists,...d.curated].some(p=>p.id===id))return false;
    data=d;activeList=id;activeRules={};const rows=results();lib().filter(rows.map(g=>g.id),undefined,{privateScope:privateList(id)});return true;
  }
  function resetScope(){restoreId++;activeRules={};activeList='';if(dialog?.open&&!voiceTicket&&data&&!pending)menu()}
  return {open,input,restore,resetScope,voiceRequest,cancelVoiceRequest,get isOpen(){return !!dialog?.open}};
})();
