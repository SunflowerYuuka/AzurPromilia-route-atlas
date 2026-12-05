import re
import os
import queue
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from capture_target import CAPTURE_MODES, FIXED, FOREGROUND_COMPAT
from overlay import DEFAULT_KEYS, EXIT_KEYS, WINDOWS, parse_key
from rare_kibo import alert_sound
from theme import theme_for, theme_manager
from vision import ROI


APPEARANCE = '外观'
POSITIONING = '取景与定位'
SHORTCUTS = '快捷键'
SOUNDS = '提示音'
DIAGNOSTICS = '定位诊断'
ACTIONS = dict(done='完成', skip='跳过', undo='撤销', interact='切换穿透',
               view='查看当前点附图', hide='隐藏 / 显示',
               close='返回规划器（F12 / Ctrl+Shift+Q 始终有效）')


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
    reserved = {parse_key(key) for key in EXIT_KEYS}
    if any(chord in reserved for action, chord in chords.items() if action != 'close'):
        raise InvalidSetting(SHORTCUTS, 'F12 和 Ctrl+Shift+Q 已保留用于停止导航')

    mode = data.get('capture_mode', FIXED)
    if mode not in CAPTURE_MODES:
        raise InvalidSetting(POSITIONING, '请选择固定窗口或前台兼容取景')

    return dict(theme=theme_for(data['theme']).id, opacity=opacity, geometry=geometry,
                roi=roi, roi_auto=data['roi_auto'], game_title=data['game_title'], capture_mode=mode,
                show_character_heading=data['show_character_heading'], keys=keys,
                rare_kibo_enabled=data['rare_kibo_enabled'], rare_kibo_wav=data['rare_kibo_wav'],
                record_diagnostics=data.get('record_diagnostics', False),
                diagnostic_screenshots=data.get('diagnostic_screenshots', True),
                diagnostic_coordinates=data.get('diagnostic_coordinates', True),
                experimental_boss=data.get('experimental_boss', False) is True,
                experimental_egg=data.get('experimental_egg', False) is True,
                experimental_coarse=data.get('experimental_coarse', False) is True)


def save_fields(settings, fields, save):
    """Stage only our fields for the existing no-argument, atomic save callback."""
    previous = {key: settings[key] for key in fields if key in settings}
    settings.update(fields, keys={**settings.get('keys', {}), **fields['keys']})
    try:
        save()
    except Exception:
        for key in fields:
            if key in previous:
                settings[key] = previous[key]
            else:
                settings.pop(key, None)
        raise


