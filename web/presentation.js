'use strict';
// The controller owns selection, the voice connection, and launch. This layer is display-only
// apart from a muted preview of the still-selected game after the stick comes to rest.
(()=>{
  const el=id=>document.getElementById(id), body=document.body, art=el('art'), clip=el('clip');
  if(!art||!clip)return;
  const dwell=1000, slowArtworkGrace=2000;
  let timer=0, epoch=0;
  function settle(){
    clearTimeout(timer);timer=0;
    const ticket=++epoch,src=art.getAttribute('src');
    if(!src?.startsWith('/media/art/')||document.hidden||body.dataset.attract)return;
    function current(view=window.ArcadeView?.snapshot()){
      return ticket===epoch&&!document.hidden&&!document.querySelector('dialog[open]')&&!body.dataset.attract&&
        src===art.getAttribute('src')&&view?.online&&view.screen==='cabinet'&&!view.privateScope&&!view.selectionPending&&
        src==='/media/art/'+encodeURIComponent(view.selected);
    }
    function attempt(waitForArtwork){
      if(ticket!==epoch)return;
      timer=0;
      const view=window.ArcadeView?.snapshot();
      if(!current(view)||!clip.hidden||view.media==='preview pending')return;
      // Give a slow still a chance to display, but allow video-only games and
      // do not let a hanging image block a preview indefinitely.
      if(waitForArtwork&&!art.complete){timer=setTimeout(()=>attempt(false),slowArtworkGrace);return}
      if(typeof preview==='function')preview(view.selected,{automatic:true,isCurrent:()=>current()});
    }
    timer=setTimeout(()=>attempt(true),dwell);
  }
  new MutationObserver(settle).observe(art,{attributes:true,attributeFilter:['src']});
  art.addEventListener('load',()=>{if(timer&&art.complete&&art.naturalWidth)settle()});
  new MutationObserver(settle).observe(body,{attributes:true,attributeFilter:['data-attract']});
  document.addEventListener('visibilitychange',settle);document.addEventListener('close',settle,true);
  window.addEventListener('arcade:browse-resumed',settle);settle();
  const modes={idle:'Standby',listen:'Listening',work:'Working',working:'Working',speak:'Speaking'};
  function label(){el('activityLabel').textContent=modes[body.dataset.activity]||'Standby'}
  new MutationObserver(label).observe(body,{attributes:true,attributeFilter:['data-activity']});label();
  // Label the existing host-only caption pane, not the transcript data.
  const identity=el('identity'),channel=el('channel');
  function captionSource(){channel.textContent=identity.textContent}
  new MutationObserver(captionSource).observe(identity,{childList:true,subtree:true,characterData:true});captionSource();
  // Let streaming captions scroll to the last spoken words without moving the rest of the screen.
  const reply=el('reply');new MutationObserver(()=>{reply.scrollTop=reply.scrollHeight}).observe(reply,{childList:true,subtree:true,characterData:true});
  // The game controller creates the actual select buttons; enrich those same controls, never
  // a second interactive list. Verify the title/ID pair before binding a thumbnail.
  const near=el('neighbors');function decorate(){el('shelfTitle').textContent=el('hostShelf').hidden?'On the shelf':'Host recommendations';const rows=typeof visible==='function'?visible():[],current=body.dataset.game,at=rows.findIndex(g=>g.id===current),cards=Array.from(near.children);
    if(!cards.length||at<0)return;const start=Math.max(0,Math.min(rows.length-cards.length,at-Math.floor(cards.length/2)));
    cards.forEach((b,i)=>{const g=rows[start+i];if(!g||b.dataset.decorated||b.textContent!==g.title)return;b.dataset.decorated='1';b.dataset.distance=String(Math.min(3,Math.abs(start+i-at)));b.style.setProperty('--distance',b.dataset.distance);
      if(b.dataset.current==='true')b.setAttribute('aria-current','true');
      const name=document.createElement('span');name.className='cardName';name.textContent=g.title;
      const pic=document.createElement('img');pic.alt='';pic.decoding='async';pic.loading='lazy';pic.onerror=()=>{pic.hidden=true};pic.src='/media/art/'+encodeURIComponent(g.id);
      b.replaceChildren(pic,name);
    });
    // The full rail normally shows every card. If space is exceptionally short,
    // scroll only this rail so the cabinet-controlled selection remains in view.
    if(body.dataset.layout==='wheel'){
      const selected=cards.find(card=>card.dataset.current==='true');
      if(selected&&near.scrollHeight>near.clientHeight){
        const top=selected.offsetTop,bottom=top+selected.offsetHeight;
        if(top<near.scrollTop)near.scrollTop=top;
        else if(bottom>near.scrollTop+near.clientHeight)near.scrollTop=bottom-near.clientHeight;
      }
    }
  }
  new MutationObserver(decorate).observe(near,{childList:true});decorate();
})();
