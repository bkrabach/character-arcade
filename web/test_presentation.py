"""Cabinet presentation checks using the existing offline QuickJS runner. No I/O to the cabinet."""
from pathlib import Path
import unittest
import quickjs

WEB = Path(__file__).parent

class CabinetPresentation(unittest.TestCase):
    def scene_context(self):
        js = quickjs.Context()
        js.eval('''const frames=[], ops=[]; let size=[1000,500];
        const document={hidden:false,body:{dataset:{activity:'idle'}}},devicePixelRatio=1.5,performance={now:()=>100};
        const requestAnimationFrame=f=>frames.push(f), motion={matches:false}, portrait={matches:false};
        const matchMedia=q=>q.includes('reduced-motion')?motion:portrait;
        const ctx=new Proxy({},{get:(o,k)=>(...args)=>{
          if(args.some(n=>typeof n==='number'&&!Number.isFinite(n)))throw Error(k+': not finite');
          ops.push([k,...args]);if(k==='fillRect'||k==='fill'||k==='stroke')ops.push(['ink',k,k==='stroke'?o.strokeStyle:o.fillStyle]);if(k==='stroke'&&o.strokeStyle==='#bafff0'){
            const start=ops.findLastIndex(op=>op[0]==='beginPath');
            ops.push(['bitOutline',ops.slice(start).filter(op=>op[0]==='moveTo'||op[0]==='lineTo').map(op=>op.slice(1))]);
          }
        }});
        const canvas={get clientWidth(){return size[0]},get clientHeight(){return size[1]},getContext(){return ctx}};''')
        js.eval((WEB/'scenes.js').read_text('utf-8'))
        js.eval('''const scene=mountScene(canvas);let now=0;
        function step(delay=600){ops.length=0;frames.shift()(now+=delay)}
        const outline=()=>ops.find(op=>op[0]==='bitOutline')[1];
        const crosses=p=>p.map(([x,y],i)=>{const [a,b]=p[(i+11)%12],[c,d]=p[(i+1)%12];return (x-a)*(d-y)-(y-b)*(c-x)});
        ''')
        return js

    def test_scene_transforms_and_host_activity(self):
        js = self.scene_context()
        for key in ('bit','party','raster'):
            for state in ('idle','listen','work','speak'):
                for w,h in ((640,400),(1920,620)):
                    js.eval(f"scene.reset('{key}');document.body.dataset.activity='{state}';size=[{w},{h}];step()")
                    self.assertGreater(js.eval('ops.length'), 20)
                    self.assertTrue(js.eval("ops[0][0]==='setTransform'&&ops[0][1]===ops[0][4]"))
        self.assertEqual(js.eval('Hosts.party.name'),'Scout')
        js.eval('motion.matches=true;step();let still=JSON.stringify(ops);step()')
        self.assertTrue(js.eval('still===JSON.stringify(ops)'))

    def test_bit_forms_are_not_affine_variants_and_reduced_motion_is_static(self):
        js = self.scene_context()
        js.eval('motion.matches=true;portrait.matches=true;size=[360,570]')
        for state, indentations in (('idle',0),('working',4),('speak',6)):
            js.eval(f"document.body.dataset.activity='{state}';step()")
            # An affine rescaling of the diamond cannot introduce any concave vertices.
            self.assertEqual(js.eval('crosses(outline()).filter(z=>z<-.001).length'), indentations)
            self.assertTrue(js.eval('outline().every(([x,y])=>x>0&&x<360/570*520&&y>0&&y<520)'))
            js.eval('var still=JSON.stringify(ops);step()')
            self.assertTrue(js.eval('still===JSON.stringify(ops)'))

    def test_bit_eases_between_poses_and_articulates_while_active(self):
        js = self.scene_context()
        js.eval('''step();var standby=outline();document.body.dataset.activity='work';step(40);
        const delta=(a,b)=>Math.max(...a.map(([x,y],i)=>Math.hypot(x-b[i][0],y-b[i][1])));''')
        self.assertLess(js.eval('delta(standby,outline())'), 3)
        js.eval('step(100);var unfolding=outline();step(220);var working=outline()')
        self.assertGreater(js.eval('delta(standby,unfolding)'), 4)
        self.assertGreater(js.eval('delta(unfolding,working)'), 10)
        # Individual arms change angles in the same activity, beyond translation/rotation/scale.
        js.eval('''const armRatio=p=>{const len=(i,j)=>Math.hypot(p[i][0]-p[j][0],p[i][1]-p[j][1]);return len(0,1)/len(0,3)};
        step(145)''')
        self.assertGreater(js.eval('Math.abs(armRatio(working)-armRatio(outline()))'), .02)
        js.eval("var before=outline();document.body.dataset.activity='speak';step(40)")
        self.assertLess(js.eval('delta(before,outline())'), 15)

    def test_scout_and_raster_activity_cues_are_distinct_without_motion(self):
        js = self.scene_context()
        js.eval('''motion.matches=true;portrait.matches=true;size=[360,570];
        const ink=(verb,color)=>ops.filter(op=>op[0]==='ink'&&op[1]===verb&&op[2]===color).length;
        function pose(host,activity){scene.reset(host);document.body.dataset.activity=activity;step();
          if(ops.find(op=>op[0]==='translate')[2]>90)throw Error('portrait pose below header');}''')
        for host, world in (('party','#263833'),('raster','#2b2137')):
            for mode, marks in zip(('idle','work','speak'), ((0,1,3) if host=='party' else (0,6,1))):
                js.eval(f"pose('{host}','{mode}')")
                self.assertEqual(js.eval(f"ink('fillRect','{world}')"),1)
                self.assertEqual(js.eval("ink('stroke','#fff5bd')" if host=='party' else
                                         "ink('fillRect','#f6bc73')+ink('fill','#aff3bc')"),marks)
                js.eval('var frozen=JSON.stringify(ops);step()')
                self.assertTrue(js.eval('frozen===JSON.stringify(ops)'))

    def preview_context(self):
        js = quickjs.Context()
        js.eval('''let timers=[], events={}, observes={}, previews=[], current, modals=false, selected='a', online=true, screen='cabinet', privateScope=false, selectionPending=false;
        const src={value:'/media/art/a'}, art={complete:true,naturalWidth:640,getAttribute:()=>src.value,addEventListener:(name,fn)=>events[name]=fn}, body={dataset:{game:'a',activity:'listen'}}, clip={hidden:true};
        const ids={art,clip,identity:{textContent:'Bit'},channel:{},activityLabel:{},reply:{scrollHeight:90},neighbors:{children:[]},browseAxis:{},shelfTitle:{},hostShelf:{hidden:true}};
        const document={body,hidden:false,getElementById:id=>ids[id],querySelector:()=>modals,addEventListener(){}},window={ArcadeView:{snapshot:()=>({online,screen,selected,privateScope,selectionPending})},addEventListener:(name,fn)=>events[name]=fn};
        const delays=[],setTimeout=(cb,ms)=>(delays.push(ms),timers.push(cb),timers.length),clearTimeout=()=>{},preview=(key,options)=>{current=options.isCurrent;previews.push(options.automatic?key:'manual')};
        class MutationObserver{constructor(cb){this.cb=cb}observe(el,opts){if(el===art)observes.art=this.cb;if(el===body)observes[opts.attributeFilter[0]==='data-attract'?'attract':'activity']=this.cb;if(el===ids.neighbors)observes.cards=this.cb;if(el===ids.identity)observes.identity=this.cb;if(el===ids.reply)observes.reply=this.cb}}
        ''')
        js.eval((WEB/'presentation.js').read_text('utf-8'))
        return js

    def test_preview_timer_never_clicks_or_targets_stale_selection(self):
        js = self.preview_context()
        self.assertEqual(js.eval('ids.activityLabel.textContent'),'Listening')
        js.eval("body.dataset.activity='working';observes.activity()")
        self.assertEqual(js.eval('ids.activityLabel.textContent'),'Working')
        self.assertEqual(js.eval('ids.channel.textContent'),'Bit')
        js.eval("ids.identity.textContent='Raster';observes.identity();observes.reply()")
        self.assertEqual(js.eval('ids.channel.textContent'),'Raster')
        self.assertEqual(js.eval('ids.reply.scrollTop'),90)
        js.eval("src.value='/media/art/b';selected='b';observes.art();timers.shift()()")
        self.assertEqual(js.eval('previews.length'),0)
        js.eval('timers.shift()()');self.assertEqual(js.eval('previews.join()'),'b')
        js.eval('modals=true;observes.art();timers.shift()();modals=false;body.dataset.attract="browse";observes.art()')
        self.assertEqual(js.eval('previews.length'),1);self.assertEqual(js.eval('timers.length'),0)
        js.eval('''delete body.dataset.attract;const resumed=events['arcade:browse-resumed'];
        screen='game';resumed();timers.shift()();online=false;screen='cabinet';resumed();timers.shift()();
        online=true;privateScope=true;resumed();timers.shift()();''')
        self.assertEqual(js.eval('previews.join()'),'b')
        js.eval('privateScope=false;resumed();resumed();timers.shift()()')
        self.assertEqual(js.eval('previews.join()'),'b')
        js.eval('timers.shift()()')
        self.assertEqual(js.eval('previews.join()'),'b,b')
        self.assertTrue(js.eval('delays.every(ms=>ms===1000)'))
        # Scrolling the compact rail should reveal the selected whole card, not move the page.
        js.eval('''body.dataset.game='a';body.dataset.layout='wheel';
        const visible=()=>[{id:'a'}], card={dataset:{decorated:'1',current:'true'},offsetTop:120,offsetHeight:30};
        Object.assign(ids.neighbors,{children:[card],scrollTop:0,scrollHeight:160,clientHeight:100});observes.cards()''')
        self.assertEqual(js.eval('ids.neighbors.scrollTop'),50)

    def test_preview_restarts_dwell_when_slow_still_loads(self):
        js = self.preview_context()
        js.eval('art.complete=false;art.naturalWidth=0;timers.shift()()')
        self.assertEqual(js.eval('delays.join()'),'1000,2000')
        self.assertEqual(js.eval('previews.length'),0)
        js.eval('art.complete=true;art.naturalWidth=640;events.load();timers.shift()()')
        self.assertEqual(js.eval('delays.join()'),'1000,2000,1000')
        self.assertEqual(js.eval('previews.length'),0)
        js.eval('timers.shift()()')
        self.assertEqual(js.eval('previews.join()'),'a')

    def test_preview_allows_video_only_and_rearms_when_attract_ends(self):
        for complete in ('true','false'):
            js = self.preview_context()
            js.eval(f'art.complete={complete};art.naturalWidth=0;body.dataset.attract="video";observes.attract();timers.shift()()')
            self.assertEqual(js.eval('previews.length'),0)
            js.eval('delete body.dataset.attract;observes.attract();timers.shift()()')
            if complete == 'false':
                self.assertEqual(js.eval('previews.length'),0)
                js.eval('timers.shift()()')
            self.assertEqual(js.eval('previews.join()'),'a')

    def test_preview_checks_browse_ownership_again_before_reveal(self):
        js = self.preview_context()
        js.eval('selectionPending=true;timers.shift()()')
        self.assertEqual(js.eval('previews.length'),0)
        js.eval("selectionPending=false;events['arcade:browse-resumed']();timers.shift()()")
        self.assertTrue(js.eval('current()'))
        for change, restore in [('modals=true','modals=false'), ('document.hidden=true','document.hidden=false'),
                                ('online=false','online=true'), ('selectionPending=true','selectionPending=false'),
                                ('privateScope=true','privateScope=false')]:
            js.eval(change)
            self.assertFalse(js.eval('Boolean(current())'))
            js.eval(restore)
        js.eval("src.value='/media/art/b';selected='b';observes.art()")
        self.assertFalse(js.eval('Boolean(current())'))

    def marquee_context(self):
        js = quickjs.Context()
        js.eval('''let state={selected:'a',session:'one',marquee:'Do not replace real art'}, poll, catalogDone;
        const requests=[],images=[];
        const nodes={fallback:{textContent:'Character Arcade'}};
        class Image {
          set src(path){this.path=path;images.push(this)}
          cloneNode(){return Object.assign(new Image(),{hidden:this.hidden,path:this.path})}
          removeAttribute(){delete this.path}
          replaceWith(next){nodes.sign=next}
        }
        nodes.sign=new Image();nodes.sign.hidden=true;
        const document={getElementById:id=>nodes[id]},setInterval=cb=>poll=cb;
        const CabinetKit={async api(path){
          requests.push(path);
          if(path==='games')return new Promise(done=>catalogDone=done);
          if(state===null)throw Error('offline');return state;
        }};''')
        js.eval((WEB/'marquee.js').read_text('utf-8'))
        self.drain(js)
        return js

    @staticmethod
    def drain(js):
        while js.execute_pending_job():
            pass

    def test_marquee_read_only_running_priority_and_same_selection_return(self):
        js = self.marquee_context()
        self.assertEqual(js.eval('nodes.sign.path'),'/media/marquee/a')
        js.eval('nodes.sign.onload()')
        self.assertTrue(js.eval('!nodes.sign.hidden&&nodes.fallback.hidden'))
        js.eval("state={...state,playing:true,game:'r 2'};poll()")
        self.drain(js)
        self.assertEqual(js.eval('nodes.sign.path'),'/media/marquee/r%202')
        js.eval('images[0].onload()')
        self.assertTrue(js.eval('nodes.sign.hidden&&!nodes.fallback.hidden'))
        js.eval('nodes.sign.onload();images[0].onerror();state={...state,playing:false};poll()')
        self.drain(js)
        self.assertEqual(js.eval('nodes.sign.path'),'/media/marquee/a')
        self.assertEqual(js.eval('requests.join()'),'state,state,state')

    def test_marquee_missing_art_title_and_stale_fallback_after_reconnect(self):
        js = self.marquee_context()
        js.eval("nodes.sign.onerror();state={...state,selected:'b'};poll()")
        self.drain(js)
        js.eval("catalogDone([{id:'a',title:'Old title'},{id:'b',title:'B & <B>'}])")
        self.drain(js)
        self.assertNotEqual(js.eval('nodes.fallback.textContent'),'Old title')
        js.eval('nodes.sign.onerror()')
        self.drain(js)
        self.assertEqual(js.eval('nodes.fallback.textContent'),'B & <B>')
        self.assertTrue(js.eval('nodes.sign.hidden&&!nodes.fallback.hidden'))
        js.eval('state=null;poll()')
        self.drain(js)
        self.assertEqual(js.eval('nodes.fallback.textContent'),'Cabinet offline')
        js.eval("state={selected:'b',session:'one'};poll()")
        self.drain(js)
        self.assertEqual(js.eval('nodes.sign.path'),'/media/marquee/b')
        js.eval('nodes.sign.onload()')
        self.assertTrue(js.eval('!nodes.sign.hidden&&nodes.fallback.hidden'))

if __name__=='__main__':unittest.main()
