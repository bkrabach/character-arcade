"""Small local-only cabinet settings. Never persists microphone grants or call data."""
import json
import os
import re
import tempfile
import threading
from pathlib import Path

DEFAULTS = dict(voiceMode='unset', keepInGame=False, shareHandoff=False, shareContinuity=False, startup='first',
                scope='all', attract='off', layout='auto', lastGame='', lastPlaylist='', volume=75)
OPTIONS = dict(voiceMode=('unset','recorded','diagnostic', 'private'), startup=('first', 'last', 'random'),
               scope=('all', 'last'), attract=('off', 'browse', 'video'), layout=('auto', 'focus', 'tiles', 'wheel'))


def validate(patch):
    if not isinstance(patch, dict) or patch.keys() - DEFAULTS.keys():
        raise ValueError('Unknown preference')
    for key, value in patch.items():
        if key in OPTIONS:
            ok = value in OPTIONS[key]
        elif key in ('keepInGame', 'shareHandoff', 'shareContinuity'):
            ok = type(value) is bool
        elif key == 'volume':
            ok = type(value) is int and 0 <= value <= 100
        else:
            ok = isinstance(value, str) and re.fullmatch('[a-zA-Z0-9_-]{0,100}', value)
        if not ok:
            raise ValueError('Invalid preference')
    return patch


class Preferences:
    def __init__(self, root):
        self.path = Path(root).resolve() / 'preferences-v1.json'
        self.lock = threading.RLock()

    def load(self):
        with self.lock:
            if self.path.resolve() != self.path:
                raise OSError('Linked preferences file')
            try:
                if self.path.stat().st_size > 8192:
                    raise ValueError('Oversized file')
                data = validate(json.loads(self.path.read_text(encoding='utf-8')))
            except (FileNotFoundError, ValueError, RecursionError):
                data = {}
            return {**DEFAULTS, **data}

    def update(self, patch):
        validate(patch)
        with self.lock:
            merged = {**self.load(), **patch}
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix='.prefs-')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(merged, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.path)
            finally:
                Path(tmp).unlink(missing_ok=True)
            return merged
