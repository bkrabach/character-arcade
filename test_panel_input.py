"""Playfield input dispatch tests using the installed QuickJS engine, not physical devices."""
import unittest
from html.parser import HTMLParser
from pathlib import Path
import quickjs

MOCK="""
const window=globalThis, nodes=new Map(), events={}, opened=[], moves=[], boxes=[];
const frame=[],requestAnimationFrame=f=>frame.push(f);let closed=false,busy=false,playing=false, talks=0, launches=0;
function make(id){return {id,open:false,children:[],value:'',maxLength:20,addEventListener(){},scrollIntoView(){},focus(){document.activeElement=this},getClientRects(){return [1]},closest(q){return q==='dialog[open]'&&this.parent?.open?this.parent:null},matches(q){return this.kind==='text'&&q.startsWith('input:not(')},showModal(){this.origin=document.activeElement;this.open=true;opened.push(this);(this.autofocus||this.children[0]||this).focus()},close(){this.open=false;opened.splice(opened.lastIndexOf(this),1);document.activeElement=this.origin},replaceChildren(...x){this.children=x;x.forEach(c=>c.parent=this);this.firstElementChild=x[0]},querySelectorAll(){return this.children},click(){this.onclick?.()},dispatchEvent(){}}}
const document={getElementById(id){if(!nodes.has(id))nodes.set(id,Object.assign(make(id),{querySelector(){return null}}));return nodes.get(id)},querySelector(){return null},querySelectorAll(){return opened},hasFocus(){return true},addEventListener(n,f){events[n]=f}};
const $=id=>document.getElementById(id), Event=class{constructor(type){this.type=type}};
let clock=0, devices=[];const performance={now:()=>clock},navigator={getGamepads:()=>devices};
function poll(t){clock=t;frame.shift()(t)}
function panel(index=0,id='TS-RT-JK'){const p={index,id,mapping:'',axes:[],buttons:[]};devices.push(p);return p}
function press(p,i,on=true){p.buttons[i]={pressed:on}}
function tap(p,i,t){press(p,i);poll(t);press(p,i,false);poll(t+1)}
function stick(p,x,y,t){p.axes=[x,y];poll(t);p.axes=[];poll(t+1)}
function hover(target,x=5,y=2){events.pointermove({target,clientX:x,clientY:y,pointerType:'mouse'})}
function pointer(n,target){let stopped=false;events[n]({target,pointerId:1,preventDefault(){stopped=true},stopImmediatePropagation(){}});if(!stopped&&n==='click')target.click();return stopped}
window.addEventListener=(n,f)=>events[n]=f;const ArcadeLive={toggle(){talks++}};window.ArcadeLive=ArcadeLive;
function button(k,f){return Object.assign(make(k),{onclick:f})}function move(d){moves.push(d)}function launch(){launches++}
function key(code,up=false,extra={}){let blocked=false;events[up?'keyup':'keydown']({code,preventDefault(){blocked=true},stopImmediatePropagation(){},...extra});return blocked}
"""


class MenuMarkup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.controls = {}
        self.in_menu = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'dialog':
            self.in_menu = attrs.get('id') == 'panelMenu'
        elif self.in_menu and tag == 'button':
            self.controls[attrs['id']] = attrs

    def handle_endtag(self, tag):
        if tag == 'dialog':
            self.in_menu = False


