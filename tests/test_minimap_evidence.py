import unittest

import cv2
import numpy as np


def texture(seed=4):
    gray = cv2.GaussianBlur(np.random.default_rng(seed).integers(0, 256, (180, 180), np.uint8), (5, 5), 1)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)


def translated(frame, dx, dy):
    return cv2.warpAffine(frame, np.float32([[1, 0, dx], [0, 1, dy]]), frame.shape[1::-1])


class MotionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.frame = texture()
        self.mask = np.full(self.frame.shape[:2], 255, np.uint8)

    def test_stationary_texture_rejects_large_candidate_jump(self):
        from minimap_evidence import MotionGate, estimate_translation
        gate = MotionGate()
        self.assertTrue(gate.check((100, 200), 0, None, 1.75))
        evidence = estimate_translation(self.frame, self.frame, self.mask, self.mask)
        self.assertIsNotNone(evidence)
        self.assertFalse(gate.check((124, 200), .2, evidence, 1.75))
        # A rejected point cannot become the next trusted baseline.
        self.assertTrue(gate.check((100, 200), .4, evidence, 1.75))

    def test_real_translation_is_accepted(self):
        from minimap_evidence import MotionGate, estimate_translation
        moved = translated(self.frame, -19, 9)
        evidence = estimate_translation(self.frame, moved, self.mask, self.mask)
        self.assertIsNotNone(evidence)
        self.assertAlmostEqual(evidence.dx, -19, delta=.6)
        self.assertAlmostEqual(evidence.dy, 9, delta=.6)
        self.assertGreaterEqual(evidence.support, 6)
        self.assertLess(evidence.residual, 2)
        for valid, candidate in [(True, (138, 182)), (False, (62, 218)), (False, (119, 191))]:
            with self.subTest(candidate=candidate):
                gate = MotionGate()
                gate.check((100, 200), 0, None, 2.)
                self.assertEqual(gate.check(candidate, .2, evidence, 2.), valid)

    def test_sparse_or_occluded_pair_abstains(self):
        from minimap_evidence import MotionGate, estimate_translation
        icon = np.zeros_like(self.frame)
        icon[65:115, 65:115] = self.frame[65:115, 65:115]
        sparse = np.zeros_like(self.mask)
        sparse[64:116, 64:116] = 255
        for old, new, pm, cm in ((icon, icon, self.mask, self.mask),
                                 (self.frame, self.frame, self.mask, sparse),
                                 (self.frame, self.frame, sparse, self.mask),
                                 (self.frame, texture(93), self.mask, self.mask),
                                 (self.frame, np.zeros_like(self.frame), self.mask, self.mask),
                                 (self.frame, self.frame[:100], self.mask, self.mask[:100])):
            with self.subTest():
                self.assertIsNone(estimate_translation(old, new, pm, cm))
        gate = MotionGate()
        gate.check((100, 200), 0, None, 1.75)
        self.assertTrue(gate.check((150, 200), .2, None, 1.75))

    def test_canonical_mask_preserves_downsampled_holes_and_interpolation_footprint(self):
        from minimap_evidence import canonical_mask
        native = np.ones((540, 540), np.uint8)
        native[270, 270] = 0
        self.assertFalse(canonical_mask(native, (540, 540, 3))[90, 90])
        native = np.ones((100, 320), np.uint8)
        native[57, 179] = 0
        # Linear interpolation of a one-pixel indicator shows every canonical
        # pixel whose RGB could depend on the excluded native pixel.
        footprint = cv2.resize(np.float32(native == 0), (180, 180)) > 0
        self.assertTrue(footprint.any())
        usable = canonical_mask(native, (100, 320, 3))
        self.assertFalse(usable[footprint].any())
        self.assertTrue(usable[0, 0])

    def test_excluded_pixels_cannot_affect_translation(self):
        from minimap_evidence import estimate_translation
        moved = translated(self.frame, -19, 9)
        pm, cm = self.mask.copy(), self.mask.copy()
        pm[67:112, 68:111] = 0
        cm[54:99, 77:123] = 0
        old_noisy, new_noisy = self.frame.copy(), moved.copy()
        old_noisy[pm == 0] = texture(111)[pm == 0]
        new_noisy[cm == 0] = texture(112)[cm == 0]
        original = estimate_translation(self.frame, moved, pm, cm)
        self.assertIsNotNone(original)
        self.assertAlmostEqual(original.dx, -19, delta=.6)
        self.assertAlmostEqual(original.dy, 9, delta=.6)
        self.assertEqual(original, estimate_translation(old_noisy, new_noisy, pm, cm))

    def test_inconsistent_motion_abstains(self):
        from minimap_evidence import estimate_translation
        pulled = translated(self.frame, -14, 0)
        pulled[90:] = translated(self.frame, 14, 0)[90:]
        self.assertIsNone(estimate_translation(self.frame, pulled, self.mask, self.mask))

    def test_gate_reset_does_not_compare_to_old_anchor(self):
        from minimap_evidence import MotionGate, estimate_translation
        still = estimate_translation(self.frame, self.frame, self.mask, self.mask)
        gate = MotionGate()
        gate.check((100, 100), 1, None, 1.)
        gate.reset()
        self.assertTrue(gate.check((999, 999), 1.2, still, 1.))
