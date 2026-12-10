"""Guided, local-only rare Kibo calibration creation.

The settings UI captures one client-area screenshot of the already-selected
game window and lets the user frame the target icon.  This module turns that
pure input into the existing version-1 calibration format: a bounded viewport
search crop, one PNG template copied out of the framed icon body, and the
window title/executable/client size that the live worker re-validates.

Nothing here captures the screen, talks to a window, or reaches the network;
no game asset is shipped with the repository.  The generated file only feeds
the foreground-compatible alert path, and the loader keeps rejecting
out-of-bounds or otherwise invalid calibrations.
"""
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile

import numpy as np
from PIL import Image


CAPTURE_MODE = 'foreground_compat'
DEFAULT_MAX_ERROR = 8
MAX_JSON_BYTES = 16_384
MAX_PNG_BYTES = 96_000
MAX_EVIDENCE = 240

_VIEWPORT_MIN = 40
_VIEWPORT_MAX = 1024
_VIEWPORT_AREA = 600_000
_ICON_MAX = 96
_CLIENT_MIN = 40
_CLIENT_MAX = 8192


@dataclass(frozen=True)
class CalibrationDraft:
    """Plain data ready for an atomic local save, with no UI dependency."""

    data: dict
    icon_name: str
    icon_png: bytes


