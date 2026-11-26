"""Windows master volume and independent automatic MAME 0.254 mix."""
from contextlib import contextmanager
import ctypes
from math import log10
import os
from threading import Lock
from uuid import UUID

# Cabinet baseline: leave headroom for voice over games even with ducking off.
# This is a game-only trim, independent of the Windows endpoint level.
GAME_MIX_GAIN = 0.5


def game_mix_percent(percent):
    if type(percent) is not int or not 0 <= percent <= 100:
        raise ValueError('Volume must be a whole percent from 0 to 100')
    return round(percent * GAME_MIX_GAIN)


def mame_audio_args(percent):
    """Match browser media amplitude as closely as MAME's whole-dB steps allow."""
    if type(percent) is not int or not 0 <= percent <= 100:
        raise ValueError('Volume must be a whole percent from 0 to 100')
    if percent == 0:
        # Finite attenuation is not silence. Disable only the child's sound output.
        return ['-sound', 'none']
    return ['-volume', str(round(20 * log10(percent / 100)))]


def live_audio_args(percent):
    """Keep sound initialized for automatic in-game mix changes.

    MAME 0.254's Windows XAudio2 backend maps -32..0 to linear 0..1,
    unlike DirectSound's dB mapping. Pin the backend for consistent semantics.
    """
    if type(percent) is not int or not 0 <= percent <= 100:
        raise ValueError('Volume must be a whole percent from 0 to 100')
    return ['-sound', 'xaudio2', '-volume', str(round(32 * percent / 100) - 32)]


class VolumeUnavailable(RuntimeError):
    """There is no usable Windows master volume; never fall back to game mix."""


_HR = ctypes.c_int32
_BOOL = ctypes.c_int32
_PTR = ctypes.c_void_p
_FLOAT = ctypes.c_float


def _guid(value):
    return (ctypes.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


_DEVICE_ENUMERATOR = _guid('BCDE0395-E52F-467C-8E3D-C4579291692E')
_IID_ENUMERATOR = _guid('A95664D2-9614-4F35-A746-DE8DB63617E6')
_IID_ENDPOINT_VOLUME = _guid('5CDF2C82-841E-4546-9722-0CF74078229A')
_CLSCTX_ALL = 23


def _check(hr, operation):
    if hr < 0:
        raise VolumeUnavailable(f'Windows system volume unavailable ({operation}: 0x{hr & 0xffffffff:08X})')


def _com_call(obj, slot, result, argtypes, *args):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(_PTR))).contents
    return ctypes.WINFUNCTYPE(result, _PTR, *argtypes)(table[slot])(obj, *args)


class _EndpointVolume:
    def __init__(self, obj):
        self.obj = obj

    def _call(self, slot, name, argtypes, *args):
        _check(_com_call(self.obj, slot, _HR, argtypes, *args), name)

    def get_scalar(self):
        scalar = _FLOAT()
        self._call(9, 'GetMasterVolumeLevelScalar', (ctypes.POINTER(_FLOAT),), ctypes.byref(scalar))
        return scalar.value

    def set_scalar(self, scalar):
        self._call(7, 'SetMasterVolumeLevelScalar', (_FLOAT, _PTR), scalar, None)

    def get_muted(self):
        muted = _BOOL()
        self._call(15, 'GetMute', (ctypes.POINTER(_BOOL),), ctypes.byref(muted))
        return bool(muted.value)

    def set_muted(self, muted):
        self._call(14, 'SetMute', (_BOOL, _PTR), muted, None)


