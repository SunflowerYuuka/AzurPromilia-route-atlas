"""Windowed LoFTR bootstrap; no shell, console Python or automatic downloads."""
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox


def main():
    root = tk.Tk(); root.withdraw()
    try:
        frozen = getattr(sys, 'frozen', False)
        folder = Path(sys.executable if frozen else __file__).resolve().parent
        entry = (folder / 'loftr-runtime' if frozen else folder) / 'app.py'
        if not entry.is_file():
            raise ValueError('请完整解压 ZIP，并保留旁边的 loftr-runtime 目录。')
        env = os.environ.copy()
        configured = env.get('AZUR_LOFTR_PYTHON')
        config = folder / '.loftr-python.local'
        if not configured and config.is_file():
            configured = config.read_text(encoding='utf-8-sig').strip()
        runtimes = [Path(configured)] if configured else [Path.home()/'miniconda3/envs/manga-env/pythonw.exe', Path(sys.prefix)/'pythonw.exe']
        runtime = next((p.with_name('pythonw.exe') for p in runtimes if p.with_name('pythonw.exe').is_file()), None)
        if runtime is None:
            chosen = filedialog.askopenfilename(parent=root, title='选择已安装 torch 和 kornia 的 pythonw.exe', filetypes=[('Windows Python','pythonw.exe')])
            if not chosen: return 0
            runtime=Path(chosen)
        weights = Path(env.get('AZUR_LOFTR_WEIGHTS') or Path.home()/'.cache/torch/hub/checkpoints/loftr_outdoor.ckpt')
        if not weights.is_file():
            chosen = filedialog.askopenfilename(parent=root,title='选择可信的 LoFTR outdoor 权重',filetypes=[('LoFTR checkpoint','*.ckpt *.pth')])
            if not chosen: return 0
            weights=Path(chosen)
        env['AZUR_LOFTR_WEIGHTS']=str(weights);env.setdefault('AZUR_LOFTR_DEVICE','cuda');env.setdefault('AZUR_NAV_DATA',str(Path(env['LOCALAPPDATA'])/'AzurPromiliaNavigator-LoFTR-Trial'))
        if frozen:
            # Never mix the portable bootloader DLL search path with external Python.
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        code=subprocess.run([str(runtime),'-B',str(entry)],env=env,cwd=entry.parent,creationflags=subprocess.CREATE_NO_WINDOW).returncode
        if code: raise RuntimeError(f'实验环境启动失败（{code}）。请检查所选 Python 环境和权重。')
        return 0
    except Exception as exc:
        messagebox.showerror('LoFTR 试验版',str(exc), parent=root);return 1
    finally: root.destroy()

if __name__=='__main__': sys.exit(main())
