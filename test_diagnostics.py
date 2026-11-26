import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import time
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import diagnostics as d


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.root = Path(tmp.name)

    def journal(self):
        j = d.Journal(self.root); self.addCleanup(j.close); return j

    def cli(self,*args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.assertEqual(d.main(['--data-dir',str(self.root),*args]),0)
        return out.getvalue()

    def test_timeline_and_summary(self):
        j=self.journal(); j.log('launch',id='pacman',text='not metadata'); self.assertTrue(j.capture('model.request',{'input':'Try Pac-Man'},call_id='abc-123')); j.close()
        records=[json.loads(line) for line in self.cli('--hours','1','--last','1','--timeline').splitlines()]
        self.assertEqual([r['event'] for r in records],['session.start','launch','model.request','session.end'])
        self.assertEqual(records[2]['call_id'],'abc-123'); self.assertNotIn('not metadata',str(records))
        self.assertEqual(records[2]['payload']['input'],'Try Pac-Man'); self.assertNotIn('Try Pac-Man',self.cli())

    def test_scrubs_nested_and_encoded_material(self):
        j=self.journal(); key='opaque-canary'; forbidden='DO_NOT_RETAIN'
        with patch.dict(os.environ,{'OPENAI_API_KEY':key}):
            payload={'params':json.dumps({'Authorization':forbidden,'normal':key,'headers':{'X-Debug':forbidden}}),
                     'arguments':json.dumps({'client_secret':forbidden,'game':'Joust'}),'audio':{'data':forbidden},'offer':'v=0\r\nm=audio '+forbidden,
                     'odd':'Bearer '+forbidden,'content':[{'type':'response.output_audio.delta','delta':forbidden}],
                     'opaque':'sk-proj-'+forbidden,'unparsed':{'arguments':'{"password": "'+forbidden}, 'binary':b'123'}
            self.assertTrue(j.capture('tool.call',payload,call_id=key)); j.log('select',id=key)
        output=self.cli('--timeline'); self.assertNotIn(key,output); self.assertNotIn(forbidden,output); self.assertIn('Joust',output); self.assertIn('redacted',output)

    def test_limits_and_drop_visibility(self):
        j=self.journal(); self.assertTrue(j.capture('bounded',{'long':'x '*40000,'many':['ok']*500}))
        with patch('diagnostics.os.open',side_effect=OSError): self.assertFalse(j.capture('failed',{}))
        self.assertTrue(j.capture('recovered',{})); records=list(d.rows(j.parts[True][0]))
        self.assertEqual(records[-1]['dropped_before'],1); self.assertGreater(records[0]['limits']['truncated'],0)
        self.assertLessEqual(len(records[0]['payload']['many']),128)

    def test_rotation_and_cap(self):
        with patch.multiple(d,SEGMENT_BYTES=700,TOTAL_BYTES=3600):
            j=self.journal()
            for i in range(35): self.assertTrue(j.capture('tool.result',{'index':i,'data':'some useful text '*15}))
            j.close(); sizes=[s.st_size for _,s,_,_ in d._files(self.root)]
            self.assertLessEqual(sum(sizes),3600); self.assertLessEqual(max(sizes),700)
            self.assertGreater(len(sizes),1); timeline=self.cli('--timeline'); self.assertIn('evicted',timeline); self.assertIn('"index": 34',timeline)

    def test_cleanup_legacy_and_details_even_with_recent_mtime(self):
        for sub in ('sessions','details'):
            p=self.root/sub; p.mkdir(); (p/'20000101-000000-abcdef123456.jsonl').write_text('old')
            (p/'unrelated.jsonl').write_text('untouched')
        result=json.loads(self.cli('--cleanup-only')); self.assertEqual(result['expired'],2)
        self.assertEqual(sorted(p.name for p in self.root.rglob('*') if p.is_file()),['unrelated.jsonl']*2)
        self.assertEqual(json.loads(self.cli('--cleanup-only'))['expired'],0)

    def test_open_session_age_rolls(self):
        j=self.journal(); j.capture('before',{}); part=j.parts[True]
        j.parts[True]=(part[0],time.time()-d.SEGMENT_AGE-1,*part[2:]); j.capture('after',{})
        self.assertNotEqual(part[0],j.parts[True][0]); self.assertTrue(part[0].exists())

    def test_cleanup_preview_and_allowlisted_logs_preserve_audit(self):
        old = time.time()-d.RETENTION-120
        paths=[]
        for name in ('launcher/20000101-000000-1.log','mame-isolated/mame-previous.log','panel/LEDBlinky/LEDBlinky.log',
                     'launcher/custom.log','mame-isolated/mame-current.cfg','library-audit-v1.json','preferences-v1.json'):
            path=self.root/name; path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text('fixture'); os.utime(path,(old,old)); paths.append(path)
        preview = json.loads(self.cli('--cleanup-preview'))
        self.assertEqual((preview['expired'], preview['deferred_auxiliary']), (2, 1))
        self.assertTrue(all(p.exists() for p in paths))
        swept = json.loads(self.cli('--cleanup-only'))
        self.assertEqual((swept['expired'], swept['deferred_auxiliary']), (2, 1))
        self.assertFalse(any(p.exists() for p in paths[:2]))
        self.assertTrue(all(p.read_text()=='fixture' for p in paths[2:]))

    def test_redirected_auxiliary_ancestor_fails_before_deletion(self):
        sessions = self.root/'sessions'; sessions.mkdir()
        expired = sessions/'20000101-000000-abcdef123456.jsonl'; expired.write_text('old')
        target = self.root/'unmanaged'; target.mkdir()
        try: (self.root/'panel').symlink_to(target,target_is_directory=True)
        except OSError as e: self.skipTest('symlink creation unavailable: '+str(e))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(d.main(['--data-dir',str(self.root),'--cleanup-only']),1)
        self.assertIn('cleanup refused',err.getvalue())
        self.assertTrue(expired.exists())

    def test_scheduled_cleanup_caps_only_launcher_logs(self):
        now = time.time()
        recent = time.strftime('%Y%m%d-%H%M%S', time.localtime(now-60))
        files = {}
        for name, size, modified in (
            ('launcher/20000101-000000-1.log', 7, now-d.RETENTION-1),
            (f'launcher/{recent}-2.log', 7, now-180),
            (f'launcher/{recent}-3.log', 7, now-120),
            (f'launcher/{recent}-4.log', 7, now-60),
            (f'sessions/{recent}-abcdef123456.jsonl', 20, now-60),
            ('mame-isolated/mame-last.log', 20, now-60),
            ('panel/LEDBlinky/LEDBlinky.log', 20, now-60),
            ('launcher/voice-records.sqlite3', 30, now-d.RETENTION-1),
            ('launcher/voice-records.sqlite3-wal', 30, now-d.RETENTION-1),
            ('director/turns/turn-abcdefgh/history.sqlite3', 30, now-d.RETENTION-1),
            ('browser/main/History', 30, now-d.RETENTION-1),
        ):
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x'*size)
            os.utime(path, (modified, modified))
            files[name] = (path, size)
        with patch.object(d, 'LAUNCHER_TOTAL_BYTES', 14):
            self.assertEqual(d.cleanup(self.root)['evicted'], 0)
            preview = json.loads(self.cli('--cleanup-preview'))
            self.assertEqual((preview['expired'], preview['evicted']), (1, 1))
            self.assertTrue(all(path.exists() for path, _ in files.values()))
            result = json.loads(self.cli('--cleanup-only'))
            self.assertEqual(result, dict(preview, preview=False))
            self.assertEqual(result['auxiliary_bytes_remaining'], 54)
            self.assertEqual(result['launcher_bytes_remaining'], 14)
            self.assertEqual(result['bytes_remaining'], 20)
            for name, (path, size) in files.items():
                if name in ('launcher/20000101-000000-1.log', f'launcher/{recent}-2.log'):
                    self.assertFalse(path.exists(), name)
                else:
                    self.assertEqual(path.read_bytes(), b'x'*size, name)
            again = json.loads(self.cli('--cleanup-only'))
            self.assertEqual((again['expired'], again['evicted']), (0, 0))

    def test_sleep_length_timestamp_jump_expires_only_owned_logs(self):
        now = time.time()
        recent = time.strftime('%Y%m%d-%H%M%S', time.localtime(now))
        log = self.root/'launcher'/f'{recent}-1.log'
        log.parent.mkdir()
        log.write_text('last diagnostic before interruption')
        scratch = self.root/'browser'/'main'/'History'
        scratch.parent.mkdir(parents=True)
        scratch.write_text('out of scope')
        home = self.root/'afterhours-cabinet-deadbeef'/'ready'
        home.parent.mkdir(); home.write_text('http://127.0.0.1:43827')
        os.utime(home, (now-d.RETENTION,)*2)
        os.utime(log, (now, now))
        with patch('diagnostics.time.time', return_value=now+d.RETENTION-1):
            self.assertEqual(json.loads(self.cli('--cleanup-only'))['expired'], 0)
        with patch('diagnostics.time.time', return_value=now+d.RETENTION+1):
            self.assertEqual(json.loads(self.cli('--cleanup-only'))['expired'], 1)
        self.assertFalse(log.exists())
        self.assertEqual(scratch.read_text(), 'out of scope')
        self.assertTrue(home.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows cross-process sweep slot')
    def test_missed_sweep_catches_up_after_busy_process_exits(self):
        import sys
        log = self.root/'launcher'/'20000101-000000-1.log'
        log.parent.mkdir(); log.write_text('stale on simulated wake')
        now = time.time(); os.utime(log, (now, now))
        started, release = self.root/'started', self.root/'release'
        script = '''
from pathlib import Path
import os, sys, time
from diagnostics import _sweep_slot
root = Path(sys.argv[1])
with _sweep_slot(root) as acquired:
    assert acquired
    (root/'started').touch()
    until = time.monotonic()+15
    while not (root/'release').exists() and time.monotonic() < until:
        time.sleep(.02)
    os._exit(19)
'''
        child = subprocess.Popen([sys.executable, '-B', '-c', script, str(self.root)],
                                 cwd=Path(__file__).resolve().parent)
        try:
            deadline = time.monotonic()+10
            while not started.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(started.exists())
            with patch('diagnostics.time.time', return_value=now+d.RETENTION+1):
                self.assertEqual(json.loads(self.cli('--cleanup-only')), dict(status='busy', preview=False))
                self.assertEqual(json.loads(self.cli('--cleanup-preview')), dict(status='busy', preview=True))
                self.assertTrue(log.exists())
            release.touch()
            self.assertEqual(child.wait(timeout=10), 19)
            with patch('diagnostics.time.time', return_value=now+d.RETENTION+1):
                self.assertEqual(json.loads(self.cli('--cleanup-preview'))['expired'], 1)
                self.assertTrue(log.exists())
                self.assertEqual(json.loads(self.cli('--cleanup-only'))['expired'], 1)
                self.assertFalse(log.exists())
        finally:
            if child.poll() is None:
                child.kill(); child.wait()

    @unittest.skipUnless(os.name == 'nt', 'Windows open-file sharing fixture')
    def test_current_segments_survive_sleep_until_rotation_or_close(self):
        j = self.journal(); j.capture('capture.before_sleep', {})
        current = j._current_paths()
        session, detail = j.parts[False][0], j.parts[True][0]
        wake = time.time()+d.RETENTION+1
        with patch('diagnostics.time.time', return_value=wake):
            preview = d.cleanup(self.root, auxiliary=True, preview=True)
            sweep = d.cleanup(self.root, auxiliary=True)
            self.assertEqual((preview['expired'], preview['errors']), (0, 2))
            self.assertEqual(sweep, dict(preview, preview=False))
            self.assertTrue(all(p.exists() for p in current))
            self.assertTrue(j.capture('capture.after_sleep', {}))
            self.assertFalse(detail.exists())
            self.assertTrue(session.exists())
            j.close()
            self.assertTrue(any(row['event'] == 'capture.after_sleep'
                                for row in d.rows(j.parts[True][0])))
            self.assertGreaterEqual(d.cleanup(self.root)['expired'], 1)

    @unittest.skipUnless(os.name == 'nt', 'Windows process-exit fixture')
    def test_process_exit_releases_pins_without_session_end(self):
        import sys
        child = subprocess.Popen([sys.executable, '-B', '-c',
            'import os,sys; from diagnostics import Journal; '
            'j=Journal(sys.argv[1]); assert j.capture("fixture", {}); os._exit(17)',
            str(self.root)], cwd=Path(__file__).resolve().parent)
        try:
            self.assertEqual(child.wait(timeout=15), 17)
        finally:
            if child.poll() is None:
                child.kill(); child.wait()
        segments = list(d._files(self.root))
        self.assertEqual(len(segments), 2)
        self.assertFalse(any(row['event'] == 'session.end' for p, *_ in segments for row in d.rows(p)))
        with patch('diagnostics.time.time', return_value=time.time()+d.RETENTION+1):
            result = json.loads(self.cli('--cleanup-only'))
        self.assertEqual((result['expired'], result['errors']), (2, 0))

    def test_replaced_launcher_candidate_is_not_removed(self):
        log = self.root/'launcher'/'20000101-000000-1.log'
        log.parent.mkdir(); log.write_text('old')
        past = time.time()-d.RETENTION-120
        os.utime(log, (past, past))
        snapshot = list(d._auxiliary_files(self.root))
        log.rename(log.with_suffix('.saved'))
        log.write_text('replacement'); os.utime(log, (past, past))
        with patch.object(d, '_auxiliary_files', return_value=iter(snapshot)):
            self.assertEqual(d.cleanup(self.root, auxiliary=True)['expired'], 0)
        self.assertEqual(log.read_text(), 'replacement')

    @unittest.skipUnless(os.name == 'nt', 'Windows ready-home recovery')
    def test_ready_recovery_skips_unmarked_and_unrecognized_homes(self):
        base = self.root/d.READY_AREA
        unmarked, unknown = (base/('run-'+c*32) for c in ('a', 'b'))
        past = time.time()-d.RETENTION-120
        for home in (unmarked, unknown):
            home.mkdir(parents=True)
            (home/'ready').write_text('fixture')
        (unknown/d.READY_MARKER).touch()
        (unknown/'voice-records.sqlite3').write_bytes(b'fixture evidence')
        for home in (unmarked, unknown):
            os.utime(home, (past, past))
        result = json.loads(self.cli('--cleanup-only'))
        self.assertEqual((result['ready_homes_expired'], result['ready_homes_deferred']), (0, 2))
        self.assertTrue(all((home/'ready').exists() for home in (unmarked, unknown)))
        self.assertEqual((unknown/'voice-records.sqlite3').read_bytes(), b'fixture evidence')

    def test_cleanup_preserves_committed_voice_evidence_without_call_closure(self):
        from test_voice_records import event, png
        from voice_records import VoiceRecords

        store = VoiceRecords(self.root)
        store.open_call('fixture-call', 'Bit')
        events = [event(1), event(2, 'assistant', 'I saved the feedback.')]
        store.append('fixture-call', events)
        screen = png()
        feedback = store.feedback(dict(op='create', call_id='fixture-call', seq=1,
                                       title='Retain this feedback'), screen)
        db = store.path
        before = db.read_bytes()
        old = time.time()-d.RETENTION-120
        os.utime(db, (old, old))
        logs = self.root/'launcher'; logs.mkdir()
        log = logs/'20000101-000000-1.log'; log.write_text('abandoned launcher log')
        os.utime(log, (old, old))
        # No close_call: reopen the store as an offline reader after the sweep.
        self.assertEqual(json.loads(self.cli('--cleanup-only'))['expired'], 1)
        self.assertEqual(db.read_bytes(), before)
        reader = VoiceRecords(self.root, read_only=True)
        self.assertIsNone(reader.calls()[0]['closed_utc'])
        self.assertEqual([(row['role'], row['text']) for row in reader.transcript('fixture-call')],
                         [(row['role'], row['text']) for row in events])
        self.assertEqual(reader.feedback({'op': 'get', 'id': feedback['id']})['source']['seq'], 1)
        self.assertEqual(reader.image(feedback['image_id']), screen)

    @unittest.skipUnless(os.name == 'nt', 'Windows open-file sharing fixture')
    def test_open_launcher_log_is_preserved_and_failure_reported(self):
        directory = self.root/'launcher'; directory.mkdir()
        log = directory/'20000101-000000-1.log'
        with log.open('xb') as active, patch.object(d, 'LAUNCHER_TOTAL_BYTES', 1):
            active.write(b'active diagnostic'); active.flush()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(d.main(['--data-dir', str(self.root), '--cleanup-only']), 1)
            result = json.loads(out.getvalue())
            self.assertEqual((result['evicted'], result['errors']), (0, 1))
            self.assertEqual(result['launcher_bytes_remaining'], len(b'active diagnostic'))
            self.assertTrue(log.exists())

    def test_skip_hardlinked_auxiliary_log(self):
        launcher=self.root/'launcher'; launcher.mkdir()
        unrelated=self.root/'unrelated'; unrelated.write_text('untouched')
        old=time.time()-d.RETENTION-120; os.utime(unrelated,(old,old))
        link=launcher/'20000101-000000-2.log'
        try: os.link(unrelated,link)
        except OSError as e: self.skipTest('hard link unavailable: '+str(e))
        self.assertEqual(json.loads(self.cli('--cleanup-only'))['expired'],0)
        self.assertTrue(link.exists()); self.assertEqual(unrelated.read_text(),'untouched')

    @unittest.skipUnless(os.name == 'nt','native NTFS junction fixture')
    def test_native_windows_junction_is_not_traversed(self):
        sessions = self.root/'sessions'; sessions.mkdir()
        expired = sessions/'20000101-000000-abcdef123456.jsonl'; expired.write_text('old')
        target=self.root/'outside'; target.mkdir()
        old=target/'20000101-000000-1.log'; old.write_text('leave it')
        past=time.time()-d.RETENTION-120; os.utime(old,(past,past))
        link=self.root/'launcher'
        proc=subprocess.run(['cmd.exe','/d','/c','mklink','/J',str(link),str(target)],capture_output=True)
        if proc.returncode: self.skipTest('NTFS junction fixture unavailable')
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(d.main(['--data-dir',str(self.root),'--cleanup-only']),1)
            self.assertEqual(old.read_text(),'leave it')
            self.assertTrue(expired.exists())
        finally:
            link.rmdir()

    @unittest.skipUnless(os.name == 'nt', 'native NTFS junction fixture')
    def test_native_windows_parent_redirect_after_enumeration_is_refused(self):
        launcher = self.root/'launcher'; launcher.mkdir()
        old = launcher/'20000101-000000-1.log'; old.write_text('fixture')
        past = time.time()-d.RETENTION-120; os.utime(old, (past, past))
        candidates = list(d._auxiliary_files(self.root))
        target = self.root/'moved'; launcher.rename(target)
        # Same file ID and metadata under the original name through a junction.
        proc = subprocess.run(['cmd.exe','/d','/c','mklink','/J',str(launcher),str(target)],
                              capture_output=True)
        if proc.returncode: self.skipTest('NTFS junction fixture unavailable')
        try:
            with patch.object(d, '_auxiliary_files', return_value=iter(candidates)):
                result = d.cleanup(self.root, auxiliary=True)
            self.assertEqual((result['expired'], result['errors']), (0, 1))
            self.assertEqual((target/old.name).read_text(), 'fixture')
        finally:
            launcher.rmdir()

    def test_windows_reparse_points_rejected_independent_of_type(self):
        import stat
        from types import SimpleNamespace
        for mode in (stat.S_IFDIR,stat.S_IFREG):
            self.assertTrue(d._linked(SimpleNamespace(st_mode=mode,st_file_attributes=0x400)))

    def test_audio_chunk_named_by_event(self):
        j=self.journal(); j.capture('response.output_audio.delta',{'delta':'QUJD'})
        self.assertNotIn('QUJD',self.cli('--timeline'))

    def test_refuses_linked_file_and_redirected_directory(self):
        p=self.root/'sessions'; p.mkdir(); external=self.root/'elsewhere'; external.mkdir()
        target=external/'untouched'; target.write_text('private')
        link=p/'20000101-000000-abcdef123456.jsonl'
        try: link.symlink_to(target)
        except OSError as e: self.skipTest('symlink creation unavailable: '+str(e))
        self.assertEqual(d.cleanup(self.root)['expired'],0); self.assertEqual(list(d.rows(link)),[])
        (self.root/'details').symlink_to(external,target_is_directory=True)
        with self.assertRaises(OSError): d.Journal(self.root)
        self.assertEqual(target.read_text(),'private'); self.assertTrue(link.is_symlink())


if __name__=='__main__': unittest.main()
