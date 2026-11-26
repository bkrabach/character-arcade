"""Private fixture tests; run with the existing QuickJS-enabled cabinet test interpreter."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from playlist_store import PlaylistStore
try:
    import quickjs
except ImportError:
    quickjs=None


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);root=Path(tmp.name);self.orig=root/'LaunchBox';self.private=root/'private'
        src=self.orig/'Data/Platforms';src.mkdir(parents=True);ps=self.orig/'Data/Playlists';ps.mkdir()
        def game(i,g,year,mode):
            return f'<Game><ID>{i}</ID><Title>{i}</Title><Platform>Arcade</Platform><Genre>{g}</Genre><PlayMode>{mode}</PlayMode><ReleaseDate>{year}</ReleaseDate></Game>'
        (src/'Arcade.xml').write_text('<LaunchBox>'+game('a','Maze','1985-01-01','2-Player Alternating')+game('b','Sports','','')+game('c','Puzzle','1991','Single Player')+'</LaunchBox>')
        def rule(k,v):return f'<PlaylistFilter><FieldKey>{k}</FieldKey><Value>{v}</Value><ComparisonTypeKey>Contains</ComparisonTypeKey></PlaylistFilter>'
        (ps/'auto.xml').write_text('<LaunchBox><Playlist><Name>Old Rules</Name><PlaylistId>auto</PlaylistId><AutoPopulate>true</AutoPopulate></Playlist>'+rule('Platform','Arcade')+rule('Genre','maze')+rule('Genre','puzzle')+'</LaunchBox>')
        (ps/'manual.xml').write_text('<LaunchBox><Playlist><Name>Old List</Name><PlaylistId>m</PlaylistId></Playlist><PlaylistGame><GameId>b</GameId></PlaylistGame></LaunchBox>')
        self.store=PlaylistStore(self.private,library=self.orig)
    def change(self,op,**args):return self.store.update(dict(op=op,revision=self.store.load()['revision'],**args))
    def hashes(self):return {f:hashlib.sha256(f.read_bytes()).digest() for f in self.orig.rglob('*.xml')}
    def test_readonly(self):
        old=self.hashes();v=self.store.load();self.assertEqual({l['id']:l['games'] for l in v['curated']},{'lb-auto':['a','c'],'lb-m':['b']});self.assertEqual(v['facts']['a'],{'players':'2','mode':'Alternating','decade':'1980s'});self.assertEqual(v['facts']['b']['mode'],'Unknown');self.assertFalse(self.private.exists())
        with self.assertRaises(ValueError):self.change('delete',list='lb-auto')
        self.change('copy',source='lb-auto',name='My rules snapshot');self.assertEqual(self.hashes(),old);self.assertEqual(self.store.load()['lists'][0]['kind'],'manual')
    def test_updates_survive_restart(self):
        a=self.change('create',name='A',kind='manual')['lists'][0]['id'];b=self.change('create',name='B',kind='manual')['lists'][1]['id']
        self.change('memberships',game='b',lists=[a,b]);self.change('memberships',game='a',lists=[a]);self.change('memberships',game='b',lists=[b]);self.change('rename',list=a,name='Revised');r=PlaylistStore(self.private,library=self.orig).load();self.assertEqual([(p['name'],p['games']) for p in r['lists']],[('Revised',['a']),('B',['b'])]);self.change('delete',list=b);self.assertEqual(len(self.store.load()['lists']),1)
    def test_stale_and_failed_updates_preserve_file(self):
        s=self.change('create',name='Smart',kind='smart',rules={'mode':'Alternating'})['lists'][0]['id'];self.change('rules',list=s,rules={'genre':'Maze','players':'2'});before=self.store.path.read_bytes()
        for change in [dict(op='delete',revision=0,list=s),dict(op='memberships',revision=2,game='a',lists=[s]),dict(op='rules',revision=2,list=s,rules={'other':'All'})]:
            with self.assertRaises(ValueError):self.store.update(change)
        with patch('playlist_store.os.replace',side_effect=OSError('simulated failure')),self.assertRaises(OSError):self.change('delete',list=s)
        self.assertEqual(before,self.store.path.read_bytes());self.assertEqual(list(self.private.iterdir()),[self.store.path]);self.assertNotIn('curated',json.loads(before))
    def test_original_dir_rejected(self):
        with self.assertRaises(ValueError): PlaylistStore(self.orig/'Data',library=self.orig)

    def test_voice_membership_delta_is_revision_bound(self):
        a=self.change('create',name='A',kind='manual')['lists'][0]['id']
        b=self.change('create',name='B',kind='manual')['lists'][1]['id']
        s=self.change('create',name='Smart',kind='smart')['lists'][2]['id']
        old=self.hashes()
        before=self.change('memberships',game='a',lists=[b])['revision']
        added=self.change('add',game='a',list=a)
        self.assertEqual([p['games'] for p in added['lists'][:2]],[['a'],['a']])
        self.assertEqual(self.change('add',game='a',list=a)['revision'],added['revision'])
        with self.assertRaises(ValueError):self.store.update(dict(op='remove',game='a',list=a,revision=before))
        for key,gid in [(s,'a'),('lb-auto','a'),(a,'missing'),([], 'a')]:
            with self.assertRaises(ValueError):self.change('remove',game=gid,list=key)
        self.assertEqual([p['games'] for p in self.change('remove',game='a',list=a)['lists'][:2]],[[],['a']])
        self.assertEqual(self.hashes(),old)


@unittest.skipUnless(quickjs,'requires QuickJS')
class PanelTests(unittest.TestCase):
    def setUp(self):
        self.ctx=quickjs.Context();self.js('''const window=globalThis;
const timers=new Map();let nextTimer=0,now=0;
const performance={now:()=>now};function setInterval(fn){const id=++nextTimer;timers.set(id,fn);return id}
function clearInterval(id){timers.delete(id)} function tick(n){now+=n;for(const fn of [...timers.values()])fn()}
const events=[];
class E {
    constructor(tag){this.tag=tag;this.style={};this.children=[];this.handlers={};this.textContent=''}
    append(...c){this.children.push(...c)} replaceChildren(...c){this.children=c}
    addEventListener(name,fn){this.handlers[name]=fn} emit(name){this.handlers[name]?.({preventDefault(){}})}
    setAttribute(){} showModal(){this.open=true} close(){this.open=false;events.push(()=>this.emit('close'))}
    focus(){document.activeElement=this} click(){this.onclick?.({isTrusted:false})} pointer(){this.onclick?.({isTrusted:true})}
}
const document=new E('document');document.body=new E('body');document.createElement=tag=>new E(tag);
document.querySelectorAll=()=>document.body.children.filter(el=>el.tag==='dialog'&&el.open);
const source=new E('button');source.focus();
const rows=[{id:'a',title:'Asteroids',genre:'Shooter / Flying',playable:true},{id:'b',title:'Bubble',genre:'Puzzle',playable:false}];let current='b',filtered=null,calls=[],d={facts:{a:{players:'2',mode:'Alternating',decade:'1980s'},b:{decade:'1990s'}},revision:0,curated:[],lists:[{name:'One',id:'one',kind:'manual',games:[]},{name:'Two',id:'two',kind:'manual',games:[]}]};
let privateScope=false,live=true,voiceResult,reads=0,delayRead=false,delayWrite=false,finishRead,finishWrite;
window.ArcadeLibrary={games:()=>rows,current:()=>current,filter:(ids,list,scope)=>{filtered=ids;privateScope=scope?.privateScope},select:id=>current=id};
const CabinetKit={api:async(path,b)=>{
    if(b){calls.push(b);if(delayWrite)await new Promise(r=>finishWrite=r);if(b.revision!==d.revision)throw Error('Stale');d.revision++;
        if(b.op==='create')d.lists.push({id:'added',name:b.name,kind:b.kind,games:[]});
        if(b.op==='delete')d.lists=d.lists.filter(p=>p.id!==b.list);
    }else{reads++;if(delayRead)await new Promise(r=>finishRead=r)}
    return JSON.parse(JSON.stringify(d));
}};
function voice(args){voiceResult=undefined;ArcadeCollections.voiceRequest(args,()=>live).then(r=>voiceResult=JSON.stringify(r))}
function pad(a){ArcadeCollections.input(a)} function dialog(){return document.body.children[0]} function panel(){return dialog().children[2]}
function button(prefix){const b=panel().children.find(e=>e.textContent.startsWith(prefix));if(!b)throw Error('Missing '+prefix);return b}
function choose(prefix){button(prefix).focus();pad('select')}
function flushClose(){events.splice(0).forEach(fn=>fn())}
''');self.js((Path(__file__).parent/'web/collections.js').read_text(encoding='utf8'));self.js('ArcadeCollections.open()')
    def js(self,s):
        v=self.ctx.eval(s)
        while self.ctx.execute_pending_job():pass
        return v
    def test_filter_and_jump(self):
        self.js("pad('select');choose('Decade');choose('1980s');choose('Show 1 game')");self.assertEqual(self.js('filtered.join()'),'a');self.assertFalse(self.js('ArcadeCollections.isOpen'));self.js('ArcadeCollections.open()');self.js("choose('Jump to letter');pad('select')");self.assertEqual(self.js('current'),'a')
    def test_multi_and_naming(self):
        self.js("choose('Add game');pad('select');pad('down');pad('select');choose('Create collection');pad('select');pad('right');pad('select');choose('Save')");self.assertEqual(self.js('calls[0].name'),'AB');self.js("choose('Save memberships')");self.assertEqual(self.js('calls[1].lists.join()'),'one,two,added');self.assertEqual(self.js('calls[1].game'),'b')

    def test_manual_save_dismissal_does_not_redraw_or_retry_after_failure(self):
        self.js("delayWrite=true;choose('Add game');pad('select');choose('Save memberships')")
        self.assertIn('does not undo',self.js('dialog().children[1].textContent'))
        self.js("pad('back');d.revision++;finishWrite()")
        self.assert_dismissed()
        self.assertEqual(self.js('calls.length'),1)
        self.js("ArcadeCollections.open()")
        self.js("choose('Add game');choose('Save memberships');finishWrite()")
        self.assertEqual(self.js('calls[1].revision'),1)

    def test_stale_manual_draft_requires_reopening_instead_of_resubmitting(self):
        self.js("choose('Add game');pad('select');let oldSave=button('Save memberships');d.revision++;choose('Save memberships')")
        self.assertIn('Save not confirmed',self.js('dialog().children[1].textContent'))
        self.js('oldSave.pointer()')
        self.assertEqual(self.js('calls.length'),1)
        self.assertEqual(self.js('calls[0].revision'),0)

    def test_manual_browse_refuses_a_collection_deleted_after_review(self):
        self.js("choose('Collections');choose('One');d.lists.shift();d.revision++;choose('Browse')")
        self.assertIsNone(self.js('filtered'))
        self.assertIn('Collections changed',self.js('dialog().children[1].textContent'))

    def test_dismissed_full_library_action_cannot_report_error_in_new_panel(self):
        self.js("window.ArcadeShow={all:async current=>await new Promise(r=>finishAll=()=>r({error:current()?'live':'stale'}))};let finishAll;choose('Show entire library');pad('back');ArcadeCollections.open()")
        self.js('finishAll();flushClose()')
        self.assertEqual(self.js('dialog().children[3].textContent'),'')
        self.assertTrue(self.js('ArcadeCollections.isOpen'))

    def test_late_restore_cannot_replace_the_revision_of_a_visible_draft(self):
        self.js("""pad('back');let restored,finishRestore;const api=CabinetKit.api;
            CabinetKit.api=()=>new Promise(r=>finishRestore=r);
            ArcadeCollections.restore('one').then(r=>restored=r);
            CabinetKit.api=api;const old=JSON.parse(JSON.stringify(d));d.revision++;
            ArcadeCollections.open()""")
        self.js("choose('Add game');pad('select');finishRestore(old)")
        self.assertIs(self.js('restored'),False)
        self.assertIsNone(self.js('filtered'))
        self.js("choose('Save memberships')")
        self.assertEqual(self.js('calls[0].revision'),1)

    def test_reset_scope_supersedes_pending_restore_without_opening_panel(self):
        self.js("pad('back');delayRead=true;let restored;ArcadeCollections.restore('one').then(r=>restored=r);ArcadeCollections.resetScope();finishRead()")
        self.assertIs(self.js('restored'),False)
        self.assertIsNone(self.js('filtered'))

    def test_paging_and_back(self):
        self.js("choose('Collections');pad('pagedown')");self.assertEqual(self.js('document.activeElement.textContent'),'Back');self.js("pad('pageup')");self.assertEqual(self.js('document.activeElement.textContent'),'New manual collection');self.js("pad('back');pad('back')");self.assertFalse(self.js('ArcadeCollections.isOpen'))

    def test_voice_delete_is_panel_confirmed_and_revision_bound(self):
        self.js("pad('back');voice({op:'delete',collection:'one'})")
        self.assertEqual(self.js('voiceResult'),' {"status":"check_panel"}'.strip())
        self.assertEqual(self.js('document.activeElement.textContent'),'Cancel')
        self.assertEqual(self.js('calls.length'),0)
        self.js("pad('select');voice({op:'delete',collection:'one'})")
        self.assertEqual(self.js('calls.length'),0)
        self.js("d.revision++;choose('Confirm change')")
        self.assertEqual(json.loads(self.js('JSON.stringify(calls[0])')),dict(op='delete',list='one',revision=0))
        self.assertIn('Save not confirmed',self.js('document.body.children[0].children[1].textContent'))

    def test_voice_private_browse_only_changes_view_after_player_input(self):
        self.js("pad('back');d.lists[0].games=['a'];voice({op:'browse',collection:'One'})")
        self.assertEqual(self.js('voiceResult'),'{"status":"check_panel"}')
        self.assertIsNone(self.js('filtered'))
        self.js("choose('Browse 1 game')")
        self.assertEqual(self.js('filtered.join()'),'a')
        self.assertTrue(self.js('privateScope'))
        self.assertEqual(self.js('current'),'b')
        self.js("voice({op:'browse',collection:'does not exist'})")
        self.assertEqual(self.js('voiceResult'),'{"status":"check_panel"}')

    def test_voice_browse_refuses_a_collection_changed_after_review(self):
        self.js("pad('back');d.lists[0].games=['a'];voice({op:'browse',collection:'One'})")
        self.js("d.revision++;d.lists[0].games=['b'];choose('Browse 1 game')")
        self.assertIsNone(self.js('filtered'))
        self.assertIn('Collections changed',self.js('dialog().children[1].textContent'))
        self.assertEqual(self.js('calls.length'),0)
        self.assertEqual(json.loads(self.js('voiceResult')),{'status':'check_panel'})

    def test_voice_browse_read_cannot_apply_after_cancel_or_expiry(self):
        for dismiss in ("pad('back')", 'tick(120000)'):
            self.js(f"pad('back');voice({{op:'browse',collection:'One'}})")
            self.js("finishRead=undefined;delayRead=true;choose('Browse')")
            self.assertEqual(self.js('typeof finishRead'),'function')
            self.js(f"{dismiss};delayRead=false;finishRead()")
            self.assert_dismissed()
            self.assertIsNone(self.js('filtered'))
            self.assertEqual(self.js('calls.length'),0)

    def test_voice_session_must_still_be_active(self):
        self.js("pad('back');voice({op:'remove',collection:'Two'})")
        self.assertIn('Bubble',self.js('document.body.children[0].children[1].textContent'))
        self.js("live=false;choose('Confirm change')")
        self.assertFalse(self.js('ArcadeCollections.isOpen'))
        self.assertEqual(self.js('calls.length'),0)
        self.js("voice({op:'browse'})")
        self.assertEqual(self.js('reads'),2)
        self.assertEqual(self.js('voiceResult'),'{"status":"unavailable"}')

    def test_voice_consent_cannot_be_asserted_by_tool_arguments(self):
        self.js("pad('back');voice({op:'delete',collection:'One',confirm:true})")
        self.assertEqual(self.js('voiceResult'),'{"status":"invalid_request"}')
        self.assertEqual(self.js('reads'),1)
        self.js("voice({op:'add',collection:'Two'})")
        self.js("current='a';choose('Confirm change')")
        self.assertEqual(json.loads(self.js('JSON.stringify(calls[0])')),dict(op='add',list='two',game='b',revision=0))
        self.js("ArcadeCollections.cancelVoiceRequest()")
        self.assertFalse(self.js('ArcadeCollections.isOpen'))

    def assert_dismissed(self):
        self.assertFalse(self.js('ArcadeCollections.isOpen'))
        self.assertEqual(self.js('timers.size'),0)
        self.assertEqual(self.js('dialog().children.map(el=>el.textContent).join(\'\')'),'')
        self.assertEqual(self.js('panel().children.length'),0)

    def test_fresh_review_requires_panel_activation_and_submits_once(self):
        self.js("pad('back');voice({op:'delete',collection:'One'})")
        self.assertEqual(json.loads(self.js('voiceResult')),{'status':'check_panel'})
        self.js("let oldConfirm=button('Confirm'); oldConfirm.click()")
        self.assertEqual(self.js('calls.length'),0)
        self.js('oldConfirm.pointer();oldConfirm.pointer()')
        self.assertEqual(self.js('calls.length'),1)
        self.assertEqual(self.js('d.lists.map(p=>p.name).join()'),'Two')
        self.assertEqual(json.loads(self.js('voiceResult')),{'status':'check_panel'})
        self.assertIn('Saved on this cabinet',self.js('dialog().children[1].textContent'))
        self.js("choose('Close')")
        self.assert_dismissed()
        self.assertTrue(self.js('document.activeElement===source'))

    def test_expiry_dismisses_without_input_and_blocks_even_before_timer(self):
        self.js("pad('back');voice({op:'delete',collection:'One'})")
        self.js("let stale=button('Confirm');tick(119999)")
        self.assertTrue(self.js('ArcadeCollections.isOpen'))
        self.js('tick(1)')
        self.assert_dismissed()
        self.js("voice({op:'delete',collection:'Two'})")
        self.js('stale.pointer();now+=120000;button(\'Confirm\').pointer()')
        self.assert_dismissed()
        self.assertEqual(self.js('calls.length'),0)

    def test_cancel_during_read_cannot_redraw_or_close_a_new_review(self):
        self.js("pad('back');delayRead=true;voice({op:'browse'})")
        self.assertTrue(self.js('ArcadeCollections.isOpen'))
        self.js('let oldRead=finishRead;ArcadeCollections.cancelVoiceRequest()')
        self.assert_dismissed()
        self.js("delayRead=false;voice({op:'rename',collection:'Two',name:'Replacement'})")
        self.js('oldRead();flushClose()')
        self.assertIn('Rename Two to Replacement',self.js('dialog().children[1].textContent'))
        self.assertEqual(self.js('timers.size'),1)
        self.js("dialog().emit('cancel')")
        self.assert_dismissed()
        self.assertEqual(self.js('calls.length'),0)

    def test_read_finishing_after_expiry_does_not_show_private_results(self):
        self.js("pad('back');delayRead=true;voice({op:'browse',collection:'One'});tick(120000)")
        self.assert_dismissed()
        self.js('finishRead()')
        self.assert_dismissed()
        self.assertEqual(json.loads(self.js('voiceResult')),{'status':'unavailable'})
        self.assertIsNone(self.js('filtered'))

    def test_post_submission_dismissal_does_not_retry_or_resurrect_panel(self):
        for i,(name,dismiss,remaining) in enumerate([
            ('One',"choose('Close')",'Two'),('Two','tick(120000)','')
        ],1):
            self.js(f"pad('back');delayWrite=true;voice({{op:'delete',collection:'{name}'}})")
            self.js(f"choose('Confirm');{dismiss}")
            self.assert_dismissed()
            self.assertEqual(self.js('calls.length'),i)
            self.js('finishWrite()')
            self.assert_dismissed()
            self.assertEqual(self.js('calls.length'),i)
            self.assertEqual(self.js('d.lists.map(p=>p.name).join()'),remaining)
            self.assertEqual(json.loads(self.js('voiceResult')),{'status':'check_panel'})

    def test_revoked_hidden_covered_and_native_close_scrub_review(self):
        self.js("pad('back');voice({op:'browse',collection:'One'})")
        self.assertEqual(self.js('document.activeElement.textContent'),'Close')
        self.js('live=false;tick(250)')
        self.assert_dismissed()
        self.js("live=true;voice({op:'browse',collection:'One'})")
        self.js("document.hidden=true;document.emit('visibilitychange')")
        self.assert_dismissed()
        self.js("document.hidden=false;voice({op:'browse',collection:'One'})")
        self.js("const other=new E('dialog');document.body.append(other);other.showModal();other.focus();tick(250)")
        self.assert_dismissed()
        self.assertTrue(self.js('document.activeElement===other'))
        self.js("other.close();source.focus();voice({op:'browse',collection:'One'})")
        self.js('dialog().close();flushClose()')
        self.assert_dismissed()
        self.assertIsNone(self.js('filtered'))

    def test_panel_only_result_is_same_for_missing_name_or_read_error(self):
        for request in ("{op:'browse',collection:'One'}", "{op:'browse',collection:'Unknown'}"):
            self.js(f"pad('back');voice({request})")
            self.assertEqual(json.loads(self.js('voiceResult')),{'status':'check_panel'})
            self.js('ArcadeCollections.cancelVoiceRequest()')
            self.assert_dismissed()
        self.js("CabinetKit.api=async()=>{throw Error('private path or name')};voice({op:'browse'})")
        self.assertEqual(json.loads(self.js('voiceResult')),{'status':'check_panel'})
        self.assertNotIn('private path or name',self.js('dialog().children[1].textContent'))
        self.assertEqual(self.js('calls.length'),0)

    def test_review_freezes_rules_before_loading_private_data(self):
        self.js("pad('back');delayRead=true;const rules={genre:'Puzzle'};voice({op:'create',kind:'smart',name:'Draft',rules});rules.genre='Shooter';finishRead()")
        self.assertIn('Genre: Puzzle',self.js('dialog().children[1].textContent'))
        self.js("choose('Confirm')")
        self.assertEqual(json.loads(self.js('JSON.stringify(calls[0].rules)')),{'genre':'Puzzle'})

if __name__=='__main__':unittest.main()
