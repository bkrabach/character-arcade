import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import voice_records_import as migration


class TestVoiceRecordsImport(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.session = '0123456789ab'
        self.timestamp = '2026-11-25T07:40:00+00:00'

    def write(self, payloads, second=0):
        details = self.root / 'details'
        details.mkdir(exist_ok=True)
        path = details / f'20261125-0740{second:02d}-{self.session}.jsonl'
        records = (dict(ts=self.timestamp, session=self.session, seq=100+i,
                        event='voice.client', call_id='test-call', payload=p)
                   for i, p in enumerate(payloads, start=second*100))
        path.write_text(''.join(json.dumps(r)+'\n' for r in records), encoding='utf-8')
        return path

    def caption(self, seq, role='user', text='synthetic do not print', **fields):
        event = ('session.input_transcript.delta' if role == 'user'
                 else 'session.output_transcript.delta')
        return dict(seq=seq, kind='receive', type=event, event_type=event,
                    text=text, elapsed_ms=seq*10, omitted_chars=0) | fields

    def test_inventory_read_only_and_missing_source(self):
        self.assertFalse(migration.inventory(self.root)['details_directory_present'])
        segment = self.write([self.caption(1)])
        original = segment.read_bytes()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(migration.main(['--source-root', str(self.root)]), 0)
        self.assertNotIn('synthetic do not print', out.getvalue())
        self.assertNotIn('test-call', out.getvalue())
        self.assertEqual(json.loads(out.getvalue())['mode'], 'dry-run')
        self.assertEqual(json.loads(out.getvalue())['user_deltas'], 1)
        self.assertEqual(segment.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [self.root/'details'])

    def test_require_explicit_destination_and_apply(self):
        for args in (['--apply'], ['--destination-root', str(self.root)]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                migration.main(args)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_preserves_order_provenance_and_quality(self):
        self.write([self.caption(4, 'assistant', 'retained prefix [truncated]', omitted_chars=17),
                    dict(seq=1, kind='mic.request', character='raster')])
        self.write([dict(seq=3, kind='receive', type='response.event',
                         event_type='response.output_text.delta', text='not speech'),
                    self.caption(2), dict(seq=6, kind='end', lost_before=1)], second=1)
        summary, [batch] = migration.scan(self.root)
        self.assertEqual((summary['user_deltas'], summary['assistant_deltas']), (1, 1))
        self.assertEqual(summary['counted_omitted_chars'], 17)
        self.assertEqual(batch['coverage'], 'partial')
        self.assertEqual(batch['source_call_id'], 'test-call')
        self.assertEqual(batch['cabinet_session_id'], self.session)
        self.assertEqual(batch['character'], 'raster')
        self.assertTrue(batch['source_loss_reported'])
        self.assertTrue(batch['source_end_seen'])
        self.assertEqual(batch['trace_seq_gaps'], 1)
        user, assistant = batch['deltas']
        self.assertEqual((user['role'], user['source_seq'], user['source_ts'], user['source_elapsed_ms']),
                         ('user', 2, self.timestamp, 20))
        self.assertEqual(user['journal_seq'], 201)
        self.assertEqual(user['source_segment'], f'20261125-074001-{self.session}.jsonl')
        self.assertEqual(assistant['role'], 'assistant')
        self.assertIn('client_truncated', assistant['limits'])

    def test_duplicate_and_conflicting_sequences(self):
        self.write([self.caption(1), self.caption(1), self.caption(2)])
        self.write([self.caption(1, text='conflicting')], second=1)
        summary, [batch] = migration.scan(self.root)
        self.assertEqual(summary['duplicate_trace_events'], 1)
        self.assertEqual(summary['conflicting_trace_sequences'], 1)
        self.assertEqual(summary['calls_with_trace_gaps'], 1)
        self.assertEqual([d['source_seq'] for d in batch['deltas']], [2])

    def test_explicit_store_contract_can_repeat_without_duplicates(self):
        class TemporaryStore:
            def __init__(self):
                self.deltas = {}

            def import_legacy_call(self, batch):
                before = len(self.deltas)
                for delta in batch['deltas']:
                    key = (batch['cabinet_session_id'], batch['source_call_id'], delta['source_seq'])
                    self.deltas.setdefault(key, delta['text'])
                return len(self.deltas) - before

        self.write([self.caption(1), self.caption(2, 'assistant')])
        store = TemporaryStore()
        self.assertEqual(migration.import_retained(self.root, store)['inserted_deltas'], 2)
        self.assertEqual(migration.import_retained(self.root, store)['inserted_deltas'], 0)


if __name__ == '__main__':
    unittest.main()
