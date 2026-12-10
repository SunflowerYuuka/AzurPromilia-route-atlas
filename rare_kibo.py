"""Opt-in in-memory rare Kibo recognition and one-shot sound playback."""
from dataclasses import dataclass
from functools import partial
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import threading
import time
import wave


SCAN_INTERVAL = .25  # start no faster than 4 Hz; no catch-up scans
MAX_SAMPLE_GAP = 1.
MAX_WAV_BYTES = 1_048_576


class RareKiboAlert:
    """Only a pair of consecutive hits on one channel can start a presence."""

    def __init__(self, *, enabled=True, notification_interval=3.):
        self.enabled = enabled
        self.notification_interval = notification_interval
        self.reset()

    def reset(self):
        self._present = False
        self._last_alert = -math.inf
        self._pause()

    def _pause(self):
        self._hits = (0, 0)
        self._absent_since = self._previous = None

    def observe(self, captured_at, minimap_hit, viewport_hit, foreground):
        """None is an unavailable channel, not evidence that the icon disappeared."""
        if not self.enabled or not foreground or not math.isfinite(captured_at):
            self._pause()
            return False
        if self._previous is not None:
            if captured_at <= self._previous:
                self._pause()
                return False
            if captured_at - self._previous > MAX_SAMPLE_GAP:
                self._pause()
        self._previous = captured_at
        self._hits = tuple((n + 1 if hit is True else 0) for n, hit in
                           zip(self._hits, (minimap_hit, viewport_hit)))
        if minimap_hit is False and viewport_hit is False:
            if self._absent_since is None:
                self._absent_since = captured_at
            if captured_at - self._absent_since >= 2.:
                self._present = False
        else:
            self._absent_since = None
        if not self._present and max(self._hits) >= 2:
            # A presence detected during cooldown is latched, not played late.
            self._present = True
            if captured_at - self._last_alert >= self.notification_interval:
                self._last_alert = captured_at
                return True
        return False


def _disk_path(value, suffix):
    """Only local regular files, not URLs, shares, devices, or NTFS streams."""
    raw = os.fspath(value)
    path = Path(raw)
    if (raw.startswith(('//', '\\\\')) or ':' in raw[len(path.drive):] or
            (path.drive and not path.is_absolute()) or path.suffix.lower() != suffix):
        raise ValueError('Expected a local ' + suffix + ' file')
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        get_drive_type = ctypes.WinDLL('kernel32').GetDriveTypeW
        get_drive_type.argtypes, get_drive_type.restype = (wintypes.LPCWSTR,), wintypes.UINT
        # Reject mapped network shares both before and after resolving links.
        local_types = (2, 3, 5, 6)  # removable, fixed, optical, RAM disk
        if get_drive_type(path.absolute().anchor) not in local_types:
            raise ValueError('Expected a local drive')
    path = path.resolve(strict=True)
    if os.name == 'nt' and get_drive_type(path.anchor) not in local_types:
        raise ValueError('Expected a local drive')
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('Expected a regular file')
    return path


def _read_bounded(path, limit):
    with path.open('rb') as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Local file too large')
    return data


@dataclass(frozen=True)
class _Template:
    rgb: object
    support: object
    limit: float


@dataclass(frozen=True)
class _Channel:
    size: tuple
    templates: tuple

    def match(self, rgb):
        import cv2
        import numpy as np
        if rgb is None or rgb.dtype != np.uint8 or rgb.shape != (self.size[1], self.size[0], 3):
            return None
        for template in self.templates:
            scores = cv2.matchTemplate(rgb, template.rgb, cv2.TM_SQDIFF, mask=template.support)
            scores[~np.isfinite(scores)] = np.inf
            if cv2.minMaxLoc(scores)[0] <= template.limit:
                return True
        return False


@dataclass(frozen=True)
class _Profile:
    client_size: tuple
    window_title: str
    window_executable: str
    minimap: _Channel | None
    viewport: _Channel | None
    viewport_box: tuple | None


def _ints(value, count, lower, upper):
    if not isinstance(value, list) or len(value) != count or any(
            type(n) is not int or not lower <= n <= upper for n in value):
        raise ValueError('Invalid rare Kibo calibration dimensions')
    return tuple(value)


