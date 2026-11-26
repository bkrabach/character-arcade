"""Character Arcade's private collections. LaunchBox XML is input only."""
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import json
import os
import re
import tempfile
import threading
import uuid
import xml.etree.ElementTree as ET

from cabinet import installation, capacity

IDENT = re.compile(r'[A-Za-z0-9_-]{1,80}\Z')
FIELDS = ('Platform', 'Genre', 'Publisher', 'Source', 'PlayMode')
FACETS = {'genre', 'decade', 'players', 'mode', 'availability'}


def _rules(value):
    if not isinstance(value, dict) or value.keys() - FACETS or any(not isinstance(v, str) or not 0 < len(v) <= 120 for v in value.values()):
        raise ValueError('Invalid filters')
    return dict(value)


def _name(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 40 or not value.strip().isprintable():
        raise ValueError('Use a name of 1 to 40 characters')
    return value.strip()


def _read_originals(library):
    """Resolve observed LaunchBox rules: alternatives within a field, AND across fields."""
    fields, facts, curated = {}, {}, []
    source = library / 'Data/Platforms/Arcade.xml'
    if not source.resolve().is_relative_to(library) or not source.is_file():
        return facts, curated
    for _, game in ET.iterparse(source, events=('end',)):
        if game.tag != 'Game':
            continue
        gid = game.findtext('ID', '')
        if IDENT.fullmatch(gid) and game.findtext('Hide', '').lower() != 'true' and game.findtext('Title','').strip():
            fields[gid] = {k: game.findtext(k, '').casefold() for k in FIELDS}
            mode = fields[gid]['PlayMode']; number = game.findtext('MaxPlayers', '').strip()
            players = str(capacity(mode,int(number) if re.fullmatch(r'[1-9]\d?',number) else None) or ('1' if 'single player' in mode else 'Unknown'))
            year = game.findtext('ReleaseDate','')[:4]
            facts[gid] = {'decade':year[:3]+'0s' if year.isdigit() and 1900 <= int(year) <= 2099 else 'Unknown', 'players':players,
                          'mode':' / '.join(v for v in ('Alternating','Simultaneous') if v.lower() in mode) or ('Solo' if players == '1' else 'Unknown')}
        game.clear()
    for path in sorted((library / 'Data/Playlists').glob('*.xml')):
        if not path.resolve().is_relative_to(library):
            continue
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError):
            continue
        info = root.find('Playlist')
        if info is None or info.findtext('HideInBigBox','').lower() == 'true':
            continue
        pid = info.findtext('PlaylistId',''); name = info.findtext('Name','').strip()
        if not IDENT.fullmatch(pid) or not name:
            continue
        ids = {el.findtext('GameId','') for el in root.findall('PlaylistGame')} & fields.keys()
        groups = defaultdict(list)
        for rule in root.findall('PlaylistFilter'):
            field, op, value = (rule.findtext(k,'') for k in ('FieldKey','ComparisonTypeKey','Value'))
            if field not in FIELDS or op not in ('EqualTo','Contains') or not value:
                break  # Unsupported rules must never broaden membership.
            groups[field].append((op, value.casefold()))
        else:
            if groups and info.findtext('AutoPopulate','').lower() == 'true':
                ids.update(g for g,f in fields.items() if all(any((v == f[k] if op=='EqualTo' else v in f[k]) for op,v in options) for k,options in groups.items()))
        if ids:
            curated.append(dict(id='lb-'+pid, name=name, kind='curated', games=sorted(ids)))
    return facts, curated


