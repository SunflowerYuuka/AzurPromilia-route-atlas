import unittest
from overlay import tracking_profile


class RuntimeProfile(unittest.TestCase):
    def test_cpu_is_visible_and_slow(self):
        label, interval = tracking_profile('valley', {'AZUR_FAST_TRACKING': '0', 'AZUR_LOFTR_WEIGHTS': 'private', 'AZUR_LOFTR_DEVICE': 'cpu'})
        self.assertIn('CPU', label)
        self.assertIn('慢', label)
        self.assertGreater(interval, .16)

    def test_fast_profile_labels_local_follow_and_cpu_background_search(self):
        env = {'AZUR_LOFTR_WEIGHTS': 'private', 'AZUR_LOFTR_DEVICE': 'cpu'}
        self.assertEqual(tracking_profile('valley', env), ('局部跟随 · LoFTR CPU 后台重定位', .16))
        self.assertEqual(tracking_profile('valley', env, replay=True), ('LoFTR CPU 慢速', .8))
        self.assertEqual(tracking_profile(None, env), ('', .16))

    def test_cuda_and_regular(self):
        env = {'AZUR_LOFTR_WEIGHTS':'private','AZUR_LOFTR_DEVICE':'cuda'}
        self.assertEqual(tracking_profile('valley', env), ('局部跟随 · LoFTR CUDA 后台重定位', .16))
        self.assertEqual(tracking_profile(None, env), ('', .16))
        self.assertEqual(tracking_profile('valley', {}), ('局部跟随 · SIFT 后台重定位', .16))
