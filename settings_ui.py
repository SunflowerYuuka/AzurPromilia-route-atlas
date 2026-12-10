import re
import os
import queue
import sys
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import calibration_ui
from capture_target import CAPTURE_MODES, FIXED, FOREGROUND_COMPAT
from overlay import DEFAULT_KEYS, EXIT_KEYS, WINDOWS, parse_key
from rare_kibo import alert_sound, calibration_source, calibration_status
from theme import theme_for, theme_manager
from vision import ROI


APPEARANCE = '外观'
POSITIONING = '取景与定位'
SHORTCUTS = '快捷键'
SOUNDS = '提示音'
DEVELOPER = '开发者模式'
ACTIONS = dict(done='完成', skip='跳过', undo='撤销', interact='切换穿透',
               view='查看当前点附图', hide='隐藏 / 显示',
               close='返回规划器（F12 / Ctrl+Shift+Q 始终有效）')


_EXIT_CHORDS = frozenset(map(parse_key, EXIT_KEYS))
_EXIT_HINT = 'F12 和 Ctrl+Shift+Q 已保留用于停止导航'
_RECORD_HINT = '可直接编辑，或点按「录制」后输入快捷键（支持鼠标侧键 4/5）。'
_WINDOWS_RESERVATION_HINT = 'Windows 系统保留的组合键可能无法录制或使用。'
_MODIFIER_KEYS = {'Control_L', 'Control_R', 'Shift_L', 'Shift_R', 'Alt_L', 'Alt_R',
                  'Meta_L', 'Meta_R', 'Super_L', 'Super_R', 'Win_L', 'Win_R', 'ISO_Level3_Shift'}
_WIN_KEYS = {'Super_L', 'Super_R', 'Win_L', 'Win_R'}
# Tk on Windows reports the two X buttons as mouse buttons 4 and 5. Buttons 1-3
# and the wheel are ordinary input and must never become a shortcut.
_MOUSE_BUTTONS = {4: 'MouseButton4', 5: 'MouseButton5'}


def _modifiers(state, win_held):
    # Tk Win32 uses 0x20000 for Alt (not Mod1, which represents Num Lock).
    alt_mask = 0x20000 if WINDOWS else 0x0008
    mods = [name for mask, name in ((0x4, 'Ctrl'), (alt_mask, 'Alt'), (0x1, 'Shift')) if state & mask]
    if win_held or (not WINDOWS and state & 0x0040):
        mods.append('Win')
    return mods


def _recorded_key(event, win_held):
    # Its keycode is a virtual key, so Shift+1 still records the digit, not '!'.
    mods = _modifiers(event.state, win_held)
    if not WINDOWS:
        key = event.keysym.upper()
    elif 0x30 <= event.keycode <= 0x39 or 0x41 <= event.keycode <= 0x5a:
        key = chr(event.keycode)
    elif 0x70 <= event.keycode <= 0x87:  # VK_F1 through VK_F24
        key = f'F{event.keycode - 0x70 + 1}'
    else:
        # Never convert an unsupported VK via its keysym (e.g. numpad '1').
        raise ValueError('Unsupported virtual key')
    return '+'.join([*mods, key])


def _recorded_mouse(event, win_held):
    button = _MOUSE_BUTTONS.get(getattr(event, 'num', None))
    if button is None:
        raise ValueError('Unsupported mouse button')
    return '+'.join([*_modifiers(event.state, win_held), button])


def _win_key(event):
    if WINDOWS and event.keycode in (0x5b, 0x5c):
        return event.keycode
    return event.keysym if event.keysym in _WIN_KEYS else None


def _report_folder():
    from tracking_diagnostics import diagnostics_root
    return diagnostics_root(__file__, frozen=getattr(sys, 'frozen', False),
                            executable=sys.executable).with_name('logs')


def _open_report_folder(parent):
    title = '打开报告文件夹'
    try:
        folder = _report_folder()
        if WINDOWS and folder.is_dir():
            os.startfile(str(folder), 'explore')
            return
    except OSError:
        messagebox.showerror(title, '无法打开报告文件夹。', parent=parent)
        return
    messagebox.showinfo(title, '报告文件夹尚不可用，请先导出一份定位问题报告。', parent=parent)


