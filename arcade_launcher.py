"""Windows cabinet window and process supervisor.

Reference build: a 3840×2160 playfield, 1280×390 marquee, and optional panel
lighting with two Ultimarc I-PAC Ultimate I/O controllers and a GRS TOS428.
Software: Windows, Edge, Python 3, LaunchBox, MAME 0.254, optional LEDBlinky.
Use your own legally obtained ROMs, catalog and media; none are bundled.

The LaunchBox root defaults to ~/LaunchBox and can be overridden with
CHARACTER_ARCADE_LAUNCHBOX. The expected MAME layout is Emulators/MAME 0.254
within LaunchBox and mame-merged/mame-merged alongside LaunchBox. Close other
cabinet software before starting. In a Windows command prompt, run
`"Start Arcade.cmd" -DryRun -NoPanelLights` to check display selection without
opening a window or touching panel outputs. Drop -DryRun when ready to launch.
Use -SingleDisplay if there is no marquee.
"""
import argparse
from contextlib import contextmanager, ExitStack
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass, asdict
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from diagnostics import READY_AREA, READY_MARKER, _directory, _windows_handles
from panel_bridge import validate_panel_profile, other_owners, require_no_other_owners

BASE = Path(__file__).resolve().parent
CABINET_PORT = 43827
CABINET_ORIGIN = f'http://127.0.0.1:{CABINET_PORT}'


@dataclass(frozen=True)
class Display:
    name: str
    x: int
    y: int
    width: int
    height: int
    primary: bool


def displays():
    user = C.windll.user32
    try:
        user.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    except AttributeError:
        user.SetProcessDPIAware()

    class Info(C.Structure):
        _fields_ = [('size', W.DWORD), ('monitor', W.RECT), ('work', W.RECT),
                    ('flags', W.DWORD), ('name', W.WCHAR * 32)]
    result = []

    @C.WINFUNCTYPE(W.BOOL, W.HANDLE, W.HDC, C.POINTER(W.RECT), W.LPARAM)
    def enum(monitor, dc, rect, arg):
        info = Info(); info.size = C.sizeof(info)
        if user.GetMonitorInfoW(W.HANDLE(monitor), C.byref(info)):
            r = info.monitor
            result.append(Display(info.name, r.left, r.top, r.right-r.left, r.bottom-r.top, bool(info.flags & 1)))
        return True
    if not user.EnumDisplayMonitors(None, None, enum, 0) or not result:
        raise RuntimeError('No interactive monitors found')
    return result


def select(discovered, main_name=None, marquee_name=None, single=False):
    def named(name):
        if not name: return None
        for d in discovered:
            if d.name.lower() == name.lower(): return d
        raise ValueError('Display not found: '+name)
    main, marquee = named(main_name), named(marquee_name)
    if single and marquee: raise ValueError('Single-display mode conflicts with marquee override')
    if not main:
        choices = [d for d in discovered if d != marquee]
        if not choices: raise ValueError('Need a separate main display')
        main = max(choices, key=lambda d: (d.width/d.height < 2.5, d.width*d.height, d.primary))
    if main == marquee: raise ValueError('Main and marquee cannot use same monitor')
    if not marquee and not single:
        # Do not take over an unrelated second desktop just because it exists.
        candidates = [d for d in discovered if d != main and d.width/d.height >= 2.5]
        if len(candidates) == 1: marquee = candidates[0]
    return main, marquee


def edge_path():
    for key in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
        if os.environ.get(key):
            p = Path(os.environ[key])/'Microsoft/Edge/Application/msedge.exe'
            if p.is_file(): return str(p)
    raise RuntimeError('Microsoft Edge not found')


def parse_ready(raw):
    match = re.fullmatch(r'(http://127\.0\.0\.1:([0-9]{1,5}))/?', raw.strip())
    if not match or not 0 < int(match[2]) < 65536: raise ValueError('Invalid loopback ready file')
    return match[1]


