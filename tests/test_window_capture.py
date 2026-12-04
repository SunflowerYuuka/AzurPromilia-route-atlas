from contextlib import ExitStack
import ctypes
from ctypes import wintypes as wt
import unittest
from unittest.mock import patch
import time
import tkinter as tk
import numpy as np
from PIL import ImageGrab
import overlay
from vision import ROI

class WindowCapture(unittest.TestCase):
    def test_projection(self):
        self.assertEqual(overlay.client_roi(ROI,(1280,720)),(37,22,120,120))
        self.assertEqual(overlay.client_roi(ROI,(1920,1080)),ROI)
        self.assertEqual(overlay.client_roi(ROI,(1600,900),False),ROI)
        with self.assertRaises(ValueError):overlay.client_roi(ROI,(128,72))

    def fake_live_desktop(self):
        # The production crop, probes, Z-order overlap and revalidation all run;
        # only OS geometry/state and pixel acquisition are replaced.
        patches = ExitStack()
        self.addCleanup(patches.close)
        state = {'above': {}, 'rects': {}, 'hidden': set(), 'cloaked': set(), 'z_error': 0}
        patches.enter_context(patch.object(ctypes, 'set_last_error', lambda _: None, create=True))
        patches.enter_context(patch.object(ctypes, 'get_last_error', lambda: state['z_error'], create=True))
        frame = np.zeros((80, 80, 3), dtype=np.uint8)

        def title(_, name, __):
            name.value = 'Test Game'
            return len(name.value)

        def rect(hwnd, result):
            bounds = state['rects'].get(hwnd)
            if bounds is None:
                return False
            r = result._obj
            r.left, r.top, r.right, r.bottom = bounds
            return True

        def prior(hwnd, direction):
            self.assertEqual(direction, 3)  # GW_HWNDPREV
            return state['above'].get(hwnd)

        def cloaked(hwnd, attribute, result, size):
            self.assertEqual(attribute, 14)  # DWMWA_CLOAKED
            if hwnd not in state['cloaked']:
                return -1  # unknown, not permission to ignore possible overlap
            result._obj.value = 1
            return 0

        for name, value in dict(WINDOWS=True, foreground=lambda: 10, title_of=title,
                                set_capture_dpi=None, _client_geometry=lambda _: ((800, 450), (-100, 50)),
                                window_at=lambda _: 10, ancestor=lambda hwnd, _: hwnd,
                                prior_window=prior, window_rect=rect, get_dwm_attribute=cloaked,
                                window_visible=lambda hwnd: hwnd not in state['hidden'],
                                _grab_roi=lambda *_: frame).items():
            patches.enter_context(patch.object(overlay, name, value, create=True))
        return overlay.LiveSource((20, 10, 80, 80), 'Test Game', False), state, frame

    def test_live_capture_rejects_small_overlap_between_all_five_probes(self):
        src, state, frame = self.fake_live_desktop()
        state['above'][10] = 20
        state['rects'][20] = (-70, 70, -62, 78)
        with patch.object(overlay, '_grab_roi', side_effect=AssertionError('covered desktop must not be grabbed')):
            with self.assertRaisesRegex(ValueError, '小地图被遮挡'):
                src.read(())
        state['above'].clear()
        self.assertIs(src.read(())[0], frame)

    def test_live_capture_discards_crop_if_overlap_appears_during_grab(self):
        src, state, frame = self.fake_live_desktop()
        state['rects'][20] = (-70, 70, -62, 78)

        def grab(*_):
            state['above'][10] = 20
            return frame

        with patch.object(overlay, '_grab_roi', grab):
            with self.assertRaisesRegex(ValueError, '小地图被遮挡'):
                src.read(())
        self.assertIsNone(src.capture_context)

    def test_live_revalidation_rejects_new_overlap_and_keeps_hud_exclusion(self):
        src, state, _ = self.fake_live_desktop()
        src.read(())
        with self.assertRaisesRegex(ValueError, '悬浮窗遮挡小地图'):
            overlay._validate_capture(src.capture_context, ((-70, 70, -62, 78),))
        state['above'][10] = 20
        state['rects'][20] = (-70, 70, -62, 78)
        with self.assertRaisesRegex(ValueError, '小地图被遮挡'):
            overlay._validate_capture(src.capture_context, ())

    def test_live_capture_ignores_below_hidden_cloaked_and_edge_touching_windows(self):
        src, state, frame = self.fake_live_desktop()
        state['above'].update({21: 10, 10: 22, 22: 23, 23: 24})
        state['rects'].update({21: (-70, 70, -62, 78), 24: (0, 60, 25, 90)})
        state['hidden'].add(22)
        state['cloaked'].add(23)
        self.assertIs(src.read(())[0], frame)

    def test_live_capture_rejects_unknown_visible_bounds_and_unbounded_z_order(self):
        src, state, _ = self.fake_live_desktop()
        state['above'][10] = 20
        with self.assertRaisesRegex(ValueError, '小地图被遮挡'):
            src.read(())
        state['above'][20] = 20
        state['rects'][20] = (0, 60, 25, 90)
        with self.assertRaisesRegex(ValueError, '小地图被遮挡'):
            src.read(())

    def test_live_capture_rejects_z_order_query_failure(self):
        src, state, _ = self.fake_live_desktop()
        state['z_error'] = 1400  # ERROR_INVALID_WINDOW_HANDLE
        with self.assertRaisesRegex(ValueError, '小地图被遮挡'):
            src.read(())

    @unittest.skipUnless(overlay.WINDOWS, 'Windows capture')
    def test_worker_revalidates_focus_and_size_changed_during_matching(self):
        import queue
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock

        for change in ('focus', 'size'):
            with self.subTest(change=change), ExitStack() as patches:
                state = {'focus': 10, 'size': (800, 450)}
                patches.enter_context(patch.object(overlay, 'foreground', side_effect=lambda: state['focus']))
                def title(_handle, name, _limit):
                    name.value = 'Test Game'
                    return len(name.value)
                def client_rect(_handle, rect):
                    rect._obj.right, rect._obj.bottom = state['size']
                    return True
                for name, value in {'title_of': title, 'client_rect': client_rect, 'screen_point': lambda *_: True,
                                    'window_at': lambda _: 10, 'ancestor': lambda hwnd, _: hwnd,
                                    'prior_window': lambda *_: None, '_grab_roi': lambda *_: np.zeros((40, 40, 3), dtype=np.uint8)}.items():
                    patches.enter_context(patch.object(overlay, name, value))
                calls = []
                def update(frame, timestamp, *, validate=None):
                    calls.append(frame.size)
                    if frame.size:
                        state[change] = 11 if change == 'focus' else (900, 500)
                        if validate is not None:
                            validate()
                        calls.append('committed')
                        return (8, 9), True, 6
                    return (8, 9), False, 0
                patches.enter_context(patch.dict(sys.modules, vision=SimpleNamespace(
                    Tracker=lambda: SimpleNamespace(update=update), ROI=(0, 0, 40, 40))))
                stop, results = Mock(), queue.Queue(maxsize=1)
                stop.is_set.side_effect = [False, True]
                overlay._tracking_worker({'game_title': 'Test Game', 'roi_auto': False}, {'excluded': ()}, stop, results, (50, 50))
                result = results.get_nowait()
                self.assertFalse(result.trusted)
                self.assertIsNone(result.position)
                self.assertEqual(calls, [4800, 0])

    @unittest.skipUnless(overlay.WINDOWS, 'Windows capture')
    def test_native_live_crop_rejects_small_topmost_window_between_probes(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.title('Atlas Live Occlusion QA')
        root.geometry('480x270+80+80')
        root.update()
        handle = overlay.ancestor(root.winfo_id(), 2)
        set_foreground = overlay.native('SetForegroundWindow', wt.BOOL, wt.HWND)
        set_foreground(handle)
        root.update()
        if overlay.foreground() != handle:
            self.skipTest('Windows would not foreground the synthetic game; interactive desktop required')

        src = overlay.LiveSource((20, 20, 110, 90), 'Atlas Live Occlusion QA', False)
        self.assertEqual(src.read(())[0].shape, (90, 110, 3))
        left, top, right, bottom = src.capture_context.box
        probes = ((left, top), (right-1, top), (left, bottom-1), (right-1, bottom-1),
                  ((left+right)//2, (top+bottom)//2))
        create_window = overlay.native('CreateWindowExW', wt.HWND, wt.DWORD, wt.LPCWSTR,
                                       wt.LPCWSTR, wt.DWORD, *([ctypes.c_int] * 4),
                                       wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID)
        destroy_window = overlay.native('DestroyWindow', wt.BOOL, wt.HWND)
        # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST; WS_POPUP |
        # SS_NOTIFY | SS_BLACKRECT (an opaque, hit-testable standard control).
        blocker = create_window(0x08000088, 'STATIC', None, 0x80000104,
                                left+15, top+15, 12, 12, None, None, None, None)
        self.assertTrue(blocker, f'CreateWindowExW failed: {ctypes.get_last_error()}')
        self.addCleanup(destroy_window, blocker)
        show_window = overlay.native('ShowWindow', wt.BOOL, wt.HWND, ctypes.c_int)

        def show_blocker():
            # HWND_TOPMOST, SWP_SHOWWINDOW | SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE.
            self.assertTrue(overlay.place(blocker, -1, 0, 0, 0, 0, 0x53))
            root.update()
            self.assertEqual(overlay.foreground(), handle)
            self.assertEqual(overlay.ancestor(blocker, 2), blocker)
            self.assertTrue(overlay.window_visible(blocker))
            rect = wt.RECT()
            self.assertTrue(overlay.window_rect(blocker, ctypes.byref(rect)))
            self.assertEqual((rect.left, rect.top, rect.right, rect.bottom),
                             (left+15, top+15, left+27, top+27))
            self.assertEqual(overlay.window_at(wt.POINT(left+20, top+20)), blocker)
            for x, y in probes:
                self.assertEqual(overlay.ancestor(overlay.window_at(wt.POINT(x, y)), 2), handle)
            above = handle
            for _ in range(512):
                above = overlay.prior_window(above, 3)
                if above in (None, blocker):
                    break
            self.assertEqual(above, blocker, 'synthetic HWND must be higher in actual Z order')

        show_blocker()
        with self.assertRaisesRegex(ValueError, '小地图被遮挡'):
            src.read(())
        show_window(blocker, 0)  # SW_HIDE
        root.update()
        self.assertEqual(src.read(())[0].shape, (90, 110, 3))
        desktop_grab = overlay._grab_roi

        def grab_then_cover(*args):
            frame = desktop_grab(*args)
            show_blocker()
            return frame

        with patch.object(overlay, '_grab_roi', grab_then_cover):
            with self.assertRaisesRegex(ValueError, '小地图被遮挡'):
                src.read(())

    @unittest.skipUnless(overlay.WINDOWS,'Windows capture')
    def test_real_window_move_resize_and_resume(self):
        root=tk.Tk(); self.addCleanup(root.destroy);root.title('Atlas Window Capture QA');root.geometry('800x450+70+50');root.attributes('-topmost',True)
        canvas=tk.Canvas(root,highlightthickness=0,bg='#d321b8');canvas.pack(fill='both',expand=True)
        src=overlay.LiveSource(ROI,'Atlas Window Capture QA')
        get_pixel=overlay.gdi('GetPixel',wt.DWORD,wt.HDC,ctypes.c_int,ctypes.c_int)
        client_dc=overlay.get_dc(canvas.winfo_id())
        self.addCleanup(overlay.release_dc,canvas.winfo_id(),client_dc)
        client_origin=wt.POINT()
        def rgb_at(dc,x,y):
            value=get_pixel(dc,x,y)
            return np.array([(value>>shift)&255 for shift in (0,8,16)])
        def assert_color(actual,expected,label):
            error=np.max(np.abs(actual.astype(int)-expected.astype(int)))
            self.assertLess(error,16,f'{label}: ROI={actual.tolist()}, GDI swatch={expected.tolist()}, max channel error={error}')
        def read_when_painted(bounds,expected):
            x,y,w,h=bounds
            for _ in range(10):
                rgb,_=src.read(())
                if rgb.shape[:2] == (h,w) and np.max(np.abs(rgb[h//2,w//2].astype(int)-expected.astype(int))) < 16:
                    return rgb
                root.update();time.sleep(.04)
            return rgb
        # Avoid stealing foreground focus during unattended tests. Window geometry,
        # occlusion checks and screen pixel capture still use the real HWND.
        root.update(); handle=overlay.ancestor(root.winfo_id(),2)
        fg=patch.object(overlay,'foreground',return_value=handle);fg.start();self.addCleanup(fg.stop)
        def paint():
            root.update();size=(canvas.winfo_width(),canvas.winfo_height());x,y,w,h=overlay.client_roi(ROI,size);canvas.delete('all');canvas.create_rectangle(x,y,x+w,y+h,fill='#21bd43',outline='');root.update();root.focus_force();root.update();time.sleep(.12);return x,y,w,h
        def assert_capture(bounds):
            x,y,w,h=bounds
            root_origin=wt.POINT()
            self.assertTrue(overlay.screen_point(handle,ctypes.byref(root_origin)))
            client_origin.x=root_origin.x+canvas.winfo_rootx()-root.winfo_rootx()
            client_origin.y=root_origin.y+canvas.winfo_rooty()-root.winfo_rooty()
            # Compare within the known client swatch, not an assumed sRGB byte
            # constant: Windows display color management may transform screen DCs.
            expected=rgb_at(client_dc,x+w//2,y+h//2)
            self.assertTrue(np.array_equal(expected,[33,189,67]),expected)
            rgb=read_when_painted(bounds,expected)
            screen=ImageGrab.grab(bbox=(client_origin.x+x,client_origin.y+y,client_origin.x+x+w,client_origin.y+y+h)).convert('RGB')
            self.assertEqual(np.asarray(screen).shape,(h,w,3))
            assert_color(np.asarray(screen)[h//2,w//2],expected,'independent screen swatch')
            self.assertEqual(rgb.shape[:2],(h,w))
            assert_color(np.median(rgb,axis=(0,1)),expected,'center swatch')
            bg=rgb_at(client_dc,x-5,y+h//2)
            self.assertFalse(np.allclose(bg,expected,atol=16),f'ROI appears to capture outside the painted swatch: {bg}')
            screen_dc=overlay.get_dc(None)
            try:
                screen_bg=rgb_at(screen_dc,client_origin.x+x-5,client_origin.y+y+h//2)
            finally:
                overlay.release_dc(None,screen_dc)
            assert_color(screen_bg,bg,'independent background')
        bounds=paint();assert_capture(bounds)
        root.geometry('800x450+115+75');bounds=paint()
        assert_capture(bounds)
        root.geometry('960x540+115+75');bounds=paint()
        with self.assertRaisesRegex(ValueError,'取景已更新'):src.read(())
        assert_capture(bounds)
