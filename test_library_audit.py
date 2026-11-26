import json
import os
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import library_audit as a


class LibraryAuditTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.root = Path(t.name); self.data = self.root / 'private'; self.lib = self.root / 'LaunchBox'
        _, self.exe, self.xml, self.roms = a.locations(self.data,self.lib)
        self.exe.parent.mkdir(parents=True); self.exe.write_bytes(b'mame')
        self.roms.mkdir(parents=True); (self.roms/'parent.zip').write_bytes(b'zip')
        self.xml.parent.mkdir(parents=True)
        self.xml.write_text('<LaunchBox>'+''.join('<Game><ApplicationPath>..\\mame-merged\\mame-merged\\'+s+'.zip</ApplicationPath></Game>' for s in ('clone','clone','missing','-unsafe','../escape'))+'</LaunchBox>')

    def fixture_run(self, args, **kwargs):
        self.assertTrue(Path(kwargs['cwd']).is_relative_to(self.data))
        self.assertIn('-noreadconfig',args); self.assertIn('-noplugins',args); self.assertIn('-nowriteconfig',args)
        self.assertEqual(args[args.index('-output')+1], 'none')
        self.assertEqual(args[args.index('-verifyroms')+1:], ['clone','missing'])
        return subprocess.CompletedProcess(args,0,'romset clone [parent] is best available\n1 romsets found, 1 were OK.\n')

    def make_report(self):
        with patch.object(a.subprocess,'run',side_effect=self.fixture_run):
            self.assertEqual(a.audit(self.data,self.lib),{'missing':1,'best available':1})
        self.assertEqual(a.verified_profiles(self.data,self.lib), {'clone':'parent'})

    def test_mixed(self):
        rows = a.classify(['a','b','c','d','e'],'romset a is good\nromset b is bad\nromset c [e] is best available\nromset e is good\n4 romsets found, 3 were OK.',2,{'a','c'})
        self.assertEqual(rows,dict(a=['good','a'],b=['bad',None],c=['best available','c'],d=['missing',None],e=['no archive',None]))

    def test_failures(self):
        with self.assertRaises(RuntimeError): a.classify(['a'],'',1,{'a'})
        self.assertEqual(a.classify(['a'],"No matching systems found for 'a'",5,set())['a'], ['unknown system',None])
        with self.assertRaises(ValueError): a.locations(self.lib/'Data',self.lib)
        self.assertEqual(a.verified_profiles(self.data,self.lib),{})

    def test_metadata(self):
        disc = self.roms/'parent'/'data.chd'; disc.parent.mkdir(); disc.write_bytes(b'chd')
        for path in [self.exe,self.xml,disc,self.roms/'parent.zip']:
            with self.subTest(path=path):
                self.make_report()
                with path.open('ab') as f: f.write(b' ')
                self.assertEqual(a.verified_profiles(self.data,self.lib),{})
        self.make_report(); (self.roms/'new.zip').touch()
        self.assertEqual(a.verified_profiles(self.data,self.lib),{})

    def test_snapshot_uses_current_directory_metadata_not_enumeration_metadata(self):
        folder = self.roms / 'parent'
        folder.mkdir()
        stale = folder.stat()
        (folder / 'data.chd').write_bytes(b'chd')
        os.utime(folder, ns=(stale.st_atime_ns, stale.st_mtime_ns - 2_000_000_000))
        self.assertNotEqual(folder.stat().st_mtime_ns, stale.st_mtime_ns)
        expected = a.snapshot(self.exe, self.xml, self.roms)
        scandir = os.scandir

        @contextmanager
        def stale_enumeration(path):
            with scandir(path) as entries:
                yield (
                    SimpleNamespace(name=e.name, path=e.path, stat=lambda **_: stale)
                    if Path(e.path) == folder else e
                    for e in entries
                )

        with patch.object(a.os, 'scandir', side_effect=stale_enumeration):
            self.assertEqual(a.snapshot(self.exe, self.xml, self.roms), expected)

    def test_source_metadata_change_during_verification_preserves_report(self):
        self.make_report()
        report = self.data / a.FILE
        old = report.read_bytes()
        archive = self.roms / 'parent.zip'

        def change_source(*args, **kwargs):
            st = archive.stat()
            os.utime(archive, ns=(st.st_atime_ns, st.st_mtime_ns - 2_000_000_000))
            return self.fixture_run(*args, **kwargs)

        with patch.object(a.subprocess, 'run', side_effect=change_source):
            with self.assertRaisesRegex(RuntimeError, 'Sources changed during verification'):
                a.audit(self.data, self.lib)
        self.assertEqual(report.read_bytes(), old)
        self.assertEqual(a.verified_profiles(self.data, self.lib), {})

    def test_incomplete_run_preserves_verified_report(self):
        self.make_report()
        old=(self.data/a.FILE).read_bytes()
        with patch.object(a.subprocess,'run',side_effect=OSError), self.assertRaises(OSError): a.audit(self.data,self.lib)
        self.assertEqual((self.data/a.FILE).read_bytes(),old)

    def test_invalid_cache(self):
        self.make_report(); p=self.data/a.FILE; doc=json.loads(p.read_text()); doc['stamp']='stale'; p.write_text(json.dumps(doc))
        self.assertEqual(a.verified_profiles(self.data,self.lib),{})
        p.write_text('{'); self.assertEqual(a.verified_profiles(self.data,self.lib),{})


if __name__=='__main__': unittest.main()
