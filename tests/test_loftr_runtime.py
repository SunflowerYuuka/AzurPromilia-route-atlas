import unittest
from overlay import tracking_profile


class RuntimeProfile(unittest.TestCase):
    def test_cpu_is_visible_and_slow(self):
        label, interval = tracking_profile('valley', {'AZUR_LOFTR_WEIGHTS': 'private', 'AZUR_LOFTR_DEVICE': 'cpu'})
        self.assertIn('CPU', label)
        self.assertIn('慢', label)
        self.assertGreater(interval, .16)

    def test_cuda_and_regular(self):
        env = {'AZUR_LOFTR_WEIGHTS':'private','AZUR_LOFTR_DEVICE':'cuda'}
        self.assertEqual(tracking_profile('valley', env), ('LoFTR CUDA', .16))
        self.assertEqual(tracking_profile(None, env), ('', .16))
        self.assertEqual(tracking_profile('valley', {}), ('', .16))
