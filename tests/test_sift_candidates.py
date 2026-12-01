import math
from pathlib import Path
import tempfile
import unittest

import cv2
import numpy as np


class CandidateTests(unittest.TestCase):
    def test_grayscale_terrain_at_alternate_zoom(self):
        from sift_candidates import CandidateIndex
        rng = np.random.default_rng(51)
        world = cv2.GaussianBlur(rng.integers(0, 255, (400, 540), np.uint8), (5, 5), 1.3)
        patch = cv2.resize(world[70:234, 210:374], (180, 180))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'gray.png'
            cv2.imencode('.png', world)[1].tofile(path)
            idx = CandidateIndex(dict(image=path, width=540, height=400))
            found = idx.propose(cv2.cvtColor(patch, cv2.COLOR_GRAY2RGB), limit=1)
            self.assertTrue(found)
            self.assertLess(math.dist(found[0], (292, 152)), 3)

    def test_both_repeated_shores_are_proposed_not_just_one_peak(self):
        from sift_candidates import CandidateIndex
        rng = np.random.default_rng(301)
        world = np.full((360, 480, 3), (47, 85, 61), np.uint8)
        tile = world[:104, :104].copy()
        cv2.fillPoly(tile, [np.int32([(0, 10), (32, 26), (58, 52), (85, 47), (104, 79), (104, 104), (0, 104)])], (40, 100, 133))
        for y, x in rng.integers(0, 104, size=(20, 2)):
            cv2.circle(tile, (x, y), 2, (66, 96, 75), -1)
        world[50:154, 40:144] = world[203:307, 280:384] = tile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'test.png'
            cv2.imencode('.png', world[:, :, ::-1])[1].tofile(path)
            idx = CandidateIndex(dict(image=path, width=480, height=360))
            patch = cv2.resize(tile, (180, 180))
            cv2.circle(patch, (90, 90), 13, (255, 201, 22), -1)
            found = idx.propose(patch, limit=2)
            self.assertEqual(len(found), 2)
            for xy in ((92, 102), (332, 255)):
                self.assertLess(min(math.dist(xy, p) for p in found), 5)
            self.assertEqual(idx.propose(np.zeros_like(patch)), [])
            self.assertEqual(idx.propose(patch, limit=0), [])
