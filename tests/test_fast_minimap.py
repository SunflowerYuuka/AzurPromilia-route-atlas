import unittest

import numpy as np

import minimap_symbols as symbols


class AsyncTrackingTests(unittest.TestCase):
    def test_reports_no_candidate_separately_from_latest_frame_rejection(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st

        ground = np.random.default_rng(28).integers(20, 235, (420, 420), np.uint8)
        pool = Mock()
        empty, bad, retry = Future(), Future(), Future()
        pool.submit.side_effect = [empty, bad, retry]
        tr = st.FastSusuTracker(st.LocalTerrain(ground), lambda _: None, pool)

        def sample(x, t):
            rgb = np.repeat(ground[120:300, x-90:x+90, None], 3, axis=2)
            return tr.update(rgb, t)

        self.assertEqual(sample(200, 0), (None, False, 0))
        self.assertEqual(getattr(tr, 'last_stage', None), 'searching')
        empty.set_result((None, 1., 0))
        self.assertEqual(sample(201, .55), (None, False, 0))
        self.assertEqual(tr.last_stage, 'no_candidate')  # even though a retry was queued
        bad.set_result(((40, 40), 1., 8))
        self.assertEqual(sample(202, .7), (None, False, 0))
        self.assertEqual(tr.last_stage, 'rejected')

    def test_empty_completion_then_cooldown_are_distinct(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st

        pool = Mock()
        empty, retry = Future(), Future()
        pool.submit.side_effect = [empty, retry]
        tr = st.FastSusuTracker(Mock(), lambda _: None, pool)
        tr.update(np.full((40, 40, 3), 1, np.uint8), 0.)
        empty.set_result((None, 1., 0))
        observed = []
        for i, t in enumerate((.1, .2, .5), 2):
            self.assertEqual(tr.update(np.full((40, 40, 3), i, np.uint8), t), (None, False, 0))
            observed.append(tr.last_stage)
        self.assertEqual(observed, ['no_candidate', 'waiting', 'searching'])

    def test_failed_future_is_not_a_search_for_which_no_candidate_exists(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st

        pool = Mock()
        failed = Future()
        pool.submit.return_value = failed
        tr = st.FastSusuTracker(Mock(), lambda _: None, pool)
        tr.update(np.zeros((40, 40, 3), np.uint8), 0.)
        failed.set_exception(RuntimeError('test search failure'))
        with self.assertLogs('susu_tracker', 'ERROR'):
            self.assertEqual(tr.update(np.ones((40, 40, 3), np.uint8), .1), (None, False, 0))
        self.assertEqual(tr.last_stage, 'search_failed')

    def test_index_exception_does_not_masquerade_as_active_search(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st

        pool = Mock()
        prepare, search = Future(), Future()
        pool.submit.side_effect = [prepare, search]
        tr = st.FastSusuTracker(Mock(), lambda _: None, pool, prepare=lambda: False)
        prepare.set_exception(RuntimeError('test index failure'))
        with self.assertLogs('susu_tracker', 'ERROR'):
            self.assertEqual(tr.update(np.zeros((40, 40, 3), np.uint8), 0.), (None, False, 0))
        self.assertEqual(tr.last_stage, 'search_failed')
        self.assertEqual(tr.update(np.ones((40, 40, 3), np.uint8), .1), (None, False, 0))
        self.assertEqual(tr.last_stage, 'searching')

    def test_expired_pending_candidate_is_not_checked_against_latest_pixels(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st

        pool = Mock()
        first, retry = Future(), Future()
        pool.submit.side_effect = [first, retry]
        local = Mock()
        local.match.return_value = 200., 210.
        tr = st.FastSusuTracker(local, lambda _: None, pool)
        tr.update(np.zeros((40, 40, 3), np.uint8), 0.)
        first.set_result(((200, 210), 1., 8))
        self.assertEqual(tr.update(np.ones((40, 40, 3), np.uint8), .1), (None, False, 8))
        self.assertEqual(tr.update(np.full((40, 40, 3), 2, np.uint8), 1.), (None, False, 0))
        local.match.assert_called_once()  # first recheck only
        self.assertEqual(tr.last_stage, 'expired')

    def test_reports_pending_candidate_rejected_on_second_distinct_frame(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st

        ground = np.random.default_rng(28).integers(20, 235, (420, 420), np.uint8)
        pool = Mock()
        result = Future()
        pool.submit.return_value = result
        tr = st.FastSusuTracker(st.LocalTerrain(ground), lambda _: None, pool)

        def frame(x):
            return np.repeat(ground[120:300, x-90:x+90, None], 3, axis=2)

        tr.update(frame(200), 0)
        result.set_result(((200, 210), 1., 8))
        self.assertEqual(tr.update(frame(201), .2), (None, False, 8))
        self.assertEqual(getattr(tr, 'last_stage', None), 'searching')
        self.assertEqual(tr.update(frame(310), .4), (None, False, 0))
        self.assertEqual(tr.last_stage, 'rejected')

    def test_background_candidate_needs_two_distinct_current_frames_and_lock_skips_search(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import cv2
        import susu_tracker as st
        self.assertTrue(hasattr(st, 'FastSusuTracker'), 'asynchronous tracker missing')
        ground = np.random.default_rng(24).integers(20, 235, (420, 420), np.uint8)
        def frame(x):
            return cv2.cvtColor(ground[120:300, x-90:x+90], cv2.COLOR_GRAY2RGB)
        future = Future()
        pool = Mock()
        pool.submit.return_value = future
        tr = st.FastSusuTracker(st.LocalTerrain(ground), Mock(), pool)
        self.assertFalse(tr.update(frame(200), 0)[1])
        future.set_result(((200, 210), 1., 8))
        self.assertFalse(tr.update(frame(201), .2)[1])
        self.assertFalse(tr.update(frame(201), .4)[1])
        self.assertEqual(tr.last_stage, 'duplicate')
        self.assertEqual(tr.update(frame(202), .6), ((202., 210.), True, 8))
        self.assertEqual(getattr(tr, 'last_stage', None), 'locked')
        xy, trusted, _ = tr.update(frame(204), .8)
        self.assertTrue(trusted)
        self.assertEqual(xy, (204., 210.))
        pool.submit.assert_called_once()

    def test_index_warmup_does_not_age_the_first_search_frame(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st
        pool, prepare, search = Mock(), Mock(), Mock()
        warming, locating = Future(), Future()
        pool.submit.side_effect = [warming, locating]
        tr = st.FastSusuTracker(Mock(), search, pool, prepare=prepare)
        for i in range(8):
            frame = np.full((180, 180, 3), i, np.uint8)
            self.assertFalse(tr.update(frame, i * .4)[1])
            self.assertEqual(getattr(tr, 'last_stage', None), 'indexing')
        pool.submit.assert_called_once_with(prepare)
        warming.set_result(None)
        current = np.full((180, 180, 3), 12, np.uint8)
        self.assertFalse(tr.update(current, 3.)[1])
        fn, snapshot = pool.submit.call_args.args
        self.assertIs(fn, search)
        np.testing.assert_array_equal(snapshot, current)
        self.assertIsNot(snapshot, current)

    def test_old_background_result_is_not_verified_on_a_new_frame(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st
        first, second = Future(), Future()
        pool = Mock()
        pool.submit.side_effect = [first, second]
        local = Mock()
        tr = st.FastSusuTracker(local, Mock(), pool)
        def sample(n, t):
            return tr.update(np.full((180, 180, 3), n, np.uint8), t)
        for n, t in enumerate((0, .4, .8, 1.2, 1.6, 2.)):
            self.assertFalse(sample(n, t)[1])
        first.set_result(((200, 210), 1., 8))
        self.assertFalse(sample(9, 2.1)[1])
        self.assertEqual(tr.last_stage, 'expired')
        self.assertEqual(pool.submit.call_count, 2)
        local.match.assert_not_called()

    def test_capture_reset_invalidates_running_candidate(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        import susu_tracker as st
        self.assertTrue(hasattr(st, 'FastSusuTracker'), 'asynchronous tracker missing')
        first, second = Future(), Future()
        first.set_running_or_notify_cancel()
        pool = Mock()
        pool.submit.side_effect = [first, second]
        local = Mock()
        tr = st.FastSusuTracker(local, Mock(), pool)
        frame = np.zeros((180, 180, 3), np.uint8)
        tr.update(frame, 0)
        tr.reset_tracking()
        first.set_result(((200, 210), 1., 8))
        self.assertFalse(tr.update(frame, .1)[1])
        self.assertEqual(pool.submit.call_count, 2)
        local.match.assert_not_called()


class LocalMatchTests(unittest.TestCase):
    def test_restricted_ground_match_and_out_of_window_refusal(self):
        import cv2
        import susu_tracker
        self.assertTrue(hasattr(susu_tracker, 'LocalTerrain'), 'local matcher missing')
        ground = np.random.default_rng(14).integers(20, 235, (360, 400), np.uint8)
        local = susu_tracker.LocalTerrain(ground)
        crop = cv2.cvtColor(ground[88:268, 116:296], cv2.COLOR_GRAY2RGB)
        mask = np.ones((180, 180), np.uint8)
        mask[40:60, 55:75] = 0
        crop[40:60, 55:75] = 255
        xy = local.match(crop, (200, 180), 1., 16, mask)
        self.assertIsNotNone(xy)
        np.testing.assert_allclose(xy, (206, 178), atol=1)
        self.assertIsNone(local.match(crop, (145, 180), 1., 16, mask))


class FastMaskTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(symbols, 'color_terrain_mask'), 'color mask missing')
        self.frame = np.full((180, 180, 3), (70, 106, 93), np.uint8)

    def test_masks_white_and_gold_but_not_red_and_preserves_input(self):
        self.frame[55, 55] = (240, 240, 240)
        self.frame[65, 120] = (245, 190, 20)
        self.frame[121, 109] = (245, 40, 30)
        before = self.frame.copy()
        mask = symbols.color_terrain_mask(self.frame)
        self.assertEqual((mask[55, 58], mask[65, 117], mask[121, 109]), (0, 0, 255))
        np.testing.assert_array_equal(self.frame, before)

    def test_abstains_on_large_bright_region(self):
        self.frame[25:150, 25:150] = 245
        self.assertIsNone(symbols.color_terrain_mask(self.frame))

    def test_abstains_on_no_match_or_unsupported_crop(self):
        self.assertIsNone(symbols.color_terrain_mask(self.frame))
        self.assertIsNone(symbols.color_terrain_mask(self.frame[:100]))
