import unittest
from concurrent.futures import Future

import cv2
import numpy as np


def texture(seed=42):
    g = np.random.default_rng(seed).integers(45, 145, (180, 180), np.uint8)
    return np.repeat(g[:, :, None], 3, axis=2)


def boss(rgb, x=43, y=55, color=(210, 35, 40), portrait=True):
    cv2.circle(rgb, (x, y), 10, color, 2)
    if portrait:
        cv2.ellipse(rgb, (x, y-2), (3, 4), 0, 0, 360, (188, 132, 105), -1)
        cv2.ellipse(rgb, (x, y+5), (5, 2), 0, 0, 360, (55, 87, 130), -1)
    return rgb


class Masks(unittest.TestCase):
    def test_explicit_settings_only(self):
        from experimental_minimap import ExperimentFlags
        self.assertEqual(ExperimentFlags.from_settings({}), ExperimentFlags())
        self.assertEqual(ExperimentFlags.from_settings({'experimental_boss': True, 'experimental_egg': 1,
                                                       'experimental_coarse': True}), ExperimentFlags(True, False, True))

    def test_red_gold_structural_framed_portrait_is_masked_off_center(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        for color in ((210, 35, 40), (230, 172, 70)):
            img = boss(texture(), color=color)
            observation = ExperimentalMasker(ExperimentFlags(boss=True)).update(
                img, sample_id='1', captured_at=1., generation=0, terrain_shift=None)
            self.assertEqual(observation.outcomes, (('boss', 'hit'),))
            self.assertFalse(observation.mask[45:66, 33:54].any())
            self.assertTrue(observation.mask[90, 90])

    def test_empty_cropped_centered_and_ambiguous_never_mask(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        for label, rgb in (('empty', texture()), ('no-portrait', boss(texture(), portrait=False)),
                           ('cropped', boss(texture(), x=5)), ('center', boss(texture(), x=90, y=90)),
                           ('ambiguous', boss(boss(texture()), x=132, y=62))):
            observation = ExperimentalMasker(ExperimentFlags(boss=True)).update(
                rgb, sample_id='1', captured_at=1., generation=0, terrain_shift=None)
            with self.subTest(label=label):
                self.assertIsNone(observation.mask)

    def test_egg_requires_structural_reference_and_not_brightness_alone(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        img = texture()
        cv2.ellipse(img, (42, 69), (6, 9), 0, 0, 360, (250, 240, 230), -1)
        observation = ExperimentalMasker(ExperimentFlags(egg=True)).update(
            img, sample_id='1', captured_at=1., generation=0, terrain_shift=None)
        self.assertIsNone(observation.mask)
        self.assertEqual(observation.outcomes, (('egg', 'no_evidence'),))

    def test_fixture_egg_hold_only_for_new_frame_valid_motion_crop_epoch_and_time(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        ref = np.full((19, 15, 3), 70, np.uint8)
        cv2.ellipse(ref, (7, 9), (5, 8), 0, 0, 360, (248, 227, 168), -1)
        cv2.line(ref, (4, 10), (10, 7), (150, 100, 84), 2)
        bright = texture(); bright[56:75, 35:50] = ref
        for sample, t, gen, shape, motion, expected in (
                ('2', 1.2, 0, (180,180), (4,2), 'held'),
                ('1', 1.2, 0, (180,180), (4,2), 'invalidated'),
                ('2', 1.2, 1, (180,180), (4,2), 'invalidated'),
                ('2', 1.2, 0, (160,160), (4,2), 'invalidated'),
                ('2', 1.2, 0, (180,180), (70,0), 'invalidated'),
                ('2', 1.56, 0, (180,180), (4,2), 'invalidated'),
                ('2', 1.2, 0, (180,180), None, 'invalidated')):
            m = ExperimentalMasker(ExperimentFlags(egg=True), egg_reference=ref)
            m.update(bright, sample_id='1', captured_at=1., generation=0, terrain_shift=None)
            dark = texture(14)
            dark = dark[:shape[0], :shape[1]].copy()
            obs = m.update(dark, sample_id=sample, captured_at=t, generation=gen, terrain_shift=motion)
            self.assertEqual(obs.outcomes[-1], ('egg', expected))
            if expected == 'held':
                self.assertIsNotNone(obs.mask)
                self.assertEqual(obs.mask[65, 42], 0)
            else:
                self.assertIsNone(obs.mask)

    def test_base_terrain_budget_failure_returns_no_mask(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        img = boss(texture())
        base = np.ones((180, 180), np.uint8) * 255
        base[:35] = 0
        obs = ExperimentalMasker(ExperimentFlags(boss=True)).update(
            img, sample_id='1', captured_at=1., generation=0, terrain_shift=None, base_mask=base)
        self.assertEqual(obs.outcomes[-1], ('mask', 'insufficient_terrain'))
        self.assertIsNone(obs.mask)


class InlinePool:
    def __init__(self): self.jobs = []
    def submit(self, fn, *args):
        future = Future(); self.jobs.append((future, fn, args)); return future
    def finish(self):
        future, fn, args = self.jobs[-1]; future.set_result(fn(*args))


class Coarse(unittest.TestCase):
    def fixture(self, normal, coarse):
        from susu_tracker import FastSusuTracker, LocalTerrain
        ground = np.random.default_rng(28).integers(20, 235, (420, 420), np.uint8)
        pool = InlinePool()
        tracker = FastSusuTracker(LocalTerrain(ground), normal, pool, coarse_search=coarse)
        tracker.configure_experiments(coarse_enabled=True)
        def sample(x, t, **kwargs):
            rgb = np.repeat(ground[120:300, x-90:x+90, None], 3, axis=2)
            return tracker.update(rgb, t, **kwargs)
        return tracker, pool, sample

    def test_standard_candidate_prevents_coarse_retry(self):
        tracker, pool, sample = self.fixture(lambda _: ((40., 40.), 1., 6), self.fail)
        sample(200, 0.); pool.finish(); sample(201, .2)
        self.assertEqual(len(pool.jobs), 1)
        self.assertTrue(any(n.phase == 'verify_current' for n in tracker.notes))

    def test_coarse_only_after_standard_none_candidate_is_not_lock_and_two_updates_needed(self):
        tracker, pool, sample = self.fixture(lambda _: (None, 1., 0), lambda _: ((200., 210.), 1., 1))
        self.assertFalse(sample(200, 0., diagnostic_sample='origin')[1])
        self.assertFalse(any(n.phase == 'coarse_candidate' and n.sample == 'origin' for n in tracker.diagnostic_history))
        pool.finish()
        self.assertFalse(sample(201, .1, diagnostic_sample='current')[1])
        pool.finish()
        self.assertFalse(sample(202, .2, diagnostic_sample='second')[1])
        self.assertTrue(any(n.phase == 'coarse_candidate' and n.sample == 'origin' and n.candidate == (200., 210.)
                            for n in tracker.notes))
        self.assertTrue(any(n.phase == 'verify_current' and n.sample == 'second' for n in tracker.notes))
        self.assertTrue(sample(203, .3, diagnostic_sample='third')[1])
        self.assertTrue(any(n.phase == 'verify_second' for n in tracker.notes))

    def test_stale_or_expired_coarse_never_verified(self):
        tracker, pool, sample = self.fixture(lambda _: (None, 1., 0), lambda _: ((200., 210.), 1., 1))
        sample(200, 0.); sample(201, .8); sample(202, 1.6); pool.finish(); sample(203, 2.1)
        self.assertTrue(any(n.reason == 'timeout' for n in tracker.notes))
        self.assertFalse(any(n.phase in {'coarse_candidate', 'verify_current'} for n in tracker.notes))

    def test_masked_crop_never_submits_raw_or_coarse_job(self):
        tracker, pool, sample = self.fixture(self.fail, self.fail)
        mask = np.ones((180, 180), np.uint8); mask[45:65,33:54] = 0
        sample(200, 0., terrain_mask=mask)
        self.assertEqual(pool.jobs, [])

    def test_low_res_coarse_proposal_is_refined_and_bounded(self):
        from susu_tracker import propose_coarse
        seen = []
        result = propose_coarse(lambda: [1,2,3,4], lambda x: seen.append(x) or (x, x*2), now=2., next_allowed=1.)
        self.assertEqual(result, ((1,2), 3.))
        self.assertEqual(seen, [1,2,3])


if __name__ == '__main__': unittest.main()