class Inputs(unittest.TestCase):
    def setUp(self):
        self.ev=quickjs.Context().eval
        web=Path(__file__).parent/'web'
        self.ev(MOCK+(web/'input.js').read_text('utf8'))
        self.controls=MenuMarkup((web/'index.html').read_text('utf8')).controls
        buttons=','.join(f'$("{key}")' for key in self.controls)
        self.ev(f"$('panelMenu').replaceChildren({buttons});const grid=$('menuChoices');grid.children=[{buttons}];"
                "grid.children.forEach((b,i)=>{b.closest=q=>q==='dialog[open]'?$('panelMenu'):q==='.menu-grid,.grid-keys'?grid:b;b.matches=q=>q.startsWith('button');b.getBoundingClientRect=()=>({left:i%2*140,top:Math.floor(i/2)*48,width:130,height:38})});"
                "$('panelMenu').querySelectorAll=()=>grid.children.filter(b=>!b.disabled);"
                "$('gameInfo').replaceChildren($('detailsStart'),$('favoriteToggle'),$('playlistDetails'),$('brokenToggle'));$('hostDesk').replaceChildren($('host'));"
                "window.ArcadeBrowse={interact:()=>false,axis:()=>false,openDetails(){ $('gameInfo').showModal() }};"
                "$('host').matches=q=>q==='select';$('host').options=['Bit','Scout','Raster'];$('host').selectedIndex=0")
        for key, attrs in self.controls.items():
            if 'autofocus' in attrs:
                self.ev(f"$('panelMenu').autofocus=$('{key}')")
    def test_solo_ctrl_vs_chord(self):
        self.ev("key('ControlLeft',false,{ctrlKey:true});key('KeyF',false,{ctrlKey:true});key('ControlLeft',true)");self.assertEqual(self.ev('opened.length'),0)
        self.ev("key('ControlLeft',false,{ctrlKey:true});key('ControlLeft',true)");self.assertEqual(self.ev('opened[0].id'),'gameInfo')
        self.ev("key('AltLeft',false,{altKey:true});key('AltLeft',true)");self.assertEqual(self.ev('opened.length'),0)
    def test_b1_menu_peers_return_to_same_title_without_voice_or_launch(self):
        self.assertEqual(list(self.controls),['collectionButton','browse','favoritesButton','hostMenu'])
        self.ev("""let p=panel(),title='Cadash',selections=0,clears=0,hostChanges=0;
        const shelf=$('shelfTitle');shelf.focus();$('host').dispatchEvent=()=>hostChanges++;
        function select(id){selections++;title=id}
        Object.assign(window.ArcadeBrowse,{interact:()=>false,axis(){select('Wrong title');return true},shelfActive:true,clearShelf(){clears++}});
        window.ArcadeCollections={open(){ $('collectionsDialog').showModal() },input(a){
          if(a==='play')throw Error('Launch routed to collections');
          if(a==='back')$('collectionsDialog').close();return true;
        }};poll(0);tap(p,0,10);""")
        self.assertEqual(self.ev('opened.map(d=>d.id).join()'),'gameInfo')
        self.ev('tap(p,9,12);tap(p,1,14);tap(p,4,16)')
        self.assertEqual(self.ev('opened.map(d=>d.id).join()'),'panelMenu')
        self.assertEqual(self.ev('document.activeElement.id'),'collectionButton')
        self.ev('tap(p,9,20);stick(p,1,0,22);stick(p,0,1,24);tap(p,0,30);stick(p,1,0,40);tap(p,9,50);tap(p,1,60)')
        self.assertEqual(self.ev('document.activeElement.id'),'hostMenu')
        self.assertEqual(self.ev('hostChanges'),1)
        self.ev('stick(p,-1,0,110);stick(p,0,-1,120);tap(p,0,130)')
        self.assertEqual(self.ev('opened.map(d=>d.id).join()'),'panelMenu,collectionsDialog')
        self.ev('tap(p,9,140);tap(p,1,150)')
        self.assertEqual(self.ev('document.activeElement.id'),'collectionButton')
        self.ev('tap(p,1,160)')
        self.assertEqual(self.ev('opened.length'),0)
        self.assertEqual(self.ev('document.activeElement.id'),'shelfTitle')
        self.assertEqual(self.ev('[title,selections,clears,launches,talks].join()'),'Cadash,0,0,0,0')
        self.ev('tap(p,9,170)')
        self.assertEqual(self.ev('launches'),1)

    def test_back_and_start_in_same_poll_cannot_launch_from_menu(self):
        self.ev("let p=panel();poll(0);tap(p,0,10);press(p,1);poll(20);press(p,1,false);press(p,9);poll(30);poll(500)")
        self.assertEqual(self.ev('opened.length'),0)
        self.assertEqual(self.ev('launches'),0)
        self.ev('press(p,9,false);poll(510);tap(p,9,520)')
        self.assertEqual(self.ev('launches'),1)

    def test_menu_navigation_respects_rows_and_skips_disabled_controls(self):
        self.ev("let p=panel();$('browse').disabled=true;poll(0);key('F2');stick(p,1,0,20)")
        self.assertEqual(self.ev('document.activeElement.id'),'collectionButton')
        self.ev('stick(p,0,1,30);stick(p,1,0,40);stick(p,1,0,50)')
        self.assertEqual(self.ev('document.activeElement.id'),'hostMenu')
        self.assertEqual(self.ev('[opened.length,talks,launches].join()'),'1,0,0')
    def test_keyboard_desk_and_native_playfield_button_activation(self):
        self.assertFalse(self.ev("key('Enter',false,{target:{matches:q=>q==='button:not(:disabled)'}})"))
        self.assertTrue(self.ev("key('F2')"))
        self.assertEqual(self.ev('opened[0].id'),'panelMenu')
    def test_b2_hold_opens_setup_above_game_info(self):
        self.ev("let p=panel();poll(0);tap(p,0,1);press(p,1);poll(10);poll(3010);press(p,1,false);poll(3020)")
        self.assertEqual(self.ev("opened.map(d=>d.id).join()"),'gameInfo,options')
    def test_setup_above_collections_owns_back(self):
        self.ev("let captured=0;window.ArcadeCollections={input(){captured++;return true}};$('collectionsDialog').showModal();ArcadePanel.act('admin');ArcadePanel.act('back')")
        self.assertEqual(self.ev("opened.map(d=>d.id).join()"),'collectionsDialog')
        self.assertEqual(self.ev('captured'),0)
        self.ev("ArcadePanel.act('back')")
        self.assertEqual(self.ev('captured'),1)
    def test_f3_preserves_shifted_reset_and_exit(self):
        self.assertFalse(self.ev("key('F3',false,{shiftKey:true})"));self.assertFalse(self.ev("key('KeyX',false,{shiftKey:true})"));self.assertEqual(self.ev('talks'),0)
        self.assertTrue(self.ev("key('F3')"));self.ev("key('F3',false,{repeat:true})");self.assertEqual(self.ev('talks'),1)
    def test_existing_volume_keys_ignore_hold_text_and_game_focus(self):
        self.ev("let volumeSteps=[];ArcadeBrowse.adjustVolume=n=>volumeSteps.push(n);key('Equal');key('Equal',false,{repeat:true});key('Minus');key('Minus',false,{target:{matches:()=>true}});playing=true;key('Equal')")
        self.assertEqual(self.ev('volumeSteps.join()'),'5,-5')
    def test_raw_pad_mapping(self):
        self.ev("let p={id:'TS-RT-JK',mapping:'',buttons:[],axes:[0,-1]};for(const i of [0,1,2,3,7])p.buttons[i]={pressed:true}");self.assertEqual(self.ev("ArcadePanel.padState(p).join()"),'up,select,back,play,pagedown,pageup');self.assertEqual(self.ev("p.id='Retro Shooter 1';ArcadePanel.padState(p).length"),0)
    def test_direction_repeat_no_repeat_of_play(self):
        self.ev("let got=[],f=x=>got.push(x); let p=ArcadePanel.edge(null,[],0,f);p=ArcadePanel.edge(p,['play','up'],10,f);p=ArcadePanel.edge(p,['play','up'],100,f);p=ArcadePanel.edge(p,['play','up'],500,f)");self.assertEqual(self.ev('got.join()'),'play,up,up')
    def test_page_keys_and_play(self):
        self.ev("key('PageDown');key('PageUp');key('Digit1');playing=true;key('PageDown');key('Digit1')");self.assertEqual(self.ev('moves.join()'),'20,-20');self.assertEqual(self.ev('launches'),1)
    def test_text_field_opens_keyboard_and_cancel_does_not_edit(self):
        self.ev("let d=document.getElementById('library'),field=make('search');field.kind='text';field.value='Alien';d.replaceChildren(field);d.showModal();field.focus();ArcadePanel.act('select');document.getElementById('keys').children[0].click();ArcadePanel.act('back')");self.assertEqual(self.ev('field.value'),'Alien');self.assertFalse(self.ev("document.getElementById('panelKeys').open"))
    def test_pointer_host_then_stick_owns_focus_until_mouse_moves(self):
        self.ev("""let d=$('panelMenu'),host=$('hostMenu');ArcadePanel.act('desk');hover(host);""")
        self.assertEqual(self.ev('document.activeElement.id'),'hostMenu')
        self.ev("ArcadePanel.act('left');hover(host)")
        self.assertEqual(self.ev('document.activeElement.id'),'favoritesButton')
        self.ev("hover(host,8);let p=panel();poll(0);press(p,0);poll(10)")
        self.assertTrue(self.ev("$('hostDesk').open"))
    def test_admin_exact_threshold_and_no_back_on_release(self):
        self.ev('let p=panel();poll(0);press(p,1);poll(1);poll(3000)')
        self.assertEqual(self.ev('opened.length'),0)
        self.ev('poll(3001);press(p,1,false);poll(3060)')
        self.assertEqual(self.ev('opened.map(d=>d.id).join()'),'options')
        self.ev('press(p,1);poll(3100);press(p,1,false);poll(3120)')
        self.assertEqual(self.ev('opened.length'),0)
    def test_hold_cancellation(self):
        for interrupt in ["events.blur()", "playing=true;poll(55);playing=false", "$('library').showModal();poll(55);$('library').close()", "devices=[];poll(5010);devices=[p]"]:
            with self.subTest(interrupt=interrupt):
                self.setUp();self.ev('let p=panel();poll(0);press(p,1);poll(1);'+interrupt+';poll(5500);press(p,1,false);poll(5600)')
                self.assertEqual(self.ev('opened.length'),0)
    def test_key_hold_and_game_passthrough(self):
        self.ev("key('AltLeft',false,{altKey:true});poll(3000);key('AltLeft',true)")
        self.assertEqual(self.ev('opened.map(d=>d.id).join()'),'options')
        self.ev('playing=true');self.assertFalse(self.ev("key('F3')||key('AltLeft')||key('ArrowLeft')"))
        self.assertEqual(self.ev('talks'),0)
    def test_dedicated_start_p1_only_in_frontend(self):
        self.ev("let p=panel(),p2=panel(1,'TS-RT-JK #1');poll(0);press(p2,9);poll(10);press(p,9);poll(20);poll(1000)")
        self.assertEqual(self.ev('launches'),1)
        self.ev("press(p,9,false);poll(1100);$('options').showModal();press(p,9);poll(1200)");self.assertEqual(self.ev('launches'),1)
    def test_p1_b5_opens_menu_only_on_press_and_never_opens_over_a_modal(self):
        self.ev("let p=panel(),p2=panel(1,'TS-RT-JK #1');poll(0);tap(p2,4,10);tap(p,0,20);tap(p,4,30)")
        self.assertEqual(self.ev('opened.map(d=>d.id).join()'),'gameInfo')
        self.ev("tap(p,1,40);press(p,4);poll(50);ArcadePanel.act('back');poll(1000)")
        self.assertEqual(self.ev('opened.length'),0)
        self.ev('press(p,4,false);poll(1100);tap(p,4,1110)')
        self.assertEqual(self.ev('opened.map(d=>d.id).join()'),'panelMenu')
    def test_menu_takes_precedence_over_start_in_same_poll(self):
        self.ev('let p=panel();poll(0);press(p,4);press(p,9);poll(10)')
        self.assertEqual(self.ev('opened.map(d=>d.id).join()'),'panelMenu')
        self.assertEqual(self.ev('launches'),0)
    def test_waking_pointer_and_pad_cannot_launch(self):
        self.ev("let idle=true;window.ArcadeBrowse={interact(){let b=idle;idle=false;return b},axis(){return false}};let b=$('launch');b.onclick=launch;")
        self.assertTrue(self.ev("pointer('pointerdown',b)&&pointer('pointerup',b)&&pointer('click',b)"))
        self.ev("idle=true;let p=panel();poll(0);press(p,9);poll(10);poll(1000);press(p,9,false);poll(1100);idle=true;key('Digit1');key('Digit1',false,{repeat:true});key('Digit1',true)")
        self.assertEqual(self.ev('launches'),0)
        self.ev("pointer('pointerdown',b);pointer('click',b)");self.assertEqual(self.ev('launches'),1)
    def test_range_choice_host_axis_and_shelf_back(self):
        self.ev("""let axes=[],calls=[],shelf=true;window.ArcadeBrowse={interact:()=>false,axis:a=>{axes.push(a);return a==='down'},get shelfActive(){return shelf},clearShelf:()=>shelf=false};
        key('ArrowDown');key('PageDown');key('Escape');let r=$('volumePref'),s=$('host');r.matches=q=>q==='input[type=range]';r.stepDown=()=>r.value--;r.value=42;
        r.dispatchEvent=e=>calls.push(e.type);s.matches=q=>q==='select';s.options=[1,2,3];s.selectedIndex=0;
        let d=$('options');d.replaceChildren(r,s);d.showModal();r.focus();key('ArrowLeft');s.focus();key('ArrowLeft');""")
        self.assertEqual(self.ev('axes.join()'),'down,pagedown');self.assertEqual(self.ev('moves.join()'),'20');self.assertFalse(self.ev('shelf'))
        self.assertEqual(self.ev('r.value'),41);self.assertEqual(self.ev('calls.join()'),'input,change');self.assertEqual(self.ev('s.selectedIndex'),2)
if __name__=='__main__':unittest.main()
