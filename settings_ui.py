import re
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from overlay import DEFAULT_KEYS, EXIT_KEYS, WINDOWS, parse_key
from rare_kibo import alert_sound
from vision import ROI


def configure(parent, settings, save):
    win = tk.Toplevel(parent)
    win.title('导航设置')
    win.transient(parent)
    panel = ttk.Frame(win,padding=16)
    panel.pack()
    values = {}
    def field(key, label, default):
        i=len(values)
        var=tk.StringVar(value=default)
        ttk.Label(panel,text=label).grid(row=i,column=0,sticky='w',padx=(0,10),pady=3)
        ttk.Entry(panel,textvariable=var,width=34).grid(row=i,column=1,sticky='ew')
        values[key]=var
    field('game_title','游戏窗口标题包含',settings.get('game_title',''))
    field('roi','小地图 x,y,宽,高',','.join(map(str,settings.get('roi',ROI))))
    field('geometry','悬浮窗 宽x高+左+上',settings.get('geometry','360x300+350+70'))
    field('opacity','底图不透明度（0.08–1）',settings.get('opacity',.66))
    actions=dict(done='完成',skip='跳过',undo='撤销',interact='切换穿透',view='查看当前点附图',hide='隐藏 / 显示',close='返回规划器（F12 / Ctrl+Shift+Q 始终有效）')
    for action,title in actions.items():field(action,title,settings.get('keys',{}).get(action,DEFAULT_KEYS[action]))
    def commit():
        try:
            data={k:v.get().strip() for k,v in values.items()}
            roi=list(map(int,data['roi'].replace('，',',').split(',')))
            if len(roi)!=4 or min(roi[:2])<0 or min(roi[2:])<32:raise ValueError('请输入有效取景范围')
            opacity=float(data['opacity'])
            if not .08<=opacity<=1:raise ValueError('不透明度应在 0.08 到 1 之间')
            geo=re.fullmatch(r'(\d+)x(\d+)[+-]-?\d+[+-]-?\d+',data['geometry'])
            if not geo or int(geo[1])<240 or int(geo[2])<160:raise ValueError('悬浮窗最小为 240x160，例如 360x300+350+70')
            keys={k:data[k] for k in actions}
            if len(set(parse_key(v) for v in keys.values()))!=len(actions):raise ValueError('快捷键不能重复')
            if any(parse_key(v) in set(map(parse_key, EXIT_KEYS)) for k,v in keys.items() if k!='close'):
                raise ValueError('F12 和 Ctrl+Shift+Q 已保留用于停止导航')
            settings.update(roi=roi,roi_auto=auto.get(),geometry=data['geometry'],opacity=opacity,keys=keys,game_title=data['game_title'],
                            rare_kibo_enabled=rare_enabled.get(),rare_kibo_wav=audio.get().strip(),
                            show_character_heading=show_heading.get());save();win.destroy()
        except (ValueError,OSError) as exc:messagebox.showerror('设置未保存',str(exc),parent=win)
    auto=tk.BooleanVar(value=settings.get('roi_auto',tuple(settings.get('roi',ROI))==tuple(ROI)))
    scale_hint=ttk.Label(panel,text='')
    scale_hint.grid(row=len(values),column=1,sticky='w')
    def update_scale_hint(*_):
        scale_hint.configure(text='随窗口缩放（坐标按 1920×1080 填写）' if auto.get() else '固定取景坐标（按客户区像素填写）')
    auto.trace_add('write',update_scale_hint)
    ttk.Checkbutton(panel,text='随窗口缩放取景',variable=auto).grid(row=len(values),column=0,sticky='w')
    update_scale_hint()
    row = len(values)+1
    rare_enabled = tk.BooleanVar(value=settings.get('rare_kibo_enabled') is True)
    toggle = ttk.Checkbutton(panel, text='稀有奇波提示音', variable=rare_enabled)
    toggle.grid(row=row, column=0, sticky='w')
    ttk.Label(panel, text='仅实机导航、游戏在前台且已本机校准时监测').grid(row=row, column=1, sticky='w')
    audio = tk.StringVar(value=settings.get('rare_kibo_wav') or '')
    ttk.Label(panel, text='本机 WAV（留空用默认音）').grid(row=row+1, column=0, sticky='w')
    ttk.Entry(panel, textvariable=audio, width=34).grid(row=row+1, column=1, sticky='ew')

    def choose_audio():
        path = filedialog.askopenfilename(parent=win, title='选择本机提示音', filetypes=[('WAV', '*.wav')])
        if path:
            audio.set(path)

    audio_buttons = ttk.Frame(panel)
    audio_buttons.grid(row=row+2, column=1, sticky='w')
    ttk.Button(audio_buttons, text='选择 WAV', command=choose_audio).pack(side='left')
    preview = ttk.Button(audio_buttons, text='试听', command=lambda: alert_sound.request(audio.get().strip()))
    preview.pack(side='left')
    if not WINDOWS:
        toggle.state(['disabled'])
        preview.state(['disabled'])
    show_heading = tk.BooleanVar(value=settings.get('show_character_heading') is True)
    ttk.Checkbutton(panel, text='显示角色朝向（仅限游戏小地图设为『锁定方向』）',
                    variable=show_heading).grid(row=row+3, columnspan=2, sticky='w', pady=(8, 0))
    ttk.Label(panel, text='开启即确认游戏已锁定方向；切换到镜头朝向时请关闭。程序不会自动检测此设置。'
              ).grid(row=row+4, columnspan=2, sticky='w')
    ttk.Button(panel,text='保存',command=commit).grid(row=row+5,column=1,sticky='e',pady=8)
    win.grab_set()