def _export_position_report(parent):
    title = '导出定位问题报告'
    try:
        # Neither the settings draft nor the full-diagnostics toggle is involved.
        from tracking_report import export_report, latest_ended_report
        snapshot = latest_ended_report()
    except (ImportError, OSError, ValueError):
        messagebox.showerror(title, '无法读取最近的定位问题报告。', parent=parent)
        return
    if snapshot is None:
        messagebox.showinfo(title, '暂无已结束的实机导航会话可导出。请先完成或停止一次实机导航。', parent=parent)
        return
    try:
        from tracking_diagnostics import _plain_diagnostic_path
        folder = _report_folder()
        if not _plain_diagnostic_path(folder):
            raise OSError('Report directory must not be redirected')
        folder.mkdir(exist_ok=True)
        if not _plain_diagnostic_path(folder):
            raise OSError('Report directory must not be redirected')
        stem = datetime.now().strftime('定位问题报告-%Y%m%d-%H%M%S')
        for number in range(1, 100):
            suffix = '' if number == 1 else f'-{number}'
            path = folder / f'{stem}{suffix}.json'
            try:
                export_report(snapshot, path)  # Exclusive create; never overwrites.
            except FileExistsError:
                continue
            break
        else:
            raise OSError('No free report name')
    except (OSError, ValueError):
        messagebox.showerror(title, '不能写入软件目录下的 logs。请检查目录是否可写；若有不完整文件，请勿分享。',
                             parent=parent)
    else:
        messagebox.showinfo(title, f'已导出脱敏报告到 logs：{path.name}，不会自动上传。', parent=parent)


def _format_diagnostics_error(error):
    text = ' '.join(str(error).split())
    limit = 160
    return text if len(text) <= limit else text[:limit - 1] + '…'


class InvalidSetting(ValueError):
    def __init__(self, page, message):
        super().__init__(message)
        self.page = page


def validate_draft(data):
    try:
        opacity = float(data['opacity'])
    except ValueError:
        opacity = float('nan')
    if not .08 <= opacity <= 1:
        raise InvalidSetting(APPEARANCE, '不透明度应在 0.08 到 1 之间')

    geometry = data['geometry']
    # Tk geometry uses ASCII digits; keep its existing signed-offset forms.
    geo = re.fullmatch(r'(\d+)x(\d+)[+-]-?\d+[+-]-?\d+', geometry, flags=re.ASCII)
    if not geo or int(geo[1]) < 240 or int(geo[2]) < 160:
        raise InvalidSetting(APPEARANCE, '悬浮窗最小为 240x160，例如 360x300+350+70')

    try:
        roi = [int(part) for part in data['roi'].replace('，', ',').split(',')]
    except ValueError:
        roi = []
    if len(roi) != 4 or min(roi[:2]) < 0 or min(roi[2:]) < 32:
        raise InvalidSetting(POSITIONING, '请输入有效取景范围')

    keys = {action: data[action] for action in ACTIONS}
    try:
        chords = {action: parse_key(text) for action, text in keys.items()}
    except ValueError as exc:
        raise InvalidSetting(SHORTCUTS, str(exc)) from exc
    if len(set(chords.values())) != len(ACTIONS):
        raise InvalidSetting(SHORTCUTS, '快捷键不能重复')
    if any(chord in _EXIT_CHORDS for action, chord in chords.items() if action != 'close'):
        raise InvalidSetting(SHORTCUTS, _EXIT_HINT)

    mode = data.get('capture_mode', FIXED)
    if mode not in CAPTURE_MODES:
        raise InvalidSetting(POSITIONING, '请选择固定窗口或前台兼容取景')

    calibration = data.get('rare_kibo_calibration')
    if not isinstance(calibration, str):
        calibration = ''
    return dict(theme=theme_for(data['theme']).id, opacity=opacity, geometry=geometry,
                roi=roi, roi_auto=data['roi_auto'], game_title=data['game_title'], capture_mode=mode,
                keys=keys,
                rare_kibo_enabled=data['rare_kibo_enabled'], rare_kibo_wav=data['rare_kibo_wav'],
                rare_kibo_calibration=calibration.strip(),
                record_diagnostics=data.get('record_diagnostics', False),
                diagnostic_screenshots=data.get('diagnostic_screenshots', True),
                diagnostic_coordinates=data.get('diagnostic_coordinates', True),
                experimental_coarse=data.get('experimental_coarse', False) is True,
                experimental_recovery=data.get('experimental_recovery', False) is True)


