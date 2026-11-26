"""Read-only LaunchBox catalog, isolated standalone MAME and a dry-run LEDBlinky bridge.

No command line from LaunchBox, character code, or the browser is executable here.
Profiles are the small ROM shortlist audited with the cabinet's MAME 0.254
-verifyroms. A parent archive is normal for a clone in this merged ROM set.
"""
import os
import re
import math
import subprocess
import threading
import time
from pathlib import Path, PureWindowsPath
import xml.etree.ElementTree as ET
import unicodedata
import difflib
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import islice
from cabinet_audio import MasterVolume, mame_audio_args
from game_talk import GameAssistance
from preferences import Preferences

STARTERS = dict.fromkeys('1942 asteroid centiped defender dkong duckhunt galaga gauntlet ikari lethalen mslug outrun ptblank robotron tempest tron'.split())
STARTERS.update(pacman='puckman', tmntu='tmnt', sf2ua='sf2')
MAME_REL = 'Emulators/MAME 0.254/mame.exe'
ROM_REL = PureWindowsPath('../mame-merged/mame-merged')
ART_DIRS = ('Screenshot - Gameplay', 'Box - Front', 'Clear Logo')
IMAGE_EXTENSIONS = ('png', 'jpg', 'jpeg', 'webp')
LOGO_EXTENSIONS = ('png', 'webp')
MEDIA_KINDS = ('art', 'video', 'marquee', 'logo')
SEARCH_ID_PAGE_LIMIT = 512
MEDIA_REGIONS = ('North America', 'United States', 'World', 'Japan', 'Europe')
LOGO_REGIONS = MEDIA_REGIONS + ('Asia', 'Brazil', 'Canada', 'China', 'France', 'Germany', 'Hong Kong',
                               'Italy', 'Korea', 'Spain', 'Taiwan', 'United Kingdom')

# Anchor a small cross-section in recognizable titles, but only if the actual
# catalog marks them playable. These are ROM keys, not an availability list.
_SHOWCASE = 'pacman gauntlet outrun galaga sf2ua ptblank dkong mslug'.split()
_TEAM_ROMS = {'gauntlet', 'tmntu', 'ikari', 'mslug'}
# Optional hand-picked reference for a well-known voice query; still subject to
# the same eligibility and deduplication rules as the rest of the catalog.
_GSTREAM = {rom:i for i,rom in enumerate('ddonpach s1945 raiden batrideru gunbird esprade bgareggat 1943u truxton cyvern bbakraid varthu dragnblz gigawing twincobru mushisam'.split())}
_STOP = set('a an the for of to on this cabinet do does we have has can could would there i you me my our us show find recommend suggestion suggestions suggest give see want look looking like love try some something game games title titles arcade please play playing available playable installed local support supports allows allow what which in from with that are is any pick right now classic classics where how let lets as by at all be it them more another ones one also'.split())
_NOTE_STOP = _STOP | set('about after again and before both each even get into just new not or other over player players so than then these they through time up use using when will your br'.split())
_ALIASES = {'racer':'driving','racers':'driving','racing':'driving','fighters':'fighter','fighting':'fighter',
            'shooters':'shooter','platformer':'platform','platformers':'platform','puzzles':'puzzle',
            'mazes':'maze','dungeons':'dungeon','monsters':'monster','swords':'sword','spells':'spell',
            'rpgs':'rpg','scrolling':'scroll','scrolls':'scroll','shmup':'shooter','shmups':'shooter',
            'delivers':'deliver','delivering':'deliver','newspapers':'newspaper'}
_GENRES = {'driving','fighter','shooter','platform','puzzle','maze','sports','gallery','vertical','horizontal'}
_ACTION_GENRES = {'action', 'fighter', 'platform', 'shooter'}
_BRAWLER_GENRES = {'fighter 2 5d','fighter 2d','platform fighter scroll','beat em up','brawler'}
_PLAYABLE = {'recommend', 'suggest', 'pick', 'playable', 'play', 'playing', 'try', 'installed'}
_NUMBERS = dict(zip('one two three four five six seven eight nine ten'.split(), range(1, 11)))
_COUNT = re.compile(r'\b(?:(?P<more>more than) |at least |up to )?(?P<count>\d+|' + '|'.join(_NUMBERS)
                    + r')\s*(?:(?P<mode>simultaneous|alternating) )?(?:players?|persons?|people|friends?|of us|p)\b')
