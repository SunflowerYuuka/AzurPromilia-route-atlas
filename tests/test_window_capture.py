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

    def test_worker_revalidates_focus_and_size_changed_during_matching(self):
        from contextlib import ExitStack
        import queue
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock

        for change in ('focus', 'size'):
            with self.subTest(change=change), ExitStack() as patches:
                state = {'focus': 10, 'size': (800, 450)}
                target = Mock(hwnd=10, witness=SimpleNamespace(foreground_epoch=lambda *_: 1))
                target.validate.side_effect = lambda: 1 if (change == 'focus' and state['focus'] != 10) or (
                    change == 'size' and state['size'] != (800, 450)) else 0
                for name, value in {'WINDOWS': True, 'set_capture_dpi': None, 'is_iconic': lambda _: False,
                                    '_client_box_fully_visible': lambda _: True}.items():
                    patches.enter_context(patch.object(overlay, name, value, create=True))
                patches.enter_context(patch.object(overlay, 'foreground', side_effect=lambda: state['focus'], create=True))
                def title(_handle, name, _limit):
                    name.value = 'Test Game'
                    return len(name.value)
                def client_rect(_handle, rect):
                    rect._obj.right, rect._obj.bottom = state['size']
                    return True
                for name, value in {'title_of': title, 'client_rect': client_rect, 'screen_point': lambda *_: True,
                                    'window_at': lambda _: 10, 'ancestor': lambda hwnd, _: hwnd,
                                    '_grab_roi': lambda *_: np.zeros((40, 40, 3), dtype=np.uint8)}.items():
                    patches.enter_context(patch.object(overlay, name, value, create=True))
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
                stop.is_set.side_effect = lambda: stop.wait.call_count >= 1
                overlay._tracking_worker({'capture_mode': 'foreground_compat', 'roi_auto': False},
                                         {'excluded': ()}, stop, results, (50, 50), target=target)
                result = results.get_nowait()
                self.assertFalse(result.trusted)
                self.assertIsNone(result.position)
                self.assertEqual(calls, [4800, 0])

    @unittest.skipUnless(overlay.WINDOWS,'Windows capture')
    def test_real_window_move_resize_and_resume(self):
        import ctypes
        from ctypes import wintypes as wt
        root=tk.Tk(); self.addCleanup(root.destroy);root.title('Atlas Window Capture QA');root.geometry('800x450+70+50');root.attributes('-topmost',True)
        canvas=tk.Canvas(root,highlightthickness=0,bg='#d321b8');canvas.pack(fill='both',expand=True)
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
        from unittest.mock import Mock
        from types import SimpleNamespace
        target = Mock(hwnd=handle, witness=SimpleNamespace(foreground_epoch=lambda *_: 1))
        target.validate.return_value = 0
        src = overlay.LiveSource(ROI, target=target, capture_mode='foreground_compat')
        self.addCleanup(src.close)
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
