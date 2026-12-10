"""Offline tests; opt into the real CPU/GPU model with AZUR_LOFTR_WEIGHTS."""
import math
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import cv2
import numpy as np


class DenseTests(unittest.TestCase):
    def setUp(self):
        from dense_verify import DenseVerifier
        self.v = DenseVerifier()
        self.mini = np.random.default_rng(2).integers(0, 256, (180, 180, 3), np.uint8)
        self.terrain = self.mini[:, :, 0].repeat(3, axis=0).repeat(3, axis=1)
        self.p = np.float32([(x, y) for x in (56, 80, 112, 136) for y in (56, 80, 112, 136)])

    def test_default_is_disabled_and_no_ml_import(self):
        code = "import sys; from dense_verify import DenseVerifier; DenseVerifier(); assert not ({'torch','kornia'} & sys.modules.keys())"
        subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1], check=True)
        self.assertEqual(self.v.verify(self.mini, self.terrain, [(260, 260)], .5), (None, 0))

    def test_ready_reports_only_a_loaded_local_model(self):
        self.assertFalse(self.v.ready)
        self.v._model = object()
        self.assertTrue(self.v.ready)

    def test_explicit_missing_checkpoint_reports_load_problem(self):
        from dense_verify import DenseModelError, DenseVerifier
        with self.assertRaises(DenseModelError):
            DenseVerifier('no-such-local-model.ckpt')

    def verify_points(self, p, q, candidates=((260, 260),)):
        # Substitute only the expensive external feature matcher. The actual
        # crop, masking, uniqueness, geometry, and competition paths still run.
        self.v._model = object()
        with patch.object(self.v, '_match', return_value=(p, q, np.ones(len(p)))):
            return self.v.verify(self.mini, self.terrain, list(candidates), .5)

    def test_recovers_offset_in_full_map_pixels(self):
        xy, votes = self.verify_points(self.p, self.p + (16 + 8, 16 - 4))
        self.assertGreaterEqual(votes, 10)
        self.assertLess(math.dist(xy, (263.75, 258.125)), .2)

    def test_rejects_conflicting_location(self):
        self.assertEqual(self.verify_points(self.p, self.p+16, ((140, 140), (340, 340))), (None, 0))

    def test_duplicate_endpoints_masked_icons_wrong_scale_and_collinear_support(self):
        for p, q in [(np.tile(self.p[:4], (8, 1)), np.tile(self.p[:4]+16, (8, 1))),
                     (self.p, np.tile(self.p[:4]+16, (4, 1))),
                     (self.p, (self.p-96)*1.4+112),
                     (self.p*.15+82, self.p*.15+98),
                     (self.p*.15+3, self.p*.15+19),
                     (np.column_stack([np.arange(40,152,8), np.full(14,60)]),
                      np.column_stack([np.arange(56,168,8), np.full(14,76)]))]:
            with self.subTest(sample=p[0]):
                self.assertEqual(self.verify_points(p, q), (None, 0))

    @unittest.skipUnless(os.getenv('AZUR_LOFTR_WEIGHTS'), 'explicit local model not configured')
    def test_real_model_scaled_patch_wrong_and_duplicated_terrain(self):
        from dense_verify import DenseVerifier
        from susu_data import areas
        area = next(a for a in areas() if a['id']=='100000')
        terrain = cv2.imdecode(np.fromfile(area['image'], np.uint8), cv2.IMREAD_GRAYSCALE)
        mini = cv2.cvtColor(cv2.resize(terrain[973:1076,1135:1238], (200,200)), cv2.COLOR_GRAY2RGB)
        cv2.circle(mini, (100,100), 11, (255,0,0), -1)
        import torch
        with patch.object(torch.hub, 'load_state_dict_from_url', side_effect=AssertionError('network forbidden')):
            v = DenseVerifier(os.environ['AZUR_LOFTR_WEIGHTS'], os.getenv('AZUR_LOFTR_DEVICE','cpu'))
            wrong = (700, 1300)
            xy, votes = v.verify(mini, terrain, [wrong, (1194,1020)], 103/180)
            self.assertIsNotNone(xy)
            self.assertLess(math.dist(xy, (1186,1024)), 3)
            self.assertGreaterEqual(votes, 10)
            self.assertEqual(v.verify(mini, terrain, [wrong], 103/180), (None, 0))
            double = np.concatenate([terrain,terrain],axis=1)
            self.assertEqual(v.verify(mini, double, [(1186,1024),(1186+terrain.shape[1],1024)], 103/180), (None, 0))
