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

    def test_boss_mask_requires_reference_template(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        img = boss(texture())
        self.assertIsNone(ExperimentalMasker(ExperimentFlags(boss=True)).update(
            img, sample_id='1', captured_at=1., generation=0, terrain_shift=None).mask)
        for color in ((210,35,40),(230,172,70)):
            img = boss(texture(), color=color)
            reference = img[45:66,33:54].copy()
            obs = ExperimentalMasker(ExperimentFlags(boss=True), boss_reference=reference).update(
                img, sample_id='1', captured_at=1., generation=0, terrain_shift=None)
            self.assertEqual(obs.outcomes, (('boss','hit'),))
            self.assertFalse(obs.mask[45:66,33:54].any())

    def test_egg_requires_reference_not_brightness(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        img=texture();cv2.ellipse(img,(42,69),(6,9),0,0,360,(250,240,230),-1)
        obs=ExperimentalMasker(ExperimentFlags(egg=True)).update(img,sample_id='1',captured_at=1.,generation=0,terrain_shift=None)
        self.assertIsNone(obs.mask)
        self.assertEqual(obs.outcomes,(('egg','no_evidence'),))

    def test_egg_hold_requires_independent_validated_motion(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        from minimap_evidence import MotionEvidence
        ref=np.full((19,15,3),70,np.uint8);cv2.ellipse(ref,(7,9),(5,8),0,0,360,(248,227,168),-1)
        bright=texture();bright[56:75,35:50]=ref
        good=MotionEvidence(4,2,18,.5)
        for shift, sample, gen, t, want in ((good,'2',0,1.2,'held'),(None,'2',0,1.2,'invalidated'),
            (MotionEvidence(60,0,20,.5),'2',0,1.2,'invalidated'),(good,'1',0,1.2,'invalidated'),
            (good,'2',1,1.2,'invalidated'),(good,'2',0,1.56,'invalidated')):
            m=ExperimentalMasker(ExperimentFlags(egg=True),egg_reference=ref)
            m.update(bright,sample_id='1',captured_at=1.,generation=0,terrain_shift=None)
            obs=m.update(texture(9),sample_id=sample,captured_at=t,generation=gen,terrain_shift=shift)
            self.assertEqual(obs.outcomes[-1],('egg',want))
            self.assertEqual(obs.mask is not None,want=='held')
            if want == 'held':
                self.assertFalse(obs.mask[62, 46])
                self.assertTrue(obs.mask[62, 37])

    def test_combined_mask_budget_fails_closed(self):
        from experimental_minimap import ExperimentalMasker, ExperimentFlags
        img=boss(texture());ref=img[45:66,33:54].copy();base=np.full((180,180),255,np.uint8);base[:35]=0
        obs=ExperimentalMasker(ExperimentFlags(boss=True),boss_reference=ref).update(
            img,sample_id='1',captured_at=1.,generation=0,terrain_shift=None,base_mask=base)
        self.assertEqual(obs.outcomes[-1],('mask','insufficient_terrain'));self.assertIsNone(obs.mask)


class InlinePool:
    def __init__(self): self.jobs=[]
    def submit(self,fn,*args):
        f=Future();self.jobs.append((f,fn,args));return f
    def finish(self):
        f,fn,args=self.jobs[-1];f.set_result(fn(*args))


class Coarse(unittest.TestCase):
    def fixture(self,normal,coarse):
        from susu_tracker import FastSusuTracker,LocalTerrain
        ground=np.random.default_rng(28).integers(20,235,(420,420),np.uint8);pool=InlinePool()
        tracker=FastSusuTracker(LocalTerrain(ground),normal,pool,coarse_search=coarse);tracker.configure_experiments(coarse_enabled=True)
        def sample(x,t,**kw):return tracker.update(np.repeat(ground[120:300,x-90:x+90,None],3,axis=2),t,**kw)
        return tracker,pool,sample
    def test_standard_proposal_preempts_coarse(self):
        tr,pool,s=self.fixture(lambda _:((40.,40.),1.,6),self.fail);s(200,0.);pool.finish();s(201,.2)
        self.assertEqual(len(pool.jobs),1);self.assertTrue(any(n.phase=='verify_current' for n in tr.notes))
    def test_coarse_candidate_is_not_lock_and_query_frame_is_recorded(self):
        tr,pool,s=self.fixture(lambda _:(None,1.,0),lambda _:((200.,210.),1.,1))
        s(200,0.,diagnostic_sample='origin');pool.finish();s(201,.1,diagnostic_sample='current');pool.finish()
        self.assertFalse(s(202,.2,diagnostic_sample='second')[1])
        proposal=next(n for n in tr.notes if n.phase=='coarse_candidate')
        self.assertEqual((proposal.sample,proposal.captured_at,proposal.candidate),('current',.1,(200.,210.)))
        self.assertEqual(tr.coarse_origin_sample,'origin')
        self.assertEqual(tr.coarse_query_time,.1)
        self.assertTrue(s(203,.3,diagnostic_sample='third')[1])
    def test_stale_result_is_not_verified(self):
        tr,pool,s=self.fixture(lambda _:(None,1.,0),lambda _:((200.,210.),1.,1))
        s(200,0.);s(201,.8);s(202,1.6);pool.finish();s(203,2.1)
        self.assertTrue(any(n.reason=='timeout' for n in tr.notes))
        self.assertFalse(any(n.phase in {'coarse_candidate','verify_current'} for n in tr.notes))
    def test_masked_crop_never_submits_raw_or_coarse_job(self):
        tr,pool,s=self.fixture(self.fail,self.fail);m=np.ones((180,180),np.uint8);m[45:65,33:54]=0
        s(200,0.,terrain_mask=m);self.assertEqual(pool.jobs,[])
    def test_proposal_helper_is_bounded(self):
        from susu_tracker import propose_coarse
        seen=[];got=propose_coarse(lambda:[1,2,3,4],lambda x:seen.append(x) or (x,x*2),now=2.,next_allowed=1.)
        self.assertEqual(got,((1,2),3.));self.assertEqual(seen,[1,2,3])

if __name__=='__main__':unittest.main()