_TEAM = re.compile(r'\b(?:co ops?|coops?|co ?operative|cooperatively|on the same team|work together|team up)\b')
_TOGETHER = re.compile(r'\b(?:together|simultaneous(?:ly)?|at the same time|at once|all at once|side by side|without (?:taking turns|alternating)|(?:not|no) (?:alternating|turn taking|taking turns))\b')
_ALTERNATING = re.compile(r'\b(?:alternating|take turns|taking turns|turn taking)\b')
_BRAWLER = re.compile(r'\b(?:beat\s*(?:em|them)\s*ups?|brawlers?)\b')
_SELECTED = re.compile(r'(?:this(?: one| game| title)?|(?:(?:the )?(?:current|selected|highlighted)(?: one| game| title)?)|it)\b')
_SIMILAR = re.compile(r'(?:^like|\b(?:games?|titles?|something|ones|more) like|\bsimilar to)\s+')
_ERA = re.compile(r'\b((?:19|20)?\d0)s\b')
_FANTASY = frozenset('dungeon monster fantasy magic spell wizard treasure rpg'.split())
_ROLE_PLAYING = re.compile(r'\brole playing\b')
_SIDE_SCROLL = re.compile(r'\b(?:(?:side|horizontal(?:ly)?) ?scroll(?:ing|er|ers)?|scrolls? (?:sideways|horizontally))\b')
_PLATFORM_SCROLL = re.compile(r'\b(?:scroll(?:ing)? platform(?:ers?)?|platform(?:ers?)? scroll(?:ing)?)\b')

# Small, inspectable concept vocabulary for gameplay descriptions. Unlike a
# fuzzy title or a dense embedding, each match must supply evidence for every
# requested concept. Keep these out of the genre, year and player-mode parsers.
_DETAIL_GROUPS = {
    'dungeon': ('dungeon', 'dungeons', 'underground chambers', 'underground labyrinth'),
    'magic_user': ('wizard', 'wizards', 'mage', 'mages', 'sorcerer', 'sorcerers', 'spellcaster', 'spellcasters'),
    'loot': ('treasure', 'treasures', 'loot', 'spoils'),
    'branching_route': ('branching routes', 'branching paths', 'alternate routes', 'different routes',
                        'choice of routes', 'choose which route', 'choose a route', 'choose one of three routes'),
    'short_tasks': ('quick fire rounds', 'short challenges', 'rapid fire challenges', 'bite sized challenges',
                    'rapid challenges', 'quick challenges', 'brief challenges'),
    'precision': ('accuracy tests', 'test your aim', 'precise aiming', 'target practice', 'sharpshooting'),
    'lightgun': ('light gun', 'light guns', 'lightgun', 'lightguns', 'aim at the screen', 'aiming at the screen', 'point at the screen'),
    'cycling': ('bicycle', 'bicycles', 'cycle pedals', 'pedal a bike', 'pedaling a bike', 'cycling'),
    'trackball': ('trackball', 'trackballs', 'track ball', 'track balls', 'roller ball', 'rollerball'),
    'isometric': ('isometric', 'diagonal overhead view', 'diagonal top down view'),
    'pinball': ('pinball', 'flipper table', 'flipper tables', 'table with flippers'),
    'tube': ('tube shooter', 'shooting down a tube', 'shoot down a tunnel', 'cylindrical arena'),
    'headbutt': ('headbutt', 'headbutts', 'headbutting', 'head butt', 'head butts', 'head butting', 'invincible forehead'),
}
_DETAIL_KEYS = {phrase: concept for concept, phrases in _DETAIL_GROUPS.items() for phrase in phrases}
_DETAIL_RE = re.compile(r'\b(?:' + '|'.join(map(re.escape, sorted(_DETAIL_KEYS, key=lambda phrase: (-len(phrase), phrase)))) + r')\b')


def _words(value):
    folded = unicodedata.normalize('NFKD', value.casefold())
    return ' '.join(re.findall(r'[^\W_]+', ''.join(c for c in folded if not unicodedata.combining(c))))


def _terms(text, stop):
    return {_ALIASES.get(w, w) for w in text.split() if w not in stop}


def _description_intent(text):
    """Return concept IDs and the unconsumed text; unknown words are not dropped."""
    concepts = set()

    def match(m):
        concepts.add(_DETAIL_KEYS[m[0]])
        return ' '

    return concepts, _DETAIL_RE.sub(match, text)


@dataclass(frozen=True)
class _Entry:
    game: dict
    title: str
    rom: str
    genre: str
    title_terms: frozenset
    genre_terms: frozenset
    description: frozenset
    concepts: frozenset
    fantasy: bool
    capacity: int
    simultaneous: int
    alternating: int
    cooperative: bool
    brawler: bool
    multiplayer: bool
    side_scroll: bool


def capacity(mode, fallback):
    numbers = [int(n) for n in re.findall(r'\b(\d+) players?\b', _words(mode or ''))]
    return max(numbers) if numbers else 1 if 'single' in (mode or '').lower() else fallback


