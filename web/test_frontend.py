"""Software-only JS contract tests. Run using Python with quickjs-ng; no cabinet I/O."""
from html.parser import HTMLParser
from pathlib import Path
import json,re,unittest
import quickjs

ROOT=Path(__file__).parent
class Page(HTMLParser):
    def __init__(self,name):
        super().__init__(); self.ids=[]; self.assets=[]; self.feed((ROOT/name).read_text('utf-8'))
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if 'id' in a:self.ids.append(a['id'])
        if tag in ('script','link'):self.assets.append(a.get('src') or a.get('href'))

class Frontend(unittest.TestCase):
    def setUp(self):
        self.c=quickjs.Context();self.ev=self.c.eval
        self.load('kit.js')
    def load(self,f):self.ev((ROOT/f).read_text('utf-8'))
    def drain(self):
        for _ in range(100):
            if not self.c.execute_pending_job():return
        self.fail('Job loop')
    def test_assets(self):
        for file,script in [('index.html','main.js'),('marquee.html','marquee.js')]:
            page=Page(file);self.assertEqual(len(page.ids),len(set(page.ids)))
            for src in page.assets:self.assertTrue((ROOT/src).is_file())
            for key in re.findall(r"(?:\$|getElementById|txt)\('([\w-]+)'",(ROOT/script).read_text('utf-8')):self.assertIn(key,page.ids)
    def test_script_contract(self):
        self.ev("const ids=new Set(['a','b']); const check=s=>CabinetKit.validate(s,ids)")
        for cue in [{'op':'launch','id':'a'},{'op':'preview','id':'bad'},{'op':'select','id':'a','extra':1},{'op':'effect','name':'other'},{'op':'compare','ids':['a','a']},{'op':'marquee','text':'z'*97}]:
            with self.assertRaises(quickjs.JSException):self.ev('check('+json.dumps([cue])+')')
        self.assertEqual(self.ev("check([{op:'effect',name:'scan'},{op:'select',id:'a'},{op:'preview',id:'b'},{op:'compare',ids:['a','b']},{op:'speak',text:'Hi'},{op:'marquee',text:'OK'}]).length"),6)
        self.ev("let invoked=0; CabinetKit.run([{op:'select',id:'a'},{op:'select',id:'b'}],ids,{select(){invoked++}},()=>!invoked)");self.drain();self.assertEqual(self.ev('invoked'),1)
    def main_fixture(self):
        self.ev('''const nodes=new Map(), handlers={}, calls=[], events=[], frames=[];
        const window=globalThis, devicePixelRatio=1, performance={now:()=>100}, matchMedia=()=>({matches:false}), navigator={getGamepads:()=>[]};
        const ctx=new Proxy({},{get:()=>()=>{}});class Element{constructor(){this.classList={remove(){},add(){}};this.dataset={};this.children=[];this.clientWidth=640;this.clientHeight=520;this.attributes={}}getContext(){return ctx}removeAttribute(){}setAttribute(k,v){this.attributes[k]=v}pause(){}load(){}async play(){}replaceChildren(...x){this.children=x}append(...x){this.children.push(...x)}addEventListener(){}showModal(){this.open=true}close(){this.open=false}focus(){document.activeElement=this}click(){if(!this.disabled)this.onclick?.()} }
        const document={getElementById:i=>{if(!nodes.has(i))nodes.set(i,new Element());return nodes.get(i)},body:new Element(),createElement:()=>new Element(),querySelectorAll:()=>[],querySelector:()=>Array.from(nodes.values()).find(n=>n.open),addEventListener(){},hasFocus:()=>true};window.addEventListener=(n,fn)=>handlers[n]=fn;const setInterval=()=>{},requestAnimationFrame=f=>frames.push(f),AbortSignal={timeout:()=>({}),any:()=>({})}; class AbortController{abort(){}};
        const setTimeout=()=>1,clearTimeout=()=>{};
        const persisted=new Map();window.localStorage={getItem:k=>persisted.get(k)??null,setItem:(k,v)=>persisted.set(k,v)};
        let selectOverride,characterOverride,playlistsOverride,posted=[],launches=[];
        const catalog=['a','b'].map(id=>({id,title:'Game '+id,playable:true,players:2})), state={character:'bit',selected:'a',playing:false};
        const response=(data,ok=true)=>({ok,json:async()=>data});
        async function fetch(path,opt){const action=path.split('/api/')[1],body=JSON.parse(opt.body||'{}');calls.push(action);if(opt.body&&opt.headers['X-Cabinet']!=='1')throw Error('Missing header');if(action==='select'){posted.push(body.id);if(selectOverride)return await selectOverride(body.id);state.selected=body.id}if(action==='character'){if(characterOverride)return await characterOverride(body.character);state.character=body.character}if(action==='playlists'&&playlistsOverride)return playlistsOverride(body);if(action==='launch'){launches.push(body.id);state.selected=state.game=body.id;state.playing=true}return response(action==='games'?catalog:{ok:true,...state})}
        let release;
        const holdNext=()=>{selectOverride=key=>new Promise(resolve=>{selectOverride=null;release=()=>{state.selected=key;resolve(response({ok:true,...state}))}})};
        const snap=()=>JSON.stringify(ArcadeView.snapshot());''')
        self.load('scenes.js');self.load('main.js');self.drain();self.assertEqual(self.ev("$('selectionStatus').textContent"),'Game a · 1 of 2')
    def test_main_mock(self):
        self.main_fixture()
        self.assertEqual(json.loads(self.ev('snap()')),dict(selected='a',preview=None,media='no confirmed media',nearby=['b'],count=2,position=1,filtered=False,privateScope=False,screen='cabinet',online=True,running='',layout='focus',shelf=False,selectionPending=False))
        self.ev("preview('a')"); self.drain(); self.assertEqual(self.ev('ArcadeView.snapshot().media'),'preview pending')
        self.ev("Object.assign($('clip'),{paused:false,ended:false,readyState:3})"); self.assertEqual(self.ev('ArcadeView.snapshot().preview'),'a')
        self.ev("stopVideo(); Object.assign($('art'),{hidden:false,complete:true,naturalWidth:100})"); self.assertEqual(self.ev('ArcadeView.snapshot().media'),'artwork')
        self.ev("$('library').open=true;$('search').value='PRIVATE SEARCH'");self.assertEqual(self.ev('ArcadeView.snapshot().screen'),'library');self.assertNotIn('PRIVATE',self.ev('JSON.stringify(ArcadeView.snapshot())'));self.ev("$('library').open=false")
        self.ev("$('panelMenu').open=$('gameInfo').open=true")
        self.assertEqual(self.ev('ArcadeView.snapshot().screen'),'gameInfo')
        self.ev("$('panelMenu').open=$('gameInfo').open=false")
        self.assertNotIn('voice/',self.ev("calls.join('/')"));self.ev('move(1)');self.drain();self.assertEqual(self.ev('state.selected'),'b');
        self.assertEqual(self.ev("$('infoTitle').textContent"),'Game b')
        self.assertEqual(self.ev("$('infoMeta').textContent"),'2P · Ready to play')
        for i,h in enumerate(['party','bit','raster']):
            self.ev(f"setHost('{h}'); const f{i}=frames.splice(0);f{i}.forEach(fn=>fn({200+i*200}));");self.drain();self.assertEqual(self.ev('state.character'),h)
        self.ev("ArcadeShow.shelf(['b','a'])");self.drain();self.assertEqual(self.ev('visible().map(g=>g.id).join()'),'b,a');self.assertEqual(self.ev('state.selected'),'b');self.assertFalse(self.ev("$('hostShelf').hidden"))
        self.ev("ArcadeShow.shelf(['unknown'])");self.drain();self.assertEqual(self.ev('visible().length'),2)
        self.ev('clearShelf(); ArcadeShow.focus("a")');self.drain();self.assertTrue(self.ev("$('hostShelf').hidden"));self.assertEqual(self.ev('state.selected'),'a');self.assertNotIn('launch',self.ev("calls.join('/')"));self.assertEqual(self.ev('typeof ask'),'undefined');self.assertIn('event',self.ev("calls.join('/')"));self.ev('launch()');self.drain();self.assertTrue(self.ev("$('launch').disabled&&playing"));self.assertNotIn('realtime/connect',self.ev("calls.join('/')"))
        self.ev('''playing=state.playing=false;online=true;games=[{id:'a',title:'Alpha'},{id:'b',title:'Alpha sequel'},{id:'n',title:'2 Games'},{id:'z',title:'Zed'}];
        byId=new Map(games.map(g=>[g.id,g]));view=null;renderHost('bit');renderGame('b');
        const currentLetter=()=>$('letterRail').children.find(n=>n.dataset.current==='true').textContent;''')
        self.assertEqual(self.ev('currentLetter()'),'A')
        self.ev("ArcadeBrowse.axis('down')");self.drain()
        self.assertEqual(self.ev('id+currentLetter()'),'zZ')
        self.ev("ArcadeBrowse.axis('down')");self.drain()
        self.assertEqual(self.ev('id+currentLetter()'),'n#')
        self.ev("renderHost('raster');ArcadeBrowse.axis('right')");self.drain()
        self.assertEqual(self.ev('id+currentLetter()'),'aA')
        self.assertEqual(self.ev("$('browseAxis').textContent"),'↑ ↓ Games · ← → Letters')
        self.ev("ArcadeBrowse.axis('down')");self.drain()
        self.assertEqual(self.ev('id+currentLetter()'),'bA')
        self.ev("ArcadeLibrary.filter(['b','n']);ArcadeBrowse.axis('right')");self.drain()
        self.assertEqual(self.ev('id+currentLetter()'),'n#')
        self.ev('ArcadeLibrary.filter([])')
        self.assertEqual(self.ev('currentLetter()'),'—')
    def test_start_waits_for_the_exact_player_selection(self):
        self.main_fixture()
        self.ev('holdNext();move(1)');self.drain()
        self.assertEqual(self.ev("$('launch').textContent"),'Selecting…')
        self.ev('launch();launch()');self.drain()
        self.assertEqual(self.ev('launches.length'),0)
        self.ev('release()');self.drain()
        self.assertEqual(self.ev('launches.join()'),'b')
        self.assertEqual(self.ev('running'),'b')

    def test_character_start_requires_exact_current_selection_and_live_call(self):
        self.main_fixture()
        self.ev("let receipt,live=true;ArcadeBrowse.startSelected('b').then(r=>receipt=r)");self.drain()
        self.assertEqual(self.ev('receipt.status'),'selection_changed')
        self.ev("ArcadeBrowse.startSelected('a',()=>live).then(r=>receipt=r);live=false");self.drain()
        self.assertEqual(self.ev('receipt.status'),'launch_superseded')
        self.assertEqual(self.ev('launches.length'),0)
        self.ev("live=true;ArcadeBrowse.startSelected('a',()=>live).then(r=>receipt=r)");self.drain()
        self.assertEqual(json.loads(self.ev('JSON.stringify(receipt)')),dict(ok=True,game='a',gameRun=None))
        self.assertEqual(self.ev('launches.join()'),'a')

    def test_start_drops_failed_or_superseded_selection(self):
        self.main_fixture()
        self.ev('holdNext();move(1)');self.drain()
        self.ev('launch();move(1);release()');self.drain()
        self.assertEqual(self.ev('launches.length'),0)
        self.assertEqual(self.ev('id'),'a')
        self.ev("selectOverride=()=>new Promise(resolve=>{release=()=>resolve(response({ok:true,...state}));});move(1)");self.drain()
        self.ev('launch();release()');self.drain()
        self.assertEqual(self.ev('launches.length'),0)
        self.assertEqual(self.ev('id'),'a')

    def test_same_title_preview_attempts_do_not_cancel_each_other(self):
        self.main_fixture()
        self.ev("let v=$('clip'),attempts=[];v.play=()=>new Promise((ok,fail)=>attempts.push({ok,fail}));preview('a');preview('a');attempts[0].fail()");self.drain()
        self.assertTrue(self.ev("v.hidden&&previewId==='a'"))
        self.ev('attempts[1].ok()');self.drain()
        self.assertFalse(self.ev('v.hidden'))
        self.ev("preview('a');stopVideo();attempts[2].ok()");self.drain()
        self.assertTrue(self.ev("v.hidden&&!previewId"))

    def test_browse_resume_emits_only_on_browse_entry(self):
        self.main_fixture()
        self.ev("""const resumed=[]; globalThis.Event=class{constructor(type){this.type=type}};
        window.dispatchEvent=e=>resumed.push([e.type,id,playing,online]);
        sync(state); sync({...state,playing:true,game:'a'}); sync(state); sync(state);
        online=false; sync({...state,playing:true,game:'a'});
        online=false; sync(state); online=false; sync(state);""")
        self.assertEqual(json.loads(self.ev('JSON.stringify(resumed)')),
                         [['arcade:browse-resumed','a',False,True]]*3)

    def test_play_mode_label_is_consistent_in_shelf_and_details(self):
        self.main_fixture()
        self.ev("const mode='2-Player Alternating';Object.assign(byId.get('a'),{players:mode,playMode:mode});ArcadeShow.shelf(['a','b'])");self.drain()
        self.assertIn('2-Player Alternating',self.ev("$('infoMeta').textContent"))
        self.assertEqual(self.ev("$('hostShelf').children[0].children[0].textContent"),'2-Player Alternating')

    def test_full_match_shelf_is_atomic_scrollable_and_catalog_only_safe(self):
        self.main_fixture()
        self.ev('''const rows=Array.from({length:600},(_,i)=>({id:'m'+i,title:'Platformer '+i,playable:i!==599,playMode:i===599?'2-Player Alternating':'2-Player Simultaneous'}));
          document.createElement=()=>Object.assign(new Element(),{style:{}});
          for(const g of rows)byId.set(g.id,g);games.push(...rows);
          const options={all:true,playable_total:599,catalog_only_total:1};let result;
          holdNext();ArcadeShow.shelf(rows.map(g=>g.id),()=>true,options).then(r=>result=r);''');self.drain()
        self.assertEqual(self.ev('visible().length'),602)
        self.assertTrue(self.ev("$('hostShelf').hidden"))
        self.ev('release()');self.drain()
        self.assertEqual(json.loads(self.ev('JSON.stringify(result)')),dict(filtered=True,count=600,playable_total=599,catalog_only_total=1))
        self.assertEqual(self.ev("$('hostShelf').children[0].textContent"),'600 matches')
        self.ev('''const scroller=$('hostShelf').children[1],track=scroller.children[0];
          scroller.scrollLeft=597*152;scroller.onscroll();''')
        self.assertLess(self.ev('track.children.length'),15)
        self.assertEqual(self.ev('track.children.at(-1).dataset.rank'),'599')
        self.assertIn('Catalog only',self.ev('track.children.at(-1).children[0].textContent'))
        self.assertIn('2-Player Alternating',self.ev('track.children.at(-1).children[0].textContent'))
        self.ev('track.children.at(-1).click()');self.drain()
        self.assertEqual(self.ev('ArcadeView.snapshot().position'),600)
        self.assertTrue(self.ev("$('launch').disabled&&$('detailsStart').disabled"))
        self.ev('launch()');self.drain()
        self.assertEqual(self.ev('launches.length'),0)
        self.ev('clearShelf()');self.drain()
        self.assertTrue(self.ev("$('hostShelf').hidden&&view===null"))

    def test_manual_browse_ranks_titles_and_respects_scope_offline(self):
        self.main_fixture()
        self.ev("games=[{id:'a',title:'Pocket Café',genre:'Puzzle'},{id:'b',title:'Café',rom:'cafe'},{id:'c',title:'Other',genre:'Café Puzzle'}];$('search').value='cafe';search();")
        titles="$('results').children.map(b=>b.textContent).join(',')"
        self.assertEqual(self.ev(titles),'Café,Pocket Café,Other')
        self.ev("view=[games[0],games[2]];$('search').value='puzzle cafe';search();")
        self.assertEqual(self.ev(titles),'Pocket Café,Other')
        self.assertNotIn('voice/',self.ev("calls.join('/')"))
    def test_search_reports_true_count_and_last_page_without_reordering(self):
        self.main_fixture()
        self.ev("games=Array.from({length:123},(_,i)=>({id:String(i),title:'Test title '+i}));$('search').value='test';$('search').oninput()")
        self.assertEqual(self.ev("$('searchCount').textContent"),'123 matches · 1–30 shown')
        self.assertTrue(self.ev("$('resultsPrev').disabled&&!$('resultsNext').disabled"))
        self.ev("for(let i=0;i<4;i++)$('resultsNext').click()")
        self.assertEqual(self.ev("$('searchCount').textContent"),'123 matches · 121–123 shown')
        self.assertEqual(self.ev("$('results').children.at(-1).textContent"),'Test title 122')
        self.assertTrue(self.ev("!$('resultsPrev').disabled&&$('resultsNext').disabled"))
        self.ev("$('search').value='122';$('search').oninput()")
        self.assertEqual(self.ev("$('searchCount').textContent"),'1 match · 1–1 shown')

    def test_clear_all_receipt_only_after_ack_and_clears_search_and_private_shelf(self):
        self.main_fixture()
        self.ev("""let result, resets=0;window.ArcadeCollections={resetScope(){resets++}};
          ArcadeLibrary.filter(['a'],'personal',{privateScope:true});ArcadeShow.shelf(['b']);""");self.drain()
        self.ev("$('search').value='old filter';holdNext();ArcadeShow.all().then(r=>result=r)");self.drain()
        self.assertTrue(self.ev("result===undefined&&ArcadeView.snapshot().shelf&&resets===0"))
        self.ev('release()');self.drain()
        self.assertEqual(json.loads(self.ev('JSON.stringify(result)')),dict(filtered=False,count=2,selected='b'))
        self.assertTrue(self.ev("!ArcadeView.snapshot().filtered&&!ArcadeView.snapshot().shelf&&!priorScope&&!privateScope&&$('search').value===''&&resets===1&&prefs.lastPlaylist===''"))

    def test_voice_browse_filters_letters_and_restores_private_shelf_origin(self):
        self.main_fixture()
        self.ev("""let result; const browse=(args,current=()=>true)=>ArcadeShow.browse(args,current).then(r=>result=r);
          Object.assign(byId.get('a'),{title:'Asteroids',genre:'Shooter / Space',year:1979,playMode:'2-Player Alternating'});
          Object.assign(byId.get('b'),{title:'Bubble',genre:'Platform',year:1986,playMode:'2-Player Simultaneous'});
          browse({op:'filter',rules:{players:2,mode:'simultaneous',decade:1980,genre:'Platform',availability:'ready'}});""")
        self.drain();self.assertTrue(self.ev("result.status==='shown'&&visible().length===1&&id==='b'"))
        self.ev("browse({op:'letter',letter:'A'})");self.drain();self.assertEqual(self.ev('result.status'),'no_match')
        self.ev("gameFlags={a:1};browse({op:'favorites'})");self.drain()
        self.assertTrue(self.ev("JSON.stringify(result)==='{\"status\":\"shown\"}'&&privateScope&&id==='a'&&ArcadeView.snapshot().count===undefined"))
        self.ev("browse({op:'letter',letter:'A'})");self.drain();self.assertEqual(self.ev('result.status'),'unavailable')
        self.ev("ArcadeShow.shelf(['b'])");self.drain()
        self.ev("let current=true;holdNext();browse({op:'leave_shelf'},()=>current)");self.drain()
        self.ev('current=false;release()');self.drain();self.assertTrue(self.ev("result.status==='not_confirmed'&&id==='b'&&shelfIDs.length===1"))
        self.ev("browse({op:'leave_shelf'})");self.drain()
        self.assertTrue(self.ev("result.status==='shown'&&!shelfIDs.length&&privateScope&&favoritesScope&&id==='a'&&launches.length===0"))

    def test_voice_browse_pages_only_named_view_and_wake_is_not_selection(self):
        self.main_fixture()
        self.ev("""let result;const browse=(args)=>ArcadeShow.browse(args,()=>true).then(r=>result=r);
          for(let n=0;n<32;n++){const g={id:'row'+n,title:'Row '+n,playable:true};games.push(g);byId.set(g.id,g)}
          attracting=true;posted.length=0;browse({op:'letter',letter:'R'});""")
        self.drain();self.assertTrue(self.ev("result.status==='woke_only'&&!attracting&&id==='a'&&!posted.length&&!launches.length"))
        self.ev("browse({op:'page',target:'library',direction:'next'})");self.drain();self.assertEqual(self.ev('result.status'),'unavailable')
        self.ev("$('search').value='';$('browse').onclick();browse({op:'page',target:'library',direction:'next'})");self.drain()
        self.assertTrue(self.ev("result.status==='shown'&&searchPage===1&&id==='a'&&!posted.length"))
        self.ev("browse({op:'page',target:'library',direction:'next'})");self.drain();self.assertEqual(self.ev('result.status'),'boundary')
        self.ev("$('library').close();document.createElement=()=>Object.assign(new Element(),{style:{}});ArcadeShow.shelf(games.map(g=>g.id),()=>true,{all:true,playable_total:games.length,catalog_only_total:0})");self.drain()
        self.ev("browse({op:'page',target:'shelf',direction:'next'})");self.drain()
        self.assertEqual(json.loads(self.ev('JSON.stringify([result.status,id,searchPage,shelfIDs.length])')),['shown','row10',1,34])
        self.ev("browse({op:'letter',letter:'R'})");self.drain();self.assertTrue(self.ev("result.status==='shown'&&id==='row0'&&!launches.length"))

    def test_preview_guard_cancels_only_its_pending_video(self):
        self.main_fixture()
        self.ev("let live=true, finish; $('clip').play=()=>new Promise(r=>finish=r);preview('a',{automatic:true,isCurrent:()=>live});")
        self.ev('live=false;finish()');self.drain()
        self.assertTrue(self.ev("$('clip').hidden&&!previewId"))
        self.ev("live=true;preview('a',{automatic:true,isCurrent:()=>live});const old=finish;preview('a');live=false;old()")
        self.drain();self.assertEqual(self.ev('previewId'),'a')
        self.ev('finish()');self.drain();self.assertFalse(self.ev("$('clip').hidden"))

    def test_clear_all_stale_or_failed_keeps_old_scope(self):
        self.main_fixture()
        self.ev("let valid=true,result;ArcadeLibrary.filter(['a'],'personal',{privateScope:true});holdNext();ArcadeShow.all(()=>valid).then(r=>result=r)");self.drain()
        self.ev('valid=false;release()');self.drain()
        self.assertTrue(self.ev("!!result.error&&privateScope&&visible().length===1&&prefs.lastPlaylist==='personal'"))
        self.ev("selectOverride=()=>response({error:'denied'},false);ArcadeShow.all().then(r=>result=r)");self.drain()
        self.assertTrue(self.ev("!!result.error&&privateScope&&visible().length===1&&prefs.lastPlaylist==='personal'"))

    def test_clear_all_from_empty_filter_requires_ack_before_start(self):
        self.main_fixture()
        self.ev("let result;ArcadeLibrary.filter([],'empty',{privateScope:true});holdNext();ArcadeShow.all().then(r=>result=r)")
        self.drain()
        self.ev('launch()');self.drain()
        self.assertTrue(self.ev("id===''&&privateScope&&result===undefined&&launches.length===0"))
        self.ev('release()');self.drain()
        self.assertTrue(self.ev("result.selected==='a'&&result.count===2&&launches.length===0"))

    def test_details_flags_persist_and_broken_blocks_start_until_cleared(self):
        self.main_fixture()
        self.ev("Object.assign(byId.get('a'),{description:'Detail prose'});$('detailsButton').click()")
        self.assertEqual(self.ev("$('infoDescription').textContent"),'Detail prose')
        self.assertEqual(self.ev('ArcadeView.snapshot().screen'),'gameInfo')
        self.ev("launch();$('favoriteToggle').click();$('brokenToggle').click();gameFlags=readFlags();$('gameInfo').close();launch()")
        self.drain()
        self.assertTrue(self.ev("flags('a')===3&&$('launch').disabled&&launches.length===0"))
        self.ev("$('favoritesButton').click();$('detailsButton').click();$('brokenToggle').click();$('detailsStart').click()")
        self.drain()
        self.assertTrue(self.ev("privateScope&&visible().length===1&&flags('a')===1&&launches.join()==='a'"))

    def test_details_saves_only_manual_playlist_memberships_at_read_revision(self):
        self.main_fixture()
        self.ev("""let postedMemberships;
          const lists=[{id:'manual',kind:'manual',name:'Favorites 2',games:[]},{id:'smart',kind:'smart',name:'Automatic'}];
          playlistsOverride=body=>{if(body.op){postedMemberships=body;lists[0].games=['a'];return response({revision:4,lists})}return response({revision:3,lists})};
          $('detailsButton').click();$('playlistDetails').click();""");self.drain()
        self.assertEqual(self.ev("$('gamePlaylistChoices').children.length"),1)
        self.ev("$('gamePlaylistChoices').children[0].click();$('saveGamePlaylists').click()");self.drain()
        self.assertEqual(json.loads(self.ev('JSON.stringify(postedMemberships)')),dict(op='memberships',game='a',lists=['manual'],revision=3))
        self.assertEqual(self.ev('ArcadeView.snapshot().screen'),'gameInfo')

    def test_shelves_use_clear_logo_with_title_fallback(self):
        self.main_fixture()
        for host_id,center in [('bit',0),('party',0),('raster',3)]:
            self.ev(f"renderHost('{host_id}');var [logo,fallback]=$('neighbors').children[{center}].children;")
            self.assertTrue(self.ev("logo.hidden&&!fallback.hidden&&logo.src==='/media/logo/a'&&fallback.textContent==='Game a'"))
            self.ev('logo.onload()');self.assertTrue(self.ev('!logo.hidden&&fallback.hidden'))
            self.ev('logo.onerror()');self.assertTrue(self.ev('logo.hidden&&!fallback.hidden'))
    def test_centered_wheel_tapers_symmetrically_and_keeps_center_at_boundaries(self):
        self.main_fixture()
        self.ev("""games=Array.from({length:10},(_,i)=>({id:String(i),title:'Game '+i}));
        byId=new Map(games.map(g=>[g.id,g]));renderHost('raster');
        const near=()=>$('neighbors').children;""")
        for key in ['0','5','9']:
            self.ev(f"renderGame('{key}')")
            self.assertEqual(self.ev("near().map(x=>x.dataset.distance).join()"),'3,2,1,0,1,2,3')
            self.assertEqual(self.ev("near()[3].attributes['aria-label']"),'Game '+key)
    def test_tile_navigation_follows_rows_and_columns(self):
        self.main_fixture()
        self.ev("games=Array.from({length:11},(_,i)=>({id:String(i),title:'Game '+i}));byId=new Map(games.map(g=>[g.id,g]));renderHost('party');renderGame('0')")
        for direction,expected in [('down','3'),('left','3'),('right','4'),('down','7'),('down','10'),('right','10'),('up','7')]:
            self.ev(f"ArcadeBrowse.axis('{direction}')");self.drain();self.assertEqual(self.ev('id'),expected)
    def test_late_host_ack_reconciles_without_reconnecting(self):
        self.main_fixture()
        self.ev("let live=true,resumes=0,result;window.ArcadeLive={prepareHostSwitch:()=>()=>{resumes++;return true}};characterOverride=key=>new Promise(resolve=>release=()=>{state.character=key;resolve(response({ok:true,...state}))});ArcadeShow.switchHost('party',()=>live).then(r=>result=r)")
        self.drain();self.assertTrue(self.ev("host==='bit'&&result===undefined"))
        self.ev('live=false;release()');self.drain()
        self.assertTrue(self.ev("host==='party'&&resumes===0&&result===false"))
        self.ev("state.character='raster';refresh()");self.drain()
        self.assertTrue(self.ev("host==='raster'&&resumes===0"))
    def test_display_rejection_keeps_last_rendered_scope_and_selection(self):
        self.main_fixture()
        self.ev("ArcadeLibrary.filter(['a'],'home',{privateScope:true}); const before=snap(); let result; holdNext(); ArcadeShow.shelf(['b','a']).then(r=>result=r)")
        self.drain();self.assertTrue(self.ev('ArcadeView.snapshot().selectionPending&&snap()===JSON.stringify({...JSON.parse(before),selectionPending:true})&&result===undefined'))
        self.ev('release()');self.drain()
        self.assertEqual(json.loads(self.ev('JSON.stringify(result)')),dict(ids=['b','a'],count=2))
        self.ev("const shelf=snap(); selectOverride=()=>response({error:'denied'},false); ArcadeShow.shelf(['a']).then(r=>result=r)")
        self.drain();self.assertTrue(self.ev('!!result.error&&snap()===shelf'))
        self.ev("selectOverride=()=>response({...state,ok:true,selected:'a'}); ArcadeShow.focus('b').then(r=>result=r)")
        self.drain();self.assertTrue(self.ev("!!result.error&&snap()===shelf&&posted.at(-1)==='b'"))
        self.ev('clearShelf()');self.drain();self.assertTrue(self.ev('snap()===before'))
        self.ev("selectOverride=()=>response({error:'denied'},false); ArcadeShow.focus('b').then(r=>result=r)")
        self.drain();self.assertTrue(self.ev('!!result.error&&snap()===before'))

    def test_newer_display_filter_and_player_intent_win(self):
        self.main_fixture()
        self.ev("let first,second; holdNext(); ArcadeShow.shelf(['b']).then(r=>first=r)");self.drain()
        self.ev("ArcadeShow.shelf(['a','b']).then(r=>second=r); release()");self.drain()
        self.assertTrue(self.ev("!!first.error&&second.ids.join()==='a,b'&&shelfIDs.join()==='a,b'&&id==='a'"))
        self.ev("holdNext(); ArcadeShow.focus('b').then(r=>first=r)");self.drain()
        self.ev("ArcadeLibrary.filter(['a'],'personal',{privateScope:true});release()");self.drain()
        self.assertTrue(self.ev("!!first.error&&id==='a'&&state.selected==='a'&&!ArcadeBrowse.shelfActive"))
        private=json.loads(self.ev('snap()'))
        self.assertTrue(private['privateScope']);self.assertEqual(private['nearby'],[])
        self.assertFalse({'count','position','filtered'} & private.keys())
        self.ev("holdNext(); ArcadeShow.focus('b').then(r=>first=r)");self.drain()
        self.ev("select('a');release()");self.drain()
        self.assertTrue(self.ev("!!first.error&&id==='a'&&state.selected==='a'&&ArcadeView.snapshot().privateScope"))

    def test_failed_replacement_restores_server_selection_after_stale_write(self):
        self.main_fixture()
        self.ev("let first,second;holdNext();ArcadeShow.shelf(['b']).then(r=>first=r)");self.drain()
        self.ev("selectOverride=key=>{selectOverride=null;return response({error:'denied'},false)};ArcadeShow.focus('b').then(r=>second=r);release()");self.drain()
        self.ev('refresh()');self.drain()
        self.assertTrue(self.ev("!!first.error&&!!second.error&&state.selected==='a'&&id==='a'&&!ArcadeBrowse.shelfActive"))

    def test_private_scope_restoration_and_expired_display(self):
        self.main_fixture()
        self.ev("ArcadeLibrary.filter(['a'],'private',{privateScope:true}); let live=true,result; holdNext(); ArcadeShow.shelf(['b'],()=>live).then(r=>result=r)");self.drain()
        self.ev('live=false;release();');self.drain()
        self.assertTrue(self.ev("!!result.error&&id==='a'&&state.selected==='a'&&!ArcadeBrowse.shelfActive&&ArcadeView.snapshot().privateScope"))
        self.ev("ArcadeShow.shelf(['b']);");self.drain()
        self.assertFalse(self.ev('ArcadeView.snapshot().privateScope'))
        self.ev("ArcadeShow.shelf(['b','a']);");self.drain()
        self.ev('clearShelf()');self.drain()
        self.assertTrue(self.ev("id==='a'&&ArcadeView.snapshot().privateScope"))
        self.ev("ArcadeShow.shelf(['b']);");self.drain()
        self.ev("ArcadeShow.focus('a');");self.drain()
        self.assertTrue(self.ev("id==='a'&&ArcadeView.snapshot().privateScope&&!ArcadeBrowse.shelfActive"))
        self.ev("ArcadeShow.focus('b');");self.drain()
        self.assertTrue(self.ev("id==='b'&&!ArcadeView.snapshot().privateScope"))
        self.ev("ArcadeLibrary.filter([], 'empty', {privateScope:true});ArcadeShow.shelf(['b']);");self.drain()
        self.ev('clearShelf();refresh()');self.drain()
        self.assertTrue(self.ev("ArcadeView.snapshot().privateScope&&id===''&&visible().length===0"))

    def test_marquee_mock(self):
        self.ev("let content={},document={body:{dataset:{}},getElementById:i=>content[i]||=( {})},setInterval=()=>{},AbortSignal={timeout(){}}; async function fetch(){return {ok:true,json:async()=>({selected:'a',character:'party',marquee:'Join us'})}} ");self.load('marquee.js');self.drain();self.assertEqual(self.ev('content.sign.src'),'/media/marquee/a');self.ev('content.sign.onload()');self.assertFalse(self.ev('content.sign.hidden'))
if __name__=='__main__':unittest.main(verbosity=2)
