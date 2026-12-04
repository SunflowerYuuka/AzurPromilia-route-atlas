import unittest

import numpy as np

import minimap_symbols as symbols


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
