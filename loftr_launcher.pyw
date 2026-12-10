"""GUI launcher for the private runtime provisioned by Install-LoFTR.cmd."""
import os
import sys
from pathlib import Path

# Running this source entry point must not write __pycache__ beside the app.
sys.dont_write_bytecode = True
import error_log

if __name__ == '__main__':
    error_log.initialize(error_log.data_root(loftr=True))
    error_log.install_hooks()

try:
    from loftr_startup import INSTALL, LaunchError, launch, load_installed_runtime, payload_paths, user_root
except Exception as exc:
    if __name__ != '__main__':
        raise
    error_log.record_error('loftr.import', exc)
    raise SystemExit(1) from None


def _paths():
    frozen = bool(getattr(sys, 'frozen', False))
    release = Path(sys.executable if frozen else __file__).resolve().parent
    return payload_paths(release, frozen)


def resolve_runtime(local_app_data=None):
    return load_installed_runtime(user_root(local_app_data), _paths()[1])


def main():
    error_log.initialize(error_log.data_root(loftr=True))
    error_log.install_hooks()
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
    except Exception as exc:
        error_log.record_error('loftr.tk', exc)
        return 1

    stage = 'loftr.runtime'
    try:
        error_log.install_tk_hook(root)
        root.withdraw()
        runtime = resolve_runtime()
        stage = 'loftr.isolation'
        if os.name == 'nt' and getattr(sys, 'frozen', False):
            # PyInstaller prepends its extraction directory to the OS DLL search
            # path. External pythonw must not load the launcher's Python/Tcl DLLs.
            import ctypes
            if not ctypes.windll.kernel32.SetDllDirectoryW(None):
                raise OSError('无法隔离私有 Python DLL 路径')
        stage = 'loftr.child'
        return launch(runtime, _paths()[0], lambda warning: messagebox.askokcancel(
            'LoFTR · 切换到 CPU？', warning, default=messagebox.CANCEL,
            icon=messagebox.WARNING, parent=root))
    except Exception as exc:
        if isinstance(exc, LaunchError):
            stage = exc.stage
        guidance = {
            'loftr.runtime': '找不到或无法验证 LoFTR 运行时。',
            'loftr.isolation': '无法隔离私有 Python 运行时。',
            'loftr.probe': 'LoFTR 模型自检未通过。',
            'loftr.child': 'LoFTR 导航无法启动或意外退出。',
        }
        error_log.show_error(root, stage, exc, title='LoFTR 启动失败',
                             message=f'{guidance[stage]}\n{INSTALL}')
        return 1
    finally:
        try:
            root.destroy()
        except tk.TclError as exc:
            error_log.record_error('loftr.cleanup', exc)


if __name__ == '__main__':
    raise SystemExit(main())
