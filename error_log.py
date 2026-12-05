"""Always-on local exception metadata, independent of opt-in tracking diagnostics.

Only call with a constant stage name listed below. Never pass an exception
message to the UI helpers. The logger doesn't initialize Tk or upload anything.
"""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import queue
import re
import stat
import sys
import tempfile
import threading

VERSION = '0.2.5-local12'
DIRECTORY = 'error-logs'
_FILENAME = 'errors-local12.json'
_MAX_BYTES = 128 * 1024
_MAX_ENTRIES = 48
_MAX_FRAMES = 12
_MAX_REPEAT = 999999
_STAGES = frozenset({
    'unknown', 'python.uncaught', 'thread.uncaught', 'gui.callback', 'startup.tk', 'startup.app',
    'app.settings', 'app.archive.preview', 'app.archive.write', 'app.route_mode',
    'app.exploration', 'app.select_target', 'app.progress', 'app.progress.rollback',
    'app.export', 'app.import', 'navigation.start', 'navigation.hotkeys', 'navigation.alert',
    'navigation.calibration', 'navigation.setup', 'navigation.source', 'navigation.tracker',
    'navigation.capture', 'navigation.update', 'navigation.publish', 'navigation.cleanup',
    'navigation.reference_image', 'navigation.search', 'navigation.index', 'navigation.window_start',
    'app.reference_image', 'startup.import', 'loftr.import', 'loftr.tk', 'loftr.runtime', 'loftr.isolation',
    'loftr.probe', 'loftr.child', 'loftr.cleanup',
    'selector.discovery', 'selector.confirmation', 'window_observer.setup', 'window_observer.pump',
    'window_observer.cleanup', 'window_observer.live_timeout', 'window_observer.live_identity',
    'window_observer.foreground',
})
_MODULES = frozenset({
    'app', 'capture_target', 'dense_verify', 'error_log', 'experimental_minimap', 'exploration',
    'loftr_launcher', 'loftr_preflight', 'loftr_startup', 'minimap_evidence', 'minimap_symbols',
    'navigation_session', 'overlay', 'point_editor', 'rare_kibo', 'routes', 'settings_ui',
    'sift_candidates', 'susu_data', 'susu_tracker', 'susu_ui', 'theme', 'tracking_diagnostics',
    'vision', 'window_capture', 'window_picker',
})
_EXCEPTION_TYPES = (
    ArithmeticError, AssertionError, AttributeError, EOFError, FileExistsError, FileNotFoundError,
    ImportError, IndexError, IsADirectoryError, KeyError, MemoryError, ModuleNotFoundError,
    NotADirectoryError, NotImplementedError, OSError, OverflowError, PermissionError, RuntimeError,
    RecursionError, SyntaxError, TimeoutError, TypeError, UnicodeDecodeError, UnicodeEncodeError,
    ValueError, ZeroDivisionError,
)
_OTHER_TYPES = {
    'tkinter': ('TclError',), 'sqlite3': ('DatabaseError', 'OperationalError', 'IntegrityError'),
    'json': ('JSONDecodeError',), 'PIL.Image': ('DecompressionBombError',),
    'PIL': ('UnidentifiedImageError',), 'subprocess': ('TimeoutExpired', 'CalledProcessError'),
    'cv2': ('error',),
}
_TYPE_NAMES = frozenset({'Exception', *(cls.__name__ for cls in _EXCEPTION_TYPES),
                        *(name for names in _OTHER_TYPES.values() for name in names)})
_FUNCTION = re.compile(r'(?:[A-Za-z_][A-Za-z_0-9]{0,63}|<(?:module|lambda|listcomp|dictcomp|setcomp|genexpr)>)\Z')
_STAMP = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z\Z')
_LOCK = threading.RLock()
_data_root = _last_directory = None
_SHOWING = False
_ASYNC = queue.Queue(maxsize=24)
_ASYNC_START = threading.Lock()
_async_worker = None
_NO_UI = (KeyboardInterrupt, SystemExit, GeneratorExit)


