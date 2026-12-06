"""Mouse side-button hotkeys in the native worker: polled, never registered."""
import queue
import threading
import time
import unittest
from unittest.mock import patch

import overlay as o


@unittest.skipUnless(o.WINDOWS, 'requires the Windows hotkey backend')
class MouseHotkeyBackendTests(unittest.TestCase):
    def test_side_button_polls_without_registering_and_keeps_reservations(self):
        stop, actions = threading.Event(), queue.Queue()
        queried, registered, unregistered = set(), [], []
        down = {0x11: True}  # Ctrl held down

        def state(vk):
            queried.add(vk)
            return -32768 if down.get(vk) else 0

        def fake_register(hwnd, number, mods, vk):
            registered.append((number, vk))
            return True

        def fake_unregister(hwnd, number):
            unregistered.append(number)
            return True

        keys = {'interact': 'Ctrl+MouseButton4', 'done': 'F12', 'close': 'Ctrl+Shift+Q'}
        with patch.object(o, 'register', fake_register), \
                patch.object(o, 'unregister', fake_unregister), \
                patch.object(o, 'async_key_state', state), \
                patch.object(o, 'peek', lambda *args: False):
            worker = threading.Thread(target=o._keys_worker, args=(keys, stop, actions))
            worker.start()
            try:
                self.assertTrue(self.until(lambda: 0x05 in queried))
                self.assertTrue(self.until(lambda: 0x51 in [vk for _, vk in registered]))
                self.assertNotIn(0x05, [vk for _, vk in registered],
                                 'RegisterHotKey does not support X buttons')
                self.assertNotIn(0x7B, [vk for _, vk in registered], 'F12 stays reserved')
                self.assertIn(0x51, [vk for _, vk in registered], 'Ctrl+Shift+Q stays registered')
                self.assertTrue(self.until(
                    lambda: any(kind == 'error' and '保留' in text for kind, text in list(actions.queue))))

                down[0x05] = True
                self.assertTrue(self.until(lambda: ('action', 'interact') in list(actions.queue)))
                down[0x05] = False
            finally:
                stop.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())

        self.assertEqual(unregistered, [3], 'only the registered close chord is unregistered')

    @staticmethod
    def until(predicate):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(.005)
        return False