def save_fields(settings, fields, save):
    """Stage only our fields for the existing no-argument, atomic save callback."""
    # Retired experiment keys are dropped on a successful save but participate
    # in the existing rollback: a failed save restores them unchanged.
    retired = ('experimental_continuous',)
    touched = fields.keys() | {'show_minimap_preview', *retired}
    previous = {key: settings[key] for key in touched if key in settings}
    settings.update(fields, keys={**settings.get('keys', {}), **fields['keys']})
    settings.pop('show_minimap_preview', None)
    for key in retired:
        settings.pop(key, None)
    try:
        save()
    except Exception:
        for key in touched:
            if key in previous:
                settings[key] = previous[key]
            else:
                settings.pop(key, None)
        raise


def configure(parent, settings, save, *, choose_target=None) -> tk.Toplevel:
    if choose_target is None:
        choose_target = settings.get('_choose_target')
    if choose_target is None:
        def choose_target(owner):
            from window_picker import choose_target as pick_window
            return pick_window(owner, settings.get('game_title'))
    manager = theme_manager(parent)
    previous_theme = manager.current.id
    win = tk.Toplevel(parent)
    win.title('导航设置')
    win.transient(parent)
    manager.bind(win, lambda theme: win.configure(background=theme.paper))

    footer = ttk.Frame(win, padding=(16, 8, 16, 16))
    footer.pack(side='bottom', fill='x')
    notebook = ttk.Notebook(win)
    notebook.pack(fill='both', expand=True, padx=16, pady=(16, 0))
    pages = {}
    for name in (APPEARANCE, POSITIONING, SHORTCUTS, SOUNDS, DEVELOPER):
        page = ttk.Frame(notebook, padding=16)
        page.columnconfigure(1, weight=1)
        notebook.add(page, text=name)
        pages[name] = page
    notebook.enable_traversal()

    values = {}

    def field(page, row, key, label, default):
        var = tk.StringVar(master=win, value=default)
        ttk.Label(page, text=label).grid(row=row, column=0, sticky='w', padx=(0, 10), pady=3)
        ttk.Entry(page, textvariable=var, width=34).grid(row=row, column=1, sticky='ew')
        values[key] = var
        return var

    def flag(key, initial):
        var = tk.BooleanVar(master=win, value=initial)
        values[key] = var
        return var

    # Shared with the sounds page: the rare-kibo alert locks foreground capture,
    # so the positioning lock state must follow this variable live.
    rare_enabled = flag('rare_kibo_enabled', settings.get('rare_kibo_enabled') is True)

    appearance = pages[APPEARANCE]
    field(appearance, 5, 'opacity', '底图不透明度（0.08–1）', settings.get('opacity', .45))
    field(appearance, 6, 'geometry', '悬浮窗 宽x高+左+上', settings.get('geometry', '360x300+350+70'))
    ttk.Label(appearance, text='主题会立即预览；保存后记住选择。', style='Muted.TLabel').grid(
        row=0, columnspan=2, sticky='w', pady=(0, 6))
    theme_var = values['theme'] = tk.StringVar(master=win, value=previous_theme)
    for row, theme_id in enumerate('abcd', 1):
        ttk.Radiobutton(appearance, text=theme_for(theme_id).name, value=theme_id, variable=theme_var,
                        command=lambda: manager.set_theme(theme_var.get())).grid(
            row=row, columnspan=2, sticky='w', pady=2)

    positioning = pages[POSITIONING]
    field(positioning, 0, 'game_title', '窗口标题筛选（不绑定）', settings.get('game_title', ''))
    roi = settings.get('roi', ROI)
    field(positioning, 1, 'roi', '小地图 x,y,宽,高', ','.join(map(str, roi)))
    auto = flag('roi_auto', settings.get('roi_auto', tuple(roi) == tuple(ROI)))
    ttk.Checkbutton(positioning, text='随窗口缩放取景', variable=auto).grid(row=2, column=0, sticky='w')
    scale_hint = ttk.Label(positioning, style='Muted.TLabel')
    scale_hint.grid(row=2, column=1, sticky='w')

    def update_scale_hint(*_):
        scale_hint.configure(text='随窗口缩放（坐标按 1920×1080 填写）' if auto.get()
                             else '固定取景坐标（按客户区像素填写）')

    auto.trace_add('write', update_scale_hint)
    update_scale_hint()
    ttk.Label(positioning, text='位置可信时显示固定图标，不识别或显示角色朝向。',
              style='Muted.TLabel', wraplength=430).grid(row=4, columnspan=2, sticky='w')

    mode = settings.get('capture_mode', FIXED)
    mode_var = values['capture_mode'] = tk.StringVar(master=win, value=mode if mode in CAPTURE_MODES else FIXED)
    mode_choices = []
    for row, choice, label in ((5, FIXED, '固定窗口取景（默认）'), (6, FOREGROUND_COMPAT, '前台兼容取景（手动选择）')):
        radio = ttk.Radiobutton(positioning, text=label, value=choice, variable=mode_var)
        radio.grid(row=row, columnspan=2, sticky='w', pady=(3, 0))
        mode_choices.append(radio)
    lock_hint = ttk.Label(positioning, text='', style='Muted.TLabel', wraplength=430)
    lock_hint.grid(row=7, columnspan=2, sticky='w')
    ttk.Label(positioning, text=('每次导航需确认同一个窗口。兼容模式要求指定窗口在前台且小地图无遮挡；不会自动切换。'
                                      '若无法可靠监测前台切换，自动到达确认会停用。'),
              style='Muted.TLabel', wraplength=430).grid(row=8, columnspan=2, sticky='w')

    def selected_mode():
        value = mode_var.get()
        return value if value in CAPTURE_MODES else FIXED

    def sync_capture_lock(*_):
        locked = rare_enabled.get() is True
        for radio in mode_choices:
            radio.state(['disabled' if locked else '!disabled'])
        if locked:
            preference = '前台兼容取景' if selected_mode() == FOREGROUND_COMPAT else '固定窗口取景'
            lock_hint.configure(
                text=f'已锁定为前台兼容取景：已开启稀有奇波提示音；关闭提示音后恢复你选择的「{preference}」。')
        else:
            lock_hint.configure(text='')

    mode_var.trace_add('write', sync_capture_lock)
    rare_enabled.trace_add('write', sync_capture_lock)
    sync_capture_lock()

    # Ordinary navigation fallbacks, deliberately off by default. They are not
    # diagnostic experiments: enabling them never starts diagnostic recording.
    ttk.Label(positioning, text='定位兜底（默认关闭；开启不会自动记录定位诊断）',
              style='Muted.TLabel', wraplength=430).grid(row=9, columnspan=2, sticky='w', pady=(8, 0))
    fallback_choices = (
        ('experimental_coarse', '失锁后粗搜候选兜底（仅快速定位）'),
        ('experimental_recovery', '小地图覆盖干扰复核兜底（仅实机快速定位）'))
    for row, (key, label) in enumerate(fallback_choices, 10):
        var = flag(key, settings.get(key, False) is True)
        ttk.Checkbutton(positioning, text=label, variable=var).grid(
            row=row, columnspan=2, sticky='w', pady=2)


    shortcuts = pages[SHORTCUTS]
    keys = settings.get('keys', {})
    record_buttons = {}
    recording = None
    win_held = set()
    escape_held = False
    record_status = ttk.Label(shortcuts, text=_RECORD_HINT, style='Muted.TLabel', wraplength=430)
    record_status.grid(row=len(ACTIONS), columnspan=3, sticky='w', pady=(8, 0))
    if WINDOWS:
        ttk.Label(shortcuts, text=_WINDOWS_RESERVATION_HINT, style='Muted.TLabel', wraplength=430).grid(
            row=len(ACTIONS) + 1, columnspan=3, sticky='w', pady=(4, 0))

    def finish_recording(message=_RECORD_HINT):
        nonlocal recording
        if recording is not None:
            record_buttons[recording].configure(text='录制')
            recording = None
        win_held.clear()
        record_status.configure(text=message)

    def start_recording(action):
        nonlocal recording
        finish_recording()
        button = record_buttons[action]
        button.focus_set()
        if win.focus_get() is not button:
            return
        recording = action
        button.configure(text='等待按键')
        record_status.configure(text=f'录制「{ACTIONS[action]}」：按下快捷键，Esc 取消。')

    def commit_candidate(action, candidate):
        try:
            chord = parse_key(candidate)
        except ValueError:
            record_status.configure(text='不支持此按键。请使用 F1–F24、字母、主键盘数字或鼠标侧键，可搭配修饰键。')
            return
        if action != 'close' and chord in _EXIT_CHORDS:
            record_status.configure(text=_EXIT_HINT + '，请改按其他组合。')
            return
        for other in ACTIONS:
            if other == action:
                continue
            try:
                other_chord = parse_key(values[other].get())
            except ValueError:
                continue  # Do not overwrite an unrelated manual edit; Save still validates it.
            if chord == other_chord:
                record_status.configure(text=f'与「{ACTIONS[other]}」的快捷键冲突，请改按其他组合。')
                return
        values[action].set(candidate)
        finish_recording('快捷键已录制，保存后生效。')

    def capture_key(event, action):
        nonlocal escape_held
        if recording != action or win.focus_get() is not event.widget:
            return None
        if event.keysym == 'Escape':
            escape_held = True
            finish_recording('已取消录制。')
            return 'break'
        win_key = _win_key(event)
        if win_key is not None:
            win_held.add(win_key)
        elif event.keysym not in _MODIFIER_KEYS:
            try:
                candidate = _recorded_key(event, win_held)
            except ValueError:
                record_status.configure(text='不支持此按键。请使用 F1–F24、字母、主键盘数字或鼠标侧键，可搭配修饰键。')
                return 'break'
            commit_candidate(action, candidate)
        return 'break'

    def capture_mouse(event, action=None):
        action = recording if action is None else action
        if recording is None or action != recording or win.focus_get() is not record_buttons[action]:
            return None
        try:
            candidate = _recorded_mouse(event, win_held)
        except ValueError:
            # Left/right/middle clicks and wheel keep their normal behaviour
            # and leave recording armed.
            return None
        commit_candidate(action, candidate)
        return 'break'

    def release_key(event, action):
        nonlocal escape_held
        if event.keysym == 'Escape':
            escape_held = False
        if recording == action:
            win_held.discard(_win_key(event))

    def lose_record_focus(action):
        nonlocal escape_held
        escape_held = False
        if recording == action:
            finish_recording('焦点已离开，录制已取消。')

    for row, (action, label) in enumerate(ACTIONS.items()):
        field(shortcuts, row, action, label, keys.get(action, DEFAULT_KEYS[action]))
        button = record_buttons[action] = ttk.Button(
            shortcuts, text='录制', width=10, command=lambda action=action: start_recording(action))
        button.grid(row=row, column=2, sticky='w', padx=(8, 0))
        # Keyboard events land on the focused widget, so bind those per button.
        # Mouse events land under the pointer; the dialog-level binding below
        # accepts side buttons whenever the recording button still holds focus.
        button.bind('<KeyPress>', lambda event, action=action: capture_key(event, action))
        button.bind('<KeyRelease>', lambda event, action=action: release_key(event, action))
        button.bind('<ButtonPress>', lambda event, action=action: capture_mouse(event, action))
        button.bind('<FocusOut>', lambda event, action=action: lose_record_focus(action))

    win.bind('<ButtonPress>', lambda event: capture_mouse(event), add='+')

    sounds = pages[SOUNDS]
    toggle = ttk.Checkbutton(sounds, text='稀有奇波提示音', variable=rare_enabled)
    toggle.grid(row=0, column=0, sticky='w')
    ttk.Label(sounds, text=('开启后，路线导航与自由导航锁定为前台兼容取景，关闭后恢复此前的取景选择；'
                            '仅指定窗口在前台且已校准时监测，试听不会锁定取景。'),
              style='Muted.TLabel', wraplength=300).grid(row=0, column=1, sticky='w')
    audio = field(sounds, 1, 'rare_kibo_wav', '本机 WAV（留空用默认音）', settings.get('rare_kibo_wav') or '')

    def choose_audio():
        path = filedialog.askopenfilename(parent=win, title='选择本机提示音', filetypes=[('WAV', '*.wav')])
        if path:
            audio.set(path)

    audio_buttons = ttk.Frame(sounds)
    audio_buttons.grid(row=2, column=1, sticky='w', pady=(6, 0))
    ttk.Button(audio_buttons, text='选择 WAV', command=choose_audio).pack(side='left', padx=(0, 6))
    preview = ttk.Button(audio_buttons, text='试听', command=lambda: alert_sound.request(audio.get().strip()))
    preview.pack(side='left')

    # The calibration path is app-managed: the user never browses for or edits
    # the JSON. Only a successful, re-validated save replaces the stored path.
    stored_calibration = settings.get('rare_kibo_calibration')
    if not isinstance(stored_calibration, str):
        stored_calibration = ''
    calibration = tk.StringVar(master=win, value=stored_calibration.strip())
    values['rare_kibo_calibration'] = calibration
    ttk.Label(sounds, text='稀有图标校准').grid(row=3, column=0, sticky='w', padx=(0, 10), pady=3)
    calibration_status_label = ttk.Label(sounds, text='', style='Muted.TLabel', wraplength=430)
    calibration_status_label.grid(row=5, column=0, columnspan=2, sticky='w', pady=(4, 0))
    calibration_hint_label = ttk.Label(sounds, text='', style='Muted.TLabel', wraplength=430)
    calibration_hint_label.grid(row=6, column=0, columnspan=2, sticky='w', pady=(2, 0))

    def refresh_calibration_status():
        path, source = calibration_source(calibration.get())
        calibration_status_label.configure(text=calibration_status(path, source=source).detail)

    def sync_calibration_hint(*_):
        calibration_hint_label.configure(
            text=calibration_ui.calibration_hint(rare_enabled.get() is True))

    def guided_calibration():
        if not WINDOWS:
            return
        try:
            saved = calibration_ui.run_guided_calibration(win, choose_target=choose_target)
        except (OSError, ValueError, tk.TclError) as exc:
            from error_log import show_error
            show_error(win, 'app.calibration', exc, title='引导校准未完成',
                       message='设置中的旧校准保持不变。')
            saved = None
        finally:
            try:
                win.grab_set()
            except tk.TclError:
                pass
        if saved is not None:
            calibration.set(str(saved))
            refresh_calibration_status()

    calibration_buttons = ttk.Frame(sounds)
    calibration_buttons.grid(row=4, column=1, sticky='w', pady=(6, 0))
    guided = ttk.Button(calibration_buttons, text='引导校准', command=guided_calibration)
    guided.pack(side='left', padx=(0, 6))
    check = ttk.Button(calibration_buttons, text='检查状态', command=refresh_calibration_status)
    check.pack(side='left')
    refresh_calibration_status()
    rare_enabled.trace_add('write', sync_calibration_hint)
    sync_calibration_hint()
    if not WINDOWS:
        toggle.state(['disabled'])
        preview.state(['disabled'])
        guided.state(['disabled'])
        check.state(['disabled'])

    developer = pages[DEVELOPER]
    ttk.Button(developer, text='导出定位问题报告', command=lambda: _export_position_report(win)).grid(
        row=0, column=0, sticky='w')
    ttk.Button(developer, text='打开报告文件夹', command=lambda: _open_report_folder(win)).grid(
        row=0, column=1, sticky='w', padx=(8, 0))
    ttk.Label(developer, text='点击导出后，自动将最近一次已结束的实机导航脱敏摘要保存到软件目录下的 logs。无需事先开启诊断，不会自动上传。',
              style='Muted.TLabel', wraplength=440).grid(row=1, column=0, columnspan=2, sticky='w', pady=(4, 10))
    for row, key, label in ((2, 'record_diagnostics', '记录定位诊断（仅在你开启时记录）'),
                            (3, 'diagnostic_screenshots', '保存关键事件小地图裁图'),
                            (4, 'diagnostic_coordinates', '保存候选与可信坐标（分开标注）')):
        var = flag(key, settings.get(key, key != 'record_diagnostics') is True)
        ttk.Checkbutton(developer, text=label, variable=var).grid(row=row, column=0, columnspan=2, sticky='w', pady=2)
    ttk.Label(developer, text='详细诊断仅存本机，名额满时保留已有日志并停止新记录；可包含小地图裁图和坐标，请勿直接公开原始日志。',
              style='Muted.TLabel', wraplength=440).grid(row=5, column=0, columnspan=2, sticky='w', pady=(4, 6))
    diagnostics_status = ttk.Label(developer, text=settings.get('_diagnostics_filename', '当前会话尚无日志'),
                                   wraplength=440)
    diagnostics_status.grid(row=7, column=0, columnspan=2, sticky='w', pady=(4, 8))

    diagnostics_error = [None]
    status_after_id = [None]

    def refresh_diagnostics_status():
        if settings.get('_diagnostics_migration_failed'):
            diagnostics_status.configure(text='部分旧定位诊断未导入；旧数据未改动。可打开日志目录检查。')
        errors = settings.get('_diagnostics_errors')
        error = None
        if errors is not None:
            try:
                error = errors.get_nowait()
            except queue.Empty:
                pass
        if error:
            diagnostics_error[0] = _format_diagnostics_error(error)
        if diagnostics_error[0]:
            diagnostics_status.configure(text=f'诊断停止：{diagnostics_error[0]}')

    def poll_diagnostics_status():
        status_after_id[0] = None
        if not win.winfo_exists():
            return
        refresh_diagnostics_status()
        if win.winfo_exists():
            status_after_id[0] = win.after(500, poll_diagnostics_status)

    def stop_status_poll():
        if status_after_id[0] is not None:
            try:
                win.after_cancel(status_after_id[0])
            except tk.TclError:
                pass
            status_after_id[0] = None

    def on_tab_changed(_event=None):
        selected = notebook.select()
        if recording is not None and selected not in (shortcuts, str(shortcuts)):
            finish_recording('已取消录制。')
        if selected in (developer, str(developer)):
            refresh_diagnostics_status()

    def open_log_directory():
        refresh_diagnostics_status()
        directory = settings.get('_diagnostics_directory')
        if directory and os.name == 'nt':
            try:
                directory = Path(directory)
                if directory.is_dir():
                    os.startfile(str(directory), 'explore')
                    return
            except OSError:
                pass
        messagebox.showinfo('定位诊断日志', '日志目录暂不可用。可能尚未生成日志，或当前系统不支持打开。', parent=win)

    def open_error_logs():
        from error_log import open_log_directory as open_error_log_directory
        if not open_error_log_directory():
            messagebox.showinfo('错误日志', '错误日志目录暂不可用，可能尚未生成错误日志。', parent=win)

    notebook.bind('<<NotebookTabChanged>>', on_tab_changed)
    status_after_id[0] = win.after(0, poll_diagnostics_status)
    ttk.Label(developer, text='两个定位兜底已移至「取景与定位」；开启它们不会自动开启定位诊断。',
              style='Muted.TLabel', wraplength=440).grid(row=8, column=0, columnspan=2, sticky='w', pady=(2, 0))
    ttk.Button(developer, text='打开日志目录', command=open_log_directory).grid(row=6, column=0, sticky='w', padx=(0, 8))
    ttk.Button(developer, text='打开错误日志目录', command=open_error_logs).grid(row=6, column=1, sticky='w')

    def cancel():
        stop_status_poll()
        manager.set_theme(previous_theme)
        win.destroy()

    def commit():
        if recording is not None:
            finish_recording('已取消录制。')
        data = {key: var.get() for key, var in values.items()}
        data = {key: value.strip() if isinstance(value, str) else value for key, value in data.items()}
        try:
            fields = validate_draft(data)
            save_fields(settings, fields, save)
        except InvalidSetting as exc:
            notebook.select(pages[exc.page])
            messagebox.showerror('设置未保存', str(exc), parent=win)
        except (OSError, ValueError) as exc:
            from error_log import show_error
            show_error(win, 'app.settings', exc, title='设置未保存',
                       message='请检查本机数据目录是否可写。更改未保存。')
        else:
            stop_status_poll()
            win.destroy()

    def on_escape(_event):
        if not escape_held:
            cancel()
        return 'break'

    ttk.Button(footer, text='保存', style='Accent.TButton', command=commit).pack(side='right')
    ttk.Button(footer, text='取消', command=cancel).pack(side='right', padx=(0, 8))
    win.protocol('WM_DELETE_WINDOW', cancel)
    win.bind('<Escape>', on_escape)
    win.bind('<Destroy>', lambda event: stop_status_poll() if event.widget is win else None, add='+')
    win.grab_set()
    return win
