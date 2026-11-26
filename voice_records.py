"""Private local voice records; the caller must enforce recording opt-out.

Use an owner-private data directory. Sequence numbers start at 1. at_ms is
UTC Unix milliseconds. All successful writes commit before returning.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4
from zlib import crc32


DB_NAME = 'voice_records.sqlite3'
STATUSES = ('open', 'in_progress', 'resolved', 'closed')
MAX_BATCH = 4096
MAX_EVENT_BYTES = 64 * 1024
MAX_CALL_EVENTS = 1_000_000
MAX_CALL_TEXT = 256 * 1024 * 1024
MAX_IMAGE_BYTES = 24 * 1024 * 1024
MAX_CALL_IMAGES = 512 * 1024 * 1024
MAX_REVISION = 1000
MAX_SEQ = 2**63 - 1
MAX_TIME = 253402300799999
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

SCHEMA = '''
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS calls (
    call_id TEXT PRIMARY KEY, character TEXT NOT NULL,
    opened_utc TEXT NOT NULL, closed_utc TEXT,
    event_count INTEGER NOT NULL DEFAULT 0,
    text_bytes INTEGER NOT NULL DEFAULT 0,
    image_bytes INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    call_id TEXT NOT NULL REFERENCES calls(call_id),
    seq INTEGER NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, at_ms INTEGER NOT NULL,
    PRIMARY KEY (call_id, seq)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY, revision INTEGER NOT NULL, status TEXT NOT NULL, updated_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS feedback_order ON feedback(updated_utc DESC,id);
CREATE TABLE IF NOT EXISTS revisions (
    id TEXT NOT NULL REFERENCES feedback(id), revision INTEGER NOT NULL, op TEXT NOT NULL,
    call_id TEXT NOT NULL, seq INTEGER NOT NULL, recorded_utc TEXT NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL,
    PRIMARY KEY(id, revision), FOREIGN KEY(call_id, seq) REFERENCES events(call_id, seq)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS images (
    image_id TEXT PRIMARY KEY, id TEXT NOT NULL, revision INTEGER NOT NULL,
    size INTEGER NOT NULL, sha256 TEXT NOT NULL, png BLOB NOT NULL,
    UNIQUE(id, revision), FOREIGN KEY(id, revision) REFERENCES revisions(id, revision)
);
CREATE TABLE IF NOT EXISTS requests (
    call_id TEXT NOT NULL REFERENCES calls(call_id), request_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
    PRIMARY KEY(call_id, request_id), FOREIGN KEY(id, revision) REFERENCES revisions(id, revision)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS legacy_calls (
    cabinet_session_id TEXT NOT NULL, source_call_id TEXT NOT NULL,
    metadata TEXT NOT NULL, PRIMARY KEY(cabinet_session_id, source_call_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS incomplete_calls (
    call_id TEXT PRIMARY KEY REFERENCES calls(call_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS legacy_events (
    cabinet_session_id TEXT NOT NULL, source_call_id TEXT NOT NULL,
    source_seq INTEGER NOT NULL, delta TEXT NOT NULL,
    PRIMARY KEY(cabinet_session_id, source_call_id, source_seq),
    FOREIGN KEY(cabinet_session_id, source_call_id) REFERENCES legacy_calls(cabinet_session_id, source_call_id)
) WITHOUT ROWID;
PRAGMA user_version = 3;
COMMIT;
'''


def _iso(value):
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _now():
    return _iso(datetime.now(timezone.utc))


def _utc(ms):
    return _iso(EPOCH + timedelta(milliseconds=ms))


def _integer(value, name, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f'{name} must be an integer between {lo} and {hi}')
    return value


def _text(value, name, size, required=False):
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f'{name} must be a string' + (' and not blank' if required else ''))
    try:
        length = len(value.encode('utf-8'))
    except UnicodeEncodeError as exc:
        raise ValueError(f'{name} must be valid UTF-8') from exc
    if length > size:
        raise ValueError(f'{name} exceeds {size} UTF-8 bytes')
    return value


def _id(value, name='call_id'):
    value = _text(value, name, 160, required=True)
    if not value.isprintable():
        raise ValueError(f'{name} must be printable')
    return value


def _png(data):
    if not isinstance(data, bytes) or not 45 <= len(data) <= MAX_IMAGE_BYTES:
        raise ValueError(f'screenshot must be PNG bytes (maximum {MAX_IMAGE_BYTES} bytes)')
    if not data.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR'):
        raise ValueError('screenshot is not a PNG')
    width, height = (int.from_bytes(data[i:i + 4], 'big') for i in (16, 20))
    if not (1 <= width <= 16384 and 1 <= height <= 16384 and width * height <= 64_000_000):
        raise ValueError('invalid screenshot dimensions')
    view, pos, found_data = memoryview(data), 8, False
    while pos + 12 <= len(data):
        size = int.from_bytes(view[pos:pos + 4], 'big')
        end = pos + 8 + size
        if end + 4 > len(data):
            break
        kind = data[pos + 4:pos + 8]
        if crc32(view[pos + 4:end]) != int.from_bytes(view[end:end + 4], 'big'):
            raise ValueError('PNG checksum mismatch')
        if kind == b'IDAT':
            found_data |= size > 0
        if kind == b'IEND':
            if size == 0 and end + 4 == len(data) and found_data:
                return sha256(data).hexdigest()
            break
        pos = end + 4
    raise ValueError('incomplete or invalid PNG screenshot')


class VoiceRecords:
    """SQLite service. Invalid input raises ValueError; absent records raise LookupError."""

    def __init__(self, root, *, read_only=False):
        self.path = Path(root).absolute() / DB_NAME
        self.read_only = read_only
        if not read_only:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        with self._connect() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version in (0, 1, 2) and not read_only:
                db.executescript(SCHEMA)
            elif version not in (2, 3):
                raise ValueError(f'unsupported voice records database schema: {version}')

    @contextmanager
    def _connect(self):
        mode = 'ro' if self.read_only else 'rw'
        db = sqlite3.connect(self.path.as_uri() + '?mode=' + mode, uri=True,
                             isolation_level=None, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            if not self.read_only:
                db.execute('PRAGMA synchronous=FULL')
            yield db
        finally:
            db.close()

    @contextmanager
    def _transaction(self, write=False):
        if write and self.read_only:
            raise ValueError('voice records are read-only')
        with self._connect() as db, db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    @staticmethod
    def _call(db, cid):
        call = db.execute('SELECT * FROM calls WHERE call_id=?', (cid,)).fetchone()
        if call is None:
            raise LookupError('voice call not found')
        return call

    @staticmethod
    def _summary(call):
        return {key: call[key] for key in ('call_id', 'character', 'opened_utc', 'closed_utc', 'event_count')}

    def open_call(self, cid, character):
        cid, character = _id(cid), _text(character, 'character', 160, required=True)
        with self._transaction(write=True) as db:
            db.execute('INSERT OR IGNORE INTO calls(call_id,character,opened_utc) VALUES(?,?,?)',
                       (cid, character, _now()))
            call = self._call(db, cid)
            if call['character'] != character:
                raise ValueError('call_id already belongs to another character')
            return self._summary(call)

    def append(self, cid, events):
        """Atomically append a batch. Existing exact events, even on a closed call, are no-ops."""
        cid = _id(cid)
        if not isinstance(events, list) or len(events) > MAX_BATCH:
            raise ValueError(f'events must be a list of at most {MAX_BATCH} entries')
        batch = {}
        for event in events:
            if not isinstance(event, dict) or set(event) != {'seq', 'role', 'text', 'at_ms'}:
                raise ValueError('event must contain seq, role, text and at_ms')
            seq = _integer(event['seq'], 'seq', 1, MAX_SEQ)
            role = event['role']
            if role not in ('user', 'assistant'):
                raise ValueError('event role must be user or assistant')
            fields = (role, _text(event['text'], 'text', MAX_EVENT_BYTES),
                      _integer(event['at_ms'], 'at_ms', 0, MAX_TIME))
            if batch.setdefault(seq, fields) != fields:
                raise ValueError(f'conflicting transcript event at sequence {seq}')
        with self._transaction(write=True) as db:
            call = self._call(db, cid)
            new, nbytes = [], 0
            for seq, fields in batch.items():
                existing = db.execute('SELECT role,text,at_ms FROM events WHERE call_id=? AND seq=?',
                                      (cid, seq)).fetchone()
                if existing is None:
                    new.append((cid, seq, *fields))
                    nbytes += len(fields[1].encode('utf-8'))
                elif tuple(existing) != fields:
                    raise ValueError(f'conflicting transcript event at sequence {seq}')
            if new and call['closed_utc'] is not None:
                raise ValueError('call is closed; new transcript events are not accepted')
            if new and (call['event_count'] + len(new) > MAX_CALL_EVENTS or call['text_bytes'] + nbytes > MAX_CALL_TEXT):
                raise ValueError('call transcript quota exceeded; batch not recorded')
            if new:
                db.executemany('INSERT INTO events(call_id,seq,role,text,at_ms) VALUES(?,?,?,?,?)', new)
                db.execute('UPDATE calls SET event_count=event_count+?,text_bytes=text_bytes+? WHERE call_id=?',
                           (len(new), nbytes, cid))
            last = db.execute('SELECT MAX(seq) FROM events WHERE call_id=?', (cid,)).fetchone()[0]
            return {'call_id': cid, 'inserted': len(new), 'last_seq': last or 0}

    def close_call(self, cid, *, incomplete=False):
        """Close only after flushing the transcript producer's queue."""
        cid = _id(cid)
        if type(incomplete) is not bool:
            raise ValueError('incomplete must be boolean')
        with self._transaction(write=True) as db:
            self._call(db, cid)
            if incomplete:
                db.execute('INSERT OR IGNORE INTO incomplete_calls VALUES(?)', (cid,))
            db.execute('UPDATE calls SET closed_utc=? WHERE call_id=? AND closed_utc IS NULL', (_now(), cid))
            return self._summary(self._call(db, cid))

    def calls(self):
        with self._transaction() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            flagged = {r[0] for r in db.execute('SELECT call_id FROM incomplete_calls')} if version >= 3 else set()
            return [dict(self._summary(call), coverage=('incomplete' if call['call_id'] in flagged else
                         'unclosed' if not call['closed_utc'] else 'received_machine_captions'))
                    for call in db.execute('SELECT * FROM calls ORDER BY opened_utc DESC,call_id')]

    def transcript(self, cid, after=0, limit=200):
        """Read committed events in sequence order. after is an exclusive cursor."""
        cid = _id(cid)
        after, limit = _integer(after, 'after', 0, MAX_SEQ), _integer(limit, 'limit', 1, 1000)
        with self._transaction() as db:
            self._call(db, cid)
            return [dict(row, utc=_utc(row['at_ms'])) for row in db.execute(
                'SELECT seq,role,text,at_ms FROM events WHERE call_id=? AND seq>? ORDER BY seq LIMIT ?',
                (cid, after, limit))]

    @staticmethod
    def _feedback_item(db, fid, revision=None, *, history=True):
        if revision is None:
            row = db.execute('SELECT revision FROM feedback WHERE id=?', (fid,)).fetchone()
            if row is None:
                raise LookupError('feedback item not found')
            revision = row['revision']
        comparison = '<=' if history else '='
        rows = db.execute(f'''SELECT r.*, e.at_ms, i.image_id, i.size, i.sha256
            FROM revisions r JOIN events e ON r.call_id=e.call_id AND r.seq=e.seq
            LEFT JOIN images i ON i.id=r.id AND i.revision=r.revision
            WHERE r.id=? AND r.revision{comparison}? ORDER BY r.revision''', (fid, revision))
        audit, images = [], []
        for row in rows:
            source = {key: row[key] for key in ('call_id', 'seq', 'at_ms')}
            source['utc'] = _utc(row['at_ms'])
            entry = {key: row[key] for key in ('revision', 'op', 'recorded_utc', 'title', 'body', 'status')}
            entry['source'] = source
            if row['image_id'] is not None:
                entry['image_id'] = row['image_id']
                images.append({'id': row['image_id'], 'size': row['size'], 'sha256': row['sha256'],
                               'revision': row['revision'], 'source': source})
            audit.append(entry)
        item = dict(audit[-1], id=fid)
        if history:
            item.update(revisions=audit, images=images)
        return item

    def feedback(self, body, screenshot=None):
        """Read a snapshot or list; writes require call_id, seq of a committed event.

        Optional request_id deduplicates writes per call and replays the original
        result. Use a later call/seq to record a follow-up to an existing item.
        """
        if not isinstance(body, dict):
            raise ValueError('feedback body must be an object')
        op = body.get('op')
        fields = {'create': ('title', 'body', 'status', 'request_id'),
                  'update': ('id', 'title', 'body', 'status', 'request_id'),
                  'attach': ('id', 'request_id'), 'get': ('id',), 'list': ('status', 'offset', 'limit')}
        if not isinstance(op, str) or op not in fields:
            raise ValueError('invalid feedback operation')
        if set(body) - {'op', 'call_id', 'seq', *fields[op]}:
            raise ValueError('unexpected fields for feedback operation')
        if screenshot is not None and op not in ('create', 'attach'):
            raise ValueError('screenshot is supported only on create and attach')
        if op == 'attach' and screenshot is None:
            raise ValueError('attach requires a PNG screenshot')
        if 'status' in body and body['status'] not in STATUSES:
            raise ValueError('status must be open, in_progress, resolved or closed')
        fid = _id(body.get('id'), 'id') if op in ('get', 'update', 'attach') else None
        if op == 'get':
            with self._transaction() as db:
                return self._feedback_item(db, fid)
        if op == 'list':
            return self._list_feedback(body)
        cid, seq = _id(body.get('call_id')), _integer(body.get('seq'), 'seq', 1, MAX_SEQ)
        request = _id(body['request_id'], 'request_id') if 'request_id' in body else None
        if op == 'create' or 'title' in body:
            _text(body.get('title'), 'title', 512, required=True)
        if 'body' in body:
            _text(body['body'], 'body', 32 * 1024)
        if op == 'update' and not {'title', 'body', 'status'}.intersection(body):
            raise ValueError('update requires title, body or status')
        digest = _png(screenshot) if screenshot is not None else None
        fingerprint = sha256(json.dumps([body, digest], sort_keys=True).encode()).hexdigest() if request else None
        with self._transaction(write=True) as db:
            call = self._call(db, cid)
            if request:
                prior = db.execute('SELECT * FROM requests WHERE call_id=? AND request_id=?', (cid, request)).fetchone()
                if prior is not None:
                    if prior['fingerprint'] != fingerprint:
                        raise ValueError('request_id already used for a different feedback mutation')
                    return self._feedback_item(db, prior['id'], prior['revision'])
            if db.execute("SELECT 1 FROM events WHERE call_id=? AND seq=? AND role='user'", (cid, seq)).fetchone() is None:
                raise LookupError('feedback source transcript event not found')
            if screenshot is not None and call['image_bytes'] + len(screenshot) > MAX_CALL_IMAGES:
                raise ValueError('call image quota exceeded; mutation not recorded')
            now = _now()
            if op == 'create':
                fid, revision = uuid4().hex, 1
                title, content, status = body['title'], body.get('body', ''), body.get('status', 'open')
                db.execute('INSERT INTO feedback VALUES(?,?,?,?)', (fid, revision, status, now))
            else:
                old = self._feedback_item(db, fid, history=False)
                revision = old['revision'] + 1
                if revision > MAX_REVISION:
                    raise ValueError('feedback revision quota exceeded')
                title, content, status = (body.get(key, old[key]) for key in ('title', 'body', 'status'))
                db.execute('UPDATE feedback SET revision=?,status=?,updated_utc=? WHERE id=?', (revision, status, now, fid))
            db.execute('INSERT INTO revisions VALUES(?,?,?,?,?,?,?,?,?)',
                       (fid, revision, op, cid, seq, now, title, content, status))
            if screenshot is not None:
                db.execute('INSERT INTO images VALUES(?,?,?,?,?,?)',
                           (uuid4().hex, fid, revision, len(screenshot), digest, screenshot))
                db.execute('UPDATE calls SET image_bytes=image_bytes+? WHERE call_id=?', (len(screenshot), cid))
            if request:
                db.execute('INSERT INTO requests VALUES(?,?,?,?,?)', (cid, request, fingerprint, fid, revision))
            return self._feedback_item(db, fid, revision)

    def _list_feedback(self, query):
        offset = _integer(query.get('offset', 0), 'offset', 0, MAX_SEQ)
        limit = _integer(query.get('limit', 50), 'limit', 1, 1000)
        where, params = ('WHERE status=?', (query['status'],)) if 'status' in query else ('', ())
        with self._transaction() as db:
            rows = db.execute(f'SELECT id,revision FROM feedback {where} ORDER BY updated_utc DESC,id LIMIT ? OFFSET ?',
                              (*params, limit + 1, offset)).fetchall()
            return {'items': [self._feedback_item(db, row['id'], row['revision'], history=False) for row in rows[:limit]],
                    'next_offset': offset + limit if len(rows) > limit else None}

    def import_legacy_call(self, batch):
        """Keep diagnostic captions and provenance separate from new call transcripts."""
        meta = dict(batch)
        events = meta.pop('deltas')
        sid = _id(meta['cabinet_session_id']); cid = _id(meta['source_call_id'])
        if meta.get('coverage') != 'partial':
            raise ValueError('legacy coverage must be partial')
        with self._transaction(write=True) as db:
            db.execute('INSERT OR IGNORE INTO legacy_calls VALUES(?,?,?)', (sid, cid, json.dumps(meta)))
            return db.executemany('INSERT OR IGNORE INTO legacy_events VALUES(?,?,?,?)',
                                  ((sid, cid, e['source_seq'], json.dumps(e)) for e in events)).rowcount

    def legacy_calls(self):
        with self._transaction() as db:
            return [dict(json.loads(row['metadata']), event_count=row['event_count']) for row in db.execute(
                'SELECT metadata, (SELECT COUNT(*) FROM legacy_events e WHERE e.cabinet_session_id=c.cabinet_session_id AND e.source_call_id=c.source_call_id) event_count FROM legacy_calls c ORDER BY source_call_id')]

    def legacy_transcript(self, cid, after=0, limit=200):
        cid = _id(cid)
        after, limit = _integer(after, 'after', 0, MAX_SEQ), _integer(limit, 'limit', 1, 1000)
        with self._transaction() as db:
            matches = db.execute('SELECT * FROM legacy_calls WHERE source_call_id=?', (cid,)).fetchall()
            if len(matches) != 1:
                raise LookupError('legacy call not found or ambiguous')
            row = matches[0]
            return dict(json.loads(row['metadata']), events=[json.loads(e['delta']) for e in db.execute(
                'SELECT delta FROM legacy_events WHERE cabinet_session_id=? AND source_call_id=? AND source_seq>? ORDER BY source_seq LIMIT ?',
                (row['cabinet_session_id'], cid, after, limit))])

    def image(self, image_id):
        image_id = _id(image_id, 'image_id')
        with self._transaction() as db:
            row = db.execute('SELECT png FROM images WHERE image_id=?', (image_id,)).fetchone()
            return row['png'] if row is not None else None


