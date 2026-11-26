"""Local-only Windows voice. Only an explicit UI gesture should call start/speak.
Status contains a private draft: never log responses, and use Cache-Control: no-store.
No audio files, subprocess transcripts, cloud services or shell interpolation.
"""
import base64
import json
import os
import subprocess as sp
import threading


_COMMON = """
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object Text.UTF8Encoding($false)
if (![Environment]::UserInteractive -or [Diagnostics.Process]::GetCurrentProcess().SessionId -eq 0) { exit 4 }
Add-Type -AssemblyName System.Speech
"""
_ENGINE = """
$ri=[System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | Where-Object { $_.Culture.TwoLetterISOLanguageName -eq 'en' } | Select-Object -First 1
if (!$ri) { exit 3 }
$engine=New-Object System.Speech.Recognition.SpeechRecognitionEngine($ri)
$engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
"""
_PROBE = _COMMON + _ENGINE + """
try { [Console]::WriteLine($ri.Culture.Name) } finally { $engine.Dispose() }
"""
# A single pending pipe read is also a dead-parent detector (EOF). A short tap
# released during PowerShell startup must never result in later capture.
_RECORD = _COMMON + _ENGINE + """
try {
  $inputPipe=[Console]::OpenStandardInput()
  $byte=New-Object byte[] 1
  $release=$inputPipe.BeginRead($byte,0,1,$null,$null)
  if ($release.AsyncWaitHandle.WaitOne(1)) { exit 0 }
  $engine.InitialSilenceTimeout=[TimeSpan]::FromSeconds(6)
  $engine.BabbleTimeout=[TimeSpan]::FromSeconds(4)
  Register-ObjectEvent $engine RecognizeCompleted -SourceIdentifier finished | Out-Null
  $engine.SetInputToDefaultAudioDevice()
  $engine.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Single)
  [Console]::WriteLine('READY')
  $clock=[Diagnostics.Stopwatch]::StartNew(); $ending=$false
  while ($clock.Elapsed.TotalSeconds -lt 15) {
    $e=Get-Event -SourceIdentifier finished -ErrorAction SilentlyContinue
    if ($e) {
      $a=$e.SourceEventArgs
      if ($a.Error) { exit 2 }
      if (!$a.Cancelled -and $a.Result) { [Console]::WriteLine((ConvertTo-Json -Compress -InputObject $a.Result.Text)) }
      break
    }
    if (!$ending -and ($release.IsCompleted -or $clock.Elapsed.TotalSeconds -ge 12)) {
      $ending=$true; $engine.RecognizeAsyncStop()
    }
    Start-Sleep -Milliseconds 35
  }
} finally { $engine.Dispose() }
"""
_TTS = _COMMON + """
[Console]::InputEncoding=New-Object Text.UTF8Encoding($false)
$s=New-Object System.Speech.Synthesis.SpeechSynthesizer
try { $s.Speak([Console]::In.ReadToEnd()) } finally { $s.Dispose() }
"""


def _command(script):
    if os.name != 'nt':
        raise OSError('Windows required')
    exe = os.path.join(os.environ['SystemRoot'], 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    return [exe, '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand',
            base64.b64encode(script.encode('utf-16-le')).decode('ascii')]


def _probe():
    try:
        r = sp.run(_command(_PROBE), stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.DEVNULL,
                   creationflags=sp.CREATE_NO_WINDOW, timeout=8)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.decode('utf-8').strip(), ''
        if r.returncode == 4:
            return '', 'Voice requires an interactive Windows desktop.'
    except (OSError, ValueError, sp.TimeoutExpired):
        pass
    return '', 'Windows English desktop dictation is unavailable; type instead.'


def _spawn(script):
    return sp.Popen(_command(script), stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL,
                    creationflags=sp.CREATE_NO_WINDOW)


class VoiceLocal:
    def __init__(self):
        self._lock = threading.RLock()
        self._culture, self._error = _probe()
        self._rec = self._tts = None
        self._closed = False
        self._phase = 'idle'
        self._text = ''
        self._expiry = None

    def status(self):
        with self._lock:
            return dict(available=bool(self._culture) and not self._closed, listening=self._rec is not None,
                        ready=self._phase == 'listening', phase=self._phase, culture=self._culture,
                        text=self._text, error=self._error)

    def start(self):
        with self._lock:
            if self._rec or self._closed or not self._culture:
                return self.status()
            self._clear()
            self._kill(self._tts)
            self._error = ''
            try:
                p = self._rec = _spawn(_RECORD)
            except OSError:
                self._error = 'Could not start local recognition.'
                return self.status()
            self._phase = 'starting'
            threading.Thread(target=self._receive, args=(p,), daemon=True).start()
            return self.status()

    @staticmethod
    def _kill(p):
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass

    def _clear(self):
        self._text = ''
        if self._expiry:
            self._expiry.cancel()
            self._expiry = None

    def _expire(self, owner):
        with self._lock:
            if self._expiry is owner:
                self._clear()

    def _receive(self, p):
        watchdog = threading.Timer(21, self._kill, (p,))
        watchdog.daemon = True
        watchdog.start()
        text = error = ''
        try:
            with p.stdout:
                if p.stdout.readline().strip() == b'READY':
                    with self._lock:
                        if self._rec is p and self._phase == 'starting':
                            self._phase = 'listening'
                    line = p.stdout.readline(32768)
                    if line:
                        draft = json.loads(line.decode('utf-8'))
                        if isinstance(draft, str):
                            text = draft.strip()[:2000]
            if p.wait() != 0:
                error = 'Recognition unavailable or timed out. Check microphone access or type instead.'
            elif not text:
                error = 'No speech recognized. Wait for the microphone to be ready, then speak.'
        except (OSError, ValueError):
            error = 'Could not read local recognition result.'
        finally:
            self._kill(p)
            p.wait()
            watchdog.cancel()
            with self._lock:
                p.stdin.close()
                if self._rec is p:
                    self._rec = None
                    self._phase = 'idle'
                    if not self._closed:
                        self._text, self._error = ('' if error else text), error
                        if self._text:
                            timer = threading.Timer(60, lambda: self._expire(timer))
                            timer.daemon = True
                            self._expiry = timer
                            timer.start()

    def stop(self):
        with self._lock:
            if self._rec and self._phase != 'stopping':
                self._phase = 'stopping'
                try:
                    self._rec.stdin.close()  # EOF flushes in-flight recognition
                except OSError:
                    self._kill(self._rec)
            return self.status()

    def speak(self, text):
        """Optional local playback; do not call unless the user enabled speech."""
        with self._lock:
            if self._closed or self._rec or not isinstance(text, str) or not text.strip():
                return False
            self._kill(self._tts)
            try:
                p = self._tts = _spawn(_TTS)
            except OSError:
                return False
            threading.Thread(target=self._say, args=(p, text[:1000]), daemon=True).start()
            return True

    def _say(self, p, text):
        try:
            p.communicate(text.encode('utf-8'), timeout=45)
        except (sp.TimeoutExpired, OSError):
            self._kill(p)
            p.communicate()
        finally:
            with self._lock:
                if self._tts is p:
                    self._tts = None

    def close(self):
        with self._lock:
            self._closed = True
            self._clear()
            for p in (self._rec, self._tts):
                self._kill(p)
            self._rec = self._tts = None
            self._phase = 'idle'
            self._error = ''
