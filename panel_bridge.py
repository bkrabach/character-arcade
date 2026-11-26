"""Private LEDBlinky installation. `py panel_bridge.py --prepare` is copy-only.
The normal launcher requests browse lights; Attended Panel Test.cmd enables full output.
`py panel_bridge.py --check` reports configuration and Windows enumeration only.
The private installation must exist first. Never start this program in Big Box.
"""
import argparse
import csv
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from collections import deque
from xml.etree import ElementTree as ET
from diagnostics import data_root, _directory, _linked
from cabinet_audio import VolumeUnavailable


def prepare(root, source=Path('C:/LEDBlinky'), library=Path.home()/'LaunchBox'):
    root=Path(root).absolute(); dest=root/'panel'; source=source.resolve(); library=library.resolve(); mame=library/'Emulators/MAME 0.254'
    if any(root.is_relative_to(p) or p.is_relative_to(root) for p in (source,library)): raise ValueError('private directory required')
    _directory(root, create=True)
    if os.path.lexists(dest): raise FileExistsError('Panel snapshot already exists; no files overwritten.')
    staging=Path(tempfile.mkdtemp(prefix='panel-prepare-',dir=root))
    try:
        copy=staging/'LEDBlinky'; shutil.copytree(source,copy,ignore=shutil.ignore_patterns('*.log','Debug.zip','unins*','settings-old.ini'))
        m=staging/'MAME'; m.mkdir(); shutil.copytree(mame/'ctrlr',m/'ctrlr'); shutil.copytree(mame/'cfg',m/'cfg'); shutil.copyfile(mame/'mame.xml',m/'mame.xml'); shutil.copyfile(mame/'mame.ini',m/'mame.ini'); shutil.copyfile(library/'Data/BigBoxSettings.xml', staging/'BigBoxSettings.xml')
        cfg=copy/'settings.ini'; text=cfg.read_bytes().decode('latin1')
        for original,replacement in [(str(library/'Data/BigBoxSettings.xml'),str(dest/'BigBoxSettings.xml')),(str(mame),str(dest/'MAME')),(str(source),str(dest/'LEDBlinky'))]: text=re.sub(re.escape(original),lambda _: replacement,text,flags=re.I)
        text=re.sub(r'(?im)^[ \t]*UpdateMameIniOutput[ \t]*=[^\r\n]*','UpdateMameIniOutput=0',text)
        if 'UpdateMameIniOutput=0' not in text or any(s.lower() in text.lower() for s in (str(library),str(source))): raise ValueError('settings not fully isolated')
        if re.search(r'(?im)^[ \t]*Run\w*Command[ \t]*=[ \t]*[^\s]',text): raise ValueError('external command in profile')
        cfg.write_bytes(text.encode('latin1')); staging.rename(dest)
        return dest
    finally:
        if staging.exists(): shutil.rmtree(staging)