def wait_ready(proc, ready, timeout=60):
    until = time.monotonic()+timeout
    while time.monotonic()<until:
        if proc.poll() is not None: raise RuntimeError('Backend exited before it was ready')
        if ready.is_file():
            raw = ready.read_text(encoding='utf-8').strip()
            if raw: return parse_ready(raw)
        time.sleep(.12)
    raise TimeoutError('Backend did not publish a ready URL')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args): return None


def request_quit(origin):
    req = Request(parse_ready(origin)+'/api/quit', data=b'{}', headers={'Content-Type':'application/json','X-Cabinet':'1','Origin':origin})
    with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=2): pass


def edge_args(edge, directory, role, origin, display):
    return [edge, '--user-data-dir='+str(directory/role), '--app='+origin+('/' if role=='main' else '/marquee.html'),
            '--no-first-run','--no-default-browser-check','--disable-sync','--disable-background-mode',
            '--disable-features=msEdgeFirstRunExperience,msStartupBoost', '--start-fullscreen',
            f'--window-position={display.x},{display.y}',f'--window-size={display.width},{display.height}']


def browser_profile_home(root, temporary, role):
    if role == 'main':
        home = root/'browser'
        _directory(home/'main', create=True)
        return home
    return temporary


def owned_window(pid):
    user = C.windll.user32
    result = []
    @C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def enum(hwnd, unused):
        hwnd = W.HWND(hwnd); owner = W.DWORD()
        user.GetWindowThreadProcessId(hwnd, C.byref(owner))
        if owner.value == pid and user.IsWindowVisible(hwnd):
            cls = C.create_unicode_buffer(128); user.GetClassNameW(hwnd, cls, len(cls))
            if cls.value.startswith('Chrome_WidgetWin_'): result.append(hwnd); return False
        return True
    user.EnumWindows(enum, 0)
    return result[0] if result else None


def focus_main(hwnd):
    if not hwnd: return False
    u=C.windll.user32
    if u.IsIconic(hwnd): u.ShowWindow(hwnd,9)
    return bool(u.SetForegroundWindow(hwnd))  # OS may refuse; never synthesize keystrokes.


def backend_env(main, panel_mode='dry-run'):
    # Never forward a stale user/system environment opt-in from a normal launch.
    return dict(os.environ, PYTHONUNBUFFERED='1', AFTERHOURS_MAIN_DISPLAY=main.name,
                AFTERHOURS_PANEL=panel_mode)


def requested_panel_mode(attended=False, no_panel_lights=False):
    if attended:
        return 'attended'
    return 'dry-run' if no_panel_lights else 'browse-lights'


def select_panel_mode(root, requested):
    # Attended is explicit and fail-closed. Normal browsing can continue unlit.
    if requested == 'attended':
        validate_panel_profile(root)
    elif requested == 'browse-lights':
        try:
            validate_panel_profile(root, browse=True)
        except (OSError, RuntimeError) as exc:
            return 'dry-run', f'Browse lights unavailable; continuing without panel lights. {exc}'
    return requested, None


def place_window(hwnd, display):
    user = C.windll.user32
    if not user.SetWindowPos(hwnd,None,display.x,display.y,display.width,display.height,0x14):
        return False
    rect = W.RECT()
    # Edge/DWM may include a few invisible resize-border pixels.
    expected = (display.x,display.y,display.x+display.width,display.y+display.height)
    for _ in range(5):
        if user.GetWindowRect(hwnd,C.byref(rect)) and all(abs(a-b)<=12 for a,b in zip(
                (rect.left,rect.top,rect.right,rect.bottom),expected)):
            return True
        time.sleep(.1)
    return False


def run(edge, main, marquee, root, attended=False, no_panel_lights=False):
    import msvcrt
    _directory(root, create=True)
    with (root/'launcher.lock').open('a+b') as lock:
        lock.seek(0)
        try: msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError: raise RuntimeError('Cabinet launcher is already running') from None
        require_no_other_owners()
        mode, fallback = select_panel_mode(root, requested_panel_mode(attended, no_panel_lights))
        if fallback:
            print(fallback, file=sys.stderr, flush=True)
        return supervise(edge,main,marquee,root,mode,fallback)


