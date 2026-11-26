"""No live provider requests; the installed-package smoke is standalone and explicit."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import configure_director as d

ARGS=('Check the cabinet.', 'bit', 'demo', [{'id':'demo','title':'Demo'}])


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        # Local app data on Windows, within the authorized arcade directory.
        parent=d.root().parent if os.name=='nt' else Path(__file__).parent
        parent.mkdir(exist_ok=True)
        tmp=tempfile.TemporaryDirectory(dir=parent); self.addCleanup(tmp.cleanup); self.base=Path(tmp.name)
        for name in ('workspace','turns','template'): (self.base/name).mkdir()
        self.template=self.base/'template'/'runtime.json'
        self.template.write_text(json.dumps(d.config(self.base)), 'utf8')
        self.exe=self.base/d.BINARY; self.exe.write_bytes(b'fixture')
        for p in (patch.object(d,'root',return_value=self.base),patch.object(d,'SHA',d.hashlib.sha256(b'fixture').hexdigest())):
            p.start(); self.addCleanup(p.stop)

    @unittest.skipUnless(os.name=='nt','Windows lock')
    def test_single_use_and_cleanup(self):
        def stub(*args):
            argv,cwd,kind=d.host._connection(); self.assertEqual(kind,'openai'); self.assertEqual(list(cwd.iterdir()),[])
            h=Path(argv[2]); self.assertEqual(h.parent,self.base/'turns'); (h/'history.sqlite3').write_bytes(b'synthetic-private')
            return {'backend':'constellation-acp','reply':'Ready.','steps':[]}
        with patch.dict(os.environ),patch.object(d.host,'ask',side_effect=stub): self.assertEqual(d.worker(ARGS)['backend'],'constellation-acp')
        self.assertEqual(list((self.base/'turns').iterdir()),[])
        self.assertEqual(list((self.base/'template').iterdir()),[self.template])

    @unittest.skipUnless(os.name=='nt','Windows lock')
    def test_raises_still_purges(self):
        with patch.dict(os.environ),patch.object(d.host,'ask',side_effect=RuntimeError),self.assertRaises(RuntimeError): d.worker(ARGS)
        self.assertEqual(list((self.base/'turns').iterdir()),[])

    @unittest.skipUnless(os.name=='nt','Windows lock')
    def test_recovery_skips_active_worker(self):
        h=self.base/'turns'/'turn-abcdef12'; h.mkdir(); (h/'history.sqlite3').touch()
        with d.exclusive(self.base): self.assertEqual(d.recover(),'busy'); self.assertTrue(h.exists())
        self.assertEqual(d.recover(),'clean'); self.assertFalse(h.exists())

    @unittest.skipUnless(os.name=='nt','Windows lock')
    def test_tampered_template_refused(self):
        cfg=d.config(self.base); cfg['provider']['endpoint']='https://example.invalid'; self.template.write_text(json.dumps(cfg))
        with patch.object(d.host,'ask') as model,self.assertRaises(ValueError): d.worker(ARGS)
        model.assert_not_called()

    def test_offline(self):
        with patch.dict(os.environ,{'AFTERHOURS_OFFLINE':'1'}),patch.object(d.subprocess,'run') as run:
            self.assertEqual(d.ask(*ARGS)['backend'],'offline'); run.assert_not_called()

    def test_rejection_redaction(self):
        conn=sqlite3.connect(self.base/'history.sqlite3'); conn.execute('CREATE TABLE events(seq INTEGER,data TEXT)'); conn.execute('INSERT INTO events VALUES(1,?)',('openai request failed (HTTP 401, authentication_failed), PRIVATE',)); conn.commit(); conn.close()
        self.assertEqual(d.refusal(self.base),'http_401_authentication_failed')

    @unittest.skipUnless(os.name=='nt','Windows worker')
    def test_debug_worker_transport_is_local_only(self):
        trace=[]; result=dict(backend='constellation-acp',reply='fixture',steps=[])
        with patch.dict(os.environ,{'OPENAI_API_KEY':'unit-test','AFTERHOURS_OFFLINE':'0'}),patch.object(d.subprocess,'run') as run:
            run.return_value.returncode=0
            run.return_value.stdout=json.dumps({'result':result,'trace':[['typed.tool',{'worker_ms':3}]]})
            self.assertEqual(d.ask(*ARGS,capture=lambda *pair:trace.append(pair)),result)
            self.assertEqual(trace,[('typed.tool',{'worker_ms':3})]); self.assertIn('--capture',run.call_args.args[0]); self.assertNotIn('unit-test',run.call_args.kwargs['input'])

if __name__=='__main__': unittest.main()
