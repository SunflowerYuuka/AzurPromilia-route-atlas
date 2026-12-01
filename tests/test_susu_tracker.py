import math
import unittest

import cv2
import numpy as np

from susu_data import areas
from tools.replay_check import MOVING, ROI, frame_at, open_video


class SusuTrackerTests(unittest.TestCase):
    def test_region_terrain_acquires_then_freezes(self):
        from susu_tracker import tracker_for
        # All patches lie outside the recorded route. Test the returned units,
        # two-frame acquisition, and last-trusted coordinates after occlusion.
        for area in areas():
            with self.subTest(area=area['id']):
                img = cv2.imdecode(np.fromfile(area['image'], np.uint8), cv2.IMREAD_COLOR)
                patch = cv2.resize(img[973:1076, 1135:1238], (180, 180))[:, :, ::-1].copy()
                tracker = tracker_for(area)
                self.assertFalse(tracker.update(patch, 0)[1])
                xy, ok, _ = tracker.update(patch, .2)
                self.assertTrue(ok)
                self.assertLess(math.dist(xy, (1186, 1024)), 3)
                self.assertEqual(tracker.update(np.zeros_like(patch), .4)[:2], (xy, False))

    @unittest.skipUnless(MOVING and MOVING.is_file(), 'original recording not present')
    def test_recorded_minimap_in_susu_pixels_and_wrong_map_rejected(self):
        from susu_tracker import tracker_for
        cap = open_video(MOVING)
        x, y, w, h = ROI
        try:
            patches = [frame_at(cap, t)[y:y+h, x:x+w, ::-1].copy() for t in (14, 14.2)]
        finally:
            cap.release()
        for area in areas():
            tracker = tracker_for(area)
            tracker.update(patches[0], 14)
            xy, ok, _ = tracker.update(patches[1], 14.2)
            with self.subTest(area=area['id']):
                if area['id'] == '100000':
                    self.assertTrue(ok)
                    self.assertLess(math.dist(xy, (784, 1159)), 3)
                else:
                    self.assertFalse(ok)
                    self.assertIsNone(xy)
