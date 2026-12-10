"""Navigation keys on Windows. Native messages target only our own worker/window."""
import gc
import queue
import threading
import time
import unittest
from unittest.mock import Mock, patch

from PIL import Image
import overlay as o


@unittest.skipUnless(o.WINDOWS, 'requires a Windows desktop')
class NavigationKeys(unittest.TestCase):
    def tearDown(self):
        self.doCleanups()
        # Collect Tk wrappers on the GUI thread before the next tracking worker starts.
        gc.collect()

    def test_failed_function_key_edges_and_native_queue(self):
        # A real conflicting registration forces just F9 onto the fallback path.
        if not o.register(None, 501, 0x4000, 120):
            self.skipTest('F9 already owned outside this test')
        self.addCleanup(o.unregister, None, 501)
        stop, actions = threading.Event(), queue.Queue()
        down, queried = set(), set()
        def state(vk):
            queried.add(vk)
            return -32768 if vk in down else 0
        with patch.object(o, 'async_key_state', state, create=True):
            worker = threading.Thread(target=o._keys_worker, args=({'interact':'F9', 'view':'F10', 'hide':'F11','close':'Ctrl+Shift+Q'}, stop, actions))
            worker.start()
            try:
                self.assertTrue(self.until(lambda: 120 in queried and 123 in queried))
                down.add(120)
                self.assertTrue(self.until(lambda: ('action','interact') in list(actions.queue)))
                time.sleep(.08)
                self.assertEqual(list(actions.queue).count(('action','interact')), 1)
                down.clear()
                time.sleep(.05)
                down.update((120,123))
                self.assertTrue(self.until(lambda: ('action','close') in list(actions.queue)))
                self.assertEqual(list(actions.queue).count(('action','interact')), 2)
                self.assertTrue(queried.isdisjoint({121,122,81}))
                # Post WM_HOTKEY to the real registered thread queue, without keyboard injection.
                post = o.USER.PostThreadMessageW
                for number, key, act, mods in ((2,121,'view',0),(3,122,'hide',0),(4,81,'close',6)):
                    count = list(actions.queue).count(('action',act))
                    self.assertTrue(post(worker.native_id, 0x312, number, (key<<16)|mods))
                    self.assertTrue(self.until(lambda: list(actions.queue).count(('action',act)) == count+1))
            finally:
                stop.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())

    @staticmethod
    def until(predicate):
        deadline = time.monotonic()+1
        while time.monotonic()<deadline:
            if predicate(): return True
            time.sleep(.005)
        return False

    def test_stop_hit_and_close_in_each_mode(self):
        root = o.tk.Tk()
        self.addCleanup(root.destroy)
        root.update()
        with patch.object(o, '_keys_worker'), patch.object(o, '_tracking_worker'):
            for mode in ('passthrough','hidden','viewer'):
                with self.subTest(mode=mode):
                    point = dict(x=5,y=5,name='点',images=[])
                    closed = []
                    nav = o.Navigator(root,{'points':[point]},Image.new('RGB',(40,40)),lambda _: 'nonexistent.png',None,lambda: closed.append(True),{},target=Mock())
                    try:
                        if mode=='hidden': nav._act('hide')
                        if mode=='viewer':
                            point['images']=['missing']
                            nav._act('view')
                        else:
                            nav._act('view')
                            self.assertIn('无参考图', nav.stop_button.cget('text'))
                        root.update()
                        if mode=='viewer':
                            nav.viewer.geometry(f'220x160+{nav.stop_window.winfo_rootx()-30}+{nav.stop_window.winfo_rooty()}')
                            nav.viewer.lift()
                            root.update()
                        button = nav.stop_button
                        x,y = button.winfo_rootx()+10, button.winfo_rooty()+10
                        handle = o.ancestor(o.window_at(o.wt.POINT(x,y)),2)
                        self.assertEqual(handle, o.ancestor(button.winfo_id(),2))
                        self.assertFalse(o.get_style(handle,-20)&0x20)
                        # Exercise the button's real Tk class press/release handlers.
                        button.event_generate('<Enter>', x=10, y=10)
                        button.event_generate('<ButtonPress-1>', x=10, y=10)
                        button.event_generate('<ButtonRelease-1>', x=10, y=10)
                        root.update()
                        self.assertEqual(closed,[True])
                        self.assertFalse(button.winfo_exists())
                        self.assertTrue(nav.stop.is_set())
                    finally:
                        nav.close()
