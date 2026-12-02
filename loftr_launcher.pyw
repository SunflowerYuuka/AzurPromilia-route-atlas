"""GUI launcher for the private runtime provisioned by Install-LoFTR.cmd."""
import os
import sys
from pathlib import Path

# Running this source entry point must not write __pycache__ beside the app.
sys.dont_write_bytecode = True
from loftr_startup import INSTALL, ROOT, launch, load_installed_runtime, payload_paths


def _paths():
    frozen = bool(getattr(sys, 'frozen', False))
    release = Path(sys.executable if frozen else __file__).resolve().parent
    return payload_paths(release, frozen)


def resolve_runtime(local_app_data=None):
    local = local_app_data or os.environ.get('LOCALAPPDATA')
    if not local or not Path(local).is_absolute():
        raise RuntimeError(f'找不到本机用户数据目录。{INSTALL}')
    return load_installed_runtime(Path(local) / ROOT, _paths()[1])


def main():
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.withdraw()
    try:
        runtime = resolve_runtime()
        if os.name == 'nt' and getattr(sys, 'frozen', False):
            # PyInstaller prepends its extraction directory to the OS DLL search
            # path. External pythonw must not load the launcher's Python/Tcl DLLs.
            import ctypes
            if not ctypes.windll.kernel32.SetDllDirectoryW(None):
                raise OSError('无法隔离私有 Python DLL 路径')
        return launch(runtime, _paths()[0], lambda warning: messagebox.askokcancel(
            'LoFTR · 切换到 CPU？', warning, default=messagebox.CANCEL,
            icon=messagebox.WARNING, parent=root))
    except Exception as exc:
        message = str(exc)
        if 'Install-LoFTR.cmd' not in message:
            message += f'\n{INSTALL}'
        messagebox.showerror('LoFTR 启动失败', message, parent=root)
        return 1
    finally:
        root.destroy()


if __name__ == '__main__':
    raise SystemExit(main())