class _Record(dict):
    # The concrete sink is not a mapping field and never goes into JSON or clipboard.
    __slots__ = ('_directory',)
    _directory: Path | None


def data_root(*, loftr=False):
    """Normal app root, or the verified launcher's LoFTR child data root."""
    local = Path(os.environ.get('LOCALAPPDATA') or Path.home())
    if loftr:
        return local / 'AzurPromiliaNavigator-LoFTR'
    return Path(os.environ.get('AZUR_NAV_DATA') or local / 'AzurPromiliaNavigator')


def initialize(root):
    """Choose a primary app data root; sinks are created lazily on errors."""
    global _data_root, _last_directory
    with _LOCK:
        try:
            _data_root = Path(root)
        except Exception:
            _data_root = None
        _last_directory = None


def _exception_type(exc):
    cls = type(exc)
    for known in _EXCEPTION_TYPES:
        if cls is known:
            return known.__name__
    if cls is getattr(sys.modules.get('loftr_startup'), 'LaunchError', None):
        return 'RuntimeError'
    for module, names in _OTHER_TYPES.items():
        scope = getattr(sys.modules.get(module), '__dict__', {})
        for name in names:
            if cls is scope.get(name):
                return name
    return 'Exception'


def _stack(tb):
    result = []
    for _ in range(128):
        if tb is None:
            break
        code = tb.tb_frame.f_code
        module = Path(code.co_filename).stem
        # Keep project frames only. No filename, source line, locals or trace values.
        declared = tb.tb_frame.f_globals.get('__name__')
        if (module in _MODULES and type(declared) is str and declared in (module, '__main__', '<run_path>')
                and _FUNCTION.fullmatch(code.co_name) and 0 < tb.tb_lineno < 1000000):
            result.append(dict(module=module, function=code.co_name, line=tb.tb_lineno))
        tb = tb.tb_next
    return result[-_MAX_FRAMES:]


def _elapsed(value):
    if type(value) in (int, float) and 0 <= value <= 86_400_000 and math.isfinite(value):
        return round(value)
    return None


def _validate(row):
    """Project even on-disk or caller-modified data back to the allowed schema."""
    if type(row) not in (dict, _Record) or row.get('version') != VERSION:
        return None
    stage, stamp, kind, stack, count = (row.get(k) for k in ('stage', 'timestamp', 'exception_type', 'stack', 'count'))
    if (type(stage) is not str or stage not in _STAGES or type(stamp) is not str or not _STAMP.fullmatch(stamp)
            or type(kind) is not str or kind not in _TYPE_NAMES or type(stack) is not list or len(stack) > _MAX_FRAMES
            or type(count) is not int or not 1 <= count <= _MAX_REPEAT):
        return None
    frames = []
    for frame in stack:
        if type(frame) is not dict:
            return None
        module, function, line = (frame.get(k) for k in ('module', 'function', 'line'))
        if (type(module) is not str or module not in _MODULES or type(function) is not str
                or not _FUNCTION.fullmatch(function) or type(line) is not int or not 0 < line < 1000000):
            return None
        frames.append(dict(module=module, function=function, line=line))
    safe = dict(version=VERSION, timestamp=stamp, stage=stage, exception_type=kind, stack=frames, count=count)
    if (elapsed := _elapsed(row.get('elapsed_ms'))) is not None:
        safe['elapsed_ms'] = elapsed
    return safe


def _plain(path, *, directory=False):
    # Do not send local logs to a share or follow links/reparse points intentionally.
    if not path.is_absolute() or path.anchor.startswith('\\\\') or '..' in path.parts:
        raise OSError('error log sink is not local')
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                or not (stat.S_ISDIR if directory or part != path else stat.S_ISREG)(info.st_mode)):
            raise OSError('invalid error log sink')


