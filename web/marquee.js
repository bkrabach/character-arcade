'use strict';
// Read-only companion. The cabinet controller and launcher own input and focus.
(()=>{
  let sign=document.getElementById('sign');
  const fallback=document.getElementById('fallback');
  let key=null, session, generation=0, pending=false, used=false;
  let catalog;
  function titles(){
    if(!catalog){
      const reading=CabinetKit.api('games').then(rows=>{
        if(!Array.isArray(rows))throw Error('Invalid game catalog');
        return new Map(rows.filter(g=>typeof g?.id==='string'&&typeof g.title==='string').map(g=>[g.id,g.title]));
      }).catch(()=>{if(catalog===reading)catalog=null;return null});
      catalog=reading;
    }
    return catalog;
  }
  function render(next, message){
    if(next===key&&(next||fallback.textContent===message))return;
    key=next;
    const ticket=++generation;
    sign.hidden=true;
    fallback.hidden=false;
    fallback.textContent=message;
    if(!next)return;
    // Bind events to a fresh element for every request. A late image event
    // from an earlier selection cannot reveal or hide the current artwork.
    if(used){const fresh=sign.cloneNode(false);fresh.removeAttribute('src');sign.replaceWith(fresh);sign=fresh}
    used=true;
    const image=sign;
    image.onload=()=>{
      if(ticket!==generation)return;
      fallback.hidden=true;
      image.hidden=false;
    };
    image.onerror=async()=>{
      if(ticket!==generation)return;
      fallback.textContent='Marquee unavailable';
      const name=(await titles())?.get(next);
      if(ticket===generation&&name)fallback.textContent=name;
    };
    image.src='/media/marquee/'+encodeURIComponent(next);
  }
  async function update(){
    if(pending)return;
    pending=true;
    try{
      const state=await CabinetKit.api('state');
      if(session!==state.session){session=state.session;catalog=null;key=null}
      const current=state.playing?state.game:state.selected;
      const next=typeof current==='string'?current:'';
      render(next,next?'Loading marquee…':'Character Arcade');
    }catch{
      render('', 'Cabinet offline');
    }finally{pending=false}
  }
  update();setInterval(update,180);
})();
