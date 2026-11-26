"""Voice records tests use private temporary databases and a synthetic PNG."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

import voice_records
from voice_records import DB_NAME, VoiceRecords


def png():
    def chunk(kind, payload):
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind+payload))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\x00\x00\x00\x00')) + chunk(b'IEND', b''))


def event(seq, role='user', text='  Star fighter 🕹️\r\n\x00 exactly.  '):
    return {'seq': seq, 'role': role, 'text': text, 'at_ms': 1764057600000 + seq}


class TestVoiceRecords(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'private # voice'
        self.store = VoiceRecords(self.root)
        self.store.open_call('call-bit', 'Bit')

    def create(self, **kwargs):
        return dict(op='create', call_id='call-bit', seq=1, title='Try co-op', **kwargs)

    def test_exact_incremental_transcript_and_close(self):
        first, second = event(1), event(2, 'assistant', 'I will take a note.\n')
        self.assertEqual(self.store.append('call-bit', [second, first, first])['inserted'], 2)
        self.assertEqual(self.store.append('call-bit', [first, second]),
                         {'call_id': 'call-bit', 'inserted': 0, 'last_seq': 2})
        reader = VoiceRecords(self.root, read_only=True)
        self.assertEqual(reader.transcript('call-bit', limit=1), [dict(first, utc='2025-11-25T08:00:00.001Z')])
        self.assertEqual(reader.transcript('call-bit', after=1)[0]['text'], second['text'])
        self.assertEqual(reader.transcript('call-bit', after=2), [])
        closed = self.store.close_call('call-bit')
        self.assertTrue(closed['closed_utc'])
        self.assertEqual(reader.calls(), [dict(closed, coverage='received_machine_captions')])
        self.store.close_call('call-bit', incomplete=True)
        self.assertEqual(reader.calls()[0]['coverage'], 'incomplete')
        self.assertEqual(self.store.open_call('call-bit', 'Bit'), closed)
        self.assertEqual(self.store.close_call('call-bit'), closed)
        self.assertEqual(self.store.append('call-bit', [second])['inserted'], 0)
        with self.assertRaisesRegex(ValueError, 'closed'):
            self.store.append('call-bit', [event(3)])
        with self.assertRaises(ValueError):
            self.store.open_call('call-bit', 'Raster')
        with self.assertRaisesRegex(ValueError, 'read-only'):
            reader.close_call('call-bit')

    def test_validation_and_quota_leave_batch_unwritten(self):
        self.store.append('call-bit', [event(1)])
        with self.assertRaisesRegex(ValueError, 'conflicting.*1'):
            self.store.append('call-bit', [event(2), event(1, text='changed')])
        with self.assertRaisesRegex(ValueError, 'quota'):
            with patch.object(voice_records, 'MAX_CALL_EVENTS', 2):
                self.store.append('call-bit', [event(2), event(3)])
        for bad in (dict(event(2), seq=True), dict(event(2), text='\ud800'), dict(event(2), role='tool')):
            with self.assertRaises(ValueError):
                self.store.append('call-bit', [event(2), bad])
        self.assertEqual(len(self.store.transcript('call-bit')), 1)
        self.assertEqual(self.store.calls()[0]['event_count'], 1)

    def test_feedback_audit_retry_and_images(self):
        create = self.create(request_id='create-a', body='Keep exact wording.\r\n')
        with self.assertRaisesRegex(LookupError, 'source'):
            self.store.feedback(create)
        self.store.append('call-bit', [event(1), event(2)])
        screen = png()
        with self.assertRaises(ValueError):
            self.store.feedback(create, screen[:-1])
        with patch.object(voice_records, 'MAX_CALL_IMAGES', 1):
            with self.assertRaisesRegex(ValueError, 'quota'):
                self.store.feedback(create, screen)
        self.assertEqual(self.store.feedback({'op': 'list'})['items'], [])
        initial = self.store.feedback(create, screen)
        self.assertEqual(initial['status'], 'open')
        self.assertEqual(initial['source'], {'call_id': 'call-bit', 'seq': 1, 'at_ms': event(1)['at_ms'],
                                            'utc': self.store.transcript('call-bit')[0]['utc']})
        fid = initial['id']
        self.store.open_call('call-raster', 'Raster')
        self.store.append('call-raster', [event(1), event(2, 'assistant')])
        update = {'op': 'update', 'call_id': 'call-raster', 'seq': 1, 'id': fid, 'status': 'resolved', 'request_id': 'u'}
        with self.assertRaisesRegex(LookupError, 'source'):
            self.store.feedback(dict(update, seq=2))
        snapshot = self.store.feedback(update)
        self.assertEqual(snapshot['body'], create['body'])
        self.assertEqual(snapshot['source']['call_id'], 'call-raster')
        attachment = self.store.feedback({'op': 'attach', 'call_id': 'call-bit', 'seq': 2, 'id': fid}, screen)
        self.assertEqual(attachment['revision'], 3)
        self.assertEqual([r['op'] for r in attachment['revisions']], ['create', 'update', 'attach'])
        self.assertEqual([r['source']['seq'] for r in attachment['revisions']], [1, 1, 2])
        self.assertEqual(self.store.feedback(create, screen), initial)
        self.assertEqual(self.store.feedback(update), snapshot)
        with self.assertRaisesRegex(ValueError, 'request_id'):
            self.store.feedback(dict(update, status='closed'))
        for image in attachment['images']:
            self.assertEqual(image['sha256'], hashlib.sha256(screen).hexdigest())
            self.assertEqual(self.store.image(image['id']), screen)
        self.assertIsNone(self.store.image('missing'))
        self.assertEqual(self.store.feedback({'op': 'get', 'id': fid}), attachment)
        self.assertEqual(self.store.feedback({'op': 'list', 'status': 'open'})['items'], [])
        self.assertEqual(self.store.feedback({'op': 'list', 'status': 'resolved'})['items'][0]['id'], fid)

    def test_concurrent_retries(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.store.append('call-bit', [event(1)]), range(8)))
            self.assertEqual(sum(r['inserted'] for r in results), 1)
            snapshots = list(pool.map(lambda _: self.store.feedback(self.create(request_id='parallel')), range(8)))
        self.assertEqual(len({item['id'] for item in snapshots}), 1)
        self.assertEqual(len(self.store.feedback({'op': 'list'})['items']), 1)

    def test_read_only_cli(self):
        self.store.append('call-bit', [event(1), event(2, 'assistant')])
        item = self.store.feedback(self.create(), png())
        db = self.root / DB_NAME
        before = db.read_bytes()
        cli = [sys.executable, voice_records.__file__, '--root', str(self.root)]
        self.assertEqual(json.loads(subprocess.check_output(cli + ['calls']))[0]['call_id'], 'call-bit')
        self.assertEqual(json.loads(subprocess.check_output(cli + ['transcript', 'call-bit', '--after', '1']))[0]['seq'], 2)
        self.assertEqual(json.loads(subprocess.check_output(cli + ['feedback-get', item['id']])), item)
        self.assertEqual(json.loads(subprocess.check_output(cli + ['feedback-list']))['items'][0]['id'], item['id'])
        self.assertEqual(subprocess.check_output(cli + ['image', item['image_id']]), png())
        self.assertEqual(db.read_bytes(), before)
        missing = self.root / 'missing'
        process = subprocess.run([*cli[:3], str(missing), 'calls'], capture_output=True)
        self.assertNotEqual(process.returncode, 0)
        self.assertFalse(missing.exists())


if __name__ == '__main__':
    unittest.main()
