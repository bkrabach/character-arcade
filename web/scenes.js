'use strict';
// Public names need not match the durable character key used by saved settings.
const Hosts={
  bit:{name:'Bit',location:'01 / The diffraction grid',intro:'One signal. Two possibilities.',label:'Signal index',channel:'Binary uplink',medium:'Spectral projection',prompts:[],pitch:1.35,rate:1.08},
  party:{name:'Scout',location:'02 / Mosslight pass',intro:'There’s another trail beyond the ridge.',label:'Field guide',channel:'Trail radio',medium:'Field sketch',prompts:[],pitch:.88,rate:.93},
  raster:{name:'Raster',location:'03 / Channel 88',intro:'The tubes are warm. You’re right on time.',label:'Program guide',channel:'Studio intercom',medium:'Program monitor',prompts:[],pitch:1.01,rate:1.02}
};
function sceneActivity(raw){
  return /listen/.test(raw)?'listen':/think|work|search/.test(raw)?'work':/speak|talk|respond/.test(raw)?'speak':'idle';
}

// Twelve corresponding vertices let the same projected facets fold into very different
// profiles: a cut crystal, a tilted listening kite, a four-pronged scanner, and a flare.
const BitProfiles={
  idle:[[0,-1],[.29,-.63],[.54,-.27],[.68,0],[.55,.28],[.30,.59],[0,.95],[-.30,.59],[-.55,.28],[-.68,0],[-.54,-.27],[-.29,-.63]],
  listen:[[.22,-1.08],[.47,-.69],[.69,-.42],[.75,-.07],[.31,.18],[.19,.69],[-.27,.88],[-.42,.33],[-.73,.16],[-.93,-.04],[-.53,-.29],[-.16,-.42]],
  work:[[-.24,-1.02],[.22,-1.02],[.25,-.31],[1.12,-.26],[1.12,.19],[.26,.27],[.23,1.03],[-.23,1.03],[-.29,.27],[-1.12,.19],[-1.12,-.26],[-.27,-.31]],
  speak:[[0,-1.28],[.29,-.48],[1.02,-.84],[.63,-.09],[1.15,.41],[.37,.42],[0,1.14],[-.37,.42],[-1.15,.41],[-.63,-.09],[-1.02,-.84],[-.29,-.48]]
};
const BitStates=Object.keys(BitProfiles);
function bitVertices(weights,t,motion){
  return BitProfiles.idle.map((_,i)=>{
    let x=0,y=0;
    for(const state of BitStates){const [px,py]=BitProfiles[state][i];x+=px*weights[state];y+=py*weights[state]}
    if(!motion)return [x,y];
    // Bend each arm around its root. Adjacent vertices move together like a hinge,
    // while the speaking tips follow different beats instead of scaling as one object.
    const hinge=Math.max(0,Math.hypot(x,y)-.26),arm=Math.round(Math.atan2(y,x)*2/Math.PI);
    const fold=weights.work*.42*Math.sin(t*4+arm*1.6)+weights.speak*.22*Math.sin(t*8+i*1.7);
    return [x-y*fold*hinge,y+x*fold*hinge];
  });
}
function mountScene(canvas){
  const c=canvas.getContext('2d'); if(!c)return {reset(){},effect(){}};
  const reduce=matchMedia('(prefers-reduced-motion: reduce)'); let host='bit',cue='',end=0,last=-1000,w=1000,x=250;
  const narrow=matchMedia('(max-width: 720px) and (orientation: portrait)');
  const pose=state=>Object.fromEntries(BitStates.map(key=>[key,Number(key===state)]));
  let target='', weights=pose('idle'), from=weights, changedAt=0;
  function bitPose(state,now){
    if(reduce.matches||!target){target=state;return weights=from=pose(state)}
    if(state!==target){from=weights;target=state;changedAt=now}
    const u=Math.min(1,(now-changedAt)/320),ease=u*u*(3-2*u);
    return weights=Object.fromEntries(BitStates.map(key=>[key,from[key]*(1-ease)+Number(key===target)*ease]));
  }
  const rect=(x,y,width,height,color)=>{c.fillStyle=color;c.fillRect(x,y,width,height)};
  function path(points,color,edge,closed=true){c.beginPath();points.forEach(([x,y],i)=>i?c.lineTo(x,y):c.moveTo(x,y));if(closed)c.closePath();if(color){c.fillStyle=color;c.fill()}if(edge){c.strokeStyle=edge;c.stroke()}}
  const line=(x,y,X,Y,color)=>path([[x,y],[X,Y]],null,color,false);
  function oval(x,y,rx,ry,color,edge){c.beginPath();c.ellipse(x,y,rx,ry,0,0,2*Math.PI);if(color){c.fillStyle=color;c.fill()}if(edge){c.strokeStyle=edge;c.stroke()}}
  function stars(t,n,ink){for(let i=0;i<n;i++){const xx=(i*.61803398875%1)*w, yy=(i*57%213);rect(xx,yy,1+(i%5===0),2,i%6===0?'#9ababb':ink)}}
  function bit(t,a,now){
    rect(0,0,w,520,'#081726');stars(t,120,'#335264');const hz=283;
    for(let j=0;j<2;j++)for(let i=-1;i<55;i++){let xx=i*w/54,height=15+(i*37+j*71)%93;rect(xx+j*8,hz-height,w/65,height,j?'#153444':'#102936');if(i%3===0)rect(xx+j*8,hz-height,2,height,'#245466')}
    rect(0,hz,w,250,'#102936');line(0,hz,w,hz,'#66bdc1');for(let i=-13;i<18;i++)line(x+i*8,hz,x+i*w/7,520,'#28515d');for(let i=1;i<14;i++){let y=hz+i*i*1.44;line(0,y,w,y,'#28515d')}
    const mix=bitPose(a,now), motion=!reduce.matches, energy=mix.work+mix.speak;
    const r=Math.min(narrow.matches?43:91,w*.117), y=(narrow.matches?77:187)+(motion?Math.sin(t*1.35)*(4+(narrow.matches?2:9)*energy):0);
    const emitter=narrow.matches?144:330;
    for(let i=0;i<3;i++)oval(x,emitter,r*(.65+i*.16),8+i*5,null,i===0?'#79cfcb':'#37636b');
    path([[x-r*.7,emitter],[x-r*.37,y],[x+r*.37,y],[x+r*.7,emitter]],'#6bf5e010');
    const roll=motion?(Math.sin(t*.9)*.12+mix.work*Math.sin(t*2.6)*.3+mix.speak*Math.sin(t*4)*.13):0;
    const cos=Math.cos(roll),sin=Math.sin(roll);
    const ring=bitVertices(mix,t,motion).map(([px,py])=>[x+r*(px*cos-py*sin),y+r*(px*sin+py*cos)]);
    const prism=[x+r*(motion?Math.sin(t*1.8)*.22:.16),y-r*.12];
    const echo=ring.map(([px,py])=>[px+r*.12,py-r*.09]);
    c.save();c.shadowColor='#49ffe0';c.shadowBlur=12;
    path(echo,null,'#55d2ea66');
    const facets=['#6dfbd28f','#209784a6','#48cbb774','#326f929c','#24898180','#8debe882'];
    ring.forEach((p,i)=>path([prism,p,ring[(i+1)%ring.length]],facets[i%facets.length],'#85fff26a'));
    path(ring,null,'#bafff0');
    c.shadowBlur=0;
    // Light raster is clipped to the solid; the environment remains visible through it.
    c.save();path(ring,null,null);c.clip();
    for(let i=0;i<24;i++)rect(x-1.5*r,y-1.4*r+i*r*.12,3*r,1.4,'#b9ffec2e');
    rect(x-1.5*r,y+r*(motion?Math.sin(t*(2+energy*3)):.31),3*r,2,'#d2fff080');
    c.restore();
    if(energy>.01)for(let i=0;i<ring.length;i+=2){
      const [px,py]=ring[i], separation=r*energy*(motion?.20+.09*Math.sin(t*5+i):.24);
      const angle=Math.atan2(py-y,px-x),dx=Math.cos(angle),dy=Math.sin(angle), sx=px+dx*separation,sy=py+dy*separation;
      path([[sx-dx*6-dy*3,sy-dy*6+dx*3],[sx+dx*6,sy+dy*6],[sx-dx*6+dy*3,sy-dy*6-dx*3]],`rgba(151,255,242,${energy*.8})`);
    }
    c.restore();
  }
  function scout(t,a){
    rect(0,0,w,520,'#263833');oval(w*.39,120,43,43,'#eed79d');for(let band=0;band<3;band++){const pts=[[0,520]];for(let i=0;i<=48;i++){let ridge=154+band*53+Math.cos(i*.56+band)*27+Math.sin(i*1.8+band)*14;pts.push([i*w/48,ridge])}pts.push([w,520]);path(pts,['#637263','#435e51','#304d40'][band])}
    for(let i=0;i<62;i++){let xx=i*w/60, yy=270+Math.sin(i*.42)*16, size=24+(i*31%49);for(let j=0;j<2;j++)path([[xx-size*.31,yy+20],[xx,yy-size],[xx+size*.31,yy+20]],i%5?'#294437':'#365341');}
    path([[0,343],[w*.28,293],[w*.54,325],[w,304],[w,520],[0,520]],'#28392c');path([[0,423],[w*.35,322],[w*.46,323],[w*.18,439],[0,492]],'#596348');
    const portrait=narrow.matches, scale=Math.min(portrait?.58:1,w/610);
    c.save();c.translate(x,(portrait?77:225)+Math.sin(t)*2);c.scale(scale,scale);const tilt=a==='listen'?.08:a==='work'?-.09:0;c.rotate(tilt); // A single ranger with a survey map, not a party of interchangeable voices.
    line(51,-66,64,94,'#debc79');path([[47,-69],[55,-82],[60,-68],[55,-55]],'#f8cd83');oval(7,93,62,8,'#19281e');path([[-33,31],[-9,36],[-13,90],[-36,91]],'#322f26');path([[6,30],[28,33],[31,91],[12,91]],'#3c382b');path([[-34,84],[-10,84],[-11,94],[-43,94]],'#241f19');path([[12,84],[29,84],[40,94],[12,94]],'#241f19');path([[-21,-41],[16,-44],[44,-13],[51,49],[23,43],[7,53],[-14,43],[-53,54],[-42,-17]],'#558367','#acc197');path([[-42,-17],[-19,-37],[-10,-15],[-38,34]],'#739678');path([[-28,-45],[-23,-76],[5,-99],[28,-75],[33,-49],[13,-26],[-9,-22]],'#739474','#cfcd9e');path([[-19,-54],[2,-76],[24,-58],[17,-38],[0,-32]],'#d3a77b');path([[-17,-53],[1,-75],[26,-58],[12,-60],[-3,-51]],'#594535');rect(3,-55,4,3,'#302a23');rect(15,-55,4,3,'#302a23');path([[-10,-30],[22,-36],[34,-26],[13,-21]],'#bc764d');path([[-25,-23],[-12,-31],[31,35],[19,38]],'#ac8055');path([[-21,2],[1,-8],[13,-3],[34,-12],[26,11],[3,21],[-9,16],[-22,21]],'#ead5a4','#a5865e');line(-13,11,16,1,'#936a48');oval(a==='work'?9+Math.sin(t*3)*10:10,3,5,4,'#e3b38a');if(a==='speak')line(4,-42,11,-42+Math.sin(t*6)*2,'#85573e');c.restore();
    // Mark a route while surveying; radio arcs while speaking. Each pose also
    // reads when motion is reduced, without changing the surrounding terrain.
    c.save();c.translate(x,portrait?77:225);c.scale(scale,scale);
    if(a==='work'){
      path([[-28,20],[-13,10],[-3,13],[13,1],[25,4]],null,'#fff5bd',false);
      oval(-28,20,3,3,'#fff5bd');oval(25,4,4,4,'#fff5bd');
    }else if(a==='speak'){
      for(let i=0;i<3;i++)path([[31+i*10,-56-i*5],[39+i*12,-43],[31+i*10,-30+i*5]],null,'#fff5bd',false);
    }
    c.restore();
    for(let i=0;i<17;i++){let xx=(i*111%781)/781*w,yy=290+(i*27%91)+Math.sin(t+i)*7;rect(xx,yy,2,2,'#d2b77b')}
  }
  function raster(t,a){
    rect(0,0,w,520,'#2b2137');for(let i=0;i<12;i++){const xx=i*w/11;rect(xx,0,3,363,'#4b384e');for(let j=0;j<6;j++)rect(xx+6,16+j*50,w/11-10,3,'#44324a')}
    for(let i=0;i<7;i++)rect(w*.02+i*15,73,13,5,['#e4cc99','#e2af72','#a2c5a0','#71aaa5','#ae91bf','#ae747a','#777fa4'][i]);
    rect(0,306,w,14,'#ac7868');rect(0,321,w,199,'#4b3546');for(let i=0;i<36;i++){const v=(Math.sin(i*.7+t*(a==='speak'?5:1))+1)*6;rect(w*.42+i*6,306-v,3,v+1,i%5?'#9abf9f':'#eecf83')}
    const portrait=narrow.matches,s=Math.min(portrait?.58:1,w/650);
    c.save();c.translate(x,(portrait?80:209)+Math.sin(t)*2);c.scale(s,s);c.rotate(Math.sin(t*.5)*.013);line(-12,-68,-50,-120,'#e1b795');line(-12,-68,18,-128,'#e1b795');oval(-50,-120,3,3,'#e4cbb2');oval(18,-128,3,3,'#e4cbb2');rect(-109,-73,218,150,'#bb8f86');rect(-103,-67,162,135,'#695160');rect(-96,-60,149,119,'#244440');rect(69,-47,29,28,'#514050');rect(69,-11,29,28,'#514050');line(74,-32,90,-41,'#c6a7a1');line(74,6,92,0,'#c6a7a1');for(let i=0;i<5;i++)rect(69,30+i*6,26,2,'#624b59');
    if(a==='work'){
      // Tuning bars instead of a speaking face. Hold a clear static pattern
      // under reduced motion rather than relying on a sweep to convey work.
      for(let i=0;i<6;i++){
        const v=12+i*5+(reduce.matches?0:7*Math.sin(t*4+i));
        rect(-81+i*21,28-v,12,v,'#f6bc73');
      }
    }else{
      const eye=a==='listen'?21:Math.sin(t*.85)>.99?3:15;
      rect(-71,-31,14,eye,'#aff3bc');rect(16,-31,14,eye,'#aff3bc');
      if(a==='speak')oval(-20,18,23,reduce.matches?11:8+Math.abs(Math.sin(t*7))*10,'#aff3bc');
      else path([[-43,9],[-31,17],[-11,17],[2,9]],null,'#aff3bc',false);
    }
    for(let i=0;i<28;i++)rect(-96,-60+i*4.3,149,1,'#1a383d4a');rect(74,60,8,4,a==='work'?'#ffbd77':a==='speak'?'#ff8f89':'#98cdaa');rect(-85,77,22,10,'#785965');rect(62,77,22,10,'#785965');c.restore()
  }
  function frame(now){requestAnimationFrame(frame);if(document.hidden||now-last<(reduce.matches?400:1000/30))return;last=now;const W=canvas.clientWidth,H=canvas.clientHeight;if(!W||!H)return;const d=Math.min(devicePixelRatio||1,1.5);let pw=Math.round(W*d),ph=Math.round(H*d);if(canvas.width!==pw||canvas.height!==ph){canvas.width=pw;canvas.height=ph}w=W/H*520;x=w*(narrow.matches?.65:host==='bit'?.182:.165);c.setTransform(pw/w,0,0,pw/w,0,0);const activity=sceneActivity(document.body.dataset.activity||'idle'),t=reduce.matches?1:now*.001;({bit,party:scout,raster}[host]||bit)(t,activity,now);if(now<end&&!reduce.matches){let phase=1-(end-now)/1500;if(cue==='scan')line(0,phase*520,w,phase*520,'#a1d8c26e');else oval(x,narrow.matches?77:223,62+phase*100,60+phase*95,null,'#ccc69e80')}}
  requestAnimationFrame(frame);return {reset(key){if(host!==key)target='';host=key;end=0},effect(name){cue=name;end=performance.now()+1500}};
}