def _save(directory, entry):
    _plain(directory, directory=True)
    directory.mkdir(parents=True, exist_ok=True)
    lockfile, path, temp = (directory / name for name in ('.error-ring.lock', _FILENAME, '.error-ring.tmp'))
    for candidate in (lockfile, path, temp):
        _plain(candidate)
    # The sibling file is stable across replaces. Nonblocking advisory locking
    # keeps a second launcher/app from corrupting history or waiting on the UI.
    with lockfile.open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rows = []
        try:
            with path.open('rb') as stream:
                blob = stream.read(_MAX_BYTES + 1)
            if len(blob) <= _MAX_BYTES:
                old = json.loads(blob)
                if type(old) is list:
                    rows = [safe for row in old[-_MAX_ENTRIES:] if (safe := _validate(row)) is not None]
        except (FileNotFoundError, ValueError, RecursionError):
            pass
        def fingerprint(row):
            return row['stage'], row['exception_type'], row['stack']
        for index in range(len(rows) - 1, -1, -1):
            if fingerprint(rows[index]) == fingerprint(entry):
                entry['count'] = min(_MAX_REPEAT, rows.pop(index)['count'] + 1)
                break
        rows.append(entry)
        with temp.open('w', encoding='utf-8', newline='\n') as stream:
            json.dump(rows[-_MAX_ENTRIES:], stream, separators=(',', ':'))
            stream.write('\n')
        temp.replace(path)


def _entry(stage, exc, elapsed_ms, tb):
    if isinstance(exc, _NO_UI):
        return None
    entry = _Record(version=VERSION, timestamp=datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                    stage=stage if type(stage) is str and stage in _STAGES else 'unknown',
                    exception_type=_exception_type(exc), stack=_stack(tb), count=1)
    entry._directory = None
    if (elapsed := _elapsed(elapsed_ms)) is not None:
        entry['elapsed_ms'] = elapsed
    return entry


def _persist(entry, data):
    global _last_directory
    if not _LOCK.acquire(blocking=False):
        return False
    try:
        if _data_root == data:
            _last_directory = None
        for fallback in (False, True):
            try:
                root = (Path(tempfile.gettempdir()) / 'AzurPromiliaNavigator-local12' if fallback
                        else data if data is not None else data_root())
                directory = root / DIRECTORY
                _save(directory, entry)
                entry._directory = directory
                if _data_root == data:
                    _last_directory = directory
                break
            except Exception:
                continue
    finally:
        _LOCK.release()
    return True


def _enqueue(entry, data):
    global _async_worker
    with _ASYNC_START:
        if _async_worker is None:
            worker = threading.Thread(target=_drain, daemon=True)
            worker.start()
            _async_worker = worker
    try:
        _ASYNC.put_nowait((entry, data))
    except queue.Full:
        pass


def _record(stage, exc, elapsed_ms, tb):
    try:
        entry = _entry(stage, exc, elapsed_ms, tb)
        if entry is not None:
            data = _data_root
            if not _persist(entry, data):
                _enqueue(entry, data)
        return entry
    except BaseException:
        # Do not mask the error that the caller is already handling.
        return None


def _drain():
    while True:
        enqueued, data = _ASYNC.get()
        try:
            # Only this daemon may wait for an already-running write.
            with _LOCK:
                _persist(enqueued, data)
        except Exception:
            pass
        finally:
            _ASYNC.task_done()


def record_error_async(stage, exc, *, elapsed_ms=None):
    """Nonblocking best-effort variant for native/timing-sensitive paths.

    The bounded queue holds sanitized metadata only; overload and process exit
    may drop pending entries. No Tk calls or I/O on the calling thread.
    """
    try:
        entry = _entry(stage, exc, elapsed_ms, BaseException.__traceback__.__get__(exc))
        if entry is not None:
            _enqueue(entry, _data_root)
        return entry
    except BaseException:
        return None


def record_error(stage, exc, *, elapsed_ms=None):
    """Best-effort bounded record. Never raises; returns clipboard-safe metadata."""
    try:
        return _record(stage, exc, elapsed_ms, BaseException.__traceback__.__get__(exc))
    except BaseException:
        return None


def log_directory():
    """Directory actually used for the most recent successful persisted record."""
    return _last_directory


def _exists(parent):
    try:
        return parent is not None and bool(parent.winfo_exists())
    except Exception:
        return False


