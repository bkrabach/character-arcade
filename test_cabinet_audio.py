"""Windows volume and child mix fixtures; no native endpoint writes."""
from contextlib import contextmanager, nullcontext
import ctypes
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cabinet_audio as audio
from cabinet import Cabinet
from cabinet_audio import MasterVolume, VolumeUnavailable, game_mix_percent, live_audio_args, mame_audio_args


class AudioTests(unittest.TestCase):
    def test_amplitude_mapping_and_mute(self):
        self.assertEqual(mame_audio_args(0), ['-sound', 'none'])
        for percent, db in [(1,-40), (10,-20), (50,-6), (75,-2), (100,0)]:
            self.assertEqual(mame_audio_args(percent), ['-volume', str(db)])
        levels = [int(mame_audio_args(i)[1]) for i in range(1,101)]
        self.assertEqual(levels, sorted(levels))

    def test_invalid(self):
        for value in (True, None, '50', 2.5, -1, 101):
            with self.subTest(value=value), self.assertRaises(ValueError):
                mame_audio_args(value)

    def test_windows_backend_maps_linear_steps_and_can_unmute(self):
        for percent, step in [(0,-32), (25,-24), (50,-16), (75,-8), (100,0)]:
            self.assertEqual(live_audio_args(percent), ['-sound','xaudio2','-volume',str(step)])
        self.assertEqual([game_mix_percent(v) for v in (0,25,50,75,100)], [0,12,25,38,50])

    def test_launch_uses_fixed_automatic_mix_not_saved_player_volume(self):
        with tempfile.TemporaryDirectory() as tmp, patch('panel_bridge.Panel') as panel, patch('cabinet.subprocess.Popen') as spawn, patch('cabinet.threading.Thread'):
            root = Path(tmp)
            panel.return_value.live = False
            journal = Mock(root=root)
            cab = Cabinet(root, journal.log, library=root/'fixture-library')
            # Represent an old saved player volume regardless of whether the new
            # Preferences implementation retains that legacy key.
            legacy = {**cab.preferences.load(), 'volume': 0}
            spawn.assert_not_called()
            cab.work.mkdir()
            cab._profiles['g'] = 'example'
            cab._by_id['g'] = {'rom': 'example'}
            with patch.object(cab, '_command', return_value=['fixture-mame', 'example']), patch.object(cab.preferences, 'load', return_value=legacy):
                cab.launch('g')
            args = spawn.call_args.args[0]
            if os.name == 'nt':
                self.assertEqual(args[:6], ['fixture-mame', 'example', '-sound', 'xaudio2', '-volume', '-16'])
                self.assertEqual(args[-4:], ['-autoboot_delay', '0', '-snapview', 'native'])
                self.assertTrue(Path(args[args.index('-autoboot_script') + 1]).is_relative_to(cab.work))
            else:
                self.assertEqual(args, ['fixture-mame', 'example', '-volume', '0'])
            spawn.assert_called_once()
            self.assertEqual(spawn.return_value.method_calls, [])


class EndpointFixture:
    def __init__(self, scalar, muted=False):
        self.scalar = scalar
        self.muted = muted
        self.writes = []

    def get_scalar(self): return self.scalar
    def get_muted(self): return self.muted

    def set_scalar(self, scalar):
        self.writes.append(scalar)
        self.scalar = scalar

    def set_muted(self, muted):
        self.writes.append(('mute', muted))
        self.muted = muted


class MasterVolumeTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = EndpointFixture(0.47)
        self.open = 0
        self.closed = 0

        @contextmanager
        def factory():
            self.open += 1
            try:
                yield self.endpoint
            finally:
                self.closed += 1

        self.master = MasterVolume(factory)

    def test_default_endpoint_is_resolved_again_and_external_changes_are_read(self):
        self.assertEqual(self.master.read(), 47)
        replaced = self.endpoint
        self.endpoint = EndpointFixture(0.81)
        self.assertEqual(self.master.adjust(-5), 76)
        self.assertEqual(self.open, 2)
        self.assertEqual(self.closed, 2)
        self.assertEqual(replaced.writes, [])
        self.assertEqual(self.endpoint.writes, [0.76])

    def test_mute_and_clamped_steps(self):
        self.endpoint.muted = True
        self.assertEqual(self.master.read(), 0)
        self.assertEqual(self.master.adjust(-5), 0)
        self.assertEqual(self.endpoint.writes, [])
        self.assertEqual(self.master.adjust(5), 5)
        self.assertEqual(self.endpoint.writes, [0.05, ('mute', False)])
        self.assertEqual(self.master.set(98), 98)
        self.assertEqual(self.master.adjust(5), 100)
        self.assertEqual(self.master.adjust(5), 100)
        self.assertEqual(self.master.set(0), 0)
        self.assertEqual(self.endpoint.writes, [0.05, ('mute', False), 0.98, 1.0, ('mute', True)])

    def test_invalid_or_no_longer_eligible_does_not_write(self):
        for value in (True, None, '50', 2.5, -101, 101):
            for method in (self.master.set, self.master.adjust):
                with self.subTest(value=value, method=method), self.assertRaises(ValueError):
                    method(value)
        self.assertEqual(self.open, 0)
        allowed = Mock(return_value=False)
        self.assertIsNone(self.master.adjust(5, still_allowed=allowed))
        allowed.assert_called_once_with()
        self.assertEqual(self.endpoint.writes, [])

    def test_failed_write_is_not_retried_or_replaced_by_game_mix(self):
        with patch.object(self.endpoint, 'set_scalar', side_effect=VolumeUnavailable('fixture')) as write:
            with self.assertRaisesRegex(VolumeUnavailable, 'fixture'):
                self.master.adjust(5)
        write.assert_called_once_with(0.52)
        self.assertEqual(self.closed, 1)

    def test_guard_rechecks_before_unmuting_after_scalar_write(self):
        self.endpoint.muted = True
        allowed = Mock(side_effect=[True, False])
        self.assertIsNone(self.master.adjust(5, still_allowed=allowed))
        self.assertEqual(self.endpoint.writes, [0.05])
        self.assertTrue(self.endpoint.muted)
        self.assertEqual(allowed.call_count, 2)

    def test_dead_endpoint_after_write_does_not_replay_on_new_default(self):
        old = self.endpoint
        replacement = EndpointFixture(0.77)

        def invalidate_after_write(scalar):
            old.writes.append(scalar)
            old.get_muted = Mock(side_effect=VolumeUnavailable('device invalidated during readback'))
            self.endpoint = replacement

        with patch.object(old, 'set_scalar', side_effect=invalidate_after_write):
            with self.assertRaisesRegex(VolumeUnavailable, 'invalidated during readback'):
                self.master.adjust(5)
        self.assertEqual(old.writes, [0.52])
        self.assertEqual(replacement.writes, [])
        self.assertEqual(self.open, 1)
        self.assertEqual(self.closed, 1)
        self.assertEqual(self.master.read(), 77)
        self.assertEqual(self.master.adjust(-5), 72)
        self.assertEqual(replacement.writes, [0.72])

    def test_no_default_endpoint_reports_unavailable_and_releases_enumerator(self):
        ole = Mock()
        ole.CoInitializeEx.return_value = 0

        def create(clsid, outer, clsctx, iid, result):
            result._obj.value = 11
            return 0

        def call(obj, slot, result, argtypes, *args):
            self.assertEqual(obj.value, 11)
            slots.append(slot)
            if slot == 4:
                return ctypes.c_int32(0x80070490).value  # E_NOTFOUND
            self.assertEqual(slot, 2)
            return 0

        slots = []
        ole.CoCreateInstance.side_effect = create
        with patch.object(audio.os, 'name', 'nt'), patch.object(audio.ctypes, 'WinDLL', return_value=ole, create=True), patch.object(audio, '_com_call', side_effect=call):
            with self.assertRaisesRegex(VolumeUnavailable, 'GetDefaultAudioEndpoint: 0x80070490'):
                MasterVolume().adjust(5)
        self.assertEqual(slots, [4, 2])
        ole.CoUninitialize.assert_called_once_with()

    def test_core_audio_lookup_releases_interfaces_and_com_after_failed_activation(self):
        ole = Mock()
        ole.CoInitializeEx.return_value = 1  # S_FALSE still requires balancing.

        def create(clsid, outer, clsctx, iid, result):
            result._obj.value = 11
            return 0

        def call(obj, slot, result, argtypes, *args):
            if (obj.value, slot) == (11, 4):
                self.assertEqual(args[:2], (0, 1))  # eRender, eMultimedia
                args[2]._obj.value = 22
                return 0
            if (obj.value, slot) == (22, 3):
                return ctypes.c_int32(0x80004005).value
            if slot == 2:
                released.append(obj.value)
                return 0
            self.fail((obj.value, slot))

        released = []
        ole.CoCreateInstance.side_effect = create
        with patch.object(audio.os, 'name', 'nt'), patch.object(audio.ctypes, 'WinDLL', return_value=ole, create=True), patch.object(audio, '_com_call', side_effect=call):
            with self.assertRaisesRegex(VolumeUnavailable, 'Activate'):
                MasterVolume().read()
        self.assertEqual(released, [22, 11])
        ole.CoUninitialize.assert_called_once_with()

    def test_endpoint_abi_reads_and_writes_the_master_scalar_and_mute(self):
        state = {'scalar': 0.44, 'muted': True}
        slots = []

        def call(obj, slot, result, argtypes, *args):
            self.assertIs(obj, pointer)
            self.assertIs(result, ctypes.c_int32)
            slots.append(slot)
            if slot == 7:
                state['scalar'] = args[0]
                self.assertIsNone(args[1])
            elif slot == 9:
                args[0]._obj.value = state['scalar']
            elif slot == 14:
                state['muted'] = args[0]
                self.assertIsNone(args[1])
            elif slot == 15:
                args[0]._obj.value = state['muted']
            else:
                self.fail(slot)
            return 0

        pointer = ctypes.c_void_p(33)
        master = MasterVolume(lambda: nullcontext(audio._EndpointVolume(pointer)))
        with patch.object(audio, '_com_call', side_effect=call):
            self.assertEqual(master.set(67), 67)
        self.assertEqual(slots, [15, 7, 14, 15, 9])
        self.assertEqual(state, {'scalar': 0.67, 'muted': False})