def configure(parent, settings, save) -> tk.Toplevel:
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
    for name in (APPEARANCE, POSITIONING, SHORTCUTS, SOUNDS, DIAGNOSTICS):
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

    appearance = pages[APPEARANCE]
    field(appearance, 5, 'opacity', '底图不透明度（0.08–1）', settings.get('opacity', .66))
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
    show_heading = flag('show_character_heading', settings.get('show_character_heading') is True)
    ttk.Checkbutton(positioning, text='显示角色朝向（仅限游戏小地图设为『锁定方向』）',
                    variable=show_heading).grid(row=3, columnspan=2, sticky='w', pady=(8, 0))
    ttk.Label(positioning, text='开启即确认游戏已锁定方向；切换到镜头朝向时请关闭。程序不会自动检测此设置。',
              style='Muted.TLabel', wraplength=430).grid(row=4, columnspan=2, sticky='w')

    mode = settings.get('capture_mode', FIXED)
    mode_var = values['capture_mode'] = tk.StringVar(master=win, value=mode if mode in CAPTURE_MODES else FIXED)
    for row, choice, label in ((5, FIXED, '固定窗口取景（默认）'), (6, FOREGROUND_COMPAT, '前台兼容取景（手动选择）')):
        ttk.Radiobutton(positioning, text=label, value=choice, variable=mode_var).grid(
            row=row, columnspan=2, sticky='w', pady=(3, 0))
    ttk.Label(positioning, text=('每次导航需确认同一个窗口。兼容模式要求指定窗口在前台且小地图无遮挡；不会自动切换。'
                                      '若无法可靠监测前台切换，自动到达确认会停用；稀有奇波提示音仅在兼容模式提供。'),
              style='Muted.TLabel', wraplength=430).grid(row=7, columnspan=2, sticky='w')

    keys = settings.get('keys', {})
    for row, (action, label) in enumerate(ACTIONS.items()):
        field(pages[SHORTCUTS], row, action, label, keys.get(action, DEFAULT_KEYS[action]))

    sounds = pages[SOUNDS]
    rare_enabled = flag('rare_kibo_enabled', settings.get('rare_kibo_enabled') is True)
    toggle = ttk.Checkbutton(sounds, text='稀有奇波提示音', variable=rare_enabled)
    toggle.grid(row=0, column=0, sticky='w')
    ttk.Label(sounds, text='仅前台兼容导航、指定窗口在前台且已校准时监测；固定窗口取景不会读取屏幕。',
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
    if not WINDOWS:
        toggle.state(['disabled'])
        preview.state(['disabled'])

    diagnostics = pages[DIAGNOSTICS]
    for row, key, label in ((0, 'record_diagnostics', '记录定位诊断（实验开关开启时自动记录）'),
                            (1, 'diagnostic_screenshots', '保存关键事件小地图裁图'),
                            (2, 'diagnostic_coordinates', '保存候选与可信坐标（分开标注）')):
        var = flag(key, settings.get(key, key != 'record_diagnostics') is True)
        ttk.Checkbutton(diagnostics, text=label, variable=var).grid(row=row, column=0, columnspan=2, sticky='w', pady=3)
    ttk.Label(diagnostics, text='仅记录本次导航已有的小地图帧与显式指标；日志保存在用户资料目录，不含窗口标题、路线内容或绝对路径。达到上限停止收集。',
              style='Muted.TLabel', wraplength=440).grid(row=3, column=0, columnspan=2, sticky='w', pady=(8, 4))
    ttk.Label(diagnostics, text='相同场景先全关记录，再每次只开一项；报障请附日志、截图和相对时间。',
              style='Muted.TLabel', wraplength=440).grid(row=5, column=0, columnspan=2, sticky='w')
    diagnostics_status = ttk.Label(diagnostics, text=settings.get('_diagnostics_filename', '当前会话尚无日志'))
    diagnostics_status.grid(row=4, column=1, sticky='w')

    diagnostics_error = [None]
    status_after_id = [None]

    def refresh_diagnostics_status():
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

    def on_diagnostics_tab_changed(_event=None):
        selected = notebook.select()
        if selected == pages[DIAGNOSTICS] or selected == str(pages[DIAGNOSTICS]):
            refresh_diagnostics_status()

    def open_log_directory():
        refresh_diagnostics_status()
        directory = settings.get('_diagnostics_directory')
        if directory and os.name == 'nt':
            os.startfile(str(directory))
        else:
            messagebox.showinfo('日志目录', '日志仅在用户点击此按钮时打开；Windows 系统资源管理器可用。', parent=win)

    notebook.bind('<<NotebookTabChanged>>', on_diagnostics_tab_changed)
    status_after_id[0] = win.after(0, poll_diagnostics_status)
    for row, key, label, available in (
            (6, 'experimental_boss', '实验：Boss 遮罩（缺少参考模板，当前不可用）', False),
            (7, 'experimental_egg', '实验：闪烁蛋遮罩（缺少参考模板和配对动量证据，当前不可用）', False),
            (8, 'experimental_coarse', '实验：失锁后粗搜候选（仅快速定位，默认关闭）', True)):
        var = flag(key, available and settings.get(key, False) is True)
        checkbox = ttk.Checkbutton(diagnostics, text=label, variable=var)
        if not available:
            checkbox.state(['disabled'])
        checkbox.grid(row=row, column=0, columnspan=2, sticky='w', pady=2)
    ttk.Button(diagnostics, text='打开日志目录', command=open_log_directory).grid(row=4, column=0, sticky='w')

    def cancel():
        stop_status_poll()
        manager.set_theme(previous_theme)
        win.destroy()

    def commit():
        data = {key: var.get() for key, var in values.items()}
        data = {key: value.strip() if isinstance(value, str) else value for key, value in data.items()}
        try:
            fields = validate_draft(data)
            save_fields(settings, fields, save)
        except InvalidSetting as exc:
            notebook.select(pages[exc.page])
            messagebox.showerror('设置未保存', str(exc), parent=win)
        except (OSError, ValueError) as exc:
            messagebox.showerror('设置未保存', str(exc), parent=win)
        else:
            stop_status_poll()
            win.destroy()

    ttk.Button(footer, text='保存', style='Accent.TButton', command=commit).pack(side='right')
    ttk.Button(footer, text='取消', command=cancel).pack(side='right', padx=(0, 8))
    win.protocol('WM_DELETE_WINDOW', cancel)
    win.bind('<Escape>', lambda event: cancel())
    win.bind('<Destroy>', lambda event: stop_status_poll() if event.widget is win else None, add='+')
    win.grab_set()
    return win