def _card(game):
    # Never send paths, notes, commands or an unbounded title through the brief.
    card = {key: (game.get(key) or '')[:limit] for key, limit in [('id',80),('title',96),('genre',64),('playMode',64)]}
    card.update({key: game.get(key) for key in ('year','maxPlayers','playable')})
    card['maxPlayers'] = capacity(game.get('playMode'),card['maxPlayers'])
    return card


class CatalogGuide:
    """Immutable startup index; no network, XML parsing or media probing per query."""
    def __init__(self, games):
        self.rows = []
        self._by_id = {}
        self._aliases = defaultdict(list)
        self._anchors = {rom:i for i,rom in enumerate(_SHOWCASE)}
        playable = []
        genres = Counter()
        frequency = Counter()
        for g in games:
            title, rom, genre, mode = (_words(g.get(k) or '') for k in ('title','rom','genre','playMode'))
            # Some LaunchBox MaxPlayers entries conflict with PlayMode. Only use
            # the numeric fallback when PlayMode doesn't specify a capacity.
            cap = capacity(mode,g.get('maxPlayers')) or 0
            counts = [max(map(int,re.findall(r'(\d+) players? '+style,mode)),default=0)
                      for style in ('simultaneous','alternating')]
            title_terms = frozenset(_terms(title, ()))
            aliases = {key.replace(' ','') for key in (title,rom,_words(re.sub(r'\s*[\[(].*$', '', g['title'])))} - {''}
            notes = _ROLE_PLAYING.sub('rpg',_words((g.get('description') or '')[:1400]))
            description = frozenset(w for w in _terms(notes,_NOTE_STOP) - title_terms if len(w)>=3 and not w.isdigit())
            fantasy = len(_FANTASY & description)>=3 or ('dungeon' in description and bool(description & {'fantasy','rpg','wizard'}))
            frequency.update(description)
            genre = ' '.join(_ALIASES.get(w,w) for w in genre.split())
            concepts, _ = _description_intent(' '.join((notes, ';', title)))
            # Hardware-like wording can appear in descriptions of ports or
            # other games. Catalog taxonomy supplies this particular evidence.
            if genre == 'shooter gun': concepts.add('lightgun')
            else: concepts.discard('lightgun')
            if 'pinball' in genre.split(): concepts.add('pinball')
            genre_terms = frozenset(genre.split())
            # The LaunchBox scrolling Platform subgenres include run/jump,
            # shooter and fighter games. Bare Platform is not enough on its own.
            side_scroll = ('platform' in genre_terms and 'vertical' not in genre_terms and
                           ('scroll' in genre_terms or bool(_SIDE_SCROLL.search(genre) or _SIDE_SCROLL.search(notes))))
            row = _Entry(g,title,rom,genre,title_terms,genre_terms,description,frozenset(concepts),fantasy,cap,*counts,
                         bool(_TEAM.search(mode) or rom in _TEAM_ROMS),genre in _BRAWLER_GENRES,'multiplayer' in mode,side_scroll)
            self.rows.append(row)
            self._by_id[g['id']] = row
            for alias in sorted(aliases): self._aliases[alias].append(row)
            if g['playable']:
                playable.append(g)
                group = g['genre'].split('/')[0].split(';')[0].strip()[:40]
                if group: genres[group] += 1
        # Squared IDF makes shared gameplay vocabulary count more than prose filler.
        self._weights = {term:(1 + math.log((1+len(self.rows))/(1+n)))**2 for term,n in frequency.items()}
        self._norms = {row.game['id']:math.sqrt(self._description_weight(row.description)) for row in self.rows}
        order = self._anchors
        ranked = sorted(playable,key=lambda g:(order.get(g['rom'],99),g['title'].casefold(),g['id']))
        picks, seen, groups = [], set(), set()
        for distinct in ('anchors',True,False):
            for g in ranked:
                key = _words(g['title']); group = g['genre'].split('/')[0].strip().casefold()
                if distinct=='anchors' and g['rom'] not in order: continue
                if key in seen or (distinct is True and group in groups): continue
                seen.add(key); groups.add(group); picks.append(_card(g))
                if len(picks)==8: break
            if len(picks)==8: break
        self.brief = dict(total=len(games),playable=len(playable),browseOnly=len(games)-len(playable),
                          topPlayableGenres=dict(genres.most_common(6)),picks=picks)

    def _description_weight(self, terms):
        return math.fsum(self._weights[w] for w in terms)

    @staticmethod
    def _family(g):
        title = re.sub(r'\s*[\[(].*$', '', g['title'])
        return _words(title), g.get('parentRom') or g.get('rom') or g['id']

    def _distinct(self, games, exclude=()):
        seen,roms=set(),set()
        for gid in exclude:
            if gid in self._by_id:
                t,r=self._family(self._by_id[gid].game); seen.add(t); roms.add(r)
        for g in games:
            t,r=self._family(g)
            if t in seen or r in roms: continue
            seen.add(t); roms.add(r); yield g

    @staticmethod
    def _playable_request(phrase):
        return bool(_PLAYABLE.intersection(phrase.split())) and not bool(re.search(r'\b(?:browse only|not playable|unplayable)\b',phrase))

    @staticmethod
    def _order(row, score=0, anchor=0):
        return (-score,not row.game['playable'],anchor,row.title,row.game['id'])

    def _exact(self, phrase):
        key = phrase.replace(' ','')
        return sorted(self._aliases.get(key,()),key=lambda row:self._order(
            row, row.title.replace(' ','')==key or row.rom.replace(' ','')==key))

    def suggest(self, query, playable_only=False):
        # A fuzzy title is a spelling candidate, never a match or launch target.
        if not isinstance(query,str): return []
        phrase = _words(query[:180]); words = phrase.split()
        if (_SIMILAR.search(phrase) or _COUNT.search(phrase) or _TEAM.search(phrase) or _TOGETHER.search(phrase)
            or _ALTERNATING.search(phrase) or _BRAWLER.search(phrase) or _ERA.search(phrase)
            or _terms(phrase,_STOP) & (_GENRES | {'multiplayer'}) or _description_intent(phrase)[0]): return []
        key = ''.join(w for w in words if w not in _STOP)
        if not 4<=len(key)<=64: return []
        ready = playable_only or self._playable_request(phrase)
        aliases = (alias for alias,rows in self._aliases.items() if not ready or any(row.game['playable'] for row in rows))
        close = difflib.get_close_matches(key,aliases,12,0.76)
        games = (r.game for alias in close for r in self._exact(alias) if r.game['playable'] or not ready)
        return [_card(g) for g in islice(self._distinct(games),3)]

    def _comparison(self, phrase, match, selected):
        # Longest complete known title wins; remaining words are filters, not part of the seed.
        head, tail = phrase[:match.start()], phrase[match.end():]
        words = tail.split()
        for n in range(len(words),0,-1):
            if exact := self._exact(' '.join(words[:n])):
                return exact[0], head+' '+' '.join(words[n:])
        if ref := _SELECTED.match(tail):
            return self._by_id.get(selected), head+' '+tail[ref.end():]
        return None,''

    def _similarity(self, base, row):
        # Combine genre hierarchy with a sparse, exact description cosine. Player
        # counts affect ranking here, not eligibility unless the query requests them.
        genre_overlap = base.genre_terms & row.genre_terms
        shared = base.description & row.description
        norms = self._norms[base.game['id']] * self._norms[row.game['id']]
        cosine = self._description_weight(shared)/norms if norms else 0
        same_genre = bool(base.genre and base.genre==row.genre)
        fantasy = base.fantasy and row.fantasy
        # One generic label or a few common words alone is not a recommendation.
        if not (fantasy or same_genre or len(genre_overlap)>=2 or (genre_overlap and cosine>=0.075) or cosine>=0.14):
            return None
        genre = len(genre_overlap) / max(1,len(base.genre_terms | row.genre_terms))
        year, other = base.game.get('year'), row.game.get('year')
        era = max(0,1-abs(year-other)/15) if year and other else 0
        reference = 2 - _GSTREAM[row.rom]/20 if same_genre and base.rom=='gstream' and row.rom in _GSTREAM else 0
        # Shared gameplay concepts are stronger evidence than generic fantasy
        # words, especially for dungeon games with very different descriptions.
        concept_overlap = len(base.concepts & row.concepts)
        return 4*same_genre + 3*genre + 14*cosine + 8*fantasy + 0.8*concept_overlap + reference + 0.4*(base.simultaneous==row.simultaneous) + 0.4*era

    def _lexical(self, row, terms):
        score = 0
        for w in terms:
            if w==row.rom: score += 12
            elif w in row.title_terms: score += 8
            elif w in row.genre_terms or w==str(row.game.get('year')): score += 5
            elif len(w)>=3 and (w in row.rom or w in row.title.replace(' ','')): score += 3
            elif w in row.description: score += min(3,1+self._weights[w]/12)
            else: return None
        return score

    def search(self, query, *, playable_only=False, limit=12, selected=None, exclude=()):
        """Legacy bounded card list. Use search_page for counts and pagination."""
        limit = max(0,min(12,limit))
        if not limit: return []
        return [_card(g) for g in islice(self._matches(query,playable_only,selected,exclude),limit)]

    def search_page(self, query, *, playable_only=False, limit=12, offset=0, selected=None, exclude=(), ids_only=False):
        """Page the same ranked set as cards, or as IDs for a local display.

        Continuations must hold query, selected anchor, eligibility and exclusions fixed.
        """
        max_limit = SEARCH_ID_PAGE_LIMIT if ids_only else 12
        if type(limit) is not int or not 1<=limit<=max_limit or type(offset) is not int or offset<0:
            raise ValueError('Invalid search page')
        games = list(self._matches(query,playable_only,selected,exclude))
        total = len(games)
        ready = sum(bool(g['playable']) for g in games)
        end = offset + limit
        batch = games[offset:end]
        page = dict(total=total, playable_total=ready, catalog_only_total=total-ready, offset=offset,
                    next_offset=end if end<total else None)
        if ids_only:
            page['ids'] = [g['id'] for g in batch]
        else:
            page['matches'] = [_card(g) for g in batch]
        return page

    def _matches(self, query, playable_only, selected, exclude):
        if not isinstance(query,str) or not (phrase := _words(query[:180])): return ()
        if exact := self._exact(phrase):
            return self._distinct((r.game for r in exact if r.game['playable'] or not playable_only),exclude)
        ready = playable_only or self._playable_request(phrase)
        base = None
        text = phrase
        if similar := _SIMILAR.search(phrase):
            base,text = self._comparison(phrase,similar,selected)
            if not base: return ()
            ready = True
            exclude = (*exclude,base.game['id'])

        # Resolve title wrappers ("do we have Metal Slug") before interpreting a
        # numeric/facet word that could itself be part of the title.
        text = re.sub(r'^how many\b',' ',text)
        stripped = ' '.join(w for w in text.split() if w not in _STOP)
        if not base and (exact := self._exact(stripped)):
            return self._distinct((r.game for r in exact if r.game['playable'] or not ready),exclude)

        required = max(((int(w) if w.isdecimal() else _NUMBERS[w])+bool(more) for more,w,_ in _COUNT.findall(text)),default=0)
        text = _COUNT.sub(lambda m: ' '+(m['mode'] or '')+' ',text)
        era = None
        if decade := _ERA.search(text):
            era = int(decade[1]); era += (1900 if era >= 40 else 2000) if era < 100 else 0
            text = _ERA.sub(' ',text)
        team = bool(_TEAM.search(text)); text = _TEAM.sub(' ',text)
        brawler = bool(_BRAWLER.search(text)); text = _BRAWLER.sub(' ',text)
        together = bool(_TOGETHER.search(text)) or (required>1 and (brawler or team))
        text = _TOGETHER.sub(' ',text)
        alternating = bool(_ALTERNATING.search(text)); text = _ALTERNATING.sub(' ',text)
        multi = 'multiplayer' in text.split(); text = re.sub(r'\bmultiplayer\b',' ',text)
        # Do not silently turn an unsupported negative or disjunction into a
        # positive request. Recognized negated turn-taking was consumed above.
        if re.search(r'\b(?:no|not|without|or|except)\b',text): return ()
        side_scroll = 'platform' in _terms(text,_NOTE_STOP) and bool(_SIDE_SCROLL.search(text) or _PLATFORM_SCROLL.search(text))
        if side_scroll:
            text = _PLATFORM_SCROLL.sub(' platform ',_SIDE_SCROLL.sub(' ',text))
        text = re.sub(r'\b(?:dungeon crawl(?:ers?|ing)?|role playing)\b',
                      lambda m: {'dungeon':'dungeon','role':'rpg'}.get(m[0].split()[0],' '),text)
        terms = _terms(text,_NOTE_STOP)
        action = 'action' in terms
        genres = _GENRES.intersection(terms)
        # Exact titles have already been resolved. Treat "good" as a quality
        # modifier only when the query also contains a recommendation facet.
        ignored = {'action'} if action else set()
        if action or genres or any((base,brawler,together,team,multi,alternating,required,era is not None)):
            ignored.add('good')
        terms = tuple(sorted(terms - ignored))
        concepts, residual = _description_intent(text)
        relaxed = tuple(sorted(_terms(residual,_NOTE_STOP) - ignored)) if concepts else ()
        if not terms and not any((base,action,brawler,together,team,multi,alternating,required,era is not None,ready)): return ()
        ranked = []
        for row in self.rows:
            g = row.game
            if ready and not g['playable']: continue
            if era is not None and (g.get('year') or 0)//10 != era//10: continue
            if row.capacity < required or (multi and row.capacity<2 and not (row.cooperative or row.multiplayer)): continue
            if together and row.simultaneous < max(2,required): continue
            if alternating and row.alternating < max(2,required): continue
            if team and not (row.cooperative or (row.brawler and row.simultaneous>=2)): continue
            if brawler and not row.brawler: continue

            score = self._similarity(base,row) if base else 0
            if score is None: continue
            # Description words never establish a genre or any other hard facet.
            if genres - row.genre_terms: continue
            if action and not (row.genre_terms & _ACTION_GENRES): continue
            if side_scroll and not row.side_scroll: continue
            # A recognized description phrase requires concept evidence, not
            # just its separate words scattered across otherwise unrelated prose.
            if concepts and not concepts <= row.concepts: continue
            lexical = self._lexical(row, terms)
            semantic = lexical is None
            if semantic:
                if not concepts: continue
                lexical = self._lexical(row, relaxed)
                if lexical is None: continue
                # Prefer a row whose description supports more of the original
                # wording, even when neither row is a complete lexical match.
                lexical += len(row.description.intersection(terms))
            anchor = self._anchors.get(row.rom,len(self._anchors)) if ready else 0
            # Prefer simultaneous play for broad multiplayer action requests,
            # but keep turn-taking eligible unless the request rules it out.
            turn_only = action and required > 1 and not alternating and row.simultaneous < required
            ranked.append(((semantic, turn_only, *self._order(row,score+lexical,anchor)),g))
        ranked.sort(key=lambda pair:pair[0])
        distinct = self._distinct((g for _,g in ranked),exclude)
        if not (action and not base and {'recommend','suggest','pick'}.intersection(phrase.split())):
            return distinct
        # Interleave genres only within equal ranking tiers for broad action
        # recommendations. Keep exact lookups, similarity, hard constraints,
        # curated anchors and stable pagination unchanged.
        tiers = {g['id']: key[:5] for key,g in ranked}
        seen = Counter()
        varied = []
        for g in distinct:
            genre = g.get('genre')
            varied.append((tiers[g['id']],seen[genre],g))
            seen[genre] += 1
        return (g for _,_,g in sorted(varied,key=lambda entry:entry[:2]))


