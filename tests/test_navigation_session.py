import unittest

from navigation_session import NavigationSession
from routes import ROUTE_FOLLOWING, TARGET_NAVIGATION


class ArrivalTests(unittest.TestCase):
    def session(self, mode=ROUTE_FOLLOWING, xs=(10, 100)):
        return NavigationSession([dict(x=x, y=10) for x in xs], mode, 5)

    def test_arrival_requires_three_samples_and_half_second(self):
        for mode in (ROUTE_FOLLOWING, TARGET_NAVIGATION):
            with self.subTest(mode=mode):
                nav = self.session(mode)
                for t in (0, .25, .375):
                    self.assertFalse(nav.observe((10, 10), True, t))
                self.assertTrue(nav.observe((10, 10), True, .5))
                self.assertEqual(nav.index, 1)
                nav = self.session(mode)
                self.assertFalse(nav.observe((10, 10), True, 0))
                self.assertFalse(nav.observe((10, 10), True, .5))
                self.assertTrue(nav.observe((10, 10), True, .75))

    def test_duplicate_or_untrusted_sample_cannot_advance(self):
        nav = self.session()
        for t in (1, 1.25, 1.25, 1.125):
            self.assertFalse(nav.observe((10, 10), True, t))
        self.assertFalse(nav.observe((10, 10), False, 1.5))
        self.assertFalse(nav.observe((10, 10), True, 1.5))
        for t in (1.75, 2):
            self.assertFalse(nav.observe((10, 10), True, t))
        self.assertTrue(nav.observe((10, 10), True, 2.25))

    def test_overlapping_targets_advance_once_per_confirmation(self):
        nav = self.session(xs=(10, 10))
        for t in (0, .25):
            self.assertFalse(nav.observe((10, 10), True, t))
        self.assertTrue(nav.observe((10, 10), True, .5))
        self.assertEqual(nav.index, 1)
        for t in (.5, .75, 1):
            self.assertFalse(nav.observe((10, 10), True, t))
        self.assertTrue(nav.observe((10, 10), True, 1.25))
        self.assertFalse(nav.skip())
        self.assertEqual(nav.index, 2)

    def test_undo_inside_radius_requires_reentry(self):
        nav = self.session()
        self.assertFalse(nav.undo())
        for t in (0, .25, .5):
            nav.observe((10, 10), True, t)
        self.assertTrue(nav.undo())
        for t in (.75, 1, 1.25):
            self.assertFalse(nav.observe((10, 10), True, t))
        self.assertFalse(nav.observe((100, 10), False, 1.5))  # not a trusted exit
        self.assertFalse(nav.observe((100, 10), True, 1.25))  # not a fresh exit
        for t in (1.75, 2, 2.25):
            self.assertFalse(nav.observe((10, 10), True, t))
        self.assertFalse(nav.observe((16, 10), True, 2.5))
        for t in (2.75, 3):
            self.assertFalse(nav.observe((15, 10), True, t))
        self.assertTrue(nav.observe((15, 10), True, 3.25))

    def test_nonindependent_capture_breaks_streak_and_cannot_supply_exit(self):
        nav = self.session()
        for t in (0, .25):
            self.assertFalse(nav.observe((10, 10), True, t))
        self.assertFalse(nav.observe((10, 10), True, .5, independent=False))
        for t in (.75, 1):
            self.assertFalse(nav.observe((10, 10), True, t))
        self.assertTrue(nav.observe((10, 10), True, 1.25))
        self.assertTrue(nav.undo())
        self.assertFalse(nav.observe((100, 10), True, 1.5, independent=False))
        for t in (1.75, 2, 2.25):
            self.assertFalse(nav.observe((10, 10), True, t))

    def test_exit_clears_partial_arrival(self):
        nav = self.session()
        for t, x in ((0, 10), (.25, 10), (.5, 16), (.75, 10), (1, 10)):
            self.assertFalse(nav.observe((x, 10), True, t))
        self.assertTrue(nav.observe((10, 10), True, 1.25))

    def test_manual_skip_after_undo_does_not_require_reentry(self):
        nav = self.session(TARGET_NAVIGATION, xs=(10, 10))
        self.assertTrue(nav.skip())
        self.assertTrue(nav.undo())
        self.assertTrue(nav.skip())
        self.assertEqual(nav.index, 1)
