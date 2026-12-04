import unittest
from unittest import mock
from concurrent.futures import Future

import cv2
import numpy as np

from experimental_minimap import ExperimentFlags, ExperimentalMasker
from minimap_evidence import MotionEvidence


class MaskCompositionTests(unittest.TestCase):
    def test_strict_experiment_mask_is_intersected_with_color_mask_and_disables_raw(self):
        from overlay import combine_terrain_masks
        strict = np.ones((180, 180), np.uint8) * 255
        strict[44:67, 32:56] = 0
        color = np.ones((180, 180), np.uint8) * 255
        color[80:90, 80:90] = 0
        combined, allow_raw = combine_terrain_masks(strict, color, color_allow_raw=True)
        self.assertFalse(combined[50, 40])
        self.assertFalse(combined[85, 85])
        self.assertFalse(allow_raw)


class EggMotionTests(unittest.TestCase):
    def test_boss_heuristic_alone_is_not_enough_for_mask(self):
        ref=np.random.default_rng(12).integers(0,255,(16,16,3),np.uint8)
        frame=np.random.default_rng(13).integers(0,255,(180,180,3),np.uint8)
        obs=ExperimentalMasker(ExperimentFlags(boss=True)).update(
            frame,sample_id='1',captured_at=1.,generation=0,terrain_shift=None)
        self.assertIsNone(obs.mask)

    def test_hold_requires_valid_motion_evidence_and_conflicting_motion_invalidates(self):
        ref=np.full((19,15,3),70,np.uint8)
        cv2.ellipse(ref,(7,9),(5,8),0,0,360,(248,227,168),-1)
        bright=np.random.default_rng(4).integers(30,120,(180,180,3),np.uint8);bright[56:75,35:50]=ref
        dark=np.random.default_rng(5).integers(30,120,(180,180,3),np.uint8)
        def hold(shift):
            masker=ExperimentalMasker(ExperimentFlags(egg=True),egg_reference=ref)
            masker.update(bright,sample_id='1',captured_at=1.,generation=2,terrain_shift=None)
            return masker.update(dark,sample_id='2',captured_at=1.2,generation=2,terrain_shift=shift)
        self.assertEqual(hold(MotionEvidence(3.,1.,18,.4)).outcomes[-1],('egg','held'))
        self.assertEqual(hold(None).outcomes[-1],('egg','invalidated'))
        self.assertEqual(hold(MotionEvidence(50.,0.,20,.4)).outcomes[-1],('egg','invalidated'))


class CoarseSampleTests(unittest.TestCase):
    def test_coarse_query_sample_and_parent_search_are_separate(self):
        from susu_tracker import FastSusuTracker
        class Local:
            def match(self,*args):return None
        class Pool:
            def __init__(self):self.pending=[]
            def submit(self,fn,*args):
                f=Future();self.pending.append((f,fn,args));return f
            def finish(self):
                f,fn,args=self.pending.pop(0);f.set_result(fn(*args))
        pool=Pool();tracker=FastSusuTracker(Local(),lambda _:(None,1.,0),pool,
            coarse_search=lambda _:((120.,130.),1.,1));tracker.configure_experiments(coarse_enabled=True)
        def frame(seed):return np.random.default_rng(seed).integers(1,255,(180,180,3),np.uint8)
        tracker.update(frame(1),1.,diagnostic_sample='standard-origin',generation=4);pool.finish()
        tracker.update(frame(2),1.1,diagnostic_sample='coarse-query',generation=4)
        self.assertEqual(tracker.coarse_origin_sample,'standard-origin')
        self.assertEqual(tracker.coarse_sample,'coarse-query')
        self.assertEqual(tracker.coarse_query_time,1.1)
        pool.finish();tracker.update(frame(3),1.2,diagnostic_sample='consume-coarse',generation=4)
        p=next(n for n in tracker.notes if n.phase=='coarse_candidate')
        self.assertEqual((p.sample,p.captured_at,p.candidate),('coarse-query',1.1,(120.,130.)))
        self.assertIsNone(p.trusted)

if __name__=='__main__':unittest.main()