def _template(root, entry, size):
    import numpy as np
    from PIL import Image
    if not isinstance(entry, dict) or any(
            not isinstance(entry.get(key), str) or not entry[key].strip()
            for key in ('positive_evidence', 'negative_evidence')):
        raise ValueError('Calibration needs positive and negative evidence')
    name = entry.get('image')
    error = entry.get('max_error')
    if (not isinstance(name, str) or not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+\.png', name, re.I)
            or type(error) not in (float, int) or not 1 <= error <= 20):
        raise ValueError('Invalid icon body PNG or max_error')
    path = _disk_path(root / name, '.png')
    if path.parent != root:
        raise ValueError('Calibration PNG must be a sibling file')
    with Image.open(io.BytesIO(_read_bounded(path, 96_000)), formats=('PNG',)) as image:
        if (min(image.size) < 5 or max(image.size) > 96 or getattr(image, 'is_animated', False)
                or any(n > bound for n, bound in zip(image.size, size))):
            raise ValueError('Invalid rare icon PNG dimensions')
        rgba = np.asarray(image.convert('RGBA'))
    opaque = rgba[:, :, 3] >= 250
    rgb = np.ascontiguousarray(rgba[:, :, :3])
    count = int(opaque.sum())
    if count < max(16, opaque.size * .15) or rgb[opaque].std(axis=0).max() < 6:
        raise ValueError('Calibration PNG must contain a textured icon body')
    return _Template(rgb, np.ascontiguousarray(opaque, dtype=np.uint8), 3 * count * error**2)


def load_profile(value, *, viewport_only=False):
    """No defaults: require independently attested native-scale icon body crops."""
    if value is None or value == '':
        return None
    path = _disk_path(value, '.json')
    data = json.loads(_read_bounded(path, 16_384).decode('utf-8-sig'))
    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('Unsupported rare Kibo calibration')
    mode = data.get('capture_mode')
    if mode is not None and mode != 'foreground_compat':
        raise ValueError('Unsupported rare Kibo capture mode')
    client_size = _ints(data.get('client_size'), 2, 40, 8192)
    title = data.get('window_title')
    if not isinstance(title, str) or not title.strip() or len(title) > 510 or '\0' in title:
        raise ValueError('Calibration requires the exact game window title')
    executable = data.get('window_executable')
    if not isinstance(executable, str) or not Path(executable).is_absolute():
        raise ValueError('Calibration requires the full local game executable path')
    executable = os.path.normcase(str(_disk_path(executable, '.exe')))
    channels = {}
    box = None
    for name in (('viewport',) if viewport_only else ('minimap', 'viewport')):
        entry = data.get(name)
        if entry is None:
            continue
        if not isinstance(entry, dict):
            raise ValueError('Invalid rare Kibo channel')
        size = _ints(entry.get('size'), 2, 40, 1024)
        if size[0] * size[1] > (600_000 if name == 'viewport' else 262_144):
            raise ValueError('Rare Kibo search crop is too large')
        if any(n > bound for n, bound in zip(size, client_size)):
            raise ValueError('Search crop exceeds client size')
        if name == 'viewport':
            box = _ints(entry.get('box'), 4, 0, 8192)
            x, y, w, h = box
            if (w, h) != size or x+w > client_size[0] or y+h > client_size[1]:
                raise ValueError('Viewport crop exceeds client or has mismatched size')
        entries = entry.get('templates')
        if not isinstance(entries, list) or not 1 <= len(entries) <= 3:
            raise ValueError('A configured channel needs 1–3 icon templates')
        channels[name] = _Channel(size, tuple(_template(path.parent, item, size) for item in entries))
    if not channels:
        if viewport_only:
            return None
        raise ValueError('Configure at least one calibrated channel')
    return _Profile(client_size, title, executable, channels.get('minimap'), channels.get('viewport'), box)


CALIBRATION_ENV = 'AZUR_RARE_KIBO_CALIBRATION'

_REASON_TEXT = {
    'Expected a local .json file': '需要一个本机 JSON 文件',
    'Expected a local .png file': '需要一个本机 PNG 文件',
    'Expected a local drive': '校准文件必须位于本机磁盘',
    'Expected a regular file': '校准路径不是普通文件',
    'Local file too large': '校准文件过大',
    'Unsupported rare Kibo calibration': '校准版本不受支持',
    'Unsupported rare Kibo capture mode': '校准只能用于前台兼容模式',
    'Calibration requires the exact game window title': '缺少准确的游戏窗口标题',
    'Calibration requires the full local game executable path': '缺少游戏可执行文件完整路径',
    'Invalid rare Kibo calibration dimensions': '校准尺寸字段无效',
    'Invalid rare Kibo channel': '视野通道格式无效',
    'Rare Kibo search crop is too large': '视野搜索框过大',
    'Search crop exceeds client size': '搜索框超出客户区',
    'Viewport crop exceeds client or has mismatched size': '视野框超出客户区或宽高不一致',
    'A configured channel needs 1–3 icon templates': '视野通道需要 1–3 个图标模板',
    'Calibration needs positive and negative evidence': '模板缺少正例/负例证据说明',
    'Invalid icon body PNG or max_error': '模板 PNG 或 max_error 无效',
    'Calibration PNG must be a sibling file': '模板 PNG 必须与 JSON 同目录',
    'Invalid rare icon PNG dimensions': '模板 PNG 尺寸无效',
    'Calibration PNG must contain a textured icon body': '模板 PNG 需为有纹理的图标主体',
}