def other_owners(ignore_pids=()):
    names = r'(?:bigbox|launchbox|ledblinky(?:config)?|mame(?:32|64|ui(?:32|64)?)?)\.exe'
    tasklist = Path(os.environ['SystemRoot'])/'System32/tasklist.exe'
    data = subprocess.check_output([str(tasklist),'/FO','CSV','/NH'],timeout=3,
                                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    rows = list(csv.reader(data.decode('mbcs',errors='replace').splitlines()))
    if not rows or any(len(r) != 5 or not r[1].isdigit() for r in rows):
        raise RuntimeError('Cannot verify competing cabinet processes')
    return sorted({r[0].lower() for r in rows if int(r[1]) not in ignore_pids
                   and re.fullmatch(names,r[0],re.I)})


def require_no_other_owners(ignore_pids=()):
    if owners := other_owners(ignore_pids):
        raise RuntimeError('Close Big Box, LaunchBox, MAME and LEDBlinky before using the cabinet: '+', '.join(owners))


BROWSE_MODE = 'browse-lights'
BROWSE_FOLDER = 'LEDBlinkyBrowse'
BROWSE_SETTINGS = dict(UseGPWiz49='0', UseUltraStik='0', UseServoStik='0',
                       UseGRStos428='0', UseLEDBlinkyOutput='0', UseMameOutputs='0',
                       FEStartDefault='0', FEStartLWAFile='', CabFEStartLWAFile='')


def panel_executable(root, browse=False):
    exe = Path(root).absolute()/'panel'/ (BROWSE_FOLDER if browse else 'LEDBlinky') / 'LEDBlinky.exe'
    try:
        if _directory(exe.parent):
            info = exe.lstat()
            if not _linked(info) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                return exe
    except FileNotFoundError:
        pass
    raise RuntimeError('Prepare an isolated panel snapshot before attended operation.')


def validate_panel_profile(root, *, browse=False):
    return _validated_panel_profile(root, browse=browse)[0]


def _setting_values(text, key):
    return [v.strip() for v in re.findall(rf'(?im)^[ \t]*{key}[ \t]*=([^\r\n]*)',text)]


def _validated_panel_profile(root, *, browse=False):
    exe = panel_executable(root, browse)
    return _validate_exe_settings(exe, browse)


def _validate_exe_settings(exe, browse):
    path = exe.parent/'settings.ini'
    try: info = path.lstat()
    except FileNotFoundError: raise RuntimeError('Private LEDBlinky settings not found') from None
    if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 1024*1024:
        raise RuntimeError('Private LEDBlinky settings are not a local regular file')
    text = path.read_bytes().decode('latin1')
    if browse:
        for key, value in BROWSE_SETTINGS.items():
            if _setting_values(text, key) != [value]:
                raise RuntimeError('Unsafe or ambiguous browse lights setting: '+key)
    output = re.findall(r'(?im)^[ \t]*UpdateMameIniOutput[ \t]*=([^\r\n]*)',text)
    if [v.strip() for v in output] != ['0']:
        raise RuntimeError('Private LEDBlinky profile must disable MAME configuration writes')
    if re.search(r'(?im)^[ \t]*Run\w*Command[ \t]*=[ \t]*[^\s]',text):
        raise RuntimeError('Private LEDBlinky profile contains an external command')
    # These installed profile paths must never point at the Big Box installation.
    panel = exe.parent.parent
    for key, base in [('FESettingsFile',panel),('Colors_ini',exe.parent),('MameFolder',panel/'MAME'),
                      ('MameControllerFile',panel/'MAME'),('MameControlsFile',exe.parent),('MameXmlFile',panel/'MAME')]:
        values = re.findall(rf'(?im)^[ \t]*{key}[ \t]*=([^\r\n]*)',text)
        if not values and key != 'MameFolder': continue
        if len(values) != 1:
            raise RuntimeError('Missing or duplicate private LEDBlinky setting: '+key)
        target = Path(values[0].strip())
        if not target.is_absolute() or not target.is_relative_to(base) or '..' in target.parts:
            raise RuntimeError('LEDBlinky setting points outside the private profile: '+key)
        folder = target if key == 'MameFolder' else target.parent
        if not _directory(folder): raise RuntimeError('Missing private LEDBlinky directory: '+key)
        if key != 'MameFolder' and _linked(target.lstat()):
            raise RuntimeError('Redirected private LEDBlinky file: '+key)
    return exe, text


def prepare_browse(root):
    """One-time local copy; keep Big Box and the attended profile unchanged."""
    exe, text = _validated_panel_profile(root)
    src = exe.parent
    dest = src.with_name(BROWSE_FOLDER)
    if os.path.lexists(dest):
        return validate_panel_profile(root, browse=True)
    for key, value in BROWSE_SETTINGS.items():
        if len(_setting_values(text, key)) != 1:
            raise RuntimeError('Missing or duplicate setting in attended profile: '+key)
        text = re.sub(rf'(?im)^[ \t]*{key}[ \t]*=[^\r\n]*', lambda _: f'{key}={value}', text)
    # Share only the existing private, read-only MAME inputs; relocate LEDBlinky-local paths.
    text = re.sub(re.escape(str(src))+r'(?=[\\/]|$)', lambda _: str(dest), text, flags=re.I|re.M)
    with tempfile.TemporaryDirectory(prefix='browse-prepare-', dir=dest.parent) as tmp:
        staging = Path(tmp)/'copy'
        def ignore(folder, names):
            excluded = set()
            for name in names:
                if name.lower().endswith(('.log','.zip')) or name.lower().startswith(('debug','settings-old')):
                    excluded.add(name)
                    continue
                info = (Path(folder)/name).lstat()
                if _linked(info) or (not stat.S_ISDIR(info.st_mode) and
                    (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1)):
                    raise RuntimeError('Linked or special file in private LEDBlinky snapshot')
            return excluded
        shutil.copytree(src, staging, ignore=ignore)
        (staging/'settings.ini').write_bytes(text.encode('latin1'))
        # Validate relocated paths at their final location before reporting readiness.
        staging.rename(dest)
        try:
            return validate_panel_profile(root, browse=True)
        except BaseException:
            shutil.rmtree(dest)
            raise


def _check_input_map(exe):
    path = exe.with_name('LEDBlinkyInputMap.xml')
    info = path.lstat()
    if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 1024*1024:
        raise RuntimeError('Input map is not a local regular file of the expected size')
    root = ET.parse(path).getroot()
    mappings = [dict(name=node.get('name'), type=node.get('type'), id=node.get('id'),
                     mapped_ports=len(node.findall('port'))) for node in root.findall('ledController')]
    if not mappings:
        raise RuntimeError('No LED controllers are defined in the input map')
    return mappings


def _windows_devices():
    """Present-device inventory only; never opens a controller or serial port."""
    powershell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    query = r'''
$ErrorActionPreference = 'Stop'
$ports = @(); $usb = @()
foreach ($device in Get-PnpDevice -PresentOnly) {
    if ($device.Class -eq 'Ports' -and $device.FriendlyName -match '\bCOM[0-9]+\b') {
        $ports += [string]$Matches[0]
    }
    if ($device.InstanceId -match '^USB\\(VID_D209&PID_[0-9A-F]{4})\\') {
        $usb += @{ hardware_id = [string]$Matches[1]; status = [string]$device.Status }
    }
}
@{ serial_ports = @($ports | Sort-Object -Unique); ultimarc_usb = $usb } | ConvertTo-Json -Compress -Depth 3
'''
    data = subprocess.check_output([str(powershell),'-NoProfile','-NonInteractive','-Command',query],
                                   timeout=12, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    report = json.loads(data)
    if not isinstance(report, dict) or not all(isinstance(report.get(k), list) for k in ('serial_ports','ultimarc_usb')):
        raise RuntimeError('Unexpected Windows device inventory')
    return report


def panel_preflight(root):
    report = dict(read_only=True, physical_output_tested=False, profile_valid=False,
                  competing_processes=None, mapped_controllers=None, device_inventory=None, warnings=[])
    warnings = report['warnings']
    try:
        exe, text = _validated_panel_profile(root)
    except (OSError, RuntimeError) as exc:
        warnings.append(f'Private profile: {exc}')
    else:
        report['profile_valid'] = True
        configured = {}
        for key in ('DemoGameControls', 'DemoScrollDelay', 'DemoDuration', 'FEStartLWAFile', 'UseGRStos428'):
            values = re.findall(rf'(?im)^[ \t]*{key}[ \t]*=([^\r\n]*)',text)
            configured[key] = values[0].strip() if len(values) == 1 else None
        report['profile_options'] = configured
        report['browse_command'] = '15 <rom> MAME (lights only; no timed Game Selected demo)'
        if configured['FEStartLWAFile']:
            warnings.append('An FE startup animation is configured; observe whether it overrides the first highlight.')
        try:
            report['mapped_controllers'] = _check_input_map(exe)
        except (OSError, RuntimeError, ET.ParseError) as exc:
            warnings.append(f'Input map: {exc}')
    if os.name == 'nt':
        try:
            report['competing_processes'] = other_owners()
        except (OSError, RuntimeError, KeyError, subprocess.SubprocessError):
            warnings.append('Unable to verify competing cabinet processes.')
        try:
            report['device_inventory'] = _windows_devices()
        except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError):
            warnings.append('Unable to enumerate Windows devices.')
    else:
        warnings.append('Windows process and device inventory unavailable on this platform.')
    if report.get('profile_options', {}).get('UseGRStos428') == '1':
        inventory = report['device_inventory']
        if inventory is not None and not inventory['serial_ports']:
            warnings.append('GRS tos428 is enabled but Windows enumerated no COM ports.')
        else:
            warnings.append('GRS tos428 is enabled; this check does not identify or open its COM port.')
    if report['competing_processes']:
        warnings.append('Close the listed processes before attended output.')
    warnings.append('Windows enumeration and the input map do not confirm LEDBlinky controller recognition or physical output.')
    return report


PANEL_OWNER_NAME = r'Global\AfterHoursArcade.PanelOwner.v1'


def acquire_panel_owner():
    """A kernel lease, independent of checkout/data path; never steal possession."""
    if os.name != 'nt':
        return lambda: None  # Synthetic/offline Panel tests only.
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, False, PANEL_OWNER_NAME)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    if error == 183:
        kernel.CloseHandle(handle)
        raise RuntimeError('Another AfterHours cabinet already owns the panel.')
    return lambda: kernel.CloseHandle(handle)

