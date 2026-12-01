import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from PIL import Image, ImageTk, ImageOps


def preview(parent, paths, index=0):
    if not paths:
        return
    win = tk.Toplevel(parent)
    win.title('路径点参考图')
    label = ttk.Label(win)
    label.pack(padx=10, pady=10)
    count = tk.StringVar()
    def show(i):
        nonlocal index
        index = i % len(paths)
        with Image.open(paths[index]) as source:
            image = ImageOps.exif_transpose(source).convert('RGB')
        image.thumbnail((min(920, win.winfo_screenwidth()-80), min(600, win.winfo_screenheight()-180)))
        label.photo = ImageTk.PhotoImage(image)
        label.configure(image=label.photo)
        count.set(f'{index+1} / {len(paths)}')
    bar = ttk.Frame(win)
    bar.pack(pady=(0,10))
    ttk.Button(bar,text='上一张',command=lambda:show(index-1)).pack(side='left')
    ttk.Label(bar,textvariable=count,padding=8).pack(side='left')
    ttk.Button(bar,text='下一张',command=lambda:show(index+1)).pack(side='left')
    ttk.Button(bar,text='关闭',command=win.destroy).pack(side='left',padx=8)
    win.bind('<Escape>',lambda _:win.destroy())
    show(index)


def edit_point(parent, point, library, commit):
    win = tk.Toplevel(parent)
    win.title('编辑点位')
    win.transient(parent)
    panel = ttk.Frame(win,padding=16)
    panel.pack(fill='both',expand=True)
    name = tk.StringVar(value=point['name'])
    ttk.Label(panel,text='点位名称').pack(anchor='w')
    ttk.Entry(panel,textvariable=name,width=52).pack(fill='x',pady=(3,10))
    ttk.Label(panel,text='行进说明').pack(anchor='w')
    note = tk.Text(panel,height=5,wrap='word')
    note.pack(fill='x',pady=(3,10))
    note.insert('1.0',point['note'])
    ttk.Label(panel,text='参考图 · 按查看顺序排列').pack(anchor='w')
    files = list(point['images'])
    box = tk.Listbox(panel,height=5,exportselection=False)
    box.pack(fill='x',pady=4)
    def refresh(i=0):
        box.delete(0,'end')
        for j,path in enumerate(files):
            box.insert('end',f'{j+1:02}   {Path(path).name}')
        if files:
            box.selection_set(min(i,len(files)-1))
    def add():
        paths = filedialog.askopenfilenames(parent=win,filetypes=[('PNG / JPEG','*.png *.jpg *.jpeg')])
        try:
            for path in paths:
                files.append(library.add_image(path))
        except (OSError,ValueError) as exc:
            messagebox.showerror('图片读取失败',str(exc),parent=win)
        refresh()
    def change(op):
        if not box.curselection():
            return
        i=box.curselection()[0]
        if op=='view':
            preview(win,[library.image_path(p) for p in files],i)
        elif op=='remove':
            files.pop(i)
            refresh(i)
        elif 0<=i+op<len(files):
            files[i],files[i+op]=files[i+op],files[i]
            refresh(i+op)
    bar=ttk.Frame(panel)
    bar.pack(fill='x')
    for text,callback in [('添加图片',add),('上移',lambda:change(-1)),('下移',lambda:change(1)),('预览',lambda:change('view')),('移除',lambda:change('remove'))]:
        ttk.Button(bar,text=text,width=8,command=callback).pack(side='left',padx=1)
    def save():
        if not name.get().strip():
            messagebox.showinfo('名称','请输入点位名称',parent=win)
            return
        commit(dict(point,name=name.get().strip(),note=note.get('1.0','end-1c'),images=files))
        win.destroy()
    ttk.Button(panel,text='保存点位',command=save).pack(anchor='e',pady=(16,0))
    win.grab_set()
    refresh()