def installation():
    override = os.environ.get('CHARACTER_ARCADE_LAUNCHBOX')
    return Path(override).expanduser() if override else Path.home() / 'LaunchBox'


def safe_file(path, root):
    p = path.resolve()
    return p if p.is_relative_to(root.resolve()) and p.is_file() else None


class Cabinet:
    def __init__(self, data_dir: Path, log, *, library=None):
        self.log = log
        self.preferences = Preferences(data_dir)
        self.library = Path(library or installation()).resolve()
        self.romdir = (self.library.parent / 'mame-merged/mame-merged').resolve()
        self.exe = self.library / MAME_REL
        self.work = (Path(data_dir) / 'mame-isolated').resolve()
        for source in (self.library, self.romdir, self.library.anchor and Path(self.library.anchor) / 'LEDBlinky'):
            if source and (self.work.is_relative_to(source) or source.is_relative_to(self.work)):
                raise ValueError('Cabinet data must not overlap the original installation')
        self._lock = threading.RLock()
        self._proc = self._thread = self._active = self._selected = self._exit = None
        self._assist = None
        self._closed = False
        self._profiles = {}
        from library_audit import verified_profiles
        self.archives = {**STARTERS, **verified_profiles(data_dir,self.library)}
        self.games = self._catalog()
        self.guide = CatalogGuide(self.games)
        self._by_id = {g['id']: g for g in self.games}
        from panel_bridge import GameVolumeKeys, Panel
        self.panel = Panel(data_dir,self.log)
        self.master_volume = MasterVolume()
        self._volume_keys = GameVolumeKeys(self.master_volume, self._owned_game, self.log)
        self._led(1)
        self._volume_keys.start()

    def _owned_game(self):
        with self._lock:
            return None if self._closed else self._proc

    def _catalog(self):
        file = self.library / 'Data/Platforms/Arcade.xml'
        if not file.is_file():
            self.log('catalog.missing'); return []
        emulators = self.library / 'Data/Emulators.xml'
        ids = set()
        if emulators.is_file() and safe_file(self.exe, self.library):
            for em in ET.parse(emulators).getroot().findall('Emulator'):
                if PureWindowsPath(em.findtext('ApplicationPath', '')) == PureWindowsPath(MAME_REL):
                    ids.add(em.findtext('ID'))
        result = {}
        for _, e in ET.iterparse(file, events=('end',)):
            if e.tag != 'Game': continue
            ident = e.findtext('ID', '')
            title = e.findtext('Title','').strip()
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident) or not title or ident in result or e.findtext('Hide','').lower() == 'true':
                e.clear(); continue
            path = PureWindowsPath(e.findtext('ApplicationPath', ''))
            is_rom = path.parent == ROM_REL and path.suffix.lower() == '.zip' and re.fullmatch(r'[a-z0-9_]{1,32}', path.stem)
            rom = path.stem if is_rom else ''
            verified = (rom in self.archives and e.findtext('Emulator','') in ids and not e.findtext('CommandLine','').strip()
                        and e.findtext('Broken','').lower() != 'true' and bool(safe_file(self.romdir / ((self.archives[rom] or rom)+'.zip'), self.romdir)))
            if verified: self._profiles[ident] = rom
            year=e.findtext('ReleaseDate','')[:4]; count=e.findtext('MaxPlayers','')
            result[ident] = dict(id=ident, title=title, rom=rom, genre=e.findtext('Genre',''), players=e.findtext('PlayMode','') or count, playMode=e.findtext('PlayMode',''), maxPlayers=int(count) if count.isdigit() else None,year=int(year) if year.isdigit() else None,
                                 description=' '.join(e.findtext('Notes','').split())[:1400], playable=bool(verified))
            result[ident]['maxPlayers']=capacity(result[ident]['playMode'],result[ident]['maxPlayers'])
            result[ident]['parentRom']=self.archives.get(rom) or rom
            e.clear()
        self.log('cabinet.catalog', total=len(result), playable=len(self._profiles))
        return sorted(result.values(), key=lambda g: (not g['playable'], g['title'].casefold()))

    def library_briefing(self):
        return self.guide.brief

    def search_games(self, query, *, playable_only=False, limit=12):
        return self.guide.search(query, playable_only=playable_only, limit=limit)

    def media(self, id, kind):
        game = self._by_id.get(id)
        if not game or kind not in MEDIA_KINDS: return None
        art = kind != 'video'
        root = self.library / ('Images/Arcade' if art else 'Videos/Arcade')
        resolved_root = root.resolve()
        if not resolved_root.is_relative_to(self.library): return None
        if kind == 'logo':
            # Tiles use LaunchBox Clear Logo only, never a flyer or scanned marquee.
            categories = ('Clear Logo',)
        elif kind == 'marquee':
            categories = ('Arcade - Marquee',)
        elif art:
            # Only explicit gameplay stills, front box art or title logos are
            # eligible. A missing preview is better than a flyer or info sheet.
            categories = ART_DIRS
        else:
            categories = ('',)
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', game['title'])
        # LaunchBox preserves trailing periods before the index (Mario Bros.-01).
        # Try exact titles, then legacy trimmed names, then ROM names.
        stems = tuple(dict.fromkeys(filter(None, (title, title.rstrip('. '), game['rom']))))
        for category in categories:
            d = root / category
            # Category and file must both stay inside their expected media paths.
            if d.resolve() != resolved_root / category: continue
            regions = LOGO_REGIONS if category == 'Clear Logo' else MEDIA_REGIONS
            extensions = LOGO_EXTENSIONS if category == 'Clear Logo' else IMAGE_EXTENSIONS if art else ('mp4', 'webm')
            folders = [folder for folder in (d, *(d/region for region in regions)) if folder.is_dir()]
            for s in stems:
                for folder in folders:
                    for suffix in ('-01',''):
                        for ext in extensions:
                            p = folder / (s + suffix + '.' + ext)
                            if p.is_file() and (p := safe_file(p, d)): return p
        return None

    def _led(self, event, rom=''):
        # Big Box's internal game-start code is 3; standalone CLI is ROM MAME.
        args = [rom,'MAME'] if event == 3 else ['15',rom,'MAME'] if event == 9 else [str(event)]
        if self.panel.browse and event not in (1,2,9): args = []
        self.log('led.intent', event_id=str(event), rom=rom, mode=self.panel.lighting, argv=args)
        self.panel.event(event,rom)

    def select(self, id):
        with self._lock:
            if self._closed or self._proc: raise RuntimeError('Cabinet unavailable')
            game = self._by_id[id]
            if self._selected != id:
                self._selected = id
                if game['rom']: self._led(9, game['rom'])
                self.log('game.selected', id=id, rom=game['rom'])

    def _profile_file(self, directory, name, system):
        # Seed only input mappings; never copy image paths, plugins or output mappings.
        source = safe_file(self.exe.parent / directory / name, self.exe.parent)
        dest = self.work / directory / name
        if not dest.resolve().is_relative_to(self.work): raise ValueError('Profile escaped data directory')
        if dest.exists() or not source: return
        root = ET.Element('mameconfig', version='10')
        for cfg in ET.parse(source).getroot().findall('system'):
            if cfg.get('name') == system and cfg.find('input') is not None:
                ET.SubElement(root, 'system', name=system).append(cfg.find('input'))
        if len(root):
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as f: ET.ElementTree(root).write(f, encoding='utf-8', xml_declaration=True)

    def _command(self, rom):
        if rom not in self.archives or not safe_file(self.exe, self.library) or not safe_file(self.romdir / ((self.archives[rom] or rom)+'.zip'), self.romdir):
            raise ValueError('MAME profile or archive unavailable')
        self.work.mkdir(parents=True, exist_ok=True)
        self._profile_file('cfg','default.cfg','default'); self._profile_file('cfg',rom+'.cfg',rom)
        self._profile_file('ctrlr','custom.cfg','default')
        screen = os.environ.get('AFTERHOURS_MAIN_DISPLAY', r'\\.\DISPLAY2')
        if not re.fullmatch(r'\\\\\.\\DISPLAY[1-9][0-9]?', screen, re.I): raise ValueError('Invalid MAME screen')
        args = [str(self.exe), rom, '-noreadconfig','-nowriteconfig','-noplugins','-output','none','-rompath',str(self.romdir),
                '-screen',screen,'-skip_gameinfo','-artwork_crop','-waitvsync','-nofilter','-keyboardprovider','dinput',
                '-mouse','-multimouse','-joystick','-lightgun','-trackball_device','mouse','-dial_device','mouse','-paddle_device','mouse','-lightgun_device','mouse']
        if self.panel.lighting == 'attended': args[args.index('-output')+1]='windows'
        if (self.work / 'ctrlr/custom.cfg').is_file(): args += ['-ctrlr','custom']
        for opt, d in [('artpath','artwork'),('samplepath','samples'),('bgfx_path','bgfx'),('hashpath','hash')]:
            args += ['-'+opt,str(self.exe.parent / d)]
        return args

    def launch(self, id):
        with self._lock:
            if self._closed or self._proc: raise RuntimeError('Cabinet unavailable')
            if id not in self._profiles: raise ValueError('No audited launch profile')
            rom = self._profiles[id]
            self.select(id)
            assist = None
            try:
                args = self._command(rom)
                if os.name == 'nt':
                    assist = GameAssistance(self.work, 100, rom)
                    args += assist.launch_args()
                else:
                    args += mame_audio_args(100)
                # Retain this and the previous emulator diagnostic stream in our own profile only.
                out = self.work / 'mame-last.log'
                old = self.work / 'mame-previous.log'
                if out.exists(): out.replace(old)
                with out.open('xb') as stream:
                    try:
                        self.panel.check_game_start()
                    except subprocess.SubprocessError as exc:
                        raise RuntimeError('Cannot verify competing cabinet processes') from exc
                    proc = subprocess.Popen(args,cwd=self.work,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT)
            except (OSError, RuntimeError, ValueError, ET.ParseError) as exc:
                if assist is not None:
                    assist.close()
                self.log('launch.failed',id=id,rom=rom,error=type(exc).__name__); raise
            self._proc, self._active, self._exit = proc, id, None
            self._assist = assist
            self._led(3,rom); self.log('launch',id=id,rom=rom,pid=proc.pid)
            self._thread = threading.Thread(target=self._watch, args=(proc,id,rom,time.monotonic()), daemon=True)
            self._thread.start()

    def _watch(self, proc, id, rom, start):
        code = proc.wait()
        with self._lock:
            assist, self._assist = self._assist, None
            self._exit, self._proc, self._active = code, None, None
            self._led(4,rom)
            self.log('game.exit',id=id,rom=rom,code=code,duration_ms=round(1000*(time.monotonic()-start)))
        if assist is not None:
            assist.close()

    def game_assist(self, action, value=None, *, player_requested=False, expected_run=None):
        """Use only after a trusted player request. Never routes to launch or the OS.

        Bind the player request to ``status()['gameRun']`` before slow voice work;
        the same game launched twice has two distinct run IDs.
        """
        if player_requested is not True:
            return {'ok': False, 'status': 'player_request_required'}
        with self._lock:
            proc, assist = self._proc, self._assist
            if self._closed or proc is None or assist is None:
                return {'ok': False, 'status': 'unavailable'}
            if expected_run != assist.run:
                return {'ok': False, 'status': 'stale_game'}
        try:
            result = assist.request(proc, action, value)
        except ValueError:
            return {'ok': False, 'status': 'invalid'}
        self.log('game.assist', action=action, status=result['status'])
        return result

    def status(self):
        with self._lock:
            assist = self._assist
            return dict(playing=self._proc is not None,game=self._active,last_exit=self._exit,
                        lighting=self.panel.lighting,
                        gameRun=assist.run if assist is not None else None,
                        gameAssistReady=assist is not None and assist.ready)

    def close(self):
        with self._lock:
            if self._closed: return
            self._closed = True
            p, t = self._proc, self._thread
        self._volume_keys.close()
        if p and p.poll() is None:
            p.terminate()
            try: p.wait(timeout=3)
            except subprocess.TimeoutExpired: p.kill(); p.wait(timeout=3)
        if t: t.join(3)
        self._led(2)
        self.panel.close()
