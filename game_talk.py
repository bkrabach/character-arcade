"""Observe the dedicated F3 edge and broker bounded requests to our child MAME."""
import ctypes, os, shutil, struct, threading, time, uuid, zlib
from ctypes import wintypes as W
from pathlib import Path

from cabinet_audio import game_mix_percent, live_audio_args

_MAX_SNAPSHOT = 8 * 1024 * 1024


def _complete_png(image):
    """Check PNG framing and checksums without decoding or expanding pixels."""
    if not 57 <= len(image) <= _MAX_SNAPSHOT or not image.startswith(b'\x89PNG\r\n\x1a\n'):
        return False
    view = memoryview(image)
    offset, has_data = 8, False
    while offset + 12 <= len(view):
        size, tag = struct.unpack_from('>I4s', view, offset)
        end = offset + 8 + size
        if end + 4 > len(view) or zlib.crc32(view[offset + 4:end]) != struct.unpack_from('>I', view, end)[0]:
            return False
        if offset == 8:
            if tag != b'IHDR' or size != 13 or not all(struct.unpack_from('>II', view, offset + 8)):
                return False
        elif tag == b'IHDR':
            return False
        if tag == b'IDAT' and size:
            has_data = True
        if tag == b'IEND':
            return has_data and size == 0 and end + 4 == len(view)
        offset = end + 4
    return False


