import unittest

import numpy as np

import minimap_symbols as symbols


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