def _bounded_text(value, limit=96):
    text = ' '.join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _source_suffix(source):
    return f'（来源：{source}）' if source else ''


def _calibration_reason(exc):
    """Never echo a path or arbitrary exception text into the settings UI."""
    if isinstance(exc, FileNotFoundError):
        return '文件不存在或无法读取'
    if isinstance(exc, PermissionError):
        return '没有权限读取文件'
    if isinstance(exc, json.JSONDecodeError):
        return 'JSON 格式错误'
    if isinstance(exc, OSError):
        return '无法读取校准文件'
    return _REASON_TEXT.get(str(exc), '校准文件格式不受支持')


def calibration_source(settings_value, environ=None):
    """Return (path, user-visible source); an explicit setting wins over the environment."""
    value = settings_value.strip() if isinstance(settings_value, str) else ''
    if value:
        return value, '设置 → 提示音'
    environment = os.environ if environ is None else environ
    value = environment.get(CALIBRATION_ENV, '')
    value = value.strip() if isinstance(value, str) else ''
    return (value, '环境变量 ' + CALIBRATION_ENV) if value else ('', '')


@dataclass(frozen=True)
class CalibrationStatus:
    state: str
    detail: str
    source: str = ''
    profile: object = None


def calibration_status(value, *, source=''):
    """Read-only preview for the settings dialog and the alert worker.

    It never creates, guesses or modifies a template. Errors are reduced to
    stable Chinese reasons so a local path cannot leak into logs or UI text.
    """
    if value is None:
        return CalibrationStatus('unset', '未选择校准文件，启用后不会监测，也不会播放提示音。')
    try:
        value = os.fspath(value)
    except TypeError:
        return CalibrationStatus('invalid', '校准路径格式无效，未开始监测。', source)
    if not isinstance(value, str) or not value.strip():
        return CalibrationStatus('unset', '未选择校准文件，启用后不会监测，也不会播放提示音。')
    try:
        profile = load_profile(value, viewport_only=True)
    except Exception as exc:
        return CalibrationStatus('invalid',
                                 f'校准无效{_source_suffix(source)}：'
                                 f'{_calibration_reason(exc)}。未开始监测。', source)
    if profile is None:
        return CalibrationStatus('unusable',
                                 f'校准缺少可用的视野通道{_source_suffix(source)}，未开始监测。', source)
    width, height = profile.client_size
    view_width, view_height = profile.viewport.size
    return CalibrationStatus(
        'ready',
        f'已加载校准{_source_suffix(source)}：窗口标题「{_bounded_text(profile.window_title)}」'
        f' · 客户区 {width}×{height} · 视野 {view_width}×{view_height}。'
        '请确认与当前游戏窗口一致。',
        source, profile)


def monitor(stop, sample, notify):
    """No queue or tracking dependency; one in-memory sample at a time."""
    gate = RareKiboAlert(notification_interval=0.)  # SoundPlayer alone knows whether playback succeeded.
    while not stop.is_set():
        shot = sample()
        if shot is None:
            gate.observe(0., False, False, False)
        else:
            at, minimap, viewport, validate = shot
            def valid(check=validate):
                return not stop.is_set() and check() and not stop.is_set()

            if gate.observe(at, minimap, viewport, valid()):
                notify(valid)
        stop.wait(SCAN_INTERVAL)


def _wave_bytes(value):
    data = _read_bounded(_disk_path(value, '.wav'), MAX_WAV_BYTES)
    with wave.open(io.BytesIO(data), 'rb') as source:
        channels, width, rate, frames, _, _ = source.getparams()
        if channels not in (1, 2) or width not in (1, 2) or not 8000 <= rate <= 48000 or not 0 < frames <= rate*2:
            raise ValueError('Expected mono/stereo 8- or 16-bit PCM WAV, up to two seconds')
        # Hand only validated PCM, not arbitrary chunks or the path, to Windows.
        pcm = source.readframes(frames)
        if len(pcm) != frames * channels * width:
            raise ValueError('Truncated WAV')
    clean = io.BytesIO()
    with wave.open(clean, 'wb') as target:
        target.setparams((channels, width, rate, frames, 'NONE', 'not compressed'))
        target.writeframes(pcm)
    return clean.getvalue()


