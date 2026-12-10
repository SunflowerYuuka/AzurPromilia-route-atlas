import json
import subprocess
import sys
import unittest
from pathlib import Path


class SusuReplayCheckTests(unittest.TestCase):
    def test_synthetic_cli_measures_false_jumps_and_recovery(self):
        root = Path(__file__).resolve().parents[1]
        run = subprocess.run([sys.executable, str(root / 'tools/susu_replay_check.py'), '--synthetic'],
                             cwd=root, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        data = json.loads(run.stdout)
        self.assertGreater(data['without_motion']['false_jumps'], 0)
        self.assertEqual(data['with_motion']['false_jumps'], 0)
        self.assertEqual(data['with_motion']['failed_acquisitions'], 0)
        self.assertLessEqual(data['with_motion']['recovery_s']['teleport'], 3.2)
        for method in ('without_motion', 'with_motion'):
            self.assertGreater(data[method]['per_frame_ms']['p95'], 0)
