import tempfile
import unittest
from pathlib import Path

from exploration import Exploration


class MarksTest(unittest.TestCase):
    def test_undo_preserves_other_visits_across_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'marks.sqlite'
            marks = Exploration(path)
            marks.change('valley', 'ore', True)
            marks.change('valley', 'ore', True, 'route-A/stop-1')
            marks.change('valley', 'ore', False, 'route-A/stop-1')
            restored = Exploration(path)
            self.assertTrue(restored.contains('valley', 'ore'))
            self.assertFalse(restored.contains('city', 'ore'))
            restored.change('valley', 'ore', False)
            self.assertFalse(Exploration(path).contains('valley', 'ore'))
