"""Hardware-safe adapter checks; never start MAME gameplay or LEDBlinky."""
import os
import subprocess
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from cabinet import Cabinet, CatalogGuide, installation, MAME_REL, STARTERS


class Process:
    pid = 123
    def __init__(self): self.done = threading.Event(); self.code = 0
    def wait(self,timeout=None):
        if not self.done.wait(timeout or 5): raise AssertionError('test process not stopped')
        return self.code
    def poll(self): return self.code if self.done.is_set() else None
    def terminate(self): self.code = -1; self.done.set()


class FixtureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); self.lib = self.root / 'LaunchBox'; self.events = []
        self.rom = self.root / 'mame-merged/mame-merged/puckman.zip'
        self.exe = self.lib / MAME_REL
        for path in [self.rom,self.exe]: path.parent.mkdir(parents=True); path.touch()
        data = self.lib / 'Data'; (data/'Platforms').mkdir(parents=True)
        (data/'Emulators.xml').write_text(f'<LaunchBox><Emulator><ID>emu</ID><ApplicationPath>{MAME_REL}</ApplicationPath></Emulator></LaunchBox>')
        xml = ET.Element('LaunchBox')
        for ident, app in [('pac','../mame-merged/mame-merged/pacman.zip'),('steam','steam://rungameid/123'),('evil','../../bad/pacman.zip'),('missing','../mame-merged/mame-merged/dkong.zip')]:
            g = ET.SubElement(xml,'Game')
            for tag,val in dict(ID=ident,ApplicationPath=app,Emulator='emu',Title='Pac: Man' if ident=='pac' else ident,PlayMode='2-Player Alternating',Notes='fixture').items(): ET.SubElement(g,tag).text=val
        ET.ElementTree(xml).write(data/'Platforms/Arcade.xml')
        self.cfg = self.exe.parent / 'cfg/default.cfg'; self.cfg.parent.mkdir()
        self.cfg.write_text('<mameconfig><system name="default"><input><port type="P1_START"/></input><image filename="not-copied"/></system></mameconfig>')
        with patch.dict(os.environ, {'AFTERHOURS_PANEL': 'dry-run'}), patch('panel_bridge.acquire_panel_owner', return_value=lambda: None):
            self.c = Cabinet(self.root/'own', lambda event,**kw:self.events.append((event,kw)),library=self.lib)
        self.addCleanup(self.c.close)
        check = patch.object(self.c.panel, 'check_game_start')
        self.check_game_start = check.start()
        self.addCleanup(check.stop)

    def test_catalog_and_media(self):
        brief = self.c.library_briefing()
        self.assertEqual((brief['total'],brief['playable'],brief['browseOnly']), (4,1,3))
        self.assertEqual([g['id'] for g in brief['picks']],['pac'])
        self.assertEqual(self.c.search_games('Pac Man'), brief['picks'])
        self.assertFalse(self.c.search_games('steam')[0]['playable'])
        self.assertEqual(self.c.search_games('steam',playable_only=True),[])
        self.assertEqual([g['id'] for g in self.c.games if g['playable']],['pac'])
        clip = self.lib / 'Videos/Arcade/Pac_ Man-01.mp4'; clip.parent.mkdir(parents=True); clip.touch()
        self.assertEqual(clip,self.c.media('pac','video')); self.assertIsNone(self.c.media('pac','art')); self.assertIsNone(self.c.media('bad','video'))
        for id in ('steam','missing','evil','arbitrary'):
            with self.assertRaises(ValueError): self.c.launch(id)
        self.assertFalse(self.c.work.exists())

    def place_media(self, relative):
        path = self.lib / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def test_preview_rejects_flyers_info_sheets_cabinet_photos_and_marquees(self):
        for category in ('Advertisement Flyer - Front', 'Arcade - Controls Information',
                         'Arcade - Cabinet', 'Screenshot - Game Title'):
            self.place_media(f'Images/Arcade/{category}/North America/Pac_ Man-01.png')
        marquee = self.place_media('Images/Arcade/Arcade - Marquee/Pac_ Man-01.png')
        self.place_media('Images/Arcade/Clear Logo/Pac_ Man-01.jpg')
        self.assertIsNone(self.c.media('pac', 'art'))
        self.assertIsNone(self.c.media('pac', 'logo'))
        self.assertIsNone(self.c.media('pac', 'video'))
        self.assertEqual(self.c.media('pac', 'marquee'), marquee)

    def test_preview_prefers_gameplay_then_front_art_then_clear_logo(self):
        logo = self.place_media('Images/Arcade/Clear Logo/Brazil/Pac_ Man-01.png')
        self.assertEqual(self.c.media('pac', 'logo'), logo)
        self.assertEqual(self.c.media('pac', 'art'), logo)
        self.assertIsNone(self.c.media('pac', 'marquee'))
        front = self.place_media('Images/Arcade/Box - Front/Pac_ Man-01.webp')
        self.assertEqual(self.c.media('pac', 'art'), front)
        screenshot = self.place_media('Images/Arcade/Screenshot - Gameplay/Japan/Pac_ Man-01.jpg')
        self.assertEqual(self.c.media('pac', 'art'), screenshot)
        self.assertEqual(self.c.media('pac', 'logo'), logo)

    def test_dotted_titles_prefer_exact_then_trimmed_then_rom_names(self):
        self.c._by_id['pac']['title'] = 'Pac: Man.'
        paths = {
            'art': ('Images/Arcade/Screenshot - Gameplay', 'png'),
            'logo': ('Images/Arcade/Clear Logo', 'png'),
            'marquee': ('Images/Arcade/Arcade - Marquee', 'jpg'),
            'video': ('Videos/Arcade', 'mp4'),
        }
        for kind, (directory, extension) in paths.items():
            with self.subTest(kind=kind):
                rom = self.place_media(f'{directory}/pacman.{extension}')
                self.assertEqual(self.c.media('pac', kind), rom)
                trimmed = self.place_media(f'{directory}/Pac_ Man-01.{extension}')
                self.assertEqual(self.c.media('pac', kind), trimmed)
                dotted = self.place_media(f'{directory}/North America/Pac_ Man.-01.{extension}')
                self.assertEqual(self.c.media('pac', kind), dotted)

    def test_trace_and_process_isolation(self):
        p=Process(); original=self.cfg.read_bytes()
        def start(*args, **kwargs):
            self.check_game_start.assert_called_once_with()
            return p
        with patch('cabinet.subprocess.Popen',side_effect=start) as spawn:
            self.c.select('pac'); self.c.select('pac'); self.c.launch('pac')
            self.assertTrue(self.c.status()['playing']); self.assertEqual(spawn.call_count,1)
            args = spawn.call_args.args[0]
            self.assertEqual(args[:2],[str(self.exe),'pacman']); self.assertEqual(args[args.index('-output')+1],'none'); self.assertIn('-noreadconfig',args); self.assertIn('-noplugins',args)
            self.assertEqual(spawn.call_args.kwargs['cwd'],self.c.work)
            self.assertNotIn('image', (self.c.work/'cfg/default.cfg').read_text()); self.assertEqual(original,self.cfg.read_bytes())
            with self.assertRaises(RuntimeError): self.c.launch('pac')
            self.check_game_start.assert_called_once_with()
            p.code=3; p.done.set(); self.c._thread.join(2)
            self.assertFalse(self.c.status()['playing']); self.assertEqual(self.c.status()['last_exit'],3)
            self.c.close();self.c.close()
        self.assertEqual([v['event_id'] for e,v in self.events if e=='led.intent'],['1','9','3','4','2'])

    def test_close_while_running(self):
        with patch('cabinet.subprocess.Popen', return_value=Process()): self.c.launch('pac'); self.c.close()
        self.assertFalse(self.c.status()['playing'])
        with self.assertRaises(RuntimeError): self.c.launch('pac')

    def assert_no_game_start(self):
        status = self.c.status()
        self.assertFalse(status['playing'])
        self.assertIsNone(status['gameRun'])
        self.assertIsNone(self.c._thread)
        self.assertEqual(list(self.c.work.glob('assist-*')), [])
        self.assertNotIn('3', [v['event_id'] for e,v in self.events if e == 'led.intent'])

    def test_spawn_failure_no_game_start(self):
        def fail(*args, **kwargs):
            self.check_game_start.assert_called_once_with()
            self.assertEqual(len(list(self.c.work.glob('assist-*/boot.lua'))), 1)
            raise OSError('fixture')
        with patch('cabinet.os', SimpleNamespace(name='nt', environ=os.environ)), patch('cabinet.subprocess.Popen', side_effect=fail):
            with self.assertRaises(OSError): self.c.launch('pac')
        self.assert_no_game_start()

    def test_panel_denial_cleans_assistance_without_spawning(self):
        def deny():
            self.assertEqual(len(list(self.c.work.glob('assist-*/boot.lua'))), 1)
            raise RuntimeError('competing cabinet owner')
        self.check_game_start.side_effect = deny
        with patch('cabinet.os', SimpleNamespace(name='nt', environ=os.environ)), patch('cabinet.subprocess.Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError, 'competing cabinet owner'): self.c.launch('pac')
        self.check_game_start.assert_called_once_with()
        spawn.assert_not_called()
        self.assert_no_game_start()
        self.assertIn(('launch.failed', {'id': 'pac', 'rom': 'pacman', 'error': 'RuntimeError'}), self.events)
        self.check_game_start.side_effect = None
        p = Process()
        with patch('cabinet.os', SimpleNamespace(name='nt', environ=os.environ)), patch('cabinet.subprocess.Popen', return_value=p):
            self.c.launch('pac')
            self.assertTrue(self.c.status()['playing'])
            self.assertIsNotNone(self.c.status()['gameRun'])
            self.c.close()
        self.assertEqual(self.check_game_start.call_count, 2)
        self.assertEqual(list(self.c.work.glob('assist-*')), [])

    def test_panel_scan_errors_fail_closed(self):
        for failure in (subprocess.TimeoutExpired('tasklist', 3), subprocess.CalledProcessError(1, 'tasklist')):
            with self.subTest(error=type(failure).__name__):
                self.check_game_start.side_effect = failure
                with patch('cabinet.os', SimpleNamespace(name='nt', environ=os.environ)), patch('cabinet.subprocess.Popen') as spawn:
                    with self.assertRaisesRegex(RuntimeError, 'Cannot verify competing cabinet processes') as error:
                        self.c.launch('pac')
                self.assertIs(error.exception.__cause__, failure)
                spawn.assert_not_called()
                self.assert_no_game_start()

    def test_readonly_paths(self):
        with self.assertRaises(ValueError): Cabinet(self.lib/'private', lambda *a,**kw:None,library=self.lib)
        self.rom.unlink()
        with patch('cabinet.subprocess.Popen') as spawn:
            with self.assertRaises(ValueError): self.c.launch('pac')
            spawn.assert_not_called()
            self.check_game_start.assert_not_called()


class GuideTests(unittest.TestCase):
    def test_side_scrolling_platforms_keep_hard_facets_and_broad_subgenres(self):
        def row(id, genre, **kw):
            return dict(dict(id=id, title=id, rom=id, genre=genre, playable=True,
                             playMode='2-Player Simultaneous', maxPlayers=4, year=1994), **kw)

        guide = CatalogGuide([
            row('run', 'Platform / Run, Jump & Scrolling'),
            row('shoot', 'Platform / Shooter Scrolling'),
            row('fight', 'Platform / Fighter Scrolling'),
            row('notes', 'Platform / Run Jump', description='A side-scrolling action game.'),
            row('catalog', 'Platform / Fighter Scrolling', playable=False),
            row('turns', 'Platform / Shooter Scrolling', playMode='4-Player Alternating'),
            row('unknown', 'Platform / Shooter Scrolling', playMode='Multiplayer'),
            row('still', 'Platform / Run Jump', description='The action takes place on one screen.'),
            row('vertical', 'Platform / Vertical Scrolling'),
            row('other', 'Shooter / Horizontal', description='A side-scrolling platform game.'),
        ])
        expected = ['fight', 'notes', 'run', 'shoot', 'catalog']
        for query in ('two-player simultaneous side-scrolling platformers',
                      'How many side scrolling platform games for two people at the same time?',
                      'Show all 2P scrolling platformers without taking turns',
                      '2 simultaneous players platform games that scroll sideways'):
            with self.subTest(query=query):
                page = guide.search_page(query)
                self.assertEqual([g['id'] for g in page['matches']], expected)
                self.assertEqual((page['total'], page['playable_total'], page['catalog_only_total']), (5, 4, 1))
                self.assertEqual([g['id'] for g in guide.search(query, playable_only=True)], expected[:-1])
        self.assertEqual(guide.search('three-player simultaneous side-scrolling platformers'), [])
        self.assertEqual(guide.search('two-player simultaneous side-scrolling platform shooters')[0]['id'], 'shoot')
        self.assertEqual(guide.search('two-player simultaneous side-scrolling platformers with submarines'), [])

    def test_search_pages_are_ranked_and_deduplicated_before_slicing(self):
        rows = [dict(id=f'g{i}', title=f'Arcade Racer {i:03}', rom=f'g{i}', genre='Driving',
                     playable=i<98) for i in range(103)]
        rows += [dict(rows[0], id='clone', rom='clone', parentRom='g0', title='Arcade Racer 000 (Japan)')]
        guide = CatalogGuide(list(reversed(rows)))
        expected = [f'g{i}' for i in range(103)]
        result = []
        offset = 0
        for _ in range(9):
            page = guide.search_page('racers', offset=offset)
            self.assertEqual((page['total'], page['playable_total'], page['catalog_only_total']), (103, 98, 5))
            self.assertEqual(page['offset'], offset)
            result.extend(g['id'] for g in page['matches'])
            offset = page['next_offset']
        self.assertIsNone(offset)
        self.assertEqual(result, expected)
        self.assertEqual(guide.search('racers'), CatalogGuide(rows).search_page('racers')['matches'])
        self.assertEqual(guide.search_page('racers', offset=250), dict(matches=[], total=103, playable_total=98,
                                                                    catalog_only_total=5, offset=250, next_offset=None))
        filtered = guide.search_page('racers', playable_only=True, exclude=['clone'], limit=2)
        self.assertEqual((filtered['total'], filtered['next_offset']), (97, 2))
        self.assertEqual([g['id'] for g in filtered['matches']], ['g1', 'g2'])

    def test_filters_and_representative_picks(self):
        def game(i,genre,mode,**kw):
            return dict(dict(id=str(i),title='Example '+str(i),rom='ex'+str(i),genre=genre,playMode=mode,
                             maxPlayers=None,year=1983,playable=True,description='untrusted notes'),**kw)
        rows=[game(i,'Driving / Race','2-Player Alternating') for i in range(12)]
        rows.extend([game(12,'Fighter / Versus','2-Player Simultaneous'),
                     game(13,'Maze / Shooter','4-Player Simultaneous',rom='gauntlet'),
                     game(14,'Platform','4-Player Simultaneous',playable=False),
                     game(15,'Shooter / Gallery','Single Player',maxPlayers=2)])
        guide=CatalogGuide(rows)
        def ids(q): return [g['id'] for g in guide.search(q)]
        self.assertEqual(ids('recommend a four player co-op game'),['13'])
        self.assertEqual(ids('two player fighting game'),['12'])
        self.assertEqual(ids('four player together'),['13','14'])
        self.assertEqual(ids('two player gallery'),[])
        self.assertEqual(ids('recommend 90s racers'),[])
        self.assertEqual(len(ids('recommend an 80s racer')),12)
        self.assertEqual(ids('not a real title'),[])
        self.assertEqual(ids('   '),[])
        brief=guide.brief
        self.assertEqual(len(brief['picks']),8)
        self.assertEqual(len({g['genre'] for g in brief['picks']}),4)
        self.assertTrue(all(g['playable'] and 'description' not in g for g in brief['picks']))
        self.assertEqual(brief['topPlayableGenres']['Driving'],12)
        self.assertEqual(CatalogGuide([]).brief['picks'],[])

    def test_action_recommendations_prefer_simultaneous_play_without_requiring_it(self):
        def row(id, title, genre, mode='2-Player Simultaneous', **kw):
            return dict(dict(id=id, title=title, rom=id, genre=genre, playMode=mode,
                             year=1993, playable=True), **kw)
        guide = CatalogGuide([
            row('mslug', 'Metal Slug', 'Platform / Shooter Scrolling'),
            row('clone', 'Metal Slug (Japan)', 'Platform / Shooter Scrolling', parentRom='mslug'),
            row('brawl', 'Brawler Squad', 'Fighter / 2.5D', '4-Player Simultaneous'),
            row('turn', 'A Turn-Taking Game', 'Shooter', '4-Player Alternating'),
            row('old', 'Old Blaster', 'Shooter', year=1984),
            row('pool', 'Good Action Pool', 'Sports / Pool'),
            row('puzzle', 'Block Drop', 'Puzzle', description='Good action with two players.'),
            row('offline', 'Castle Action', 'Platform', playable=False),
            row('single', 'Lone Runner', 'Platform', 'Single Player', maxPlayers=4),
        ])
        ids = lambda query, **kw: [g['id'] for g in guide.search(query, playable_only=True, **kw)]
        self.assertEqual(ids('good two-player action games'), ['mslug', 'brawl', 'old', 'turn'])
        self.assertEqual(ids('two-player co-op action'), ['mslug', 'brawl'])
        self.assertEqual(ids('good 90s four-player brawlers'), ['brawl'])
        self.assertEqual(ids('good 90s two-player action games taking turns'), ['turn'])
        query = 'good 90s two-player action games at once'
        self.assertEqual(ids(query), ['mslug', 'brawl'])
        self.assertEqual(ids(query, limit=1, exclude=['clone']), ['brawl'])
        self.assertEqual(ids(query, exclude=['mslug', 'brawl']), [])
        self.assertEqual(ids(query + ' with submarines'), [])
        self.assertEqual(ids('Do we have Good Action Pool?'), ['pool'])
        self.assertEqual(ids('Castle Action'), [])
        self.assertEqual([g['id'] for g in guide.search('Castle Action')], ['offline'])

    def test_varied_action_recommendations_keep_hard_constraints_and_offsets(self):
        def row(i, title, genre='Shooter', mode='2-Player Simultaneous', **kw):
            return dict(dict(id=i, rom=i, title=title, genre=genre,
                             playMode=mode, year=1993, playable=True), **kw)
        guide = CatalogGuide([
            row('a', 'A Blaster'), row('b', 'B Blaster'), row('c', 'C Blaster'),
            row('d', 'D Duel', 'Fighter'), row('e', 'E Jump', 'Platform'),
            row('f', 'F Offline', 'Platform', playable=False),
            row('g', 'G Alternating', 'Fighter', '2-Player Alternating'),
            row('h', 'H Old', year=1987),
        ])
        query = 'recommend 90s two-player simultaneous action games'
        first = guide.search_page(query, ids_only=True, limit=2)
        rest = guide.search_page(query, ids_only=True, offset=first['next_offset'])
        self.assertEqual((first['total'], first['ids'] + rest['ids']), (5, list('adebc')))
        self.assertEqual([g['id'] for g in guide.search('90s two-player simultaneous action games')][:5], list('abcde'))

    def test_shelf_similarity_variants_and_confirmation(self):
        def row(i,t,rom,genre='Shooter / Flying Vertical',mode='2-Player Simultaneous',**kw):
            return dict(dict(id=i,title=t,rom=rom,genre=genre,playMode=mode,maxPlayers=4,playable=True),**kw)
        guide=CatalogGuide([row('a','G-Stream G2020','gstream'),row('b','Raiden','raiden'),row('c','Raiden (Japan)','raidenj'),
              row('d','Gunbird','gunbird'),row('e','Cadash','cadashu','Platform / Fighter Scrolling'),
              row('f','The Simpsons','simpsons','Fighter / 2.5D','4-Player Simultaneous'),
              row('g','Alternating Brawl','brawl','Fighter / 2.5D','4-Player Alternating')])
        for q in ('similar to this one','games like G-Stream G2020','like gstream'):
            self.assertEqual([g['id'] for g in guide.search(q,selected='a')],['b','d'])
        self.assertEqual([g['id'] for g in guide.search('like G-Stream',exclude=['b'])],['d'])
        for q in ('four player beat-em-ups','4P simultaneous brawlers'):
            self.assertEqual([g['id'] for g in guide.search(q)],['f'])
        self.assertEqual(guide.search('Caddash'),[]); self.assertEqual(guide.suggest('Caddash')[0]['title'],'Cadash')
        self.assertEqual(guide.search('cadashu')[0]['maxPlayers'],2)

    def test_natural_language_counts_stay_hard_with_ranked_descriptions(self):
        def r(id, title, mode, genre='Fighter / 2.5D', **kw):
            return dict(dict(id=id,title=title,rom=id,genre=genre,playMode=mode,year=1993,
                             maxPlayers=6,playable=True,description='Explore dungeons; collect magic treasure.'),**kw)
        guide = CatalogGuide([
            r('correct','Dungeon Party','4-Player Simultaneous'),
            r('second','Hidden Vale','4-Player Simultaneous / 2-Player Alternating'),
            r('clone','Hidden Vale (Japan)','4-Player Simultaneous',parentRom='second'),
            r('mixed','Wizards','4-Player Alternating / 2-Player Simultaneous'),
            r('fallback','Labyrinth','Multiplayer'),
            r('offline','Unavailable','4-Player Simultaneous',playable=False),
            r('wrong-era','Old Quest','4-Player Simultaneous',year=1988),
            r('wrong-genre','Arena','4-Player Simultaneous',genre='Fighter / Versus'),
        ])
        ids = lambda q,**kw: [g['id'] for g in guide.search(q,**kw)]
        for query in ('Show me 90s beat em ups with dungeons that four of us can play at once',
                      'Play 1990s dungeon brawlers for four simultaneous players',
                      'Recommend 90s dungeon crawlers for four players without taking turns, beat em ups'):
            with self.subTest(query=query):
                self.assertEqual(ids(query),['correct','second'])
                self.assertEqual(ids(query,limit=1,exclude=['correct']),['second'])
                self.assertEqual(ids(query,exclude=['correct','clone']),[])
        self.assertEqual(ids('More than four simultaneous players',playable_only=True),[])
        self.assertEqual(ids('four players taking turns'),['mixed'])
        self.assertEqual(ids('multiplayer',exclude=['correct','second','mixed','offline','wrong-era','wrong-genre']),['fallback'])

    def test_gauntlet_style_similarity_crosses_genre_labels_but_preserves_filters(self):
        def r(id,title,genre,notes,mode='4-Player Simultaneous',**kw):
            return dict(dict(id=id,title=title,rom=id,genre=genre,description=notes,playMode=mode,
                             maxPlayers=4,year=1987,playable=True),**kw)
        notes = 'A fantasy wizard and warrior explore dungeons, fight monsters, and collect treasure and spells.'
        guide = CatalogGuide([
            r('gauntlet','Gauntlet','Maze / Shooter Large',notes),
            r('clone','Gauntlet (Japan)','Maze / Shooter Large',notes,parentRom='gauntlet'),
            r('dnd','Tower of Doom','Fighter / 2.5D',notes),
            r('cadash','Cadash','Platform / Fighter Scrolling',notes,'2-Player Simultaneous'),
            r('tank','Tank Maze','Maze / Shooter Large','Drive a tank and aim cannon fire across the battlefield.'),
            r('racing','Out Run','Driving / Race','Choose a fast sports car and race to the finish.'),
            r('unplayable','Unavailable','Maze / Shooter Large',notes,playable=False),
        ])
        ids = lambda q,**kw: [g['id'] for g in guide.search(q,**kw)]
        self.assertEqual(ids('Similar to this one',selected='gauntlet'),['dnd','cadash','tank'])
        self.assertEqual(ids('Games like Gauntlet for four players at once',limit=1),['dnd'])
        self.assertEqual(ids('Games like Gauntlet for four players at once',exclude=['dnd']),['tank'])
        self.assertEqual(ids('Do we have Gauntlet?'),['gauntlet'])
        self.assertEqual(ids('Show me Caddash'),[])
        self.assertEqual([g['id'] for g in guide.suggest('Show me Caddash')],['cadash'])
        self.assertEqual(guide.suggest('Play Unavailble'),[])
        self.assertEqual(guide.suggest('more than 4 players together'),[])

    def test_description_concepts_keep_facets_and_reject_partial_evidence(self):
        def row(id, **kw):
            return dict(dict(id=id, title=id, rom=id, genre='Fighter / 2.5D', year=1993,
                             playMode='4-Player Simultaneous', playable=True,
                             description='Explore dungeons with a mage and find treasure.'), **kw)
        guide = CatalogGuide([
            row('Good'), row('Second'), row('Clone', parentRom='Good'),
            row('Partial', description='Explore dungeons and find treasure.'),
            row('Misleading', description='Four people at once! Explore dungeons with a mage and find treasure.',
                playMode='4-Player Alternating / 2-Player Simultaneous'),
            row('Old', year=1984), row('Unavailable', playable=False), row('Other', genre='Platform'),
        ])
        query = 'Show me 90s brawlers with sorcerers, underground chambers and loot for four players at once'
        ids = lambda *a, **kw: [g['id'] for g in guide.search(*a, **kw)]
        self.assertEqual(ids(query, playable_only=True), ['Clone', 'Second'])
        self.assertEqual(ids(query, playable_only=True, limit=1, exclude=['Clone']), ['Second'])
        self.assertEqual(ids(query + ' with submarines', playable_only=True), [])
        self.assertEqual(ids(query.replace('with sorcerers', 'without sorcerers'), playable_only=True), [])
        self.assertEqual(ids(query.replace('with sorcerers', 'no sorcerers'), playable_only=True), [])
        self.assertEqual(guide.suggest(query), [])

    def test_description_paraphrases_keep_literal_title_priority(self):
        def row(id, title, genre, notes):
            return dict(id=id, rom=id, title=title, genre=genre, description=notes,
                        year=1994, playMode='2-Player Simultaneous', playable=True)
        guide = CatalogGuide([
            row('literal', 'Target Practice', 'Sports', ''),
            row('gun', 'Precision Trials', 'Shooter / Gun', 'Quick fire rounds with accuracy tests.'),
            row('gun2', 'Bug Blaster', 'Shooter / Gun', 'Aliens swarm the city.'),
            row('false', 'Ball Burst', 'Puzzle', 'Aiming two balls at the opposite side of the screen. Its rival is a light gun game.'),
            row('track', 'Stone Roll', 'Maze', 'An isometric game played with a trackball.'),
            row('cycle', 'The Morning Route', 'Maze / Driving', 'A rider delivers a newspaper on a bicycle.'),
        ])
        for query, expected in (
            ('Target Practice', ['literal']),
            ('Bite-sized challenges to test your aim', ['gun']),
            ('Two people at once aiming at the screen', ['gun2', 'gun']),
            ('Roller ball with a diagonal overhead view', ['track']),
            ('Pedal a bike delivering newspapers', ['cycle']),
            ('Stone Rolll', []),
        ):
            with self.subTest(query=query):
                self.assertEqual([g['id'] for g in guide.search(query)], expected)
        self.assertEqual([g['id'] for g in guide.suggest('Stone Rolll')], ['track'])


@unittest.skipUnless(os.environ.get('CHARACTER_ARCADE_TEST_INSTALLED_LIBRARY') == '1'
                     and (installation()/'Data/Platforms/Arcade.xml').is_file(),
                     'installed-library checks require explicit opt-in')
class RealCabinet(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt','native Windows MAME auditor')
    def test_native_mame_accepts_isolated_options_and_rom_sets(self):
        # -verifyroms is a terminal metadata operation: no game/window/HID output.
        with tempfile.TemporaryDirectory() as d:
            c=Cabinet(d,lambda *a,**kw:None)
            try:
                cmd=c._command('ikari'); cmd[1:2]=['-verifyroms',*sorted(STARTERS)]
                result=subprocess.run(cmd,cwd=c.work,capture_output=True,timeout=90)
                output=(result.stdout+result.stderr).decode(errors='replace')
                self.assertEqual(result.returncode,0,output)
                for rom in STARTERS: self.assertIn('romset '+rom+' ',output)
            finally: c.close()

    def test_installed_catalog_readonly(self):
        with tempfile.TemporaryDirectory() as d, patch('cabinet.subprocess.Popen',side_effect=AssertionError('no hardware')):
            c=Cabinet(d,lambda *a,**kw:None)
            try:
                self.assertGreater(len(c.games),3000)
                launchable=[g for g in c.games if g['playable']]
                self.assertEqual(set(STARTERS),{g['rom'] for g in launchable})
                for g in launchable:
                    with self.subTest(rom=g['rom']):
                        self.assertTrue(c.media(g['id'],'art')); self.assertTrue(c.media(g['id'],'video'))
                self.assertFalse(c.work.exists())
            finally: c.close()


if __name__=='__main__': unittest.main()