class PlaylistStore:
    def __init__(self, data_dir, *, library=None):
        self.library = Path(library or installation()).resolve()
        self.directory = Path(data_dir).resolve()
        if self.directory.is_relative_to(self.library) or self.library.is_relative_to(self.directory):
            raise ValueError('Original and private directories must be separate')
        self.path = self.directory/'playlists-v1.json'
        self.lock = threading.RLock()
        self.originals = None

    def _read(self):
        if self.path.is_symlink():
            raise ValueError('Unexpected collections path')
        if not self.path.exists():
            return {'version':1, 'revision':0, 'lists':[]}
        data = json.loads(self.path.read_text('utf-8'))
        if data.get('version') != 1 or not isinstance(data.get('lists'),list) or not isinstance(data.get('revision'),int):
            raise ValueError('Unrecognized private collections file')
        return data

    def _view(self, data):
        if self.originals is None:
            self.originals = _read_originals(self.library)
        facts, curated = self.originals
        return {**data, 'curated':curated, 'facts':facts}

    def load(self):
        with self.lock:
            return self._view(self._read())

    def update(self, body):
        with self.lock:
            data = self._read(); view = self._view(data)
            if not isinstance(body,dict) or type(body.get('revision')) is not int or body['revision'] != data['revision']:
                raise ValueError('Collections changed; reopen and try again')
            op = body.get('op'); lists = data['lists']; by_id = {p['id']:p for p in lists}
            if op in ('create','copy','rename'):
                name = _name(body.get('name'))
                if any(p['name'].casefold()==name.casefold() and not(op=='rename' and p['id']==body.get('list')) for p in lists):
                    raise ValueError('Name already used')
            if op in ('create','copy'):
                if len(lists)>=96:
                    raise ValueError('Collection limit reached')
                if op=='copy':
                    src = next((p for p in view['curated']+lists if p['id']==body.get('source')),None)
                    if src is None: raise ValueError('Unknown source')
                    entry = deepcopy(src)
                    if entry['kind']=='curated': entry['kind']='manual'
                else:
                    kind = body.get('kind')
                    if kind not in ('manual','smart'): raise ValueError('Unknown list type')
                    entry = {'kind':kind, **({'rules':_rules(body.get('rules',{}))} if kind=='smart' else {'games':[]})}
                lists.append({**entry, 'id':uuid.uuid4().hex, 'name':name})
            elif op=='memberships':
                gid, wanted = body.get('game'), body.get('lists')
                if not isinstance(gid,str) or gid not in view['facts'] or not isinstance(wanted,list) or len(wanted)>96 or any(not isinstance(k,str) or by_id.get(k,{}).get('kind')!='manual' for k in wanted):
                    raise ValueError('Unknown game or manual list')
                for p in lists:
                    if p['kind']=='manual':
                        ids = set(p['games']); (ids.add if p['id'] in wanted else ids.discard)(gid); p['games']=sorted(ids)
            elif op in ('add','remove'):
                # Single-list delta for voice drafts. Never rewrite the game's
                # memberships in other private lists based on a stale snapshot.
                key, gid = body.get('list'), body.get('game')
                p = by_id.get(key) if isinstance(key, str) else None
                if not p or p['kind'] != 'manual' or not isinstance(gid, str) or gid not in view['facts']:
                    raise ValueError('Unknown game or manual list')
                ids = set(p['games'])
                if (gid in ids) == (op == 'add'):
                    return view  # A no-op need not invalidate panel drafts.
                (ids.add if op == 'add' else ids.discard)(gid)
                p['games'] = sorted(ids)
            elif op in ('rename','delete','rules'):
                key = body.get('list')
                p = by_id.get(key) if isinstance(key, str) else None
                if not p: raise ValueError('Not an editable playlist')
                if op=='rename': p['name']=name
                elif op=='delete': lists.remove(p)
                elif p['kind']=='smart': p['rules']=_rules(body.get('rules'))
                else: raise ValueError('Not a smart playlist')
            else: raise ValueError('Unknown operation')
            data['revision']+=1
            self.directory.mkdir(parents=True, exist_ok=True)
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.directory, delete=False) as f:
                    tmp = Path(f.name); json.dump(data,f,separators=(',',':')); f.flush(); os.fsync(f.fileno())
                os.replace(tmp,self.path)
            finally:
                if tmp: tmp.unlink(missing_ok=True)
            return self._view(data)