@contextmanager
def _default_endpoint():
    if os.name != 'nt':
        raise VolumeUnavailable('Windows system volume is unavailable on this platform')
    try:
        ole = ctypes.WinDLL('ole32')
    except OSError as exc:
        raise VolumeUnavailable('Windows Core Audio is unavailable') from exc
    ole.CoInitializeEx.argtypes = [_PTR, ctypes.c_uint32]
    ole.CoInitializeEx.restype = _HR
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None
    ole.CoCreateInstance.argtypes = [_PTR, _PTR, ctypes.c_uint32, _PTR, ctypes.POINTER(_PTR)]
    ole.CoCreateInstance.restype = _HR
    hr = ole.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
    if hr != -2147417850:  # RPC_E_CHANGED_MODE: caller already has an apartment.
        _check(hr, 'CoInitializeEx')
    enumerator, device, endpoint = _PTR(), _PTR(), _PTR()
    try:
        _check(ole.CoCreateInstance(ctypes.byref(_DEVICE_ENUMERATOR), None, _CLSCTX_ALL,
                                    ctypes.byref(_IID_ENUMERATOR), ctypes.byref(enumerator)),
               'CoCreateInstance')
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender, eMultimedia).
        _check(_com_call(enumerator, 4, _HR, (_HR, _HR, ctypes.POINTER(_PTR)),
                         0, 1, ctypes.byref(device)), 'GetDefaultAudioEndpoint')
        # IMMDevice::Activate(IAudioEndpointVolume).
        _check(_com_call(device, 3, _HR, (_PTR, ctypes.c_uint32, _PTR, ctypes.POINTER(_PTR)),
                         ctypes.byref(_IID_ENDPOINT_VOLUME), _CLSCTX_ALL, None,
                         ctypes.byref(endpoint)), 'Activate')
        yield _EndpointVolume(endpoint)
    finally:
        for obj in (endpoint, device, enumerator):
            if obj:
                _com_call(obj, 2, ctypes.c_uint32, ())  # IUnknown::Release
        if hr >= 0:
            ole.CoUninitialize()


class MasterVolume:
    """Effective integer percent of the current default render endpoint.

    Resolve the endpoint on each operation to follow device changes. An app
    should share one instance across callers to serialize read/modify/write.
    Positive writes unmute; setting zero uses endpoint mute (scalar minimum
    is not guaranteed to be silence on all devices).
    """
    def __init__(self, endpoint_factory=_default_endpoint):
        self._endpoint_factory = endpoint_factory
        self._lock = Lock()

    @staticmethod
    def _read(endpoint):
        if endpoint.get_muted():
            return 0
        scalar = endpoint.get_scalar()
        if not 0 <= scalar <= 1:
            raise VolumeUnavailable('Windows returned an invalid master volume')
        return round(scalar * 100)

    def _set(self, endpoint, percent, still_allowed=None):
        muted = endpoint.get_muted()
        if still_allowed is not None and not still_allowed():
            return None
        if percent == 0:
            if not muted:
                endpoint.set_muted(True)
        else:
            endpoint.set_scalar(percent / 100)
            if muted:
                # Scalar and mute are separate Core Audio calls. If focus was
                # lost during the first, leave the endpoint silent; don't replay.
                if still_allowed is not None and not still_allowed():
                    return None
                endpoint.set_muted(False)
        return self._read(endpoint)

    def read(self):
        with self._lock, self._endpoint_factory() as endpoint:
            return self._read(endpoint)

    def set(self, percent):
        if type(percent) is not int or not 0 <= percent <= 100:
            raise ValueError('Volume must be a whole percent from 0 to 100')
        with self._lock, self._endpoint_factory() as endpoint:
            return self._set(endpoint, percent)

    def adjust(self, delta, *, still_allowed=None):
        """Apply one clamped step, or return None if a last-moment guard vetoes it."""
        if type(delta) is not int or not -100 <= delta <= 100:
            raise ValueError('Volume step must be a whole percent from -100 to 100')
        with self._lock, self._endpoint_factory() as endpoint:
            before = self._read(endpoint)
            after = max(0, min(100, before + delta))
            if before != after or (delta < 0 and after == 0):
                return self._set(endpoint, after, still_allowed)
            return before if still_allowed is None or still_allowed() else None
