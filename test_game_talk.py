"""Offline bridge checks: a fake child claims files and emits bounded receipts."""
import struct
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock, patch

from cabinet import Cabinet
from game_talk import GameAssistance, edge


def png_one_pixel():
    def chunk(tag, data):
        body = tag + data
        return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>2I5B', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\0\0\0\0')) + chunk(b'IEND', b''))


class AssistanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.a = GameAssistance(self.root, 0, 'fixture')
        self.addCleanup(self.a.close)
        self.proc = Mock(poll=Mock(return_value=None))

    def ready(self):
        (self.a.path / 'ready').write_bytes(b'mame-assist-v1')

    def fake_request(self, action, value, wire, effect):
        self.ready()
        result = []
        thread = threading.Thread(target=lambda: result.append(self.a.request(self.proc, action, value)))
        thread.start()
        try:
            end = time.monotonic() + 0.6
            while not (paths := list(self.a.path.glob('*.req'))) and time.monotonic() < end:
                time.sleep(.005)
            self.assertEqual(len(paths), 1)
            request = paths[0]
            self.assertEqual(request.read_bytes(), wire)
            self.assertEqual(request.with_suffix('.lease').exists(), action == 'snapshot')
            request.unlink()
            effect(request)
        finally:
            thread.join(2)
        self.assertFalse(thread.is_alive())
        return result[0]

    def test_closed_gate_bad_parameters_and_no_arbitrary_commands(self):
        self.assertEqual(self.a.request(self.proc, 'pause')['status'], 'unavailable')
        for args in [('launch', None), ('coin', 0), ('coin', True), ('coin', '1'), ('duck', 1),
                     ('volume', 210), ('exit', 'anything'), ('snapshot', '../outside'), ('unknown', None)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.a.request(self.proc, *args)
        self.assertEqual([p.name for p in self.a.path.iterdir()], ['boot.lua'])

    def test_snapshot_is_local_read_and_unlinked(self):
        image = png_one_pixel()
        def child(req):
            req.with_suffix('.png').write_bytes(image)
            req.with_suffix('.ack').write_bytes(b'ok')
        result = self.fake_request('snapshot', None, b'snapshot -\n', child)
        self.assertEqual(result, {'ok': True, 'status': 'captured', 'png': image})
        self.assertEqual({p.name for p in self.a.path.iterdir()}, {'boot.lua', 'ready'})

    def test_snapshot_rejects_missing_truncated_corrupt_and_oversized_image(self):
        png = png_one_pixel()
        corrupt = png[:42] + bytes([png[42] ^ 1]) + png[43:]
        for image in (None, png[:-1], corrupt, png + b'\0' * (8 * 1024 * 1024)):
            def child(req):
                if image is not None:
                    req.with_suffix('.png').write_bytes(image)
                req.with_suffix('.ack').write_bytes(b'ok')
            self.assertEqual(self.fake_request('snapshot', None, b'snapshot -\n', child),
                             {'ok': False, 'status': 'capture_failed'})
            self.assertTrue(self.a.ready)
            self.assertEqual({p.name for p in self.a.path.iterdir()}, {'boot.lua', 'ready'})

    def test_snapshot_discards_frame_if_child_stopped_after_capture(self):
        def child(req):
            req.with_suffix('.png').write_bytes(png_one_pixel())
            ack = req.with_suffix('.ack')
            self.proc.poll.side_effect = lambda: 0 if ack.exists() else None
            ack.write_bytes(b'ok')
        self.assertEqual(self.fake_request('snapshot', None, b'snapshot -\n', child),
                         {'ok': False, 'status': 'unavailable'})
        self.assertEqual({p.name for p in self.a.path.iterdir()}, {'boot.lua', 'ready'})

    def test_snapshot_timeout_revokes_lease_and_never_replays(self):
        def child(req):
            req.with_suffix('.ack.tmp').write_bytes(b'ok')
        self.assertEqual(self.fake_request('snapshot', None, b'snapshot -\n', child),
                         {'ok': False, 'status': 'unconfirmed'})
        self.assertEqual({p.name for p in self.a.path.iterdir()}, {'boot.lua', 'ready'})
        self.assertEqual(self.a.request(self.proc, 'snapshot')['status'], 'unavailable')

    def test_duck_is_typed_and_no_game_volume_command(self):
        with self.assertRaises(ValueError):
            self.a.request(self.proc, 'volume', 70)
        for action, value, wire in [('duck', True, b'duck on\n'), ('duck', False, b'duck off\n')]:
            with self.subTest(action=action, value=value):
                result = self.fake_request(action, value, wire, lambda req: req.with_suffix('.ack').write_bytes(b'ok'))
                self.assertEqual(result, {'ok': True, 'status': 'applied'})

    def test_coin_reports_sent_not_credit_and_checks_child_errors(self):
        self.assertEqual(self.fake_request('coin', 2, b'coin 2\n', lambda req: req.with_suffix('.ack').write_bytes(b'ok')),
                         {'ok': True, 'status': 'pulse_sent'})
        self.assertEqual(self.fake_request('coin', 4, b'coin 4\n', lambda req: req.with_suffix('.ack').write_bytes(b'no_coin_input')),
                         {'ok': False, 'status': 'no_coin_input'})

    def test_exit_requires_ack_and_observed_exit(self):
        def child(req):
            req.with_suffix('.ack').write_bytes(b'ok')
            self.proc.poll.return_value = 0
        self.assertEqual(self.fake_request('exit', None, b'exit -\n', child), {'ok': True, 'status': 'exited'})

    def test_exit_is_not_confirmed_by_unexplained_process_death(self):
        def child(_):
            self.proc.poll.return_value = 4
        self.assertEqual(self.fake_request('exit', None, b'exit -\n', child), {'ok': False, 'status': 'unconfirmed'})

    def test_unclaimed_cancels_but_missing_ack_after_claim_closes_gate(self):
        self.ready()
        self.assertEqual(self.a.request(self.proc, 'pause'), {'ok': False, 'status': 'canceled'})
        self.assertEqual(self.fake_request('pause', None, b'pause -\n', lambda req: None),
                         {'ok': False, 'status': 'unconfirmed'})
        self.assertTrue(self.a.f3_safe)
        self.assertEqual(self.a.request(self.proc, 'resume')['status'], 'unavailable')

    def test_cabinet_binds_request_to_exact_process_and_never_launches(self):
        with patch('panel_bridge.Panel'), patch('cabinet.subprocess.Popen') as spawn:
            cab = Cabinet(self.root, Mock(), library=self.root / 'fixture-library')
            self.assertEqual(cab.game_assist('pause')['status'], 'player_request_required')
            self.assertEqual(cab.game_assist('pause', player_requested=True)['status'], 'unavailable')
            cab._proc, cab._assist = self.proc, self.a
            self.assertEqual(cab.game_assist('pause', player_requested=True, expected_run='old')['status'], 'stale_game')
            self.assertEqual(cab.game_assist('launch', player_requested=True, expected_run=self.a.run)['status'], 'invalid')
            self.assertEqual(cab.status()['gameRun'], self.a.run)
            with patch.object(self.a, 'request', return_value={'ok': True, 'status': 'applied'}) as call:
                self.assertTrue(cab.game_assist('pause', player_requested=True, expected_run=self.a.run)['ok'])
                call.assert_called_once_with(self.proc, 'pause', None)
            spawn.assert_not_called()

    def test_f3_edge_is_dedicated_and_nonrepeat(self):
        self.assertTrue(edge((True, False, False, False), False))
        self.assertFalse(edge((True, False, False, False), True))
        for modifier in range(1, 4):
            keys = [True, False, False, False]
            keys[modifier] = True
            self.assertFalse(edge(keys, False))