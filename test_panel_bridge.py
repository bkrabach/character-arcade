"""Record CLI arguments only. Never invoke a cabinet executable."""
from contextlib import nullcontext
import os
import subprocess
from pathlib import Path
from queue import Queue, Empty
from tempfile import TemporaryDirectory
import threading
import time
import unittest
import uuid
from unittest.mock import patch, Mock

from panel_bridge import (Panel, SETTLE_SECONDS, other_owners, prepare, acquire_panel_owner,
                          panel_preflight, prepare_browse, BROWSE_SETTINGS, BROWSE_MODE, GameVolumeKeys)
from cabinet_audio import MasterVolume, VolumeUnavailable


class GameVolumeKeysTests(unittest.TestCase):
    def setUp(self):
        self.child = Mock(pid=55)
        self.child.poll.return_value = None
        self.owned = Mock(return_value=self.child)
        self.endpoint = Mock()
        self.endpoint.get_muted.return_value = False
        self.endpoint.get_scalar.return_value = 0.5
        self.log = Mock()
        self.listener = GameVolumeKeys(MasterVolume(lambda: nullcontext(self.endpoint)), self.owned, self.log)
        self.inputs = Mock()
        self.inputs.foreground_pid.return_value = 55

    def sample(self, plus=False, minus=False, modified=False):
        self.inputs.keys.return_value = (plus, minus, modified)
        self.listener._sample(self.inputs)

    def test_released_then_press_once_ignoring_held_chords_and_modifiers(self):
        self.sample(plus=True)  # Held when first adopted.
        self.sample()
        self.sample(plus=True)
        self.sample(plus=True)
        self.sample(minus=True)  # Not re-armed before direction change.
        self.sample()
        self.sample(plus=True, minus=True)
        self.sample(minus=True)
        self.sample()
        self.sample(minus=True, modified=True)
        self.sample(minus=True)
        self.sample()
        self.sample(minus=True)
        self.assertEqual([c.args for c in self.endpoint.set_scalar.call_args_list], [(0.55,), (0.45,)])

    def test_no_effect_in_other_app_or_exited_or_replaced_game(self):
        self.sample()
        self.inputs.foreground_pid.return_value = 5
        self.sample(plus=True)
        self.inputs.foreground_pid.return_value = 55
        self.sample(plus=True)  # Held across focus recovery.
        self.sample()
        self.owned.return_value = Mock(pid=55)  # Even a recycled PID is a different child.
        self.owned.return_value.poll.return_value = None
        self.sample(plus=True)
        self.sample()
        self.owned.return_value.poll.return_value = 0
        self.sample(plus=True)
        self.endpoint.set_scalar.assert_not_called()

    def test_rechecks_focus_after_endpoint_read_before_write(self):
        self.sample()
        self.inputs.foreground_pid.side_effect = [55, 55, 999]
        self.sample(minus=True)
        self.endpoint.set_scalar.assert_not_called()
        self.log.assert_not_called()

    def test_failure_never_replays_and_close_disarms(self):
        self.sample()
        self.endpoint.set_scalar.side_effect = VolumeUnavailable('fixture')
        self.sample(plus=True)
        self.sample(plus=True)
        self.sample()
        self.listener.close()
        self.sample(minus=True)
        self.endpoint.set_scalar.assert_called_once_with(0.55)
        self.log.assert_called_once_with('game.volume.button', status='unavailable')