class _VolumeInput:
    def __init__(self):
        self.user = ctypes.WinDLL('user32')
        self.user.GetForegroundWindow.argtypes = []
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.user.GetAsyncKeyState.restype = ctypes.c_short

    def foreground_pid(self):
        hwnd = self.user.GetForegroundWindow()
        pid = wintypes.DWORD()
        if hwnd and self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
            return pid.value
        return None

    def keys(self):
        # Existing cabinet OEM Plus/Minus; don't inject or consume keyboard input.
        plus, minus, *modifiers = (bool(self.user.GetAsyncKeyState(key) & 0x8000)
                                  for key in (0xBB, 0xBD, 0x10, 0x11, 0x12, 0x5B, 0x5C))
        return plus, minus, any(modifiers)


class GameVolumeKeys:
    """Observe volume keys only for the living, foreground cabinet-owned game.

    ``owned_game`` returns the current Popen object or None under cabinet lock.
    This listener neither sends MAME commands nor depends on the lighting mode.
    """
    def __init__(self, master, owned_game, log):
        self.master = master
        self.owned_game = owned_game
        self.log = log
        self._stop = threading.Event()
        self._worker = None
        self._child = None
        self._armed = False

    def start(self):
        if os.name != 'nt' or self._worker is not None or self._stop.is_set():
            return
        try:
            inputs = _VolumeInput()
        except (OSError, AttributeError):
            self.log('game.volume.input', status='unavailable')
            return
        self._worker = threading.Thread(target=self._run, args=(inputs,), daemon=True)
        self._worker.start()

    def _run(self, inputs):
        while not self._stop.wait(0.025):
            self._sample(inputs)

    def _focused(self, inputs, child):
        return (not self._stop.is_set() and child is not None and child.poll() is None
                and inputs.foreground_pid() == child.pid)

    def _sample(self, inputs):
        child = self.owned_game()
        if not self._focused(inputs, child):
            self._child, self._armed = None, False
            return
        if child is not self._child:
            self._child, self._armed = child, False
        plus, minus, modified = inputs.keys()
        if not (plus or minus):
            self._armed = True
            return
        armed, self._armed = self._armed, False
        if not armed or modified or plus == minus:
            return

        def allowed():
            return self.owned_game() is child and self._focused(inputs, child)

        if allowed():
            try:
                # The guard runs again after acquiring the mixer lock and endpoint.
                result = self.master.adjust(5 if plus else -5, still_allowed=allowed)
            except VolumeUnavailable:
                self.log('game.volume.button', status='unavailable')
            else:
                if result is not None:
                    self.log('game.volume.button', status='confirmed')

    def close(self):
        self._stop.set()
        if self._worker is not None:
            self._worker.join(timeout=1)