def _integer(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(label + ' 必须是整数')
    return int(value)


def _client_size(value):
    if not isinstance(value, (tuple, list, np.ndarray)) or len(value) != 2:
        raise ValueError('客户区尺寸必须是 [宽, 高]')
    width, height = (_integer(n, '客户区尺寸') for n in value)
    if not (_CLIENT_MIN <= width <= _CLIENT_MAX and _CLIENT_MIN <= height <= _CLIENT_MAX):
        raise ValueError(f'客户区尺寸必须在 {_CLIENT_MIN}–{_CLIENT_MAX} 之间')
    return width, height


def _rectangle(value, label):
    if not isinstance(value, (tuple, list, np.ndarray)) or len(value) != 4:
        raise ValueError(label + ' 必须是 [x, y, 宽, 高]')
    return tuple(_integer(n, label) for n in value)


def _inside(box, outer, label):
    x, y, width, height = box
    left, top, outer_width, outer_height = outer
    if (x < left or y < top or width <= 0 or height <= 0
            or x + width > left + outer_width or y + height > top + outer_height):
        raise ValueError(label + ' 超出客户区或视野范围')


def _region(box, label):
    x, y, width, height = box
    if x < 0 or y < 0:
        raise ValueError(label + ' 起点不能为负')
    if not (_VIEWPORT_MIN <= width <= _VIEWPORT_MAX
            and _VIEWPORT_MIN <= height <= _VIEWPORT_MAX):
        raise ValueError(f'{label} 宽高必须在 {_VIEWPORT_MIN}–{_VIEWPORT_MAX} 之间')
    if width*height > _VIEWPORT_AREA:
        raise ValueError(label + ' 面积过大，请缩小视野区域')


def _bounded_text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or '\0' in value:
        raise ValueError(label + ' 必须是非空文本')
    if len(value) > limit:
        raise ValueError(label + ' 过长')
    return value


def _evidence(value, label, default):
    if value is None:
        return default
    return _bounded_text(value, label, MAX_EVIDENCE)


def _local_executable(value):
    from rare_kibo import _disk_path
    if not isinstance(value, (str, os.PathLike)):
        raise ValueError('校准需要本机游戏可执行文件完整路径')
    try:
        return os.path.normcase(str(_disk_path(value, '.exe')))
    except (OSError, ValueError) as exc:
        raise ValueError('校准需要本机游戏可执行文件完整路径') from exc


def build_calibration(*, client_size, screenshot, icon_box, viewport_box=None,
                      window_title, window_executable, max_error=DEFAULT_MAX_ERROR,
                      positive_evidence=None, negative_evidence=None):
    """Build one bounded calibration draft from a client screenshot and a box.

    ``screenshot`` is the exact client-area RGB array the UI already captured
    (uint8, shape ``(height, width, 3)``).  ``icon_box`` is the user's frame
    around the target icon sample.  ``viewport_box`` is the region that will
    be searched later; it defaults to the whole client only when that whole
    client fits the loader's scan limits, otherwise the UI must supply a
    smaller region.  The framed pixels are copied into the draft; no other
    part of the screenshot is persisted.
    """
    width, height = _client_size(client_size)
    frame = np.asarray(screenshot)
    if (frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3
            or frame.shape[:2] != (height, width)):
        raise ValueError('客户区截图必须是与该客户区同尺寸的 uint8 RGB 图像')
    if frame.size == 0:
        raise ValueError('客户区截图不能为空')

    if viewport_box is None:
        viewport_box = (0, 0, width, height)
        if (width > _VIEWPORT_MAX or height > _VIEWPORT_MAX
                or width*height > _VIEWPORT_AREA):
            raise ValueError('客户区超出扫描上限，请选择较小的视野区域')
    viewport = _rectangle(viewport_box, '视野区域')
    _region(viewport, '视野区域')
    _inside(viewport, (0, 0, width, height), '视野区域')

    icon = _rectangle(icon_box, '图标框选')
    icon_width, icon_height = icon[2], icon[3]
    if not (5 <= icon_width <= _ICON_MAX and 5 <= icon_height <= _ICON_MAX):
        raise ValueError(f'图标框选宽高必须在 5–{_ICON_MAX} 之间')
    _inside(icon, (0, 0, width, height), '图标框选')
    _inside(icon, viewport, '图标框选')
    if icon_width*icon_height < 25:
        raise ValueError('图标框选过小')

    x, y, icon_width, icon_height = icon
    body = np.ascontiguousarray(frame[y:y+icon_height, x:x+icon_width]).copy()
    if float(body.std(axis=(0, 1)).max()) < 6:
        raise ValueError('框选样本缺少纹理，请完整框住图标主体')

    title = _bounded_text(window_title, '游戏窗口标题', 510)
    executable = _local_executable(window_executable)
    if (isinstance(max_error, (bool, np.bool_))
            or not isinstance(max_error, (int, float, np.integer, np.floating))):
        raise ValueError('max_error 必须是 1–20 的数字')
    max_error = float(max_error)
    if not np.isfinite(max_error) or not 1 <= max_error <= 20:
        raise ValueError('max_error 必须是 1–20 的数字')
    max_error = int(max_error) if max_error.is_integer() else max_error
    positive = _evidence(
        positive_evidence, '正例说明',
        f'引导校准：用户框选的目标图标样本（{icon_width}×{icon_height} 像素）')
    negative = _evidence(
        negative_evidence, '负例说明',
        '引导校准：仅框内图标主体作为模板，框外区域未标注为目标')

    rgba = np.dstack((body, np.full((icon_height, icon_width), 255, np.uint8)))
    image = Image.fromarray(rgba, 'RGBA')
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    icon_png = buffer.getvalue()
    if len(icon_png) > MAX_PNG_BYTES:
        raise ValueError('图标样本 PNG 过大')
    icon_name = 'rare-icon-' + hashlib.sha256(icon_png).hexdigest()[:12] + '.png'

    data = {
        'version': 1,
        'capture_mode': CAPTURE_MODE,
        'client_size': [width, height],
        'window_title': title,
        'window_executable': executable,
        'viewport': {
            'size': [viewport[2], viewport[3]],
            'box': list(viewport),
            'templates': [{
                'image': icon_name,
                'max_error': max_error,
                'positive_evidence': positive,
                'negative_evidence': negative,
            }],
        },
    }
    return CalibrationDraft(data, icon_name, icon_png)


def _local_target(value):
    """Accept only an absolute local .json path without streams or shares."""
    try:
        raw = os.fspath(value)
    except TypeError as exc:
        raise ValueError('校准保存路径格式无效') from exc
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('校准保存路径不能为空')
    path = Path(raw)
    if path.suffix.lower() != '.json':
        raise ValueError('校准配置必须保存为 .json 文件')
    if not path.is_absolute():
        raise ValueError('校准保存路径必须是绝对路径')
    if raw.startswith(('//', '\\\\')) or ':' in raw[len(path.drive):]:
        raise ValueError('校准配置必须保存在本机普通磁盘路径')
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        get_drive_type = ctypes.WinDLL('kernel32').GetDriveTypeW
        get_drive_type.argtypes, get_drive_type.restype = (wintypes.LPCWSTR,), wintypes.UINT
        local_types = (2, 3, 5, 6)
        if get_drive_type(path.absolute().anchor) not in local_types:
            raise ValueError('校准配置必须位于本机磁盘')
        if get_drive_type(path.parent.resolve(strict=False).anchor) not in local_types:
            raise ValueError('校准配置必须位于本机磁盘')
    try:
        parent = path.parent.resolve(strict=True)
    except OSError as exc:
        raise ValueError('校准保存目录不存在') from exc
    if not parent.is_dir():
        raise ValueError('校准保存目录不存在')
    return parent/path.name


def _write(directory, name, payload):
    path = directory/name
    with path.open('wb') as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    return path


def save_calibration(destination, draft):
    """Validate the whole draft in a staging directory and replace atomically.

    The JSON and its sibling PNG are written to a temporary directory inside
    the destination folder, re-read through the real loader, and only then
    moved into place (PNG first, JSON last).  A failed validation leaves the
    destination absent and never overwrites an existing calibration.
    """
    if not isinstance(draft, CalibrationDraft):
        raise ValueError('校准草稿格式无效')
    if not draft.icon_name or Path(draft.icon_name).name != draft.icon_name:
        raise ValueError('图标模板文件名无效')
    if not draft.icon_png.startswith(b'\x89PNG\r\n\x1a\n') or len(draft.icon_png) > MAX_PNG_BYTES:
        raise ValueError('图标模板 PNG 无效')
    try:
        payload = json.dumps(draft.data, ensure_ascii=False,
                             separators=(',', ':')).encode('utf-8')
    except (TypeError, ValueError) as exc:
        raise ValueError('校准草稿无法保存') from exc
    if len(payload) > MAX_JSON_BYTES:
        raise ValueError('校准配置过大')

    target = _local_target(destination)
    staging = Path(tempfile.mkdtemp(prefix='.rare-kibo-', dir=str(target.parent)))
    try:
        png = _write(staging, draft.icon_name, draft.icon_png)
        json_path = _write(staging, 'rare.json', payload)
        from rare_kibo import load_profile
        # Authoritative check: the committed file must load through the same
        # bounded reader the alert worker uses, including PNG evidence.
        load_profile(json_path, viewport_only=True)
        os.replace(png, target.parent/draft.icon_name)
        os.replace(json_path, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return target


def create_calibration(destination, **kwargs):
    """Convenience entry point for the settings UI: build, then save."""
    return save_calibration(destination, build_calibration(**kwargs))
