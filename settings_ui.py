import re
import tkinter as tk
from tkinter import ttk, messagebox
from overlay import DEFAULT_KEYS, EXIT_KEYS, parse_key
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
            settings.update(roi=roi,roi_auto=auto.get(),geometry=data['geometry'],opacity=opacity,keys=keys,game_title=data['game_title']);save();win.destroy()
        except (ValueError,OSError) as exc:messagebox.showerror('设置未保存',str(exc),parent=win)
    auto=tk.BooleanVar(value=settings.get('roi_auto',tuple(settings.get('roi',ROI))==tuple(ROI)))
    scale_hint=ttk.Label(panel,text='')
    scale_hint.grid(row=len(values),column=1,sticky='w')
    def update_scale_hint(*_):
        scale_hint.configure(text='随窗口缩放（坐标按 1920×1080 填写）' if auto.get() else '固定取景坐标（按客户区像素填写）')
    auto.trace_add('write',update_scale_hint)
    ttk.Checkbutton(panel,text='随窗口缩放取景',variable=auto).grid(row=len(values),column=0,sticky='w')
    update_scale_hint()
    ttk.Button(panel,text='保存',command=commit).grid(row=len(values)+1,column=1,sticky='e',pady=8)
    win.grab_set()
