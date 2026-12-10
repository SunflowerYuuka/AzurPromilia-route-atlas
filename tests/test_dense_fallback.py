import unittest
import numpy as np
from pathlib import Path
from unittest.mock import Mock
from susu_tracker import MINIMAP_SCALE, SusuTracker


class DenseFallbackTest(unittest.TestCase):
    def test_dense_only_candidates_need_repeat_and_occlusion_freezes(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused'), 'width': 2048, 'height': 2048})
        tracker._terrain = Mock(return_value=(None, 0, MINIMAP_SCALE))
        tracker.dense_fallback = Mock(side_effect=[((850,1150),12),((851,1150),13),(None,0)])
        f=np.full((180,180,3), 80, np.uint8)
        self.assertFalse(tracker.update(f,0)[1]); self.assertEqual(tracker.update(f,.16),((851,1150),True,13))
        self.assertEqual(tracker.update(f,.32),((851,1150),False,0))
        self.assertFalse(tracker.locked)
