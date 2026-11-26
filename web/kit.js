'use strict';
// Trusted local content registers capabilities; a director response contains only data.
const CabinetKit=(()=>{
 const registry=new Map();
 function register(op,check){if(registry.has(op)||!(/^[a-z]{1,24}$/).test(op))throw Error('Invalid capability');registry.set(op,check);}
 const known=(v,ids)=>typeof v==='string'&&ids.has(v);
 for(const op of ['select','preview'])register(op,(s,ids)=>known(s.id,ids)?{op,id:s.id}:null);
 for(const op of ['speak','marquee'])register(op,s=>typeof s.text==='string'&&s.text.trim()&&!/[\p{Cc}\p{Cf}\p{Cs}]/u.test(s.text.replaceAll('\n',''))&&Array.from(s.text).length<=(op==='speak'?360:96)?{op,text:s.text.trim()}:null);
 register('compare',(s,ids)=>Array.isArray(s.ids)&&s.ids.length>=2&&s.ids.length<=3&&new Set(s.ids).size===s.ids.length&&s.ids.every(id=>known(id,ids))?{op:'compare',ids:[...s.ids]}:null);
 register('effect',s=>['scan','spark','pulse'].includes(s.name)?{op:'effect',name:s.name}:null);
 function validate(steps,ids){if(!Array.isArray(steps)||steps.length>8)throw Error('Invalid cue list');return steps.map(s=>{const checked=s&&registry.get(s.op)?.(s,ids);if(!checked||Object.keys(s).length!==Object.keys(checked).length)throw Error('Invalid cue');return checked;});}
 async function run(steps,ids,handlers,current){const cues=validate(steps,ids);for(const cue of cues){if(!current())return false;await handlers[cue.op](cue);}return current();}
 async function api(path,body,signal){const r=await fetch('/api/'+path,{method:body?'POST':'GET',cache:'no-store',...(body?{headers:{'Content-Type':'application/json','X-Cabinet':'1'},body:JSON.stringify(body)}:{}),signal:signal||AbortSignal.timeout(path==='ask'?90000:10000)});const data=await r.json();if(!r.ok)throw Error(String(data.error||'Cabinet unavailable').slice(0,300));return data;}
 return {register,validate,run,api};})();