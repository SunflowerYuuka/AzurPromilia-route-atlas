"""Headless contract tests; no Tk window, actual capture, clipboard or shell actions."""
import importlib
import json
import os
import queue
from pathlib import Path
import runpy
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch


def fail_with_private_values():
    window_title = 'private-window-title'
    raise OSError(5, window_title, r'C:\Users\SENSITIVE_ACCOUNT\incoming.txt')


def logged_failure(log, phase='app.import'):
    try:
        fail_with_private_values()
    except OSError as exc:
        return log.record_error(phase, exc, elapsed_ms=12.3)


class ErrorLogTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('error_log'), 'local error logger is not implemented')
        self.log = importlib.import_module('error_log')
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(self.log, '_data_root', None))
        self.enterContext(patch.object(self.log, '_last_directory', None))
        self.data = self.base / 'data'
        self.log.initialize(self.data)

    def entries(self):
        return json.loads((self.log.log_directory() / 'errors-local12.json').read_text('utf-8'))

    def test_records_only_version_timestamp_phase_and_safe_metadata(self):
        entry = logged_failure(self.log)
        self.assertEqual(self.entries(), [entry])
        self.assertEqual(entry['version'], '0.2.5-local12')
        self.assertTrue(entry['timestamp'].endswith('Z'))
        self.assertEqual(entry['stage'], 'app.import')
        self.assertEqual(entry['exception_type'], 'OSError')
        self.assertEqual(entry['elapsed_ms'], 12)
        self.assertIn(self.data, self.log.log_directory().parents)
        serialized = json.dumps(entry)
        for value in ('private-window-title', 'SENSITIVE_ACCOUNT', 'incoming.txt', 'window_title'):
            self.assertNotIn(value, serialized)
        # An arbitrary caller-provided stage and dynamically named type are untrusted.
        unknown = self.log.record_error('lookslikeusername', type('SENSITIVE_ACCOUNT', (Exception,), {})(),
                                        elapsed_ms='private-window-title')
        self.assertEqual(unknown['stage'], 'unknown')
        self.assertEqual(unknown['exception_type'], 'Exception')
        self.assertNotIn('elapsed_ms', unknown)

    def test_stack_only_keeps_known_module_function_and_line(self):
        # Run a real application helper whose traceback contains a synthetic private
        # caller; no App/Tk initialization is required.
        import app
        try:
            app.nearest([dict(x=None, y=0)], (0, 0))
        except TypeError as exc:
            entry = self.log.record_error('gui.callback', exc)
        self.assertEqual([(row['module'], row['function']) for row in entry['stack']],
                         [('app', 'nearest'), ('app', '<lambda>')])
        self.assertTrue(all(set(row) == {'module', 'function', 'line'} for row in entry['stack']))

    def test_repeats_coalesce_and_ring_is_bounded_across_initializations(self):
        for _ in range(15):
            logged_failure(self.log)
        self.log.initialize(self.data)
        logged_failure(self.log)
        self.assertEqual([row['count'] for row in self.entries()], [16])
        # Distinct line numbers from the same application frame fingerprint.
        namespace = {'__name__': 'app'}
        for line in range(1, 80):
            try:
                exec(compile('\n' * line + 'raise ValueError()', 'app.py', 'exec'), namespace)
            except ValueError as exc:
                self.log.record_error('app.import', exc)
        entries = self.entries()
        self.assertLessEqual(len(entries), 48)
        self.assertEqual(entries[-1]['stack'][-1]['line'], 80)
        self.assertLess((self.log.log_directory() / 'errors-local12.json').stat().st_size, 131072)

    def test_writable_fallback_and_sink_loss_do_not_throw(self):
        self.data.write_text('not a directory', 'utf-8')
        with patch.object(self.log.tempfile, 'gettempdir', return_value=str(self.base / 'fallback')):
            self.assertEqual(logged_failure(self.log)['stage'], 'app.import')
            self.assertIn(self.base / 'fallback', self.log.log_directory().parents)
            self.log.initialize(self.data)
        with patch.object(self.log.tempfile, 'gettempdir', return_value=str(self.data)):
            self.assertEqual(logged_failure(self.log)['stage'], 'app.import')
            self.assertIsNone(self.log.log_directory())

    def test_thread_uncaught_and_tk_callback_are_logged_without_alerting_on_threads(self):
        def worker():
            raise RuntimeError('a private thread detail')

        reports = []
        fake_root = SimpleNamespace(winfo_exists=lambda: False)
        with patch.object(sys, 'excepthook'), patch.object(threading, 'excepthook'):
            self.log.install_hooks()
            t = threading.Thread(target=worker, name='private thread name')
            t.start()
            t.join()
            sys.excepthook(RuntimeError, RuntimeError('private startup detail'), None)
            self.log.install_tk_hook(fake_root, lambda: reports.append('UI checked') or fake_root)
            fake_root.report_callback_exception(TypeError, TypeError('private callback data'), None)
        self.assertEqual(reports, ['UI checked'])
        self.assertEqual([row['stage'] for row in self.entries()], ['thread.uncaught', 'python.uncaught', 'gui.callback'])

    def test_copy_uses_sanitized_details_and_no_parent_is_noop(self):
        class Clipboard:
            def winfo_exists(self): return True
            def clipboard_clear(self): self.text = ''
            def clipboard_append(self, text): self.text += text

        clipboard = Clipboard()
        entry = logged_failure(self.log)
        entry['secret'] = 'do not copy'
        self.assertTrue(self.log.copy_details(clipboard, entry))
        self.assertEqual(json.loads(clipboard.text)['stage'], 'app.import')
        self.assertNotIn('do not copy', clipboard.text)
        self.log.show_error(None, 'gui.callback', ValueError('private'))
        self.assertEqual(self.entries()[-1]['stage'], 'gui.callback')
        self.assertFalse(self.log.copy_details(None, entry))

    def test_navigation_source_fault_records_phase_but_replay_eof_does_not(self):
        import overlay

        class CompletedReplay:
            def read(self, _excluded):
                raise EOFError()

            def close(self):
                pass

        setting = {'video': 'private-replay-path'}
        results = queue.Queue(1)
        with patch.object(overlay, 'ReplaySource', return_value=CompletedReplay()):
            overlay._tracking_worker(setting, {'excluded': ()}, threading.Event(), results, (1, 1))
        self.assertIsNone(self.log.log_directory())
        with patch.object(overlay, 'ReplaySource', side_effect=ValueError('private-replay-path')):
            overlay._tracking_worker(setting, {'excluded': ()}, threading.Event(), results, (1, 1))
        self.assertEqual(self.entries()[-1]['stage'], 'navigation.source')
        self.assertNotIn('private-replay-path', results.get().status)

    def test_completed_search_failure_is_logged_even_if_tracking_is_reset(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import numpy as np
        from susu_tracker import FastSusuTracker

        bad, cancelled = Future(), Future()
        pool = Mock()
        pool.submit.side_effect = [bad, cancelled]
        tracker = FastSusuTracker(Mock(), lambda _: None, pool)
        tracker.update(np.zeros((40, 40, 3), np.uint8), 0.)
        self.assertTrue(bad.set_running_or_notify_cancel())
        tracker.reset_tracking()
        bad.set_exception(RuntimeError('private old task'))
        tracker.update(np.ones((40, 40, 3), np.uint8), 3.)
        cancelled.cancel()
        self.log._ASYNC.join()
        self.assertIsNotNone(self.log.log_directory(), 'completed search exception was never observed')
        self.assertEqual([(item['stage'], item['count']) for item in self.entries()], [('navigation.search', 1)])

    def test_failed_navigator_initialization_destroys_partial_windows_and_restores_root(self):
        from unittest.mock import Mock
        import overlay
        root = Mock()
        root.state.return_value = 'normal'
        window = Mock()
        window.geometry.side_effect = ValueError('geometry failed')
        with patch.object(overlay.tk, 'Toplevel', return_value=window), self.assertRaises(ValueError):
            overlay.Navigator(root, {'points': []}, None, None, None, Mock(), {'video': 'fixture'})
        self.assertEqual(window.destroy.call_count, 1)
        self.assertEqual(root.deiconify.call_count, 1)

    def test_modeless_hud_notice_does_not_interrupt_queued_stop(self):
        from unittest.mock import Mock
        import overlay
        nav = object.__new__(overlay.Navigator)
        nav.closed = nav.hidden = False
        nav.settings = {}
        nav.last_window_stamp = nav.heading_expires = nav.capture_idle = None
        nav.stop_window, nav.root = Mock(), Mock()
        nav.results, nav.actions = queue.Queue(), queue.Queue()
        nav._bounds = Mock()
        nav.close = lambda: setattr(nav, 'closed', True)
        nav.shared = {'excluded': (), 'tracking_error_details': logged_failure(self.log)}
        with patch.object(overlay.error_log, 'show_details') as show:
            nav._tick()
            self.assertFalse(show.call_args.kwargs['modal'])
        self.assertEqual(nav.root.after.call_args.args, (40, nav._tick))
        nav._queue_action('close')
        nav._tick()
        self.assertTrue(nav.closed)

    def test_ordinary_startup_records_failure_before_window_exists(self):
        import app
        from tkinter import TclError
        with patch.object(app, 'DATA', self.data), patch.object(app.tk, 'Tk', side_effect=TclError('private DLL path')):
            self.assertEqual(app.main(), 1)
        self.assertEqual(self.entries()[-1]['stage'], 'startup.tk')

    def test_loftr_launcher_records_failure_before_window_exists(self):
        import tkinter
        launcher = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'loftr_launcher.pyw'))
        with patch.dict(os.environ, LOCALAPPDATA=str(self.data)), patch.object(tkinter, 'Tk',
                side_effect=tkinter.TclError('private DLL path')):
            self.assertEqual(launcher['main'](), 1)
        self.assertEqual(self.entries()[-1]['stage'], 'loftr.tk')
        self.assertEqual(self.log.log_directory().parent, self.data / 'AzurPromiliaNavigator-LoFTR')