class GameAssistance:
    """Single-flight private on-disk IPC; never sends arbitrary commands or OS input."""

    def __init__(self, work, percent, rom):
        if not isinstance(rom, str) or not 1 <= len(rom) <= 32 or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789_' for c in rom):
            raise ValueError('Invalid assistance ROM profile')
        self.audio = live_audio_args(game_mix_percent(percent))
        self.run = uuid.uuid4().hex
        self.path = work / ('assist-' + self.run)
        self.lock = threading.Lock()
        self.disabled = False
        source = Path(__file__).with_name('mame_assist.lua').read_text(encoding='ascii')
        self.path.mkdir()
        try:
            self.script = self.path / 'boot.lua'
            with self.script.open('x', encoding='ascii') as f:
                f.write(f'local function start()\nlocal home = "{self.path.name}"\n'
                        f'local initial_db = {self.audio[-1]}\nlocal expected_rom = "{rom}"\n'
                        + source + '\nend\nlocal ok, err = pcall(start)\n'
                        'if not ok then print("Cabinet game assistance unavailable: " .. tostring(err)) end\n')
        except OSError:
            self.close()
            raise

    def launch_args(self):
        return self.audio + ['-autoboot_script', str(self.script), '-autoboot_delay', '0', '-snapview', 'native']

    @property
    def ready(self):
        return not self.disabled and self.f3_safe

    @property
    def f3_safe(self):
        # A timed-out assist doesn't undo the process-local F3 reservation.
        try:
            with (self.path / 'ready').open('rb') as f:
                return f.read(32) == b'mame-assist-v1'
        except OSError:
            return False

    @staticmethod
    def argument(action, value):
        if action in ('pause', 'resume', 'exit', 'snapshot', 'settings') and value is None:
            return '-'
        if action == 'coin' and type(value) is int and 1 <= value <= 4:
            return str(value)
        if action == 'duck' and type(value) is bool:
            return 'on' if value else 'off'
        raise ValueError('Invalid game assistance request')

    def request(self, proc, action, value=None):
        arg = self.argument(action, value)
        if not self.lock.acquire(blocking=False):
            return {'ok': False, 'status': 'busy'}
        try:
            return self._request(proc, action, arg)
        finally:
            self.lock.release()

    def _request(self, proc, action, arg):
        if not self.ready or proc.poll() is not None:
            return {'ok': False, 'status': 'unavailable'}
        ident = uuid.uuid4().hex
        tmp, req, ack, png, lease = (self.path / (ident + ext) for ext in
                                     ('.tmp', '.req', '.ack', '.png', '.lease'))
        published = False
        try:
            if action == 'snapshot':
                lease.touch(exist_ok=False)
            with tmp.open('xb') as f:
                f.write(f'{action} {arg}\n'.encode('ascii'))
            tmp.rename(req)
            published = True
            until = time.monotonic() + 0.85
            while time.monotonic() < until:
                try:
                    with ack.open('rb') as f:
                        code = f.read(32).decode('ascii')
                except FileNotFoundError:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.015)
                    continue
                if code != 'ok':
                    if code not in ('no_screen', 'capture_failed', 'no_coin_input', 'ambiguous_coin',
                                    'menu_open', 'not_playing', 'coin_cooldown', 'invalid', 'unconfirmed'):
                        code = 'unconfirmed'
                    if code == 'unconfirmed':
                        self.disabled = True
                    return {'ok': False, 'status': code}
                if action == 'snapshot':
                    # This is the emulated framebuffer only. Return bytes to the local
                    # caller and immediately delete the scratch copy. No automatic upload.
                    try:
                        with png.open('rb') as f:
                            image = f.read(_MAX_SNAPSHOT + 1)
                    except OSError:
                        return {'ok': False, 'status': 'capture_failed'}
                    if not _complete_png(image):
                        return {'ok': False, 'status': 'capture_failed'}
                    if proc.poll() is not None or not self.ready:
                        return {'ok': False, 'status': 'unavailable'}
                    return {'ok': True, 'status': 'captured', 'png': image}
                if action != 'exit':
                    return {'ok': True, 'status': 'pulse_sent' if action == 'coin' else 'applied'}
                # Scheduling exit isn't proof the child has exited. Wait within budget.
                if proc.poll() is not None:
                    return {'ok': True, 'status': 'exited'}
                time.sleep(0.015)
            try:
                req.unlink()
            except OSError:
                # Already claimed or not safely removable. No replay; await next game.
                self.disabled = True
                return {'ok': False, 'status': 'unconfirmed'}
            return {'ok': False, 'status': 'canceled'}
        except (OSError, UnicodeError):
            if published:
                self.disabled = True
            return {'ok': False, 'status': 'unconfirmed' if published else 'unavailable'}
        finally:
            # Revoke the lease first. If MAME finishes after this cleanup, it
            # sees the revoked lease and removes any late scratch outputs itself.
            for path in (lease, tmp, req, ack, png, ack.with_suffix('.ack.tmp')):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

    def close(self):
        with self.lock:
            self.disabled = True
            shutil.rmtree(self.path, ignore_errors=True)

def edge(keys, previous):
    down,shift,ctrl,alt=keys
    return down and not previous and not(shift or ctrl or alt)

class GameTalk:
    def __init__(self,cab,journal):
        self.seq=0;self.stop=threading.Event();self.cab=cab;self.j=journal
        if os.name=='nt': threading.Thread(target=self.run,daemon=True).start()
    def run(self):
        user=ctypes.windll.user32;user.GetForegroundWindow.restype=W.HWND;prev=True;lastchild=None
        while not self.stop.wait(.035):
            with self.cab._lock: child,assist=self.cab._proc,self.cab._assist
            if child is None or assist is None or not assist.f3_safe:
                prev=True;lastchild=None;continue
            hwnd=user.GetForegroundWindow(); pid=W.DWORD();user.GetWindowThreadProcessId(W.HWND(hwnd),ctypes.byref(pid))
            if pid.value!=child.pid: prev=True;lastchild=None;continue
            keys=tuple(bool(user.GetAsyncKeyState(v)&0x8000) for v in (0x72,0x10,0x11,0x12))
            if lastchild is child and edge(keys,prev):
                with self.cab._lock:
                    if self.cab._proc is child and not self.stop.is_set():
                        self.seq+=1;self.j.log('game.talk.button')
            lastchild=child;prev=keys[0]
    def close(self):self.stop.set()