@unittest.skipUnless(os.name == 'nt','native panel mutex fixture')
class OwnerLeaseTests(unittest.TestCase):
    def test_mutex_rejects_duplicate_and_releases(self):
        with patch('panel_bridge.PANEL_OWNER_NAME',r'Global\AfterHoursArcade.PanelTests.'+uuid.uuid4().hex):
            release = acquire_panel_owner()
            try:
                with self.assertRaisesRegex(RuntimeError,'already owns'): acquire_panel_owner()
            finally:
                release()
            acquire_panel_owner()()


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root/'panel/LEDBlinky'
        self.folder.mkdir(parents=True)
        (self.folder/'LEDBlinky.exe').touch()
        mame = self.root/'panel/MAME'; mame.mkdir()
        self.settings = self.folder/'settings.ini'
        self.settings.write_text('UpdateMameIniOutput=0\nMameFolder='+str(mame)+'\n')
        self.owners = self.enterContext(patch('panel_bridge.other_owners', return_value=[]))
        self.lease = self.enterContext(patch('panel_bridge.acquire_panel_owner', return_value=Mock()))
        self.enterContext(patch.dict(os.environ, AFTERHOURS_PANEL='attended'))
        self.calls = Queue()
        self.release = threading.Event()
        self.release.set()
        def record(argv, **kw):
            assert Path(argv[0]) == self.folder/'LEDBlinky.exe' and kw['cwd'] == self.folder
            self.calls.put(argv[1:])
            return Mock(pid=1, wait=lambda **_: 0 if self.release.wait(2) else 1)
        self.spawn = self.enterContext(patch('panel_bridge.subprocess.Popen', side_effect=record))

    def panel(self):
        p = Panel(self.root, Mock())
        self.addCleanup(p.close)
        return p

    def take(self): return self.calls.get(timeout=1)

    def test_settled_burst_uses_only_set_game(self):
        self.assertGreater(SETTLE_SECONDS, 0)
        self.assertLessEqual(SETTLE_SECONDS, .150)
        p = self.panel()
        for i in range(100): p.event(9, f'rom{i}')
        self.assertEqual(self.take(), ['15','rom99','MAME'])
        self.assertIsNone(p.pending)  # no revert or periodic refresher scheduled
        p.close()
        self.assertTrue(self.calls.empty())

    def test_scroll_during_slow_command_never_replays_backlog(self):
        p = self.panel()
        self.release.clear()
        p.event(1)
        self.assertEqual(self.take(), ['1'])
        p.event(9, 'first')
        time.sleep(SETTLE_SECONDS * 1.5)
        p.event(9, 'latest')
        self.release.set()
        self.assertEqual(self.take(), ['15','latest','MAME'])

    def test_launch_exit_and_quit_barriers(self):
        p = self.panel()
        p.event(9,'old'); p.event(3,'ikari'); p.event(9,'bogus')
        self.assertEqual(self.take(), ['ikari','MAME'])
        with self.assertRaises(Empty): self.calls.get(timeout=SETTLE_SECONDS*1.5)
        p.event(4)
        self.assertEqual(self.take(), ['4'])
        self.assertEqual(self.take(), ['15','ikari','MAME'])
        p.event(9,'old'); p.event(2); p.event(9,'too_late'); p.close()
        self.assertEqual(self.take(), ['2'])
        self.assertTrue(self.calls.empty())

    def test_dequeued_highlight_is_dropped_if_selection_or_phase_changes(self):
        original_next = Panel._next
        for replacement, expected in [((9,'new'), ['15','new','MAME']), ((3,'new'), ['new','MAME'])]:
            with self.subTest(replacement=replacement):
                dequeued = threading.Event()
                resume = threading.Event()
                def blocked_next(panel):
                    item = original_next(panel)
                    if item and item[:2] == (15, 'old'):
                        dequeued.set()
                        resume.wait(2)
                    return item
                with patch.object(Panel, '_next', blocked_next):
                    p = self.panel()
                    try:
                        p.event(9,'old')
                        self.assertTrue(dequeued.wait(1))
                        p.event(*replacement)
                        resume.set()
                        self.assertEqual(self.take(), expected)
                    finally:
                        resume.set()
                        p.close()
                self.assertTrue(self.calls.empty())

    def test_same_pending_target_does_not_restart_settle_timer(self):
        p = self.panel()
        with p.condition:
            p.event(9,'ikari')
            first = p.pending
            p.event(9,'ikari')
            self.assertEqual(p.pending, first)
        self.assertEqual(self.take(), ['15','ikari','MAME'])

    def test_reject_invalid_rom(self):
        p = self.panel()
        for rom in ('','../outside','a MAME','bad.exe'):
            with self.assertRaises(ValueError): p.event(9,rom)
        p.close()
        self.spawn.assert_not_called()

    def test_default_is_dry_even_with_snapshot(self):
        with patch.dict(os.environ, AFTERHOURS_PANEL=''):
            p = self.panel(); p.event(9,'ikari'); p.close()
            self.spawn.assert_not_called(); self.owners.assert_not_called()

    def test_browse_profile_preserves_attended_and_dispatches_only_browse_lifecycle(self):
        with self.settings.open('a') as stream:
            stream.write(''.join(f'{key}=1\n' for key in BROWSE_SETTINGS))
        original = self.settings.read_bytes()
        exe = prepare_browse(self.root)
        self.assertEqual(prepare_browse(self.root), exe)
        self.assertEqual(self.settings.read_bytes(), original)
        with patch.dict(os.environ, AFTERHOURS_PANEL=BROWSE_MODE):
            p = self.panel()
        self.assertEqual(p.lighting, BROWSE_MODE)
        self.folder = exe.parent
        p.event(1)
        self.assertEqual(self.take(), ['1'])
        p.event(9,'ikari')
        self.assertEqual(self.take(), ['15','ikari','MAME'])
        p.event(3,'ikari'); p.event(9,'ignored'); p.event(4)
        self.assertEqual(self.take(), ['15','ikari','MAME'])
        p.event(2); p.close()
        self.assertEqual(self.take(), ['2'])
        self.assertTrue(self.calls.empty())
        self.assertEqual(self.settings.read_bytes(), original)

    def test_browse_profile_never_falls_back_to_full_attended_profile(self):
        with self.settings.open('a') as stream:
            stream.write(''.join(f'{key}={value}\n' for key,value in BROWSE_SETTINGS.items()))
        path = prepare_browse(self.root).with_name('settings.ini')
        with path.open('a') as stream:
            stream.write('UseGRStos428=1\n')
        with patch.dict(os.environ, AFTERHOURS_PANEL=BROWSE_MODE):
            p = self.panel()
        self.assertEqual(p.lighting, 'dry-run')
        p.event(1); p.event(9,'ikari'); p.close()
        self.spawn.assert_not_called()

    def test_refuses_other_owner(self):
        self.owners.return_value = ['bigbox.exe']
        with self.assertRaisesRegex(RuntimeError,'Close Big Box'): self.panel()
        self.spawn.assert_not_called()
        self.lease.return_value.assert_called_once()

    def test_refuses_profile_that_points_to_real_install(self):
        self.settings.write_text('UpdateMameIniOutput=0\nMameFolder='+str(self.root/'ordinary-mame')+'\n')
        with self.assertRaisesRegex(RuntimeError,'outside the private profile'): self.panel()
        self.lease.assert_not_called()
        self.spawn.assert_not_called()

    def test_refuses_competing_private_backend_before_output(self):
        self.lease.side_effect = RuntimeError('already owns the panel')
        with self.assertRaisesRegex(RuntimeError,'already owns'): self.panel()
        self.owners.assert_not_called()
        self.spawn.assert_not_called()

    def test_race_after_preflight_never_dispatches_later_commands(self):
        self.owners.side_effect = [[], ['launchbox.exe']]
        p = self.panel(); p.event(1); p.event(9,'ikari'); p.event(2); p.close()
        self.spawn.assert_not_called()
        self.assertFalse(p.live)
        self.lease.return_value.assert_called_once()

    def test_timed_out_command_does_not_overlap_next(self):
        stalled = Mock(wait=Mock(side_effect=[subprocess.TimeoutExpired('led',4),0]))
        healthy = Mock(wait=Mock(return_value=0))
        self.spawn.side_effect = [stalled,healthy]
        p = self.panel(); p.event(3,'ikari'); p.event(2); p.close()
        stalled.kill.assert_called_once()
        self.assertEqual(self.spawn.call_count,2)

    def test_failed_kill_after_timeout_stops_dispatch(self):
        stalled = Mock(wait=Mock(side_effect=subprocess.TimeoutExpired('led',4)),
                       kill=Mock(side_effect=PermissionError('cannot verify child exit')))
        self.spawn.side_effect = [stalled, Mock()]
        p = self.panel(); p.event(3,'ikari'); p.event(2); p.close()
        self.spawn.assert_called_once()
        self.assertFalse(p.live)
        p.log.assert_any_call('panel.error',reason='child_shutdown_unconfirmed',
                              error='PermissionError',code=3,rom='ikari')

    @unittest.skipUnless(os.name == 'nt','native Windows launch guard')
    def test_own_inflight_cli_is_not_a_competing_process(self):
        waiting = threading.Event()
        def wait(**_):
            waiting.set()
            return 0 if self.release.wait(2) else 1
        cli = Mock(pid=42, poll=Mock(return_value=None), wait=wait)
        self.spawn.side_effect = [cli]
        self.release.clear()
        p = self.panel()
        try:
            p.event(9,'ikari')
            self.assertTrue(waiting.wait(1))
            p.check_game_start()
            self.owners.assert_called_with((42,))
            self.owners.return_value = ['bigbox.exe']
            with self.assertRaisesRegex(RuntimeError,'bigbox.exe'):
                p.check_game_start()
        finally:
            self.release.set()

    @unittest.skipUnless(os.name == 'nt','native Windows inventory report path')
    def test_preflight_reports_configuration_inventory_and_no_physical_test(self):
        with self.settings.open('a') as stream:
            stream.write('UseGRStos428=1\n')
        path = self.folder/'LEDBlinkyInputMap.xml'
        path.write_text('<dat><ledController type="6" id="1" name="iPACUltimateIO"><port/></ledController></dat>')
        self.owners.return_value = ['bigbox.exe']
        with patch('panel_bridge._windows_devices', return_value={'serial_ports': [], 'ultimarc_usb': []}):
            report = panel_preflight(self.root)
        self.assertTrue(report['profile_valid'])
        self.assertFalse(report['physical_output_tested'])
        self.assertEqual(report['competing_processes'], ['bigbox.exe'])
        self.assertEqual(report['mapped_controllers'], [dict(name='iPACUltimateIO',type='6',id='1',mapped_ports=1)])
        self.assertTrue(any('no COM ports' in warning for warning in report['warnings']))
        self.spawn.assert_not_called()
        self.lease.assert_not_called()

    def test_preflight_handles_invalid_profile_without_starting_anything(self):
        self.settings.unlink()
        with patch('panel_bridge._windows_devices', side_effect=RuntimeError('query failed')):
            report = panel_preflight(self.root)
        self.assertFalse(report['profile_valid'])
        self.assertFalse(report['physical_output_tested'])
        self.assertIsNone(report['device_inventory'])
        self.assertTrue(any('Private LEDBlinky settings not found' in warning for warning in report['warnings']))
        self.spawn.assert_not_called()
        self.lease.assert_not_called()

    def test_owner_parser_fails_closed(self):
        with patch.dict(os.environ,SystemRoot=str(self.root)), patch('panel_bridge.subprocess.check_output') as tasks:
            tasks.return_value = Mock(decode=lambda *_,**__: '"MAME64.exe","10","Console","1","900 K"\n"LEDBlinky.exe","21","Console","1","950 K"')
            self.assertEqual(other_owners((21,)),['mame64.exe'])
            tasks.return_value = Mock(decode=lambda *_,**__: 'INFO: Unable to access task data')
            with self.assertRaisesRegex(RuntimeError,'Cannot verify'): other_owners()

    def test_prepare_with_fixture_only_and_no_overwrite(self):
        source = self.root/'source'; source.mkdir()
        library = self.root/'library'; mame = library/'Emulators/MAME 0.254'; mame.mkdir(parents=True)
        for name in ('cfg','ctrlr'): (mame/name).mkdir()
        for name in ('mame.xml','mame.ini'): (mame/name).write_text('fixture')
        (library/'Data').mkdir(); (library/'Data/BigBoxSettings.xml').write_text('fixture')
        settings = source/'settings.ini'
        settings.write_text('  UpdateMameIniOutput = 1\nMamePath='+str(mame)+'\n RunGameCommand = outside.exe\n')
        dest = self.root/'private'
        with self.assertRaisesRegex(ValueError,'external command'): prepare(dest,source,library)
        self.assertFalse((dest/'panel').exists())
        original = settings.read_text().split(' RunGameCommand')[0]
        settings.write_text(original)
        panel = prepare(dest,source,library)
        snapshot = (panel/'LEDBlinky/settings.ini').read_text()
        self.assertIn('UpdateMameIniOutput=0',snapshot)
        self.assertIn(str(panel/'MAME'),snapshot)
        self.assertEqual(settings.read_text(),original)
        with self.assertRaises(FileExistsError): prepare(dest,source,library)


if __name__ == '__main__': unittest.main()