def main(argv=None):
    parser = argparse.ArgumentParser(description='Read private voice records (JSON; raw PNG for image).')
    parser.add_argument('--root', required=True, help='Directory containing the voice records database')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('calls')
    commands.add_parser('legacy-calls')
    legacy = commands.add_parser('legacy-transcript')
    legacy.add_argument('call_id')
    legacy.add_argument('--after', type=int, default=0)
    legacy.add_argument('--limit', type=int, default=200)
    transcript = commands.add_parser('transcript')
    transcript.add_argument('call_id')
    transcript.add_argument('--after', type=int, default=0)
    transcript.add_argument('--limit', type=int, default=200)
    listing = commands.add_parser('feedback-list')
    listing.add_argument('--status', choices=STATUSES)
    listing.add_argument('--offset', type=int, default=0)
    listing.add_argument('--limit', type=int, default=50)
    commands.add_parser('feedback-get').add_argument('id')
    commands.add_parser('image').add_argument('id', help='Write raw PNG bytes to standard output')
    args = parser.parse_args(argv)
    try:
        records = VoiceRecords(args.root, read_only=True)
        if args.command == 'image':
            png = records.image(args.id)
            if png is None:
                raise LookupError('screenshot not found')
            sys.stdout.buffer.write(png)
            return 0
        if args.command == 'calls':
            result = records.calls()
        elif args.command == 'legacy-calls':
            result = records.legacy_calls()
        elif args.command == 'legacy-transcript':
            result = records.legacy_transcript(args.call_id, args.after, args.limit)
        elif args.command == 'transcript':
            result = records.transcript(args.call_id, args.after, args.limit)
        elif args.command == 'feedback-get':
            result = records.feedback({'op': 'get', 'id': args.id})
        else:
            query = {'op': 'list', 'offset': args.offset, 'limit': args.limit}
            if args.status is not None:
                query['status'] = args.status
            result = records.feedback(query)
        print(json.dumps(result))
        return 0
    except (LookupError, ValueError, sqlite3.Error, OSError) as exc:
        print(f'voice records: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