@contextmanager
def spawn_backend(root, env):
    """Transfer a non-delete-sharing ready-home handle at process creation."""
    base = (root/READY_AREA).absolute()
    _directory(base, create=True)
    with _windows_handles() as (pin, _):
        handles = [pin(directory, 0x81, 3, True) for directory in (*reversed(base.parents), base)]
        folder = base/('run-'+uuid.uuid4().hex)
        folder.mkdir()
        # FILE_LIST_DIRECTORY makes Windows enforce this handle's share
        # mask; metadata-only access is not sufficient for a lifetime pin.
        handles.append(pin(folder, 0x81, 3, True))
        (folder/READY_MARKER).open('xb').close()
        ready = folder/'ready'
        startup = subprocess.STARTUPINFO(lpAttributeList={'handle_list': handles})
        try:
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            proc = subprocess.Popen([sys.executable, str(BASE/'server.py'), '--port', str(CABINET_PORT),
                                     '--ready-file', str(ready), '--data-dir', str(root)], cwd=BASE,
                                    env=env, startupinfo=startup, close_fds=True)
        finally:
            for handle in handles:
                os.set_handle_inheritable(handle, False)
        yield proc, ready


def supervise(edge, main, marquee, root, panel_mode, fallback=None):
    logdir=root/'launcher'; _directory(logdir, create=True)
    # Hourly scheduled cleanup owns retention; don't delete arbitrary *.log here.
    logpath=logdir/(time.strftime('%Y%m%d-%H%M%S')+f'-{os.getpid()}.log')
    print('Launcher log:',logpath,flush=True)
    with logpath.open('x',encoding='utf-8',buffering=1) as log, ExitStack() as lifetime:
        def emit(event,**fields):
            print(json.dumps({'ts':time.time(),'event':event,**fields}),file=log,flush=True)
        folder=None
        env=backend_env(main,panel_mode)
        p=None; origin=None; windows={}
        try:
            emit('launcher.mode',lighting=env['AFTERHOURS_PANEL'],main=main.name,marquee=marquee.name if marquee else None)
            if fallback:
                emit('launcher.panel_fallback',reason=fallback)
            p, ready = lifetime.enter_context(spawn_backend(root, env))
            emit('backend.spawn',pid=p.pid)
            ready_origin=wait_ready(p,ready)
            if ready_origin != CABINET_ORIGIN:
                raise RuntimeError('Backend did not bind the cabinet origin; browser was not opened')
            origin=ready_origin; emit('backend.ready')
            for role,display in [('marquee',marquee),('main',main)]:
                if display is None: continue
                if role == 'marquee':
                    # Edge is not a consumer of the backend ready home. Its
                    # disposable profile stays outside the maintenance sweep.
                    folder = Path(tempfile.mkdtemp(prefix='afterhours-cabinet-'))
                profile=browser_profile_home(root,folder,role)
                proc=subprocess.Popen(edge_args(edge,profile,role,origin,display),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                windows[role]=proc; until=time.monotonic()+15; hwnd=None
                while proc.poll() is None and time.monotonic()<until:
                    hwnd=owned_window(proc.pid)
                    if hwnd: break
                    time.sleep(.1)
                placed=bool(hwnd and place_window(hwnd,display))
                if placed:
                    emit('window.open',role=role,pid=proc.pid,monitor=display.name,placed=True)
                    if role=='main': emit('focus.start',accepted=focus_main(hwnd))
                elif role=='main': raise RuntimeError('Could not place the private Edge window on the playfield')
                else:
                    emit('marquee.unavailable',reason='placement' if hwnd else 'no_window',monitor=display.name)
                    print('Marquee could not be placed; continuing on the playfield.',file=sys.stderr)
                    close_edge(proc)
                    del windows[role]
            state_client=build_opener(ProxyHandler({}),NoRedirect()); playing=False
            while p.poll() is None:
                proc=windows['main']
                if proc.poll() is not None or not owned_window(proc.pid): emit('main.closed'); break
                try:
                    with state_client.open(origin+'/api/state',timeout=.7) as reply:
                        active=bool(json.load(reply)['playing'])
                    if playing and not active: emit('focus.return',accepted=focus_main(owned_window(proc.pid)))
                    playing=active
                except (OSError, ValueError, KeyError): pass
                time.sleep(.4)
            if p.poll() not in (None,0): raise RuntimeError(f'Backend exited with {p.returncode}')
        except BaseException as e:
            emit('launcher.error',kind=type(e).__name__); raise
        finally:
            if p and p.poll() is None:
                if origin:
                    try: request_quit(origin); p.wait(timeout=8 if panel_mode == 'dry-run' else 20)
                    except (OSError,subprocess.TimeoutExpired): emit('backend.quit_timeout')
                if p.poll() is None:
                    try: p.terminate(); p.wait(timeout=5)
                    except (OSError,subprocess.TimeoutExpired): emit('backend.close_failed')
            for role,proc in windows.items():
                try: close_edge(proc)
                except (OSError,subprocess.TimeoutExpired): emit('window.close_failed',role=role)
            if folder is not None:
                try: folder.rmdir()  # no recursive deletion without descendant proof
                except OSError: pass
            emit('launcher.closed',temporary_profiles_removed=folder is None or not folder.exists())


def close_edge(proc):
    if proc.poll() is None:
        hwnd=owned_window(proc.pid)
        if hwnd: C.windll.user32.PostMessageW(hwnd,0x10,0,0)
        try: proc.wait(timeout=4)
        except subprocess.TimeoutExpired: proc.terminate(); proc.wait(timeout=3)


def dry_run_report(edge, main, marquee, root, attended=False, no_panel_lights=False):
    requested = requested_panel_mode(attended, no_panel_lights)
    try:
        selected, fallback = select_panel_mode(root, requested)
        panel_ready = None if requested == 'dry-run' else selected == requested
    except (OSError, RuntimeError):  # invalid attended profile: no alternative mode
        selected, fallback, panel_ready = None, None, False
    try:
        owners=other_owners(); owner_check='ok'
    except (OSError, RuntimeError, KeyError, subprocess.SubprocessError):
        owners=None; owner_check='unavailable'
    return {'dry_run':True,'edge':edge,'python':sys.executable,'main':asdict(main),
            'marquee':asdict(marquee) if marquee else None,
            'panel_mode_requested':requested,'panel_mode_selected':selected,'panel_fallback':fallback,
            'private_panel_profile_valid':panel_ready,'competing_processes':owners,'owner_check':owner_check,
            'talk_expected':'Top-center button emits F3; physical mapping not checked',
            'voice_origin':CABINET_ORIGIN,'voice_profile_persistent':True,
            'server_file_present':(BASE/'server.py').is_file(),'launched':False}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dry-run',action='store_true')
    panel=ap.add_mutually_exclusive_group()
    panel.add_argument('--attended-panel',action='store_true')
    panel.add_argument('--no-panel-lights',action='store_true',help='Disable panel lighting for this launch')
    ap.add_argument('--single-display',action='store_true')
    ap.add_argument('--main-display')
    ap.add_argument('--marquee-display')
    args=ap.parse_args()
    if os.name!='nt': ap.error('Windows required')
    d=displays(); main,marquee=select(d,args.main_display,args.marquee_display,args.single_display); edge=edge_path()
    root=Path(os.environ['LOCALAPPDATA'])/'AfterHoursArcade'
    if args.dry_run:
        print(json.dumps(dry_run_report(edge,main,marquee,root,args.attended_panel,args.no_panel_lights),indent=2)); return
    if not (BASE/'server.py').is_file(): raise RuntimeError('Missing adjacent server.py')
    run(edge,main,marquee,root,args.attended_panel,args.no_panel_lights)


if __name__=='__main__': main()
