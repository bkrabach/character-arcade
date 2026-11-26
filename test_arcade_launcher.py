from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from arcade_launcher import (Display, select, edge_args, parse_ready, wait_ready, request_quit,
                             backend_env, dry_run_report, place_window, run)


class LauncherTests(unittest.TestCase):
    m=Display('DISPLAY1',0,0,1280,390,True)
    p=Display('DISPLAY2',-1280,420,3840,2160,False)
    def test_primary_is_marquee(self):
        self.assertEqual(select([self.m,self.p]),(self.p,self.m))
    def test_single_and_disconnected(self):
        self.assertEqual(select([self.p]),(self.p,None))
        self.assertEqual(select([self.m,self.p],single=True),(self.p,None))
        self.assertEqual(select([self.p,Display('desk',0,0,1920,1080,False)]),(self.p,None))
    def test_explicit(self):
        self.assertEqual(select([self.m,self.p],'DISPLAY1','DISPLAY2'),(self.m,self.p))
        with self.assertRaises(ValueError): select([self.p],'absent')
        with self.assertRaises(ValueError): select([self.p],'DISPLAY2','DISPLAY2')
    def test_ambiguous_marquee_requires_explicit_selection(self):
        wide = Display('DISPLAY3',0,-100,3000,900,False)
        self.assertEqual(select([self.m,self.p,wide]),(self.p,None))
        self.assertEqual(select([self.m,self.p,wide],marquee_name='display3'),(self.p,wide))
    def test_backend_mode_always_overrides_inherited_attended_mode(self):
        with patch.dict('os.environ',{'AFTERHOURS_PANEL':'attended'}):
            for mode in ('dry-run', 'browse-lights', 'attended'):
                self.assertEqual(backend_env(self.p,mode)['AFTERHOURS_PANEL'],mode)
            self.assertEqual(backend_env(self.p)['AFTERHOURS_MAIN_DISPLAY'],self.p.name)

    def test_normal_preflight_only_validates_the_browse_profile(self):
        target=Path('data')
        with patch('arcade_launcher.validate_panel_profile') as validate, patch('arcade_launcher.other_owners', return_value=[]):
            report=dry_run_report('unused.exe',self.p,self.m,target)
            validate.assert_called_once_with(target,browse=True)
        self.assertEqual(report['panel_mode_requested'],'browse-lights')
        self.assertEqual(report['panel_mode_selected'],'browse-lights')
        self.assertTrue(report['private_panel_profile_valid'])
        self.assertIsNone(report['panel_fallback'])
        self.assertFalse(report['launched'])

    def test_preflight_missing_or_invalid_profile_selects_dry_mode(self):
        for exc in (FileNotFoundError('missing profile'), RuntimeError('profile unsafe')):
            with self.subTest(exc=exc), patch('arcade_launcher.validate_panel_profile',side_effect=exc), patch('arcade_launcher.other_owners',return_value=[]):
                report=dry_run_report('unused.exe',self.p,self.m,Path('data'))
                self.assertEqual(report['panel_mode_requested'],'browse-lights')
                self.assertEqual(report['panel_mode_selected'],'dry-run')
                self.assertFalse(report['private_panel_profile_valid'])
                self.assertIn('continuing without panel lights',report['panel_fallback'])

    def test_preflight_opt_out_does_not_read_profile_or_inherit_mode(self):
        with patch.dict('os.environ',{'AFTERHOURS_PANEL':'attended'}), patch('arcade_launcher.validate_panel_profile') as validate, patch('arcade_launcher.other_owners',return_value=[]):
            report=dry_run_report('unused.exe',self.p,self.m,Path('data'),no_panel_lights=True)
            validate.assert_not_called()
        self.assertEqual(report['panel_mode_requested'],'dry-run')
        self.assertEqual(report['panel_mode_selected'],'dry-run')
        self.assertIsNone(report['private_panel_profile_valid'])
        self.assertIsNone(report['panel_fallback'])

    def test_normal_launch_uses_valid_profile_or_warns_and_falls_back(self):
        with TemporaryDirectory() as t, patch.dict('sys.modules',{'msvcrt':Mock()}), patch('arcade_launcher.require_no_other_owners') as guard, patch('arcade_launcher.validate_panel_profile') as validate, patch('arcade_launcher.supervise') as supervise, patch('sys.stderr') as stderr:
            target=Path(t)
            run('unused.exe',self.p,self.m,target)
            guard.assert_called_once_with()
            validate.assert_called_once_with(target,browse=True)
            supervise.assert_called_once_with('unused.exe',self.p,self.m,target,'browse-lights',None)
            stderr.write.assert_not_called()
            validate.side_effect=RuntimeError('unsafe profile')
            supervise.reset_mock()
            run('unused.exe',self.p,self.m,target)
            supervise.assert_called_once_with('unused.exe',self.p,self.m,target,'dry-run',
                                              'Browse lights unavailable; continuing without panel lights. unsafe profile')
            self.assertIn('continuing without panel lights',stderr.write.call_args_list[0].args[0])

    def test_competitor_guard_prevents_launch_even_with_explicit_opt_out(self):
        with TemporaryDirectory() as t, patch.dict('sys.modules',{'msvcrt':Mock()}), patch('arcade_launcher.require_no_other_owners',side_effect=RuntimeError('Big Box is running')), patch('arcade_launcher.validate_panel_profile') as validate, patch('arcade_launcher.supervise') as supervise:
            with self.assertRaisesRegex(RuntimeError,'Big Box'):
                run('unused.exe',self.p,self.m,Path(t),no_panel_lights=True)
            validate.assert_not_called()
            supervise.assert_not_called()

    def test_attended_launch_never_falls_back_and_uses_original_profile(self):
        with TemporaryDirectory() as t, patch.dict('sys.modules',{'msvcrt':Mock()}), patch('arcade_launcher.require_no_other_owners'), patch('arcade_launcher.validate_panel_profile') as validate, patch('arcade_launcher.supervise') as supervise:
            target=Path(t)
            run('unused.exe',self.p,self.m,target,attended=True)
            validate.assert_called_once_with(target)
            supervise.assert_called_once_with('unused.exe',self.p,self.m,target,'attended',None)
            supervise.reset_mock()
            validate.side_effect=RuntimeError('attended profile invalid')
            with self.assertRaisesRegex(RuntimeError,'attended profile invalid'):
                run('unused.exe',self.p,self.m,target,attended=True)
            supervise.assert_not_called()

    def test_preflight_only_reports_and_never_spawns(self):
        with TemporaryDirectory() as t, patch('arcade_launcher.other_owners', return_value=['bigbox.exe']), patch('arcade_launcher.subprocess.Popen') as spawn:
            target=Path(t)/'not-created'
            report = dry_run_report('unused.exe',self.p,self.m,target,True)
            self.assertEqual(report['competing_processes'],['bigbox.exe'])
            self.assertFalse(report['private_panel_profile_valid'])
            self.assertEqual(report['panel_mode_requested'],'attended')
            self.assertIsNone(report['panel_mode_selected'])
            self.assertFalse(report['launched'])
            self.assertFalse(target.exists())
            spawn.assert_not_called()
    def test_window_placement_checks_actual_rect_not_only_win32_success(self):
        position = self.p
        def read_rect(hwnd, out):
            r=out._obj; r.left=position.x; r.top=position.y
            r.right=r.left+position.width; r.bottom=r.top+position.height
            return True
        user=SimpleNamespace(SetWindowPos=Mock(return_value=True),GetWindowRect=read_rect)
        with patch('arcade_launcher.C.windll',SimpleNamespace(user32=user),create=True), patch('arcade_launcher.time.sleep'):
            self.assertTrue(place_window(1,self.p))
            position=self.m
            self.assertFalse(place_window(1,self.p))
    def test_private_apps(self):
        a,b=[edge_args('edge',Path('temp cabinet'),r,'http://127.0.0.1:80',d) for r,d in [('main',self.p),('marquee',self.m)]]
        self.assertNotEqual(a[1],b[1]); self.assertIn('--window-position=-1280,420',a); self.assertIn('--app=http://127.0.0.1:80/marquee.html',b)
    def test_main_profile_survives_launch_folders_and_no_permission_override(self):
        from arcade_launcher import browser_profile_home, CABINET_ORIGIN
        with TemporaryDirectory() as t:
            p=Path(t).resolve(); root=p/'data'
            homes=[browser_profile_home(root,p/temp,'main') for temp in ['launch1','launch2']]
            self.assertEqual(homes,[root/'browser',root/'browser'])
            self.assertTrue((homes[0]/'main').is_dir())
            self.assertEqual(browser_profile_home(root,p/'launch1','marquee'),p/'launch1')
            argv=edge_args('edge',homes[0],'main',CABINET_ORIGIN,self.p)
            self.assertIn('--app='+CABINET_ORIGIN+'/',argv)
            self.assertFalse(any('fake' in arg or 'permission' in arg for arg in argv))
    def test_ready(self):
        for bad in ['http://example.com:90','http://127.0.0.1:65536','http://127.0.0.1:80/z','http://127.0.0.1:0','http://127.0.0.1:123@x']:
            with self.assertRaises(ValueError): parse_ready(bad)
        with TemporaryDirectory() as t:
            p=Path(t)/'ready'; p.write_text('http://127.0.0.1:8080/\n'); self.assertEqual(wait_ready(Mock(poll=lambda:None),p),'http://127.0.0.1:8080')
            with self.assertRaises(RuntimeError): wait_ready(Mock(poll=lambda:1),p)

    @unittest.skipUnless(os.name == 'nt', 'Windows inherited directory handle')
    def test_ready_home_surviving_backend_pins_until_exit(self):
        from arcade_launcher import spawn_backend
        from diagnostics import _recover_ready_homes, RETENTION

        with TemporaryDirectory() as t:
            root = Path(t)
            real_spawn = subprocess.Popen

            def fixture(argv, **options):
                self.assertIn('--ready-file', argv)
                return real_spawn([sys.executable, '-B', '-c', 'import time; time.sleep(20)'], **options)

            child = None
            try:
                with patch('arcade_launcher.subprocess.Popen', side_effect=fixture):
                    with spawn_backend(root, dict(os.environ)) as (child, ready):
                        ready.write_text('http://127.0.0.1:43827')
                        past = time.time()-RETENTION-120
                        os.utime(ready.parent, (past, past))
                        self.assertEqual(_recover_ready_homes(root, False)['ready_homes_deferred'], 1)
                self.assertIsNone(child.poll())
                self.assertEqual(_recover_ready_homes(root, False)['ready_homes_deferred'], 1)
                self.assertTrue(ready.exists())
            finally:
                if child is not None and child.poll() is None:
                    child.terminate(); child.wait(timeout=10)
            self.assertEqual(_recover_ready_homes(root, True)['ready_homes_expired'], 1)
            self.assertTrue(ready.exists())
            self.assertEqual(_recover_ready_homes(root, False)['ready_homes_expired'], 1)
            self.assertFalse(ready.parent.exists())
    def test_graceful_shutdown_contract(self):
        captured=[]
        class Quit(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                captured.append((self.path,self.headers['X-Cabinet'],self.headers['Origin'],self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200); self.end_headers()
        with HTTPServer(('127.0.0.1',0),Quit) as s:
            t=threading.Thread(target=s.handle_request,daemon=True); t.start(); origin='http://127.0.0.1:'+str(s.server_port); request_quit(origin); t.join(2)
            self.assertEqual(captured,[('/api/quit','1',origin,b'{}')])
