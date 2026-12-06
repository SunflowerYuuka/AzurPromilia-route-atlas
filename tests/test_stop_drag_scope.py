"""Headless stop-drag arrival safety tests; no Tk windows or input."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import overlay
from navigation_session import NavigationSession


class StopDragArrivalTests(unittest.TestCase):
    def test_drag_neutralizes_only_frontend_warning_and_never_votes_arrival(self):
        nav = object.__new__(overlay.Navigator)
        nav.closed = nav.hidden = nav.interactive = False
        nav.canvas = nav.base = nav.hud = Mock()
        nav.root = Mock()
        nav.root._root.return_value = nav.root
        nav.root._azur_theme_manager = SimpleNamespace(current=Mock())
        nav.displayed_target = nav.progress_error = nav.last_context = None
        nav.position, nav.status = (300, 200), '已定位'
        nav.route = {'points': [{'x': 300, 'y': 200}], 'progress': ['done']}
        nav.map = SimpleNamespace(width=500, height=500)
        nav.settings = {}
        nav.session = NavigationSession([{'x':300,'y':200}], 'route_following', 18)
        nav.steps = [None]
        nav._stop_drag = (0,0,0,0)
        nav._stop_armed = False
        nav.target_changed_at = 10.
        nav.diagnostic = nav.capture_idle = None
        nav.metrics = {'frames':0,'hz':0.,'p95_ms':0.}
        nav.timings = []
        nav.feedback, nav.feedback_until = '',0
        nav.warning = ''
        nav.after_id = None
        nav.results, nav.actions = __import__('queue').Queue(1), __import__('queue').Queue()
        nav.last_sequence = nav.last_context = nav.last_focus_epoch = nav.last_window_stamp = None
        nav.target_changed_at = nav.viewer = None
        nav.shared = {'excluded': (), 'capture_target': None, 'capture_focus': None}
        nav._draw = Mock()
        nav._bounds = Mock()
        nav.root.after.return_value = None
        nav._stop_state = 'normal'
        nav.session.reset_arrival()
        with patch.object(overlay.time, 'monotonic', return_value=10.):
            nav.results.put(overlay.TrackingResult(None, '无法确认前台连续性，已停用自动到达确认', 0,
                                                   9.9, False, 9.9, 1))
            nav._tick()
        self.assertEqual(nav.status, '已暂停 · 正在移动停止导航按钮')
        self.assertEqual(nav.session.index, 0)
        self.assertEqual(nav.session._inside_samples, 0)
        nav._stop_drag = None
        nav.status = '已定位'
        nav.session.reset_arrival()
        nav.session._last_capture = None
        nav.last_sequence = None
        for index, stamp in enumerate((10.1, 10.7, 11.3), 1):
            nav.results.put(overlay.TrackingResult((300.,200.), '已定位', 4, stamp, True, stamp, index,
                                                   independent=True))
            nav._tick()
        self.assertEqual(nav.session.index, 1)


if __name__ == '__main__':
    unittest.main()
