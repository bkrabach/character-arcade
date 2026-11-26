"""Never opens a microphone or plays audio. Integration fixture uses PCM silence."""
import io
import os
import time
import unittest
from unittest.mock import Mock, patch

import voice_local as v


def until(predicate, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(.02)
    return False


class Lifecycle(unittest.TestCase):
    def setUp(self):
        with patch.object(v, '_probe', return_value=('en-US', '')):
            self.voice = v.VoiceLocal()
        self.addCleanup(self.voice.close)

    def test_mock_result_expires_and_closes(self):
        p = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b'READY\n"fixture"\n'))
        p.wait.return_value = 0
        with patch.object(v, '_spawn', return_value=p):
            self.assertTrue(self.voice.start()['listening'])
            self.assertTrue(until(lambda: not self.voice.status()['listening']))
        self.assertEqual(self.voice.status()['text'], 'fixture')
        self.voice._expire(self.voice._expiry)
        self.assertEqual(self.voice.status()['text'], '')
        self.voice.close()
        self.assertFalse(self.voice.start()['available'])

    def test_failure_reports_no_private_details(self):
        with patch.object(v, '_spawn', side_effect=OSError('private path')):
            status = self.voice.start()
        self.assertFalse(status['listening'])
        self.assertNotIn('private', status['error'])

    def test_unavailable_never_spawns(self):
        with patch.object(v, '_probe', return_value=('', 'Not installed')), patch.object(v, '_spawn') as spawn:
            voice = v.VoiceLocal()
            self.assertFalse(voice.start()['available'])
            voice.stop()
            voice.close()
            spawn.assert_not_called()

    def test_deadline_terminates_stalled_worker(self):
        import threading
        real_timer = threading.Timer
        done = threading.Event()
        p = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b''))
        p.wait.side_effect = lambda: -1 if done.wait(2) else 0
        p.kill.side_effect = done.set
        with patch.object(v, '_spawn', return_value=p), patch.object(v.threading, 'Timer', side_effect=lambda delay, f, args: real_timer(.05, f, args)):
            self.voice.start()
            self.assertTrue(until(lambda: not self.voice.status()['listening']))
        self.assertIn('timed out', self.voice.status()['error'])


@unittest.skipUnless(os.name == 'nt', 'Windows only')
class NoDeviceIntegration(unittest.TestCase):
    def setUp(self):
        self.voice = v.VoiceLocal()
        self.addCleanup(self.voice.close)
        if not self.voice.status()['available']:
            self.skipTest('No local English dictation grammar')

    def test_release_before_ready(self):
        # Replace device access with a fail-fast assertion, not a mock recognizer.
        script = v._RECORD.replace('$engine.SetInputToDefaultAudioDevice()', 'throw "unexpected input request"')
        with patch.object(v, '_RECORD', script):
            self.voice.start()
            self.voice.stop()
            self.assertTrue(until(lambda: not self.voice.status()['listening']))
        self.assertIn('No speech', self.voice.status()['error'])

    def test_silent_one_shot(self):
        target = '$engine.SetInputToDefaultAudioDevice()'
        self.assertEqual(v._RECORD.count(target), 1)
        script = v._RECORD.replace(target, '''
          $silence=New-Object IO.MemoryStream(,(New-Object byte[] 32000))
          $fmt=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,'Sixteen','Mono')
          $engine.SetInputToAudioStream($silence,$fmt)
        ''')
        with patch.object(v, '_RECORD', script):
            self.voice.start()
            self.assertTrue(until(lambda: self.voice.status()['ready']))
            self.assertTrue(until(lambda: not self.voice.status()['listening']))
        self.assertIn('No speech', self.voice.status()['error'])


if __name__ == '__main__':
    unittest.main()
