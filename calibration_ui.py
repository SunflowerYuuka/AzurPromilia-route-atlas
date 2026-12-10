"""Guided, local-only calibration for the rare Kibo alert icon.

The settings dialog never asks the user to choose or edit a JSON file.  This
module takes the game window the user already selected, captures only that
window's client area, and lets the user frame the visible game region and then
the icon on the captured image.  The framed pixels are handed to
:mod:`rare_kibo_calibration`, which validates and stores one bounded
calibration under the app's local data root.

Tk is only touched when the wizard actually opens; nothing here switches the
game window, captures the full screen, reads a game asset or reaches a network.
"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import tkinter as tk
from tkinter import messagebox, ttk

import error_log
import rare_kibo_calibration


DIRECTORY = 'rare-kibo-calibration'
FILE = 'rare.json'
# The captured client image is shown at most this large; the wizard maps every
# canvas frame back to the original physical client pixels.
DISPLAY_LIMIT = (900, 600)
VIEWPORT_MIN = 40
VIEWPORT_MAX = 1024
VIEWPORT_AREA = 600_000
ICON_MIN = 5
ICON_MAX = 96
FOREGROUND_TIMEOUT_MS = 20_000
FOREGROUND_POLL_MS = 200
VIEWPORT_HINT = f'第 1 步：拖框选择游戏可见区域（宽高 {VIEWPORT_MIN}–{VIEWPORT_MAX} 像素）。'
ICON_HINT = '第 2 步：拖框选择稀有图标主体；请完整框住图标，并在四周留少量背景。'


@dataclass(frozen=True)
class Capture:
    """One already-taken client-area screenshot plus the window identity."""

    screenshot: np.ndarray
    client_size: tuple
    window_title: str
    window_executable: str


@dataclass(frozen=True)
class WindowAPI:
    """Injected native window access; tests never touch the real overlay."""

    client_geometry: object
    window_title: object
    window_identity: object
    grab_client_roi: object
    foreground: object = None


def calibration_destination(root=None) -> Path:
    """The single app-managed JSON path; the sibling icon PNG is written too."""
    base = Path(error_log.data_root()) if root is None else Path(root)
    return base / DIRECTORY / FILE


def calibration_hint(enabled) -> str:
    """Explain the gate: the alert locks the next navigation to foreground mode."""
    if enabled is True:
        return ('已开启稀有奇波提示音：下一次导航会锁定前台兼容取景。'
                '请先把游戏窗口切到前台并保持小地图可见，再引导校准。')
    return ('提示音尚未开启：可先预校准；开启后下一次导航会自动锁定前台兼容取景。'
            '校准时也需要先把游戏窗口切到前台并保持可见。')


def display_scale(client_size, limit=DISPLAY_LIMIT) -> float:
    """Scale used only for showing the client image, never below 1:1."""
    try:
        width, height = (int(value) for value in client_size)
    except (TypeError, ValueError):
        raise ValueError('客户区尺寸无效') from None
    if width <= 0 or height <= 0:
        raise ValueError('客户区尺寸无效')
    return min(1.0, limit[0] / width, limit[1] / height)


def canvas_to_client(x, y, scale, client_size):
    """Map one displayed canvas point back to clamped physical client pixels."""
    try:
        width, height = (int(value) for value in client_size)
    except (TypeError, ValueError):
        raise ValueError('客户区尺寸无效') from None
    if scale <= 0 or width <= 0 or height <= 0:
        raise ValueError('缩放比例无效')
    return (min(max(int(round(x / scale)), 0), width),
            min(max(int(round(y / scale)), 0), height))


def canvas_box_to_client(box, scale, client_size):
    """Map a canvas frame to an ``(x, y, width, height)`` physical client box."""
    try:
        left, top, right, bottom = box
    except (TypeError, ValueError):
        raise ValueError('框选区域无效') from None
    left, right = sorted((left, right))
    top, bottom = sorted((top, bottom))
    x, y = canvas_to_client(left, top, scale, client_size)
    opposite_x, opposite_y = canvas_to_client(right, bottom, scale, client_size)
    if opposite_x <= x or opposite_y <= y:
        raise ValueError('框选区域过小')
    return (x, y, opposite_x - x, opposite_y - y)


def _overlay_api() -> WindowAPI:
    import overlay
    return WindowAPI(client_geometry=overlay._client_geometry,
                     window_title=overlay._window_title,
                     window_identity=overlay._window_identity,
                     grab_client_roi=overlay._grab_client_roi,
                     foreground=lambda: overlay.foreground())


def _target_handle(target):
    return getattr(target, 'hwnd', None)


def _foreground_ready(api, target) -> bool:
    if api.foreground is None:
        return True
    handle = _target_handle(target)
    if not handle:
        return False
    try:
        return api.foreground() == handle
    except (OSError, ValueError):
        return False


def capture_client(target, api=None) -> Capture:
    """Grab exactly the selected window's client area, only from the foreground.

    The caller already chose this window; no other window is captured and the
    full screen is never read.  Identity, title and client size are read from
    the same handle so the stored calibration can be re-validated later.
    """
    api = _overlay_api() if api is None else api
    handle = _target_handle(target)
    if not handle:
        raise ValueError('未选择有效的游戏窗口，请重新选择。')
    if not _foreground_ready(api, target):
        raise ValueError('游戏窗口不在前台。请先切换到游戏窗口并保持可见，再开始引导校准。')
    size, _ = api.client_geometry(handle)
    width, height = (int(value) for value in size)
    if width <= 0 or height <= 0:
        raise ValueError('无法读取游戏客户区尺寸，请重新选择窗口。')
    title = api.window_title(handle)
    if not isinstance(title, str) or not title.strip():
        raise ValueError('无法读取游戏窗口标题，请重新选择窗口。')
    identity = api.window_identity(handle)
    if identity is None:
        raise ValueError('无法确认游戏窗口身份，请重新选择窗口。')
    screenshot = np.asarray(api.grab_client_roi(handle, 0, 0, width, height))
    if screenshot.shape[:2] != (height, width):
        raise ValueError('客户区截图尺寸不一致，请重试。')
    return Capture(screenshot, (width, height), title, identity[0])


def capture_foreground_client(parent, target, api=None):
    """Wait for the chosen window to reach the foreground, then capture it.

    A window chooser is itself foreground while it is open, so the user is
    asked to switch to the game.  The capture runs before the waiting window is
    destroyed, so closing our own window cannot steal the foreground between
    the check and the grab.  ``None`` means cancelled or timed out.
    """
    api = _overlay_api() if api is None else api
    if _foreground_ready(api, target):
        return capture_client(target, api)

    done = tk.BooleanVar(master=parent, value=False)
    state = {'result': None, 'error': None, 'remaining': FOREGROUND_TIMEOUT_MS,
             'cancelled': False}
    win = tk.Toplevel(parent)
    win.title('等待游戏窗口前台')
    win.transient(parent)
    panel = ttk.Frame(win, padding=12)
    panel.pack(fill='both', expand=True)
    ttk.Label(panel, text=('请切换到游戏窗口并保持小地图可见；检测到游戏在前台后会自动截取'
                           '客户区，不会抓取全屏。'),
              style='Muted.TLabel', wraplength=420).pack(anchor='w')

    def cancel():
        state['cancelled'] = True
        done.set(True)

    ttk.Button(panel, text='取消', command=cancel).pack(anchor='e', pady=(10, 0))

    def poll():
        if done.get():
            return
        if not win.winfo_exists():
            done.set(True)
            return
        if _foreground_ready(api, target):
            try:
                state['result'] = capture_client(target, api)
            except (OSError, ValueError) as exc:
                state['error'] = exc
            done.set(True)
            return
        state['remaining'] -= FOREGROUND_POLL_MS
        if state['remaining'] <= 0:
            done.set(True)
            return
        win.after(FOREGROUND_POLL_MS, poll)

    win.after(FOREGROUND_POLL_MS, poll)
    try:
        parent.wait_variable(done)
    finally:
        if win.winfo_exists():
            win.destroy()
    if state['error'] is not None:
        raise state['error']
    if state['result'] is None and not state['cancelled']:
        messagebox.showinfo('引导校准', '未检测到游戏窗口在前台，已取消本次校准。', parent=parent)
    return state['result']


def _photo(image):
    from PIL import ImageTk
    return ImageTk.PhotoImage(image)


class GuidedCalibration:
    """Two-step framing wizard over one already-captured client screenshot.

    Step 1 frames the visible game region (the later search viewport); step 2
    frames the icon sample inside that region.  Both frames are kept as
    physical client pixels.  Only ``confirm`` writes anything, and it only
    reports success after the core writer and the real loader accepted the
    file.  ``cancel`` never touches the previous calibration.
    """

    def __init__(self, parent, capture, *, destination, create=None):
        self.parent = parent
        self.capture = capture
        self.destination = Path(destination)
        self.create = rare_kibo_calibration.create_calibration if create is None else create
        self.client_size = tuple(capture.client_size)
        self.scale = display_scale(self.client_size)
        self.display_size = (max(1, round(self.client_size[0]*self.scale)),
                             max(1, round(self.client_size[1]*self.scale)))
        self.viewport_box = None
        self.icon_box = None
        self.step = 'viewport'
        self.result = None
        self.win = None
        self.canvas = None
        self.status = None
        self._anchor = None
        self._rect = None
        self._viewport_rect = None
        self._icon_rect = None

    # -- construction -----------------------------------------------------
    def open(self):
        self.win = tk.Toplevel(self.parent)
        self.win.title('引导校准稀有奇波图标')
        self.win.transient(self.parent)
        panel = ttk.Frame(self.win, padding=12)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text=('两步框选：先框出游戏可见区域，再框出稀有图标主体。'
                               '请完整框住图标并留少量背景；框选会换算回客户区原始像素。'),
                  style='Muted.TLabel', wraplength=self.display_size[0]).pack(anchor='w')
        self.canvas = tk.Canvas(panel, width=self.display_size[0], height=self.display_size[1],
                                highlightthickness=1, background='#101820')
        self.canvas.pack(pady=6)
        from PIL import Image
        image = Image.fromarray(np.asarray(self.capture.screenshot)).resize(
            self.display_size, Image.Resampling.LANCZOS)
        self._photo_ref = _photo(image)
        self.canvas.create_image(0, 0, anchor='nw', image=self._photo_ref)
        self.canvas.bind('<ButtonPress-1>', self._press)
        self.canvas.bind('<B1-Motion>', self._drag)
        self.canvas.bind('<ButtonRelease-1>', self._release)
        self.status = ttk.Label(panel, text='', style='Muted.TLabel',
                                wraplength=self.display_size[0])
        self.status.pack(anchor='w')
        buttons = ttk.Frame(panel)
        buttons.pack(fill='x', pady=(8, 0))
        ttk.Button(buttons, text='重选视野', command=self.reset).pack(side='left')
        ttk.Button(buttons, text='取消', command=self.cancel).pack(side='right')
        ttk.Button(buttons, text='确认并保存', style='Accent.TButton',
                   command=self.confirm).pack(side='right', padx=(0, 6))
        self.win.protocol('WM_DELETE_WINDOW', self.cancel)
        self.win.bind('<Escape>', lambda _event: self.cancel())
        self._set_status(self._initial_hint())
        self.win.grab_set()
        return self

    def _initial_hint(self):
        width, height = self.client_size
        if (width > VIEWPORT_MAX or height > VIEWPORT_MAX
                or width*height > VIEWPORT_AREA):
            return (f'第 1 步：客户区 {width}×{height} 超出扫描上限，'
                    f'必须框选宽高不超过 {VIEWPORT_MAX} 像素的游戏可见区域。')
        return VIEWPORT_HINT

    def _set_status(self, text):
        if self.status is not None:
            self.status.configure(text=text)

    # -- pointer framing --------------------------------------------------
    def _press(self, event):
        self._anchor = (event.x, event.y)
        self._rect = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline='#ffb347', width=2)
        return 'break'

    def _drag(self, event):
        if self._anchor is None or self._rect is None:
            return None
        self.canvas.coords(self._rect, self._anchor[0], self._anchor[1], event.x, event.y)
        return 'break'

    def _release(self, event):
        if self._anchor is None or self._rect is None:
            return None
        box = (self._anchor[0], self._anchor[1], event.x, event.y)
        self._anchor, rect, self._rect = None, self._rect, None
        if self.step == 'viewport':
            if self.select_viewport(box):
                self._viewport_rect = rect
                self.canvas.itemconfigure(rect, outline='#4ea1ff')
            else:
                self.canvas.delete(rect)
        elif self.select_icon(box):
            if self._icon_rect is not None:
                self.canvas.delete(self._icon_rect)
            self._icon_rect = rect
            self.canvas.itemconfigure(rect, outline='#ff5f5f')
        else:
            self.canvas.delete(rect)
        return 'break'

    def reset(self):
        self.viewport_box = None
        self.icon_box = None
        self.step = 'viewport'
        for item in (self._viewport_rect, self._icon_rect):
            if item is not None:
                self.canvas.delete(item)
        self._viewport_rect = self._icon_rect = None
        self._set_status(self._initial_hint())

    # -- validated selections ---------------------------------------------
    def select_viewport(self, canvas_box):
        try:
            box = canvas_box_to_client(canvas_box, self.scale, self.client_size)
        except ValueError:
            self._set_status('框选区域过小，请重新拖动框选。')
            return False
        _x, _y, width, height = box
        reason = None
        if not (VIEWPORT_MIN <= width <= VIEWPORT_MAX
                and VIEWPORT_MIN <= height <= VIEWPORT_MAX):
            reason = f'视野区域宽高需在 {VIEWPORT_MIN}–{VIEWPORT_MAX} 像素之间。'
        elif width*height > VIEWPORT_AREA:
            reason = '视野区域面积过大，请缩小范围。'
        if reason:
            self._set_status(reason)
            return False
        self.viewport_box = box
        self.icon_box = None
        if self._icon_rect is not None:
            self.canvas.delete(self._icon_rect)
            self._icon_rect = None
        self.step = 'icon'
        self._set_status(f'{ICON_HINT}（视野 {width}×{height} 像素）')
        return True

    def select_icon(self, canvas_box):
        if self.viewport_box is None:
            self._set_status('请先框选视野区域。')
            return False
        try:
            box = canvas_box_to_client(canvas_box, self.scale, self.client_size)
        except ValueError:
            self._set_status('框选区域过小，请重新拖动框选。')
            return False
        x, y, width, height = box
        if not (ICON_MIN <= width <= ICON_MAX and ICON_MIN <= height <= ICON_MAX):
            self._set_status(f'图标框选宽高需在 {ICON_MIN}–{ICON_MAX} 像素之间。')
            return False
        left, top, view_width, view_height = self.viewport_box
        if (x < left or y < top or x + width > left + view_width
                or y + height > top + view_height):
            self._set_status('图标框选必须完全位于视野区域内。')
            return False
        self.icon_box = box
        self._set_status(f'已选择图标 {width}×{height} 像素；'
                         '点「确认并保存」写入本机校准文件。')
        return True

    # -- commit / cancel ---------------------------------------------------
    def confirm(self):
        if self.viewport_box is None or self.icon_box is None:
            self._set_status('请先依次框选视野区域和稀有图标。')
            return False
        try:
            self.destination.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            error_log.show_error(self.win, 'app.calibration.save', exc,
                                 title='校准未保存',
                                 message='无法创建本机校准目录；设置中的旧校准保持不变。')
            return False
        width, height = self.icon_box[2], self.icon_box[3]
        try:
            saved = self.create(
                self.destination,
                screenshot=np.asarray(self.capture.screenshot),
                client_size=tuple(self.capture.client_size),
                window_title=self.capture.window_title,
                window_executable=self.capture.window_executable,
                viewport_box=tuple(self.viewport_box),
                icon_box=tuple(self.icon_box),
                positive_evidence=f'引导校准：用户框选的稀有图标样本（{width}×{height} 像素）',
                negative_evidence='引导校准：仅框内图标主体作为模板，框外区域未标注为目标')
            from rare_kibo import calibration_status
            status = calibration_status(saved)
            if status.state != 'ready':
                raise ValueError(status.detail or '校准文件无法使用。')
        except (OSError, ValueError) as exc:
            error_log.show_error(
                self.win, 'app.calibration.save', exc, title='校准未保存',
                message='校准文件未生成或未通过校验；设置中的旧校准保持不变。')
            return False
        self.result = Path(saved)
        self._set_status(f'校准已保存到本机：{self.result.name}。')
        self.win.destroy()
        return True

    def cancel(self):
        self.result = None
        if self.win is not None and self.win.winfo_exists():
            self.win.destroy()

    def block(self):
        """Run modally and return the saved path, if the user confirmed."""
        self.parent.wait_window(self.win)
        return self.result


def run_guided_calibration(parent, *, choose_target, api=None, destination=None):
    """Select the game window, capture its client area, then frame the icon.

    Returns the saved calibration path only after the core writer and the real
    loader accepted it.  A cancelled or failed run returns ``None`` and leaves
    the caller's previous calibration path untouched.
    """
    target = choose_target(parent)
    if target is None:
        return None
    try:
        capture = capture_foreground_client(parent, target, api)
        if capture is None:
            return None
    except (OSError, ValueError) as exc:
        error_log.show_error(parent, 'app.calibration.capture', exc,
                             title='无法开始引导校准',
                             message='请将游戏窗口切换到前台并保持可见，然后重试。')
        return None
    finally:
        target.close()
    dialog = GuidedCalibration(
        parent, capture,
        destination=calibration_destination() if destination is None else destination)
    dialog.open()
    return dialog.block()