def copy_details(parent, entry):
    """Copy one sanitized record on the Tk thread, only on explicit user action."""
    try:
        safe = _validate(entry)
        if safe is None or not _exists(parent):
            return False
        parent.clipboard_clear()
        parent.clipboard_append(json.dumps(safe, ensure_ascii=True, indent=2))
        return True
    except Exception:
        return False


def _open_directory(directory):
    try:
        if directory is not None and directory.is_dir():
            _plain(directory, directory=True)
            os.startfile(str(directory))
            return True
    except Exception:
        pass
    return False


def open_log_directory(entry=None):
    """Open the sink for this record (or most recent sink), on explicit user action."""
    return _open_directory(entry._directory if type(entry) is _Record else log_directory())


def show_details(parent, entry, *, title='操作未完成', message='发生错误。', warning=False, modal=True):
    """Present this error on an existing Tk parent; never create an implicit root."""
    global _SHOWING
    if not _exists(parent) or _SHOWING:
        return
    _SHOWING = True
    try:
        import tkinter as tk
        from tkinter import messagebox, ttk
        if not isinstance(parent, tk.Misc):
            # No Tk interpreter of our own. Keep native error reporting for adapters.
            (messagebox.showwarning if warning else messagebox.showerror)(title, message, parent=parent)
            return
        previous_grab = parent.grab_current() if modal else None
        previous_status = previous_grab.grab_status() if previous_grab is not None else None
        dialog = tk.Toplevel(parent)
        dialog.title(title)
        if parent.winfo_viewable():
            dialog.transient(parent)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text=message, wraplength=420, justify='left').pack(anchor='w')
        status = tk.StringVar(master=dialog, value='只记录安全详情，不会自动上传。')
        ttk.Label(body, textvariable=status, wraplength=420).pack(anchor='w', pady=(8, 10))
        buttons = ttk.Frame(body)
        buttons.pack(fill='x')
        ttk.Button(buttons, text='复制详情', state='normal' if entry else 'disabled', command=lambda: status.set(
            '已复制安全详情。' if copy_details(parent, entry) else '复制未完成。')).pack(side='left')
        ttk.Button(buttons, text='打开日志目录', state='normal' if entry else 'disabled', command=lambda: status.set(
            '已打开本地目录。' if open_log_directory(entry) else '日志目录暂不可用；仍可复制安全详情。')).pack(side='left', padx=8)
        close = ttk.Button(buttons, text='关闭', command=dialog.destroy)
        close.pack(side='right')
        dialog.bind('<Escape>', lambda _: dialog.destroy())
        if modal:
            dialog.wait_visibility()
            dialog.grab_set()
            close.focus_set()
            try:
                dialog.wait_window()
            finally:
                if _exists(previous_grab) and previous_status:
                    (previous_grab.grab_set_global if previous_status == 'global' else previous_grab.grab_set)()
    except Exception:
        # A destroyed window or unavailable GUI must not interfere with logging.
        pass
    finally:
        _SHOWING = False


def show_error(parent, stage, exc, *, title='操作未完成', message='发生错误。', elapsed_ms=None, warning=False):
    """Record a caught error, then present static user-facing guidance if possible."""
    entry = record_error(stage, exc, elapsed_ms=elapsed_ms)
    show_details(parent, entry, title=title, message=message, warning=warning)


def _python_hook(kind, exc, tb):
    _record('python.uncaught', exc, None, tb)


def _thread_hook(args):
    _record('thread.uncaught', args.exc_value, None, args.exc_traceback)


def install_hooks():
    """Install early process hooks; do not fall through to raw trace output."""
    sys.excepthook = _python_hook
    threading.excepthook = _thread_hook


def install_tk_hook(root, parent_for_error=None):
    """Tk callbacks run on the GUI thread. Never route worker failures into Tk."""
    def report(kind, exc, tb):
        entry = _record('gui.callback', exc, None, tb)
        try:
            parent = parent_for_error() if parent_for_error is not None else root
        except Exception:
            parent = None
        show_details(parent, entry)
    root.report_callback_exception = report
