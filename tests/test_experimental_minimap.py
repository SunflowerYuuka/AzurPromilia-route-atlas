import unittest
from concurrent.futures import Future

import numpy as np


class Flags(unittest.TestCase):
    def test_explicit_settings_only(self):
        from experimental_minimap import ExperimentFlags
        self.assertEqual(ExperimentFlags.from_settings({}), ExperimentFlags())
        self.assertEqual(ExperimentFlags.from_settings({'experimental_boss': True, 'experimental_egg': 1,
                                                        'experimental_coarse': True}), ExperimentFlags(coarse=True))

    def test_boss_and_egg_flags_removed(self):
        from experimental_minimap import ExperimentFlags
        flags = ExperimentFlags()
        self.assertFalse(hasattr(flags, 'boss'))
        self.assertFalse(hasattr(flags, 'egg'))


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