def _resolve_backend():
    import winsound
    # Synchronous is Win32's zero/default flag (not exported by older Python).
    return partial(winsound.PlaySound, flags=winsound.SND_MEMORY | winsound.SND_NODEFAULT)


def _bell_bytes():
    # "叮—咚": two short, sequential bell strikes rendered into one in-memory
    # buffer, so a single synchronous PlaySound call is still one reminder and
    # the beats cannot overlap each other or a later alert.
    rate, duration = 22050, .66
    pcm = bytearray(round(rate*duration)*2)
    beats = ((0., .22, 1046.50, .055), (.24, .42, 659.25, .11))
    partials = ((1., .62, 1.), (2.01, .17, .6), (3.02, .10, .4))
    for start, length, base, decay in beats:
        offset, frames = round(rate*start), round(rate*length)
        for i in range(frames):
            t = i/rate
            envelope = min(1., t/.006, max(0., (length-(i+1)/rate)/.03))
            tone = sum(gain*math.exp(-t/(decay*scale))*math.sin(math.tau*base*ratio*t)
                       for ratio, gain, scale in partials)
            struct.pack_into('<h', pcm, 2*(offset+i),
                             max(-32768, min(32767, round(12000*envelope*tone))))
    clip = io.BytesIO()
    with wave.open(clip, 'wb') as handle:
        handle.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        handle.writeframes(pcm)
    return clip.getvalue()


_BELL = _bell_bytes()


def _always():
    return True


def play_sound(path, default=None, custom=None, *, eligible=_always):
    """Return True only when a synchronous backend accepted one sound."""
    if not eligible():
        return False
    data = None
    if path:
        try:
            data = _wave_bytes(path)
        except (OSError, ValueError, TypeError, RuntimeError, EOFError, wave.Error):
            pass
    try:
        if default is None or (data is not None and custom is None):
            backend = _resolve_backend()
            if default is None:
                default = partial(backend, _BELL)
            if custom is None:
                custom = backend
    except (OSError, RuntimeError, ImportError):
        return False
    if data is not None:
        try:
            if not eligible():
                return False
            custom(data)
            return True
        except (OSError, RuntimeError, ImportError):
            # Rejected custom WAV and its single fallback share one event.
            pass
    try:
        if not eligible():
            return False
        default()
        return True
    except (OSError, RuntimeError, ImportError):
        return False


class SoundPlayer:
    """Shared by preview and live alerts. Drop overlapping requests; never queue sound."""

    def __init__(self, play=None):
        self._play = play
        self._busy = threading.Lock()
        self._last_automatic_success = self._last_preview_start = -math.inf

    def request(self, path, eligible=_always, *, automatic=False):
        if not self._busy.acquire(blocking=False):
            return False

        def run():
            try:
                now = time.monotonic()
                if automatic:
                    if now - self._last_automatic_success < 3.:
                        return
                else:
                    if now - self._last_preview_start < 1.:
                        return
                    self._last_preview_start = now
                play = self._play or play_sound
                if play(path, eligible=eligible) and automatic:
                    # Synchronous successful return is an upper bound on actual start.
                    # Failures, cancellations and previews never advance this clock.
                    self._last_automatic_success = time.monotonic()
            finally:
                self._busy.release()

        try:
            threading.Thread(target=run, daemon=True, name='rare-kibo-audio').start()
        except RuntimeError:
            self._busy.release()
            return False
        return True


class MonitorSlot:
    """At most one executing scan worker and one replaceable session request."""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._running = self._pending = None

    def start(self, run):
        with self._lock:
            if self._running is not None:
                self._running.set()
            stop = threading.Event()
            self._pending = (run, stop)
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, daemon=True, name='rare-kibo-monitor')
                try:
                    self._thread.start()
                except RuntimeError:
                    self._thread = self._pending = None
                    stop.set()
        return stop

    def cancel(self, stop=None):
        with self._lock:
            if self._pending is not None and (stop is None or self._pending[1] is stop):
                self._pending[1].set()
                self._pending = None
            if self._running is not None and (stop is None or self._running is stop):
                self._running.set()

    def _loop(self):
        while True:
            with self._lock:
                if self._pending is None:
                    self._thread = self._running = None
                    return
                run, stop = self._pending
                self._running, self._pending = stop, None
            if not stop.is_set():
                try:
                    run(stop)
                except Exception as exc:
                    if not stop.is_set():
                        from error_log import record_error_async
                        record_error_async('navigation.alert', exc)


alert_sound = SoundPlayer()
alert_monitor = MonitorSlot()