SETTLE_SECONDS = 0.090


class Panel:
    def __init__(self,root,log):
        self.log=log; self.folder=Path(root)/'panel/LEDBlinky'
        self.mode = os.environ.get('AFTERHOURS_PANEL')
        self.browse = self.mode == BROWSE_MODE
        self.live = self.mode in ('attended', BROWSE_MODE)
        self.worker = None
        self.condition = threading.Condition()
        self.lifecycle = deque()
        self.selection = self.pending = None
        self.highlight_revision = 0
        self.phase = 'browse'
        self.closed = False
        self.release_owner = None
        self.resident = None
        self.cli = None
        if self.live:
            try:
                self.exe = validate_panel_profile(root, browse=self.browse)
                self.folder = self.exe.parent
            except (OSError, RuntimeError):
                if not self.browse: raise
                self.live = False
                self.log('panel.disabled',reason='browse_profile_invalid')
        self.release_owner = acquire_panel_owner()
        try:
            if self.live:
                require_no_other_owners()
                self.worker = threading.Thread(target=self._run,daemon=True)
                self.worker.start()
        except BaseException:
            self._release()
            raise
    def _release(self):
        if release := self.release_owner:
            self.release_owner = None
            release()
    @property
    def lighting(self):
        return self.mode if self.live else 'dry-run'
    def check_game_start(self):
        """Call immediately before spawning MAME, while no owned game is active."""
        if os.name == 'nt':
            with self.condition:
                ours = tuple(p.pid for p in (self.resident, self.cli)
                             if self.live and p is not None and p.poll() is None)
                require_no_other_owners(ours)
    def event(self,code,rom=''):
        if not self.live: return
        if code not in (1,2,3,4,5,6,9) or code in (3,9) and not re.fullmatch('[a-z0-9_]{1,32}',rom): raise ValueError('Invalid panel event')
        with self.condition:
            if not self.live or self.closed or self.phase == 'quit': return
            if code == 9:
                if self.phase != 'browse': return
                # Repeated notifications for the same current target must not postpone it.
                if rom == self.selection and self.pending is not None: return
                self.selection = rom
                self.pending = time.monotonic() + SETTLE_SECONDS
            else:
                self.pending = None
                if not self.browse or code in (1,2):
                    self.lifecycle.append((code, rom))
                self.phase = {1:'browse', 2:'quit', 3:'game', 4:'browse', 5:'sleep', 6:'browse'}[code]
                if code == 3: self.selection = rom
                if code in (4,6) and self.selection:
                    self.pending = time.monotonic() + SETTLE_SECONDS
            self.highlight_revision += 1
            self.condition.notify()

    def _next(self):
        with self.condition:
            while True:
                if self.lifecycle:
                    code, rom = self.lifecycle.popleft()
                    return code, rom, None
                if self.closed: return None
                delay = None if self.pending is None else self.pending - time.monotonic()
                if delay is not None and delay <= 0:
                    self.pending = None
                    # Readme.txt: 15 = Set Game (lights only). Unlike FE event 9,
                    # this doesn't start DemoDuration or depend on DemoScrollDelay.
                    return 15, self.selection, self.highlight_revision
                self.condition.wait(delay)

    def _run(self):
        try:
            self._dispatch()
        finally:
            if self.resident is not None and self.resident.poll() is None:
                try:
                    self.resident.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self.log('panel.error',reason='resident_did_not_exit')
                    # Leave the actual resident visible to the next owner check.

    def _dispatch(self):
        while True:
            item=self._next()
            if item is None: break
            code,rom,revision=item
            args = [rom,'MAME'] if code == 3 else ['15',rom,'MAME'] if code == 15 else [str(code)]
            started = time.monotonic()
            try:
                if code == 1: require_no_other_owners()
                # Keep the final check and process creation together: a newer browse or
                # lifecycle intent can invalidate a highlight already taken off the queue.
                with self.condition:
                    if code == 15 and (self.closed or revision != self.highlight_revision):
                        continue
                    p=subprocess.Popen([str(self.exe),*args],cwd=self.folder,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    if code == 1:
                        self.resident = p
                    else:
                        self.cli = p
                self.log('panel.dispatched',code=code,rom=rom,pid=p.pid)
                if code==1:
                    # Resident may remain alive; allow initialization before sending more events.
                    try:
                        if p.wait(timeout=1.5): raise RuntimeError('LEDBlinky startup failed')
                    except subprocess.TimeoutExpired: pass
                else:
                    try: result = p.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        try:
                            p.kill()  # Only the individual CLI child we dispatched.
                            p.wait(timeout=1)
                        except (OSError, subprocess.SubprocessError) as exc:
                            # Never launch a second CLI process when this one may still be running.
                            self.live = False
                            self.log('panel.error',reason='child_shutdown_unconfirmed',error=type(exc).__name__,code=code,rom=rom)
                            break
                        self.log('panel.error',error='TimeoutExpired',code=code,rom=rom,
                                 duration_ms=round(1000*(time.monotonic()-started)))
                    else:
                        self.log('panel.error' if result else 'panel.cli_exit',code=code,rom=rom,result=result,
                                 duration_ms=round(1000*(time.monotonic()-started)))
                    with self.condition:
                        self.cli = None
            except (OSError, RuntimeError, subprocess.SubprocessError) as e:
                self.log('panel.error',error=type(e).__name__,code=code)
                if code == 1 or self.cli is not None:
                    # Failed startup or an unconfirmed command state: do not overlap further commands.
                    self.live = False
                    break
    def close(self):
        with self.condition:
            self.pending = None
            self.closed = True
            self.condition.notify()
        if self.worker:
            self.worker.join(timeout=10)
            if self.worker.is_alive(): self.log('panel.error',reason='shutdown_timeout')
            else: self._release()
        else: self._release()
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--prepare',action='store_true')
    action.add_argument('--check',action='store_true')
    action.add_argument('--prepare-browse',action='store_true')
    args = parser.parse_args()
    if args.prepare_browse:
        print('Browse lights profile ready:',prepare_browse(data_root()))
    elif args.check:
        print(json.dumps(panel_preflight(data_root()),indent=2))
    else:
        print(prepare(data_root()))
